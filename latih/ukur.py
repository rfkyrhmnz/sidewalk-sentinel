"""Ukur seberapa baik YOLO menemukan objek pada footage Anda: recall dan presisi, dipecah menurut ukuran kotak
(tinggi di masukan model), lokasi, dan kondisi cuaca/cahaya.

Yang diukur adalah jalur yang sama dengan aplikasi (detector.py): model.predict(frame BGR, conf, imgsz, classes=...).
Karena itu jalankan pada gambar_deploy/ (640 px, JPEG 70: apa yang sampai ke server), dan bandingkan dengan gambar/.

Label: berkas YOLO .txt per gambar (nama sama dengan gambar), baris "kelas cx cy w h" ternormalisasi, kelas COCO
(0 person, 1 bicycle, 2 car, 3 motorcycle, 5 bus, 7 truck), yaitu keluaran `yolo predict save_txt=True` yang sudah Anda koreksi.
Kolom ke-6 (keyakinan) bila ada diabaikan.

Pemakaian (dari akar repo; folder footage diisi dari footage_latih.zip, lihat latih/TUTOR.md):
    python latih/ukur.py --gambar latih/footage/gambar_deploy --label latih/footage/label --model yolo11n.pt --imgsz 640 960 1280
    python latih/ukur.py --gambar latih/footage/gambar_deploy --label latih/footage/label --conf 0.30 0.15 --csv hasil.csv
Setiap kombinasi (imgsz x conf) dilaporkan terpisah. Bawaan aplikasi: imgsz 640, conf 0,30.
"""
from __future__ import annotations

import argparse
import csv
import sys
from collections import defaultdict
from pathlib import Path

KELOMPOK = {0: "orang", 1: "kendaraan", 2: "kendaraan", 3: "kendaraan", 5: "kendaraan", 7: "kendaraan"}
PITA = (16, 32, 64, 128)                      # batas tinggi kotak (piksel masukan model); COCO menyebut < 32 px "kecil"
IOU_COCOK = 0.5


def nama_pita(h: float) -> str:
    lo = 0
    for hi in PITA:
        if h < hi:
            return f"{lo}-{hi}"
        lo = hi
    return f">={lo}"


def urutan_pita() -> list[str]:
    out, lo = [], 0
    for hi in PITA:
        out.append(f"{lo}-{hi}")
        lo = hi
    return out + [f">={lo}"]


def iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def baca_label(path: Path) -> tuple[list[tuple[int, tuple[float, float, float, float]]], int]:
    """-> ([(kelas, (x1,y1,x2,y2) ternormalisasi)], jumlah baris rusak). Kelas di luar KELOMPOK diabaikan."""
    kotak, rusak = [], 0
    if not path.is_file():
        return kotak, rusak
    for baris in path.read_text(encoding="utf-8").splitlines():
        p = baris.split()
        if not p:
            continue
        try:
            c, cx, cy, w, h = int(p[0]), *(float(v) for v in p[1:5])
        except (ValueError, IndexError):
            rusak += 1
            continue
        if c in KELOMPOK:
            kotak.append((c, (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)))
    return kotak, rusak


def cocokkan(gt: list, pred: list, ambang: float = IOU_COCOK) -> tuple[list[bool], int]:
    """Cocokkan prediksi (urut keyakinan menurun) ke kotak benar dalam satu kelompok.
    -> (apakah tiap kotak benar ditemukan, jumlah prediksi tanpa pasangan = positif palsu)."""
    ketemu = [False] * len(gt)
    palsu = 0
    for p in sorted(pred, key=lambda d: -d[0]):
        terbaik, nilai = -1, ambang
        for i, g in enumerate(gt):
            if ketemu[i]:
                continue
            v = iou(p[1], g)
            if v >= nilai:
                terbaik, nilai = i, v
        if terbaik < 0:
            palsu += 1
        else:
            ketemu[terbaik] = True
    return ketemu, palsu


def ukur_gambar(img_w: int, img_h: int, gt: list, pred: list, imgsz: int) -> dict:
    """gt: [(kelas, xyxy_norm)], pred: [(kelas, keyakinan, xyxy_norm)] -> hasil per kelompok.
    Tinggi dihitung di masukan model: sisi terpanjang gambar diskalakan ke imgsz."""
    skala = imgsz / max(img_w, img_h)
    out = {}
    for kel in ("kendaraan", "orang"):
        g = [b for c, b in gt if KELOMPOK[c] == kel]
        p = [(conf, b) for c, conf, b in pred if KELOMPOK.get(c) == kel]
        ketemu, palsu = cocokkan(g, p)
        out[kel] = {"gt": [(nama_pita((b[3] - b[1]) * img_h * skala), k) for b, k in zip(g, ketemu)], "palsu": palsu,
                    "pred": len(p)}
    return out


def jalankan(daftar, predict, imgsz: int, conf: float, manifest: dict) -> dict:
    """daftar: [(nama berkas, img_w, img_h, gt, citra)]; predict(citra, imgsz, conf) -> [(kelas, conf, xyxy_norm)]."""
    total = defaultdict(lambda: defaultdict(lambda: [0, 0]))         # (kelompok, sumbu) -> kunci -> [ditemukan, jumlah]
    palsu, pred = defaultdict(int), defaultdict(int)
    for nama, w, h, gt, citra in daftar:
        hasil = ukur_gambar(w, h, gt, predict(citra, imgsz, conf), imgsz)
        info = manifest.get(nama, {})
        for kel, r in hasil.items():
            palsu[kel] += r["palsu"]
            pred[kel] += r["pred"]
            for pita, k in r["gt"]:
                for sumbu, kunci in (("semua", "semua"), ("pita", pita), ("lokasi", info.get("lokasi", "?")),
                                     ("kondisi", info.get("kondisi", "?"))):
                    cell = total[(kel, sumbu)][kunci]
                    cell[0] += int(k)
                    cell[1] += 1
    return {"total": total, "palsu": dict(palsu), "pred": dict(pred)}


