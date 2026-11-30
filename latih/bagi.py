"""Bagi gambar berlabel menjadi train/val MENURUT LOKASI (kolom `lokasi` di manifest.csv), bukan menurut frame.

Frame yang berdekatan hampir identik; membaginya acak membuat val "mengintip" train dan angka mAP menipu.
Kelas tetap memakai ID COCO (80 kelas, nama dari kelas_coco.txt) supaya kepala model COCO tidak diinisialisasi ulang.

Pemakaian (dari akar repo):
    python latih/bagi.py --gambar latih/footage/gambar_deploy --label latih/footage/label --val B --keluar latih/hasil/dataset
Lalu:
    yolo detect train model=yolo11n.pt data=latih/hasil/dataset/data.yaml imgsz=640 epochs=60 patience=20 batch=8 freeze=10 lr0=0.002
"""
from __future__ import annotations

import argparse
import csv
import shutil
import sys
from collections import Counter
from pathlib import Path

DI_SINI = Path(__file__).resolve().parent


def baca_kelas(path: Path) -> list[str]:
    nama = [b.strip() for b in path.read_text(encoding="utf-8").splitlines() if b.strip()]
    if len(nama) != 80:
        raise ValueError(f"{path.name} harus berisi 80 nama kelas COCO, ditemukan {len(nama)}")
    return nama


def tulis_yaml(path: Path, akar: Path, nama: list[str]) -> None:
    baris = [f'path: "{akar.resolve().as_posix()}"', "train: images/train", "val: images/val", f"nc: {len(nama)}", "names:"]
    baris += [f"  {i}: {n}" for i, n in enumerate(nama)]
    path.write_text("\n".join(baris) + "\n", encoding="utf-8")


def bagi(gambar: Path, label: Path, manifest: Path, val: set[str], keluar: Path, kelas: Path) -> dict:
    with open(manifest, encoding="utf-8", newline="") as fh:
        lokasi = {r["berkas"]: r["lokasi"] for r in csv.DictReader(fh)}
    nama = baca_kelas(kelas)
    if keluar.exists():
        shutil.rmtree(keluar)
    hitung, tanpa_label, tak_dikenal = Counter(), [], []
    for p in sorted(gambar.glob("*.jpg")):
        lab = label / f"{p.stem}.txt"
        if not lab.is_file():
            tanpa_label.append(p.name)
            continue
        if p.name not in lokasi:
            tak_dikenal.append(p.name)
            continue
        bagian = "val" if lokasi[p.name] in val else "train"
        for sub, sumber in (("images", p), ("labels", lab)):
            tujuan = keluar / sub / bagian
            tujuan.mkdir(parents=True, exist_ok=True)
            shutil.copy2(sumber, tujuan / sumber.name)
        hitung[(bagian, lokasi[p.name])] += 1
    jml = {b: sum(n for (bg, _), n in hitung.items() if bg == b) for b in ("train", "val")}
    if not jml["train"] or not jml["val"]:
        raise ValueError(f"train={jml['train']} val={jml['val']}: kedua bagian harus berisi gambar (cek --val dan label)")
    tulis_yaml(keluar / "data.yaml", keluar, nama)
    return {"jumlah": jml, "per_lokasi": dict(hitung), "tanpa_label": tanpa_label, "tak_dikenal": tak_dikenal}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gambar", required=True, type=Path)
    ap.add_argument("--label", required=True, type=Path)
    ap.add_argument("--val", required=True, nargs="+", help="lokasi yang menjadi val, mis. C atau A B")
    ap.add_argument("--keluar", default=Path("dataset"), type=Path)
    ap.add_argument("--manifest", default=DI_SINI / "footage" / "manifest.csv", type=Path)
    ap.add_argument("--kelas", default=DI_SINI / "kelas_coco.txt", type=Path)
    a = ap.parse_args(argv)
    try:
        h = bagi(a.gambar, a.label, a.manifest, set(a.val), a.keluar, a.kelas)
    except ValueError as e:
        print(f"gagal: {e}", file=sys.stderr)
        return 2
    print(f"train {h['jumlah']['train']} gambar, val {h['jumlah']['val']} gambar -> {a.keluar / 'data.yaml'}")
    for (bg, lok), n in sorted(h["per_lokasi"].items()):
        print(f"  {bg:<5} lokasi {lok}: {n}")
    if h["tanpa_label"]:
        print(f"dilewati (belum berlabel): {len(h['tanpa_label'])} gambar")
    if h["tak_dikenal"]:
        print(f"dilewati (tidak ada di manifest): {', '.join(h['tak_dikenal'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
