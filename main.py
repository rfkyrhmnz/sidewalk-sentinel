#!/usr/bin/env python3
"""Sidewalk Sentinel: pemantau trotoar real-time. Kamera perangkat yang membuka aplikasi menjadi CCTV-nya.

    python main.py             # buka http://localhost:8000 di laptop; kamera laptop memantau
    python main.py --hp        # HP sebagai kamera: scan kode QR yang tampil, langsung masuk (butuh cloudflared)
    python main.py --https     # HP lewat Wi-Fi yang sama, tanpa tunnel (peringatan sertifikat sekali)
    python main.py --tetap     # alamat HP tetap (Tailscale Funnel, gratis): kode QR sama setiap server dijalankan ulang

Kendaraan dikenali model YOLO (paket ultralytics). Zona trotoar bisa diusulkan otomatis oleh model segmentasi
trotoar (models/trotoar.pt) dan tetap bisa digambar atau diperbaiki sendiri.
"""
from __future__ import annotations

import argparse
import sys
import threading
import webbrowser
from pathlib import Path


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="sidewalk-sentinel", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--hp", action="store_true",
                   help="pakai HP sebagai kamera: tunnel Cloudflare (bila cloudflared terpasang) dan kode QR di terminal "
                        "dan halaman /hp; tanpa cloudflared memakai HTTPS lokal")
    p.add_argument("--https", action="store_true",
                   help="layani HTTPS (sertifikat dibuat sendiri) agar kamera HP bisa dipakai; otomatis ikut --lan")
    p.add_argument("--lan", action="store_true", help="dengarkan di semua antarmuka, tautan berkunci untuk HP")
    p.add_argument("--tetap", action="store_true",
                   help="alamat HP yang tidak berganti, lewat Tailscale Funnel (gratis, tanpa domain). Kunci tautan "
                        "disimpan di data/kunci_akses.txt, dan laptop server dibuka tanpa kunci. Lihat README: 'Jalan 24 jam'")
    p.add_argument("--jaga", action="store_true",
                   help="dengan --tetap: jalankan server di bawah penjaga yang memulainya lagi bila berhenti, dengan "
                        "keluaran ke data/log/server.log (untuk dijalankan otomatis tanpa terminal)")
    p.add_argument("--alamat-publik", default=None, metavar="URL",
                   help="dengan --tetap: pakai alamat https ini dan jangan menjalankan Tailscale (proxy atau tunnel "
                        "bernama yang sudah Anda siapkan sendiri, diteruskan ke http://127.0.0.1:<port>)")
    p.add_argument("--kunci-baru", action="store_true",
                   help="dengan --tetap: buat kunci tautan baru; tautan dan kode QR lama berhenti berlaku")
    p.add_argument("--data", default="data", help="folder kejadian dan foto bukti (aman dihapus)")
    p.add_argument("--no-open", action="store_true", help="jangan buka browser otomatis")
    p.add_argument("--weights", default=None,
                   help="bobot YOLO untuk kendaraan (jalur ke berkas .pt). Tanpa opsi ini: models/kendaraan.pt bila ada "
                        "(hasil latihan sendiri, lihat latih/TUTOR.md), selain itu yolo11n.pt (diunduh sekali)")
    p.add_argument("--sidewalk-weights", default=None,
                   help="bobot YOLO segmentasi trotoar untuk usulan zona (bawaan models/trotoar.pt bila ada)")
    p.add_argument("--device", default=None, help="perangkat inferensi, mis. cpu, 0 (GPU pertama), mps")
    p.add_argument("--retention-days", type=int, default=30, help="simpan kejadian dan foto bukti selama ini (hari)")
    p.add_argument("--max-devices", type=int, default=64,
                   help="batas jumlah perangkat terdaftar (bawaan 64). Perangkat kosong yang lebih dari 24 jam tidak "
                        "mengirim dibersihkan otomatis. Tiap kamera aktif memakai CPU untuk YOLO, jadi makin banyak "
                        "yang aktif, makin jarang tiap kamera dicek modelnya")
    return p


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "serve":                   # kebiasaan lama: `python main.py serve --https`
        argv = argv[1:]
    parser = build_parser()
    a = parser.parse_args(argv)
    if a.max_devices < 1:
        parser.error("--max-devices harus minimal 1")
    if a.tetap and (a.hp or a.lan or a.https):
        parser.error("--tetap berdiri sendiri; jangan digabung dengan --hp, --lan, atau --https")
    if (a.jaga or a.alamat_publik or a.kunci_baru) and not a.tetap:
        parser.error("--jaga, --alamat-publik, dan --kunci-baru hanya dipakai bersama --tetap")
    if a.alamat_publik:
        from sidewalk_sentinel.tailscale import normalize_public_url
        try:
            a.alamat_publik = normalize_public_url(a.alamat_publik)
        except ValueError as e:
            parser.error(f"--alamat-publik: {e}")
    if a.jaga:                                        # penjaga menjalankan main.py lagi tanpa --jaga sebagai proses anak
        from sidewalk_sentinel.jaga import jalankan
        anak = [x for x in argv if x != "--kunci-baru"]   # kunci baru cukup dibuat sekali, bukan tiap server dimulai ulang
        if a.kunci_baru:
            from sidewalk_sentinel import access
            access.load_or_create_key(Path(a.data) / access.KEY_FILE, replace=True)
        return jalankan(anak, Path(a.data) / "log", Path(__file__).resolve())
    from sidewalk_sentinel.detector import pilih_bobot
    from sidewalk_sentinel.jaga import pantau_induk
    from sidewalk_sentinel.server import serve
    pantau_induk()                                    # hanya aktif bila dijalankan oleh penjaga (--jaga)
    bobot, sumber = pilih_bobot(a.weights)
    if sumber == "latihan":
        print(f"Model kendaraan: hasil latihan Anda ({bobot}). Hapus berkas itu untuk kembali ke yolo11n.pt.")
    if not a.no_open and not (a.lan or a.https or a.hp or a.tetap):
        threading.Timer(1.2, lambda: webbrowser.open(f"http://localhost:{a.port}/")).start()
    kw = {"weights": bobot, "device": a.device}
    if a.sidewalk_weights:
        kw["sidewalk_weights"] = a.sidewalk_weights
    serve(host=a.host, port=a.port, data_dir=a.data, lan=a.lan, retention_days=a.retention_days, https=a.https,
          hp=a.hp, open_browser=not a.no_open, max_devices=a.max_devices, tetap=a.tetap,
          alamat_publik=a.alamat_publik, kunci_baru=a.kunci_baru, **kw)
    return 0


if __name__ == "__main__":
    sys.exit(main())
