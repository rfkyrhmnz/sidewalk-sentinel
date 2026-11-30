"""Dari footage ke model dalam satu perintah: label -> bagi menurut lokasi -> latih -> ukur sebelum dan sesudah.

Sumber label ada dua:
  * tanpa --label : model besar ("guru", bawaan yolo11x) melabeli footage otomatis. Cepat, tanpa kerja tangan, tetapi
    murid paling banter menyamai guru dan ikut mewarisi kesalahannya. Angka ukur di akhir adalah KESESUAIAN DENGAN GURU,
    bukan ketepatan terhadap kenyataan.
  * --label FOLDER : label yang sudah Anda koreksi sendiri (berkas YOLO .txt, kelas COCO). Inilah yang membuat angka ukur
    bermakna. Dianjurkan begitu footage sudah dikoreksi.

Pemakaian (dari akar repo; footage diekstrak ke latih/footage, lihat latih/TUTOR.md):
    python latih/latih_otomatis.py --hanya-label           # guru melabeli saja, untuk Anda tinjau dan koreksi
    python latih/latih_otomatis.py                         # label guru -> latih murid -> ukur
    python latih/latih_otomatis.py --label latih/footage/label --murid yolo11s.pt --epochs 80
Hasil (bobot, dataset, label guru) ada di latih/hasil/ (tidak ikut git). Dengan --pasang, bobot terbaik disalin ke
models/kendaraan.pt, dan sejak itu `python main.py` (juga --hp) memakainya otomatis, untuk laptop maupun HP. Tanpa --pasang
aplikasi tidak berubah; model itu bisa dicoba dulu dengan `python main.py --weights <best.pt>`.
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

DI_SINI = Path(__file__).resolve().parent
sys.path.insert(0, str(DI_SINI))
sys.path.insert(0, str(DI_SINI.parent))

import bagi  # noqa: E402
import ukur  # noqa: E402
from sidewalk_sentinel.detector import MODEL_KENDARAAN  # noqa: E402  (satu sumber kebenaran dengan aplikasi)


def klip(v: float) -> float:
    return max(0.0, min(1.0, v))


def tulis_label(path: Path, deteksi: list) -> int:
    """deteksi: [(kelas, keyakinan, (x1, y1, x2, y2) ternormalisasi)] -> berkas YOLO .txt. Berkas kosong tetap ditulis:
    gambar tanpa objek harus punya berkas kosong, kalau tidak, ia dianggap belum berlabel."""
    baris = []
    for c, _conf, (x1, y1, x2, y2) in deteksi:
        x1, y1, x2, y2 = klip(x1), klip(y1), klip(x2), klip(y2)
        if x2 <= x1 or y2 <= y1:
            continue
        baris.append(f"{c} {(x1 + x2) / 2:.6f} {(y1 + y2) / 2:.6f} {x2 - x1:.6f} {y2 - y1:.6f}")
    path.write_text("\n".join(baris) + ("\n" if baris else ""), encoding="utf-8")
    return len(baris)


def pralabel(gambar: Path, keluar: Path, predict, imgsz: int, conf: float) -> dict[str, int]:
    """Guru melabeli setiap .jpg di `gambar`. predict(citra, imgsz, conf) -> deteksi. -> {nama berkas: jumlah kotak}."""
    import cv2
    keluar.mkdir(parents=True, exist_ok=True)
    jumlah = {}
    for p in sorted(gambar.glob("*.jpg")):
        citra = cv2.imread(str(p))
        if citra is None:
            raise ValueError(f"gambar tidak terbaca: {p}")
        jumlah[p.name] = tulis_label(keluar / f"{p.stem}.txt", predict(citra, imgsz, conf))
    return jumlah


def latih_ultralytics(murid: str, data: Path, project: Path, name: str, **argumen) -> Path:
    """Latih dengan ultralytics. -> jalur best.pt."""
    from ultralytics import YOLO
    model = YOLO(murid)
    model.train(data=str(data), project=str(project), name=name, exist_ok=True, **argumen)
    folder = getattr(getattr(model, "trainer", None), "save_dir", None) or (project / name)
    best = Path(folder) / "weights" / "best.pt"
    if not best.is_file():
        raise FileNotFoundError(f"pelatihan selesai tetapi {best} tidak ada; cek folder {folder}")
    return best


def pasang(best: Path, tujuan: Path) -> Path | None:
    """Salin best.pt ke `tujuan` (models/kendaraan.pt). Berkas lama dicadangkan sebagai kendaraan.lama.pt.
    -> jalur cadangan, atau None bila belum ada berkas lama."""
    tujuan.parent.mkdir(parents=True, exist_ok=True)
    cadangan = None
    if tujuan.is_file():
        cadangan = tujuan.with_name(f"{tujuan.stem}.lama{tujuan.suffix}")
        shutil.copy2(tujuan, cadangan)
    shutil.copy2(best, tujuan)
    return cadangan


def bandingkan(val_gambar: Path, val_label: Path, manifest: dict, awal: str, baru: str, imgsz: list[int], conf: float,
               prediktor=ukur.prediktor_ultralytics) -> dict:
    """Ukur murid sebelum dan sesudah latihan pada gambar val. -> {"sebelum": hasil, "sesudah": hasil} untuk imgsz pertama."""
    daftar, _rusak, _ = ukur.muat_daftar(val_gambar, val_label)
    if not daftar:
        raise ValueError(f"tidak ada gambar berlabel di {val_gambar}")
    keluar = {}
    for kunci, judul, bobot in (("sebelum", "MURID SEBELUM", awal), ("sesudah", "MURID SESUDAH", baru)):
        predict = prediktor(bobot)
        for sz in imgsz:
            hasil = ukur.jalankan(daftar, predict, sz, conf, manifest)
            ukur.cetak(hasil, sz, conf, [], judul=f"{judul} ({Path(bobot).name})")
            keluar.setdefault(kunci, hasil)
    return keluar


def jalankan_semua(a, prediktor=ukur.prediktor_ultralytics, pelatih=latih_ultralytics, pembanding=bandingkan,
                   tujuan_pasang: Path | None = None) -> int:
    footage, keluar = a.footage, a.keluar
    gambar, deploy, mf = footage / "gambar", footage / "gambar_deploy", footage / "manifest.csv"
    kurang = [str(p) for p in (gambar, deploy, mf) if not p.exists()]
    if kurang:
        print(f"footage belum lengkap, tidak ditemukan: {', '.join(kurang)}\n"
              "ekstrak footage_latih.zip ke folder itu (lihat latih/TUTOR.md, langkah 2)", file=sys.stderr)
        return 2

    if a.label:
        label, sumber = a.label, "label koreksi sendiri"
        print(f"[1/4] memakai label dari {label}")
    else:
        label, sumber = keluar / "label_guru", "label guru"
        print(f"[1/4] guru {a.guru} melabeli {len(list(gambar.glob('*.jpg')))} gambar (imgsz {a.imgsz_guru}, conf {a.conf_guru})")
        jumlah = pralabel(gambar, label, prediktor(a.guru), a.imgsz_guru, a.conf_guru)
        kosong = [n for n, k in jumlah.items() if k == 0]
        print(f"      {sum(jumlah.values())} kotak; {len(kosong)} gambar tanpa kotak" + (f" ({', '.join(kosong[:4])})" if kosong else ""))
        if a.hanya_label:
            print(f"      selesai. Tinjau dan koreksi label di {label}, lalu jalankan lagi dengan --label {label}")
            return 0

    dataset = keluar / "dataset"
    print(f"[2/4] membagi menurut lokasi: val = {', '.join(a.val)}")
    try:
        h = bagi.bagi(deploy, label, mf, set(a.val), dataset, a.kelas)
    except ValueError as e:
        print(f"gagal membagi: {e}", file=sys.stderr)
        return 2
    print(f"      train {h['jumlah']['train']} gambar, val {h['jumlah']['val']} gambar ({sumber})")

    print(f"[3/4] melatih {a.murid} ({a.epochs} epoch, imgsz {a.imgsz}, freeze {a.freeze})")
    argumen = {"imgsz": a.imgsz, "epochs": a.epochs, "patience": a.patience, "batch": a.batch, "freeze": a.freeze, "lr0": a.lr0}
    if a.device:
        argumen["device"] = a.device
    best = pelatih(a.murid, dataset / "data.yaml", keluar / "latih", "murid", **argumen)

    print("[4/4] mengukur pada lokasi val (gambar yang tidak ikut dilatih)")
    pembanding(dataset / "images" / "val", dataset / "labels" / "val", ukur.muat_manifest(mf), a.murid, str(best),
               sorted({a.imgsz, 960}), a.conf, prediktor)
    ukur_catatan = ("angka di atas = kesesuaian dengan label guru, bukan ketepatan lapangan" if not a.label
                    else "angka di atas dihitung terhadap label koreksi Anda")
    print(f"\ncatatan: {ukur_catatan}; val hanya {h['jumlah']['val']} gambar, jadi angkanya kasar.")
    print(f"bobot terbaik: {best}")
    tujuan = tujuan_pasang or MODEL_KENDARAAN
    if a.pasang:
        cadangan = pasang(best, tujuan)
        print(f"terpasang: {tujuan}" + (f" (berkas lama dicadangkan di {cadangan.name})" if cadangan else ""))
        print("sekarang `python main.py` dan `python main.py --hp` memakainya otomatis (laptop dan HP satu model).")
        print(f"kembali ke model bawaan: hapus {tujuan}")
    else:
        print("belum dipasang; aplikasi masih memakai model lama. Coba dulu tanpa memasang:")
        print(f"    python main.py --weights \"{best}\"")
        print("bila hasil ukurnya memuaskan, pasang dengan menjalankan lagi dengan --pasang atau:")
        print(f"    Copy-Item \"{best}\" \"{tujuan}\"")
    return 0


def buat_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--footage", type=Path, default=DI_SINI / "footage")
    ap.add_argument("--keluar", type=Path, default=DI_SINI / "hasil")
    ap.add_argument("--label", type=Path, help="folder label koreksi sendiri; bila kosong, guru yang melabeli")
    ap.add_argument("--hanya-label", action="store_true", help="berhenti setelah guru melabeli (untuk ditinjau)")
    ap.add_argument("--pasang", action="store_true",
                    help="setelah selesai, salin bobot terbaik ke models/kendaraan.pt agar aplikasi memakainya otomatis")
    ap.add_argument("--guru", default="yolo11x.pt")
    ap.add_argument("--imgsz-guru", type=int, default=1280)
    ap.add_argument("--conf-guru", type=float, default=0.35, help="lebih tinggi dari aplikasi: label guru harus bersih")
    ap.add_argument("--murid", default="yolo11n.pt", help="model yang dipakai aplikasi (bawaan yolo11n.pt)")
    ap.add_argument("--val", nargs="+", default=["B"], help="lokasi untuk val (A malam, B lapak siang, C trotoar bermural)")
    ap.add_argument("--imgsz", type=int, default=640, help="samakan dengan imgsz yang akan dipakai aplikasi")
    ap.add_argument("--epochs", type=int, default=60)
    ap.add_argument("--patience", type=int, default=20)
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--freeze", type=int, default=10, help="lapisan awal yang dibekukan; data kecil: jangan menimpa fitur COCO")
    ap.add_argument("--lr0", type=float, default=0.002)
    ap.add_argument("--conf", type=float, default=0.30, help="ambang saat mengukur (bawaan aplikasi)")
    ap.add_argument("--device", default=None, help="mis. cpu atau 0 (GPU pertama)")
    ap.add_argument("--kelas", type=Path, default=DI_SINI / "kelas_coco.txt")
    return ap


def main(argv=None) -> int:
    return jalankan_semua(buat_parser().parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
