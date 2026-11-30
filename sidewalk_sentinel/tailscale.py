"""Alamat tetap lewat Tailscale Funnel, tanpa domain dan tanpa biaya.

`tailscale funnel --bg <port>` membuat alamat `https://<mesin>.<jaringan>.ts.net` yang meneruskan lalu lintas internet
ke server di laptop ini (alamat itu tidak berganti, beda dengan tunnel cepat Cloudflare yang acak tiap dijalankan).
Tailscale yang memegang HTTPS dengan sertifikat sah, jadi kamera HP langsung boleh menyala. Pengaturan `--bg` disimpan
Tailscale sendiri dan jalan lagi setelah laptop dinyalakan ulang.

Modul ini hanya menjalankan perintah itu, membaca alamatnya dari keluaran perintah, dan mengulang dengan jeda bila
Tailscale belum siap (misalnya jaringan belum tersambung sesaat setelah laptop menyala).
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
from typing import Callable, NamedTuple
from urllib.parse import urlparse

URL_RE = re.compile(r"https://[a-z0-9][a-z0-9.-]*\.ts\.net", re.IGNORECASE)
PERSETUJUAN_RE = re.compile(r"https://login\.tailscale\.com/[^\s\"'<>)]+", re.IGNORECASE)
INSTALL_HINT = "winget install --id Tailscale.Tailscale"


def parse_url(text: str) -> str | None:
    """Alamat `https://....ts.net` pertama dalam keluaran perintah (huruf kecil, tanpa garis miring di ujung)."""
    m = URL_RE.search(text or "")
    return m.group(0).lower() if m else None


def normalize_public_url(value: str) -> str:
    """Alamat publik yang diberikan sendiri (`--alamat-publik`) menjadi `https://nama`. ValueError bila tidak layak."""
    u = urlparse(value.strip())
    if u.scheme.lower() != "https" or not u.hostname or u.username or u.password:
        raise ValueError("alamat publik harus berbentuk https://nama-host (HTTPS wajib agar kamera HP boleh menyala)")
    try:
        port = u.port
    except ValueError:
        raise ValueError("port pada alamat publik tidak valid") from None
    host = u.hostname.lower()
    return f"https://{host}" + (f":{port}" if port not in (None, 443) else "")


def find_tailscale() -> str | None:
    """Jalur tailscale: dari PATH, atau tempat pemasangan bawaan di Windows."""
    exe = shutil.which("tailscale")
    if exe:
        return exe
    if sys.platform == "win32":
        for var in ("ProgramFiles", "ProgramFiles(x86)"):
            base = os.environ.get(var)
            if base and os.path.isfile(os.path.join(base, "Tailscale", "tailscale.exe")):
                return os.path.join(base, "Tailscale", "tailscale.exe")
    return None


def command(exe: str, port: int) -> list[str]:
    # Hanya http://127.0.0.1 yang didukung Tailscale sebagai tujuan; `--bg` membuat pengaturannya bertahan setelah restart.
    return [exe, "funnel", "--bg", str(port)]


def status_command(exe: str) -> list[str]:
    return [exe, "funnel", "status"]


class Keluaran(NamedTuple):
    kode: int | None          # kode keluar; None bila perintah tak bisa dijalankan atau kehabisan waktu
    teks: str                 # stdout dan stderr digabung
    habis: bool = False       # kehabisan waktu (Tailscale menunggu persetujuan atau tidak menjawab)
    galat: str = ""           # alasan perintah tak bisa dijalankan sama sekali


def _text(value) -> str:
    if value is None:
        return ""
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)


def jalankan(cmd: list[str], timeout: float, run=subprocess.run) -> Keluaran:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        p = run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=timeout, creationflags=flags)
    except subprocess.TimeoutExpired as e:
        return Keluaran(None, _text(e.stdout) + "\n" + _text(e.stderr), habis=True)
    except OSError as e:
        return Keluaran(None, "", galat=str(e))
    return Keluaran(p.returncode, _text(p.stdout) + "\n" + _text(p.stderr))


def explain(k: Keluaran, timeout: float) -> str:
    if k.galat:
        return f"Tailscale tidak bisa dijalankan: {k.galat}. Pasang Tailscale ({INSTALL_HINT}) lalu masuk dengan akun Anda."
    m = PERSETUJUAN_RE.search(k.teks)
    if m:
        return (f"Tailscale meminta persetujuan sekali. Buka {m.group(0)} di browser dan ikuti langkahnya; "
                "server mencoba lagi sendiri.")
    lines = [ln.strip() for ln in k.teks.splitlines() if ln.strip()]
    last = lines[-1] if lines else ""
    if k.habis:
        return f"Tailscale tidak menjawab dalam {timeout:.0f} detik. {last}".strip()
    return (f"Alamat tetap belum jadi (kode {k.kode}). {last} "
            "Pastikan aplikasi Tailscale terpasang, sudah masuk, dan tersambung.").strip()


def ambil_alamat(exe: str, port: int, timeout: float = 45.0, run=subprocess.run) -> tuple[str | None, str]:
    """(alamat, "") bila Funnel menyala; (None, penjelasan) bila belum."""
    k = jalankan(command(exe, port), timeout, run)
    url = parse_url(k.teks)
    if url:
        return url, ""
    if k.kode == 0:                                   # menyala, tetapi alamatnya tak ada di keluaran: tanyakan statusnya
        status = jalankan(status_command(exe), timeout, run)
        url = parse_url(status.teks)
        if url:
            return url, ""
        return None, ("Funnel menyala, tetapi alamatnya tidak terbaca dari keluaran Tailscale. Jalankan "
                      "`tailscale funnel status`, lalu beri alamat https://....ts.net itu lewat --alamat-publik.")
    return None, explain(k, timeout)


class Funnel:
    """Menyalakan Funnel di utas latar dan mengulang dengan jeda sampai berhasil atau dihentikan.

    `on_url(alamat)` dipanggil sekali bila berhasil. `on_fail(pesan)` dipanggil tiap kali penyebab gagalnya berubah
    (bukan tiap percobaan), jadi terminal tidak penuh pengulangan."""

    def __init__(self, exe: str, port: int, on_url: Callable[[str], None], on_fail: Callable[[str], None],
                 timeout: float = 45.0, jeda: tuple[float, ...] = (5, 10, 20, 30, 60), run=subprocess.run):
        self.exe, self.port, self.on_url, self.on_fail = exe, port, on_url, on_fail
        self.timeout, self.jeda, self.run = timeout, jeda, run
        self.url: str | None = None
        self.attempts = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="funnel", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        last = None
        while not self._stop.is_set():
            self.attempts += 1
            url, message = ambil_alamat(self.exe, self.port, self.timeout, self.run)
            if self._stop.is_set():
                return
            if url:
                self.url = url
                self.on_url(url)
                return
            if message != last:
                last = message
                self.on_fail(message)
            if self._stop.wait(self.jeda[min(self.attempts - 1, len(self.jeda) - 1)]):
                return

    def stop(self) -> None:
        self._stop.set()