def cetak(hasil: dict, imgsz: int, conf: float, baris_csv: list, judul: str = "") -> None:
    print(f"\n=== {judul + ': ' if judul else ''}imgsz {imgsz}, conf {conf:.2f} ===")
    for kel in ("kendaraan", "orang"):
        semua = hasil["total"].get((kel, "semua"), {}).get("semua", [0, 0])
        if semua[1] == 0:
            continue
        pred, palsu = hasil["pred"].get(kel, 0), hasil["palsu"].get(kel, 0)
        presisi = f"{(pred - palsu) / pred:.2f}" if pred else "-"            # tanpa prediksi sama sekali: presisi tak terdefinisi
        print(f"[{kel}] kotak benar {semua[1]}  recall {semua[0] / semua[1]:.2f}  presisi {presisi}  positif palsu {palsu}")
        baris_csv.append([imgsz, conf, kel, "semua", "semua", semua[1], semua[0], palsu])
        for sumbu, urut in (("pita", urutan_pita()), ("lokasi", None), ("kondisi", None)):
            sel = hasil["total"].get((kel, sumbu), {})
            kunci = urut if urut else sorted(sel)
            bagian = []
            for k in kunci:
                if k in sel and sel[k][1]:
                    bagian.append(f"{k}: {sel[k][0]}/{sel[k][1]}")
                    baris_csv.append([imgsz, conf, kel, sumbu, k, sel[k][1], sel[k][0], ""])
            if bagian:
                judul = {"pita": "tinggi di masukan model (px)", "lokasi": "lokasi", "kondisi": "kondisi"}[sumbu]
                print(f"    {judul:<30} " + "   ".join(bagian))


def muat_manifest(path: Path | None) -> dict:
    if not path or not path.is_file():
        return {}
    with open(path, encoding="utf-8", newline="") as fh:
        return {r["berkas"]: r for r in csv.DictReader(fh)}


def muat_daftar(gambar: Path, label: Path) -> tuple[list, int, list[str]]:
    """Baca semua gambar .jpg yang punya berkas label. -> (daftar untuk jalankan(), baris label rusak, gambar tanpa label)."""
    import cv2
    daftar, rusak, tanpa_label = [], 0, []
    for p in sorted(gambar.glob("*.jpg")):
        lab = label / f"{p.stem}.txt"
        if not lab.is_file():
            tanpa_label.append(p.name)
            continue
        gt, r = baca_label(lab)
        rusak += r
        citra = cv2.imread(str(p))
        daftar.append((p.name, citra.shape[1], citra.shape[0], gt, citra))
    return daftar, rusak, tanpa_label


def prediktor_ultralytics(bobot: str):
    from ultralytics import YOLO                                     # impor di sini: pengujian tidak butuh ultralytics
    model = YOLO(bobot)
    ids = sorted(KELOMPOK)

    def predict(citra, imgsz, conf):
        res = model.predict(citra, conf=conf, imgsz=imgsz, classes=ids, verbose=False)[0]
        if res.boxes is None or len(res.boxes) == 0:
            return []
        xyxyn, cls, cf = res.boxes.xyxyn.cpu().numpy(), res.boxes.cls.cpu().numpy(), res.boxes.conf.cpu().numpy()
        return [(int(c), float(s), tuple(float(v) for v in b)) for b, c, s in zip(xyxyn, cls, cf)]
    return predict


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gambar", required=True, type=Path)
    ap.add_argument("--label", required=True, type=Path)
    ap.add_argument("--model", default="yolo11n.pt")
    ap.add_argument("--imgsz", type=int, nargs="+", default=[640])
    ap.add_argument("--conf", type=float, nargs="+", default=[0.30])
    ap.add_argument("--manifest", type=Path, default=Path(__file__).resolve().parent / "footage" / "manifest.csv")
    ap.add_argument("--csv", type=Path)
    a = ap.parse_args(argv)

    manifest = muat_manifest(a.manifest)
    daftar, rusak, tanpa_label = muat_daftar(a.gambar, a.label)
    if tanpa_label:
        print(f"{len(tanpa_label)} gambar dilewati karena belum punya label: {', '.join(tanpa_label[:5])}{' ...' if len(tanpa_label) > 5 else ''}")
    if rusak:
        print(f"peringatan: {rusak} baris label rusak diabaikan")
    if not daftar:
        print("tidak ada gambar berlabel; buat label dulu (lihat latih/TUTOR.md)", file=sys.stderr)
        return 2
    predict = prediktor_ultralytics(a.model)
    baris = []
    for sz in a.imgsz:
        for cf in a.conf:
            cetak(jalankan(daftar, predict, sz, cf, manifest), sz, cf, baris)
    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["imgsz", "conf", "kelompok", "sumbu", "kunci", "jumlah_gt", "ditemukan", "positif_palsu"])
            w.writerows(baris)
        print(f"\nCSV: {a.csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
