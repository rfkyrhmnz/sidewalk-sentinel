"""Penjaga: menjalankan server sebagai proses anak dan memulainya lagi bila berhenti tanpa disengaja.

Dipakai untuk pemakaian tanpa dilihat (`python main.py --tetap --jaga`, biasanya dari Penjadwal Tugas Windows saat masuk
ke akun). Keluaran server ditulis ke `data/log/server.log` karena tidak ada terminal yang melihatnya. Berhenti dengan
Ctrl+C (kode keluar 0) dianggap disengaja dan tidak dimulai ulang; kode keluar lain (galat, proses dimatikan, jalur
port sedang dipakai) dimulai ulang dengan jeda yang membesar supaya galat yang terus berulang tidak memenuhi CPU dan log.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

LOG_NAME = "server.log"
LOG_MAX_BYTES = 5 * 1024 * 1024
ENV_PENJAGA = "SIDEWALK_PENJAGA"


def pantau_induk() -> bool:
    """Di server anak: berhenti bila penjaga (induk) mati. Mengembalikan True bila pemantauan dipasang.

    Penjaga membuka pipa ke stdin anak dan menahannya tetap terbuka. Bila penjaga mati dengan cara apa pun, termasuk dimatikan
    paksa oleh Penjadwal Tugas, sistem menutup pipa itu dan anak membaca akhir berkas lalu berhenti. Tanpa ini anak yatim bisa
    terus memegang port dan melayani dengan kunci lama sementara penjaga baru gagal terus karena port terpakai."""
    if os.environ.get(ENV_PENJAGA) != "1" or sys.stdin is None:
        return False

    def tunggu() -> None:
        try:
            while sys.stdin.buffer.read(4096):
                pass
        except (OSError, ValueError):
            pass
        print("Penjaga berhenti; server ikut berhenti.", flush=True)
        os._exit(3)                                   # bukan 0: bila terpasang keliru di tempat lain, kegagalannya terlihat

    threading.Thread(target=tunggu, name="pantau-induk", daemon=True).start()
    return True


def rotate_log(path: Path, max_bytes: int = LOG_MAX_BYTES) -> None:
    """Log yang terlalu besar dipindah ke `.1` (satu cadangan); log lama lebih dari itu dibuang."""
    try:
        if path.exists() and path.stat().st_size > max_bytes:
            os.replace(path, path.with_name(path.name + ".1"))
    except OSError:
        pass


def anak_argv(argv: list[str]) -> list[str]:
    """Argumen untuk server anak: yang diberikan tanpa --jaga, dan tanpa membuka browser (tidak ada yang melihat)."""
    out = [a for a in argv if a != "--jaga"]
    if "--no-open" not in out:
        out.append("--no-open")
    return out


def jalankan(argv: list[str], log_dir: Path, script: str | Path, jeda_awal: float = 5.0, jeda_maks: float = 120.0,
             sehat_setelah: float = 300.0, popen=subprocess.Popen, sleep=time.sleep, now=time.monotonic,
             maks_putaran: int | None = None) -> int:
    """Menjalankan `script argv...` terus-menerus. Mengembalikan 0 bila berhenti disengaja (kode 0 atau Ctrl+C).

    Anak yang hidup minimal `sehat_setelah` detik dianggap sehat: jeda mulai ulang kembali ke `jeda_awal`."""
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / LOG_NAME
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",   # QR dan teks Indonesia tidak jadi galat di berkas
           ENV_PENJAGA: "1"}
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    jeda, putaran = jeda_awal, 0
    print(f"Penjaga aktif. Keluaran server: {log_path}")
    while maks_putaran is None or putaran < maks_putaran:
        putaran += 1
        rotate_log(log_path)
        started = now()
        with open(log_path, "a", encoding="utf-8", errors="replace") as log:
            log.write(f"\n===== server dimulai {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n")
            log.flush()
            try:
                anak = popen([sys.executable, "-u", str(script), *anak_argv(argv)], stdin=subprocess.PIPE,
                             stdout=log, stderr=subprocess.STDOUT, env=env, creationflags=flags)
            except OSError as e:
                kode = None
                log.write(f"server tidak bisa dijalankan: {e}\n")
            else:
                try:
                    kode = anak.wait()
                except KeyboardInterrupt:
                    _hentikan(anak)
                    return 0
                finally:
                    _tutup_pipa(anak)
        if kode == 0:
            return 0
        lama = now() - started
        if lama >= sehat_setelah:
            jeda = jeda_awal
        tunggu, jeda = jeda, min(jeda * 2, jeda_maks)
        with open(log_path, "a", encoding="utf-8", errors="replace") as log:
            log.write(f"===== server berhenti (kode {kode}) setelah {lama:.0f} detik; mulai ulang {tunggu:.0f} detik lagi =====\n")
        try:
            sleep(tunggu)
        except KeyboardInterrupt:
            return 0
    return 1


def _tutup_pipa(anak) -> None:
    pipa = getattr(anak, "stdin", None)
    if pipa is not None:
        try:
            pipa.close()
        except OSError:
            pass


def _hentikan(anak) -> None:
    try:
        anak.wait(10)                                 # Ctrl+C juga sampai ke anak; beri waktu menutup dengan rapi
    except (subprocess.TimeoutExpired, KeyboardInterrupt):
        anak.terminate()
        try:
            anak.wait(5)
        except subprocess.TimeoutExpired:
            anak.kill()
