"""Alamat tetap (--tetap): Tailscale Funnel, kunci yang tersimpan, laptop tanpa kunci, dan penjaga yang memulai ulang server.

Tidak ada Tailscale sungguhan dan tidak ada jaringan: perintah `tailscale` diganti skrip Python kecil yang mencetak
keluaran seperti Tailscale. Format keluaran itu DITULIS dari dokumentasi Tailscale, belum dicocokkan dengan program
sungguhan, jadi tes ini membuktikan jalur dari keluaran ke alamat berkunci ke kode QR, bukan bahwa Tailscale
sungguhan mencetak persis begitu (pembacaan alamat bertumpu pada pola https://....ts.net, dan ada --alamat-publik
sebagai jalan keluar bila polanya meleset).
"""
from __future__ import annotations

import functools
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT))

from sidewalk_sentinel import access, jaga, tailscale  # noqa: E402
from sidewalk_sentinel import server as srv  # noqa: E402
from sidewalk_sentinel.server import make_server  # noqa: E402
from support import Client, ColorDetector, FakeSegmenter  # noqa: E402
from test_hp import Run, read_out, terminal_qr_to_text, wait_state  # noqa: E402
import main as aplikasi  # noqa: E402

FUNNEL_OUT = """\
Available on the internet:

https://Laptop-Rumah.tail1234.ts.net/
|-- / proxy http://127.0.0.1:8000

Funnel started and running in the background.
To disable the proxy, run: tailscale funnel --https=443 off
"""
ALAMAT = "https://laptop-rumah.tail1234.ts.net"


def fake(script: str) -> list[str]:
    return [sys.executable, "-u", "-c", script]


def mencetak(text: str, kode: int = 0) -> list[str]:
    return fake(f"import sys; sys.stdout.write({text!r}); sys.exit({kode})")


# ================================================================= access: IP di belakang proxy
def test_ip_dari_x_forwarded_for_memakai_entri_terakhir_dan_hanya_dari_loopback():
    h = {"X-Forwarded-For": "9.9.9.9, 203.0.113.7"}
    assert access.client_ip("127.0.0.1", h, True, "x-forwarded-for") == "203.0.113.7", "entri awal bisa ditulis klien"
    assert access.client_ip("198.51.100.4", h, True, "x-forwarded-for") == "198.51.100.4", "bukan dari loopback: diabaikan"
    assert access.client_ip("127.0.0.1", h, False, "x-forwarded-for") == "127.0.0.1", "tanpa trust_proxy: diabaikan"
    assert access.client_ip("127.0.0.1", {"X-Forwarded-For": "bukan-ip"}, True, "x-forwarded-for") == "127.0.0.1"


def test_header_milik_tunnel_lain_tidak_dipercaya():
    palsu = {"Cf-Connecting-Ip": "6.6.6.6", "X-Forwarded-For": "7.7.7.7"}
    assert access.client_ip("127.0.0.1", palsu, True, "x-forwarded-for") == "7.7.7.7", "Funnel: Cf-* dari klien diabaikan"
    assert access.client_ip("127.0.0.1", palsu, True) == "6.6.6.6", "Cloudflare (bawaan): X-Forwarded-For klien diabaikan"


# ================================================================= access: kunci tersimpan
def test_kunci_dibuat_sekali_lalu_dipakai_ulang_dan_bisa_diganti(tmp_path):
    f = tmp_path / "baru" / access.KEY_FILE
    k1 = access.load_or_create_key(f)
    assert len(k1) >= 16 and f.read_text().strip() == k1, "folder induk ikut dibuat"
    assert access.load_or_create_key(f) == k1, "dijalankan ulang: kunci sama"
    k2 = access.load_or_create_key(f, replace=True)
    assert k2 != k1 and access.load_or_create_key(f) == k2, "kunci baru menggantikan, dan itu yang tersimpan"
    assert list(f.parent.glob("*.tmp")) == [], "berkas sementara tidak tertinggal"


@pytest.mark.parametrize("isi", ["", "pendek", "ada spasi di dalam kunci ini ya", "kunci/berisi/garis/miring", "\xff\xfe"])
def test_berkas_kunci_rusak_diganti_bukan_dipakai(tmp_path, isi):
    f = tmp_path / access.KEY_FILE
    f.write_bytes(isi.encode("latin-1"))
    k = access.load_or_create_key(f)
    assert access._KEY.fullmatch(k) and f.read_text().strip() == k


# ================================================================= tailscale: membaca keluaran
def test_alamat_diambil_dari_keluaran_dan_tautan_lain_diabaikan():
    assert tailscale.parse_url(FUNNEL_OUT) == ALAMAT
    assert tailscale.parse_url("Visit https://login.tailscale.com/f/funnel?node=abc") is None
    assert tailscale.parse_url("see https://tailscale.com/kb/1223/funnel") is None
    assert tailscale.parse_url("") is None and tailscale.parse_url(None) is None


def test_alamat_publik_sendiri_dinormalkan_dan_yang_tak_layak_ditolak():
    n = tailscale.normalize_public_url
    assert n(" https://Kamera.Contoh.ID/jalan?x=1 ") == "https://kamera.contoh.id"
    assert n("https://kamera.contoh.id:443") == "https://kamera.contoh.id"
    assert n("https://kamera.contoh.id:8443") == "https://kamera.contoh.id:8443"
    for buruk in ("http://kamera.contoh.id", "kamera.contoh.id", "https://", "https://user:pw@kamera.contoh.id",
                  "https://kamera.contoh.id:abc", "ftp://kamera.contoh.id"):
        with pytest.raises(ValueError):
            n(buruk)


def test_perintah_tailscale_memakai_bg_dan_port(monkeypatch):
    assert tailscale.command("ts", 8123) == ["ts", "funnel", "--bg", "8123"]
    monkeypatch.setattr(tailscale.shutil, "which", lambda name: "/opt/ts/tailscale" if name == "tailscale" else None)
    assert tailscale.find_tailscale() == "/opt/ts/tailscale"
    monkeypatch.setattr(tailscale.shutil, "which", lambda name: None)
    monkeypatch.setattr(tailscale.sys, "platform", "linux")
    assert tailscale.find_tailscale() is None


def test_tailscale_dicari_di_folder_pemasangan_windows(monkeypatch, tmp_path):
    exe = tmp_path / "Tailscale" / "tailscale.exe"
    exe.parent.mkdir()
    exe.write_text("x")
    monkeypatch.setattr(tailscale.shutil, "which", lambda name: None)
    monkeypatch.setattr(tailscale.sys, "platform", "win32")
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    monkeypatch.delenv("ProgramFiles(x86)", raising=False)
    assert tailscale.find_tailscale() == str(exe)


def cp(kode, out="", err=""):
    return subprocess.CompletedProcess([], kode, out, err)


class RunTiruan:
    """Pengganti subprocess.run: jawaban per subperintah (funnel --bg, funnel status), dan mencatat pemanggilannya."""

    def __init__(self, **jawaban):
        self.jawaban, self.dipanggil = jawaban, []

    def __call__(self, cmd, **kw):
        kunci = "status" if "status" in cmd else "bg"
        self.dipanggil.append(kunci)
        j = self.jawaban[kunci]
        if isinstance(j, BaseException):
            raise j
        return j


def test_ambil_alamat_dari_keluaran_funnel_bg():
    run = RunTiruan(bg=cp(0, FUNNEL_OUT))
    assert tailscale.ambil_alamat("ts", 8000, 5, run) == (ALAMAT, "")
    assert run.dipanggil == ["bg"], "alamat sudah ada: tidak perlu menanyakan status"


def test_ambil_alamat_menanyakan_status_bila_keluaran_bg_tak_memuatnya():
    run = RunTiruan(bg=cp(0, "Funnel started."), status=cp(0, FUNNEL_OUT))
    assert tailscale.ambil_alamat("ts", 8000, 5, run) == (ALAMAT, "")
    assert run.dipanggil == ["bg", "status"]


def test_alamat_tak_terbaca_menunjuk_alamat_publik_sebagai_jalan_keluar():
    run = RunTiruan(bg=cp(0, "ok"), status=cp(0, "tidak ada alamat"))
    url, pesan = tailscale.ambil_alamat("ts", 8000, 5, run)
    assert url is None and "--alamat-publik" in pesan and "tailscale funnel status" in pesan


def test_persetujuan_sekali_dari_tailscale_dijelaskan_dengan_tautannya():
    out = "Funnel is not enabled on your tailnet.\nTo enable, visit:\n\n\thttps://login.tailscale.com/f/funnel?node=nXYZ\n"
    url, pesan = tailscale.ambil_alamat("ts", 8000, 5, RunTiruan(bg=cp(1, "", out)))
    assert url is None and "https://login.tailscale.com/f/funnel?node=nXYZ" in pesan and "persetujuan" in pesan


def test_tailscale_belum_terpasang_dijelaskan_dengan_cara_memasang():
    url, pesan = tailscale.ambil_alamat("ts", 8000, 5, RunTiruan(bg=FileNotFoundError("tidak ada")))
    assert url is None and tailscale.INSTALL_HINT in pesan and "tidak ada" in pesan


def test_tailscale_diam_sampai_batas_waktu_dilaporkan_termasuk_keluaran_yang_sempat_tercetak():
    habis = subprocess.TimeoutExpired(["ts"], 5, output=b"Menunggu persetujuan...\n", stderr=None)   # bytes: kebiasaan Python
    url, pesan = tailscale.ambil_alamat("ts", 8000, 5, RunTiruan(bg=habis))
    assert url is None and "tidak menjawab dalam 5 detik" in pesan and "Menunggu persetujuan" in pesan


def test_gagal_lain_menampilkan_baris_terakhir_tailscale_dan_petunjuk():
    url, pesan = tailscale.ambil_alamat("ts", 8000, 5, RunTiruan(bg=cp(1, "", "baris awal\nTailscale is stopped.\n")))
    assert url is None and "Tailscale is stopped." in pesan and "kode 1" in pesan and "sudah masuk" in pesan


# ================================================================= tailscale: utas Funnel
def tunggu(kondisi, timeout=10.0):
    t = time.time() + timeout
    while time.time() < t:
        if kondisi():
            return True
        time.sleep(0.01)
    return False


def test_funnel_mengulang_sampai_berhasil_dan_melaporkan_tiap_penyebab_sekali():
    jawaban = [cp(1, "", "Tailscale is stopped."), cp(1, "", "Tailscale is stopped."), cp(1, "", "Logged out."), cp(0, FUNNEL_OUT)]
    run = lambda cmd, **kw: jawaban.pop(0)          # noqa: E731
    urls, gagal = [], []
    f = tailscale.Funnel("ts", 8000, urls.append, gagal.append, jeda=(0.01,), run=run)
    f.start()
    assert tunggu(lambda: urls), "akhirnya berhasil"
    assert urls == [ALAMAT] and f.url == ALAMAT and f.attempts == 4
    assert len(gagal) == 2 and "stopped" in gagal[0] and "Logged out" in gagal[1], "pesan sama berturut-turut tidak diulang"


def test_funnel_berhenti_mengulang_saat_diminta_dan_tidak_melapor_sesudahnya():
    n = []
    def run(cmd, **kw):
        n.append(1)
        return cp(1, "", "gagal terus")
    urls, gagal = [], []
    f = tailscale.Funnel("ts", 8000, urls.append, gagal.append, jeda=(0.01,), run=run)
    f.start()
    assert tunggu(lambda: len(n) >= 3)
    f.stop()
    f._thread.join(5)
    assert not f._thread.is_alive()
    sebelum = len(n)
    time.sleep(0.1)
    assert len(n) == sebelum and urls == []


def test_funnel_yang_dihentikan_saat_perintah_berjalan_tidak_memanggil_on_url():
    mulai, lanjut = threading.Event(), threading.Event()
    def run(cmd, **kw):
        mulai.set()
        lanjut.wait(5)
        return cp(0, FUNNEL_OUT)
    urls = []
    f = tailscale.Funnel("ts", 8000, urls.append, lambda m: None, jeda=(0.01,), run=run)
    f.start()
    assert mulai.wait(5)
    f.stop()
    lanjut.set()
    f._thread.join(5)
    assert urls == [], "server sudah berhenti: jangan mencetak QR dan mengubah keadaan sesudahnya"


# ================================================================= server: mode --tetap
@pytest.fixture()
def funnel_tiruan(monkeypatch):
    """Tailscale tiruan yang langsung berhasil, dengan jeda ulang sangat pendek."""
    monkeypatch.setattr(tailscale, "find_tailscale", lambda: "tailscale-tiruan")
    monkeypatch.setattr(tailscale, "command", lambda exe, port: mencetak(FUNNEL_OUT))
    monkeypatch.setattr(tailscale, "Funnel", functools.partial(tailscale.Funnel, jeda=(0.05,)))


def jalankan_tetap(monkeypatch, tmp_path, host="127.0.0.1", **kw):
    run = Run(monkeypatch, tmp_path, **kw)
    run.kw.update(hp=False, tetap=True, host=host)
    return run


def test_tetap_memberi_alamat_ts_net_berkunci_di_laptop_saja_dan_qr_terbaca(monkeypatch, tmp_path, capsys, funnel_tiruan):
    run = jalankan_tetap(monkeypatch, tmp_path)
    with run as app:
        info = wait_state(app, ("siap", "gagal"))
        assert info["state"] == "siap", info
        assert app.host == "127.0.0.1", "server tidak dibuka ke Wi-Fi: hanya proses Tailscale di laptop yang meneruskan"
        assert app.https is False and app.trust_proxy and app.proxy_header == "x-forwarded-for"
        assert app.local_open and app.key_persistent
        url = f"{ALAMAT}/?k={app.token}"
        assert info["url"] == url and info["mode"] == "tetap"
        assert (tmp_path / "data" / access.KEY_FILE).read_text().strip() == app.token
        out = read_out(capsys, "Jangan dibagikan")
        time.sleep(0.3)
        assert run.opened == [f"http://localhost:{app.port}/hp"], "halaman QR di laptop dibuka sekali saat alamat siap"
    assert terminal_qr_to_text(out) == url
    assert "tidak berganti" in out and "tanpa kunci" in out


def test_tetap_memaksa_server_hanya_di_loopback_tanpa_https_lokal_walau_diminta_lain(monkeypatch, tmp_path, funnel_tiruan):
    with jalankan_tetap(monkeypatch, tmp_path, host="0.0.0.0", lan=True, https=True) as app:
        run_host = app.host
        assert run_host == "127.0.0.1", "server yang menerima lalu lintas dari Funnel tidak boleh terbuka ke Wi-Fi"
        assert app.https is False and app.lan is False
        assert wait_state(app, ("siap",))["url"].startswith(ALAMAT)


def test_dijalankan_ulang_alamat_kunci_dan_perangkat_tetap_sama(monkeypatch, tmp_path, funnel_tiruan):
    from support import Phone
    with jalankan_tetap(monkeypatch, tmp_path) as app:
        url1, token1 = wait_state(app, ("siap",))["url"], app.token
        hp = Phone(Client(app.port, cookie=f"ss_key={app.token}"), name="HP Dapur")
        hp.register()
        key = hp.key
    with jalankan_tetap(monkeypatch, tmp_path) as app:
        info = wait_state(app, ("siap",))
        assert (info["url"], app.token) == (url1, token1), "kode QR yang sama tetap berlaku"
        c = Client(app.port, cookie=f"ss_key={app.token}; ss_dev={key}")
        st, d = c.req("GET", "/api/info", headers={"Host": "laptop-rumah.tail1234.ts.net", "X-Forwarded-Host": "laptop-rumah.tail1234.ts.net"})
        assert st == 200
        assert [cam.spec.name for cam in app.cams.list()] == ["HP Dapur"], "perangkat yang sama dikenali, tidak mendaftar lagi"


def test_kunci_baru_mencabut_tautan_lama(monkeypatch, tmp_path, funnel_tiruan):
    with jalankan_tetap(monkeypatch, tmp_path) as app:
        lama = app.token
        wait_state(app, ("siap",))
    with jalankan_tetap(monkeypatch, tmp_path, kunci_baru=True) as app:
        assert app.token != lama
        assert Client(app.port, cookie=f"ss_key={lama}").req("GET", "/api/info", headers={"Host": "x.ts.net"})[0] == 403


def test_laptop_masuk_tanpa_kunci_tetapi_lewat_tunnel_tetap_butuh_kunci(monkeypatch, tmp_path, funnel_tiruan):
    with jalankan_tetap(monkeypatch, tmp_path) as app:
        wait_state(app, ("siap",))
        anon = Client(app.port)
        assert anon.req("GET", "/api/connect")[0] == 200, "laptop (sambungan lokal sungguhan) boleh tanpa kunci"
        assert anon.req("GET", "/")[0] == 200 and anon.req("GET", "/hp")[0] == 200
        # Yang dilakukan Funnel: sambung dari 127.0.0.1, Host berupa nama publik, dan header X-Forwarded-*.
        lewat_funnel = {"Host": "laptop-rumah.tail1234.ts.net", "X-Forwarded-Host": "laptop-rumah.tail1234.ts.net",
                        "X-Forwarded-Proto": "https", "X-Forwarded-For": "203.0.113.7"}
        assert anon.req("GET", "/api/info", headers=lewat_funnel)[0] == 403
        assert anon.req("GET", "/", headers=lewat_funnel)[0] == 403
        # Tiap lapisan sendirian sudah cukup menolak, jadi satu yang meleset (Tailscale berhenti memasang header) tidak membuka pintu.
        assert anon.req("GET", "/api/info", headers={"Host": "laptop-rumah.tail1234.ts.net"})[0] == 403, "tanpa header proxy, Host publik"
        assert anon.req("GET", "/api/info", headers={"X-Forwarded-For": "203.0.113.7"})[0] == 403, "Host lokal, header proxy ada"
        assert anon.req("GET", "/api/info", headers={"Host": "evil.example"})[0] == 403, "DNS rebinding"
        # Dengan kunci, HP lewat Funnel masuk, tetapi bukan sebagai pusat.
        hp = Client(app.port, cookie=f"ss_key={app.token}")
        assert hp.req("GET", "/api/info", headers=lewat_funnel)[0] == 200
        assert hp.req("GET", "/api/connect", headers=lewat_funnel)[0] == 403, "QR dan daftar perangkat hanya untuk pusat"


def test_tanpa_mode_tetap_laptop_tetap_butuh_kunci(tmp_path):
    server, app = make_server("127.0.0.1", 0, tmp_path / "data", token="rahasia-rahasia-1234",
                              detector=ColorDetector(), sidewalk=FakeSegmenter())
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert app.local_open is False and app.key_persistent is False
        c = Client(app.port)
        assert c.req("GET", "/api/info")[0] == 403, "perilaku lama: tanpa --tetap, kunci tetap wajib bahkan di laptop"
        assert "berganti setiap server" in c.req("GET", "/", raw=True)[1].decode()
        app.key_persistent = True
        assert "hanya berganti bila" in c.req("GET", "/", raw=True)[1].decode(), "teks halaman tolak mengikuti mode kunci tersimpan"
    finally:
        server.shutdown()
        app.close()


def test_tailscale_tak_terpasang_server_tetap_jalan_di_laptop_dan_menjelaskan(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(tailscale, "find_tailscale", lambda: None)
    with jalankan_tetap(monkeypatch, tmp_path) as app:
        info = wait_state(app, ("gagal", "siap"))
        assert info["state"] == "gagal" and tailscale.INSTALL_HINT in info["message"] and info["url"] is None
        assert Client(app.port).req("GET", "/api/info")[0] == 200, "aplikasi di laptop tetap jalan"
    assert "Alamat tetap belum jadi" in read_out(capsys, "Alamat tetap belum jadi")


def test_persetujuan_tailscale_dijelaskan_lalu_sembuh_sendiri_tanpa_jalan_ulang(monkeypatch, tmp_path, capsys):
    penanda = tmp_path / "sudah-disetujui"
    skrip = (f"import sys, pathlib; p = pathlib.Path({str(penanda)!r})\n"
             f"if p.exists(): sys.stdout.write({FUNNEL_OUT!r}); sys.exit(0)\n"
             "sys.stderr.write('To enable, visit:\\n\\thttps://login.tailscale.com/f/funnel?node=nABC\\n'); sys.exit(1)")
    monkeypatch.setattr(tailscale, "find_tailscale", lambda: "tailscale-tiruan")
    monkeypatch.setattr(tailscale, "command", lambda exe, port: fake(skrip))
    monkeypatch.setattr(tailscale, "Funnel", functools.partial(tailscale.Funnel, jeda=(0.05,)))
    with jalankan_tetap(monkeypatch, tmp_path) as app:
        info = wait_state(app, ("gagal", "siap"))
        assert info["state"] == "gagal" and "login.tailscale.com/f/funnel?node=nABC" in info["message"]
        penanda.write_text("ya")                                  # pemilik menyetujui di browser
        info = wait_state(app, ("siap",))
        assert info["url"] == f"{ALAMAT}/?k={app.token}"


def test_alamat_publik_sendiri_dipakai_tanpa_menjalankan_tailscale(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(tailscale, "find_tailscale", lambda: pytest.fail("Tailscale tidak boleh dicari bila alamat diberikan"))
    with jalankan_tetap(monkeypatch, tmp_path, alamat_publik="https://kamera.contoh.id") as app:
        info = wait_state(app, ("siap",))
        assert info["url"] == f"https://kamera.contoh.id/?k={app.token}" and info["mode"] == "tetap"
        out = read_out(capsys, "Jangan dibagikan")
        # Proxy buatan sendiri belum diketahui meneruskan Host asli dan header proxy: laptop pun wajib berkunci (gagal tertutup).
        assert app.local_open is False and app.key_persistent
        assert Client(app.port).req("GET", "/api/info")[0] == 403
        assert Client(app.port, cookie=f"ss_key={app.token}").req("GET", "/api/connect")[0] == 200
    assert "alamat publik yang diberikan" in out and terminal_qr_to_text(out) == info["url"]
    assert f"http://localhost:{app.port}/?k={app.token}" in out and "laptop pun memakai kunci" in out


# ================================================================= main.py
@pytest.fixture()
def serve_palsu(monkeypatch):
    panggilan = []
    monkeypatch.setattr(srv, "serve", lambda **kw: panggilan.append(kw))
    return panggilan


def test_main_meneruskan_opsi_tetap_dan_tidak_membuka_browser_sendiri(monkeypatch, tmp_path, serve_palsu):
    dibuka = []
    monkeypatch.setattr(aplikasi.webbrowser, "open", lambda url: dibuka.append(url))
    assert aplikasi.main(["--tetap", "--alamat-publik", "https://Kamera.Contoh.ID/x", "--kunci-baru", "--data", str(tmp_path)]) == 0
    kw = serve_palsu[0]
    assert kw["tetap"] is True and kw["alamat_publik"] == "https://kamera.contoh.id" and kw["kunci_baru"] is True
    assert kw["hp"] is False
    time.sleep(1.5)
    assert dibuka == [], "laptop dibuka lewat halaman /hp setelah alamat siap, bukan oleh timer main()"
    serve_palsu.clear()
    aplikasi.main(["--no-open"])
    assert serve_palsu[0]["tetap"] is False and serve_palsu[0]["alamat_publik"] is None and serve_palsu[0]["kunci_baru"] is False


@pytest.mark.parametrize("argv", [["--tetap", "--hp"], ["--tetap", "--lan"], ["--tetap", "--https"],
                                  ["--jaga"], ["--alamat-publik", "https://a.b"], ["--kunci-baru"],
                                  ["--tetap", "--alamat-publik", "http://a.b"], ["--tetap", "--alamat-publik", "a.b"]])
def test_main_menolak_kombinasi_yang_tidak_masuk_akal(argv, serve_palsu, capsys):
    with pytest.raises(SystemExit) as e:
        aplikasi.main(argv)
    assert e.value.code == 2 and serve_palsu == []


def test_main_memasang_pemantau_induk_hanya_di_proses_server_bukan_di_penjaga(monkeypatch, tmp_path, serve_palsu):
    dipasang = []
    monkeypatch.setattr(jaga, "pantau_induk", lambda: dipasang.append(1))
    assert aplikasi.main(["--tetap", "--no-open", "--data", str(tmp_path)]) == 0
    assert dipasang == [1] and len(serve_palsu) == 1, "server anak memantau penjaganya"
    monkeypatch.setattr(jaga, "jalankan", lambda *a, **k: 0)
    aplikasi.main(["--tetap", "--jaga", "--data", str(tmp_path)])
    assert dipasang == [1], "penjaga sendiri tidak memantau apa pun"


def test_main_jaga_menjalankan_penjaga_dengan_argumen_anak_tanpa_jaga(monkeypatch, tmp_path, serve_palsu):
    panggilan = []
    monkeypatch.setattr(jaga, "jalankan", lambda argv, log_dir, script, **kw: panggilan.append((argv, log_dir, script)) or 0)
    d = str(tmp_path / "data")
    assert aplikasi.main(["--tetap", "--jaga", "--data", d, "--port", "8123"]) == 0
    argv, log_dir, script = panggilan[0]
    assert "--jaga" in argv, "pengurangan --jaga dilakukan penjaga, bukan main()"
    assert log_dir == tmp_path / "data" / "log" and Path(script) == ROOT / "main.py"
    assert serve_palsu == [], "server tidak dijalankan di proses penjaga"


def test_main_jaga_dengan_kunci_baru_menggantinya_sekali_dan_tidak_meneruskannya_ke_anak(monkeypatch, tmp_path):
    panggilan = []
    monkeypatch.setattr(jaga, "jalankan", lambda argv, log_dir, script, **kw: panggilan.append(argv) or 0)
    d = tmp_path / "data"
    lama = access.load_or_create_key(d / access.KEY_FILE)
    aplikasi.main(["--tetap", "--jaga", "--kunci-baru", "--data", str(d)])
    baru = access.load_or_create_key(d / access.KEY_FILE)
    assert baru != lama
    assert "--kunci-baru" not in panggilan[0], "bila ikut ke anak, tiap restart mencabut tautan HP lagi"


# ================================================================= penjaga
class AnakTiruan:
    def __init__(self, kode, mati=None):
        self.kode, self.mati, self.terminated = kode, mati, False

    def wait(self, timeout=None):
        if self.mati:
            raise self.mati
        return self.kode

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.terminated = True


class PabrikAnak:
    def __init__(self, *kode):
        self.kode, self.cmd, self.kw = list(kode), [], []

    def __call__(self, cmd, **kw):
        self.cmd.append(cmd)
        self.kw.append(kw)
        k = self.kode.pop(0)
        if isinstance(k, BaseException):
            raise k
        return AnakTiruan(k)


def log_text(d: Path) -> str:
    return (d / jaga.LOG_NAME).read_text(encoding="utf-8")


def test_penjaga_memulai_ulang_dengan_jeda_membesar_lalu_berhenti_bila_anak_selesai_normal(tmp_path):
    pabrik, tidur = PabrikAnak(1, 3, 0), []
    assert jaga.jalankan(["--tetap"], tmp_path, "main.py", popen=pabrik, sleep=tidur.append, now=lambda: 0.0) == 0
    assert len(pabrik.cmd) == 3 and tidur == [5.0, 10.0]
    assert pabrik.cmd[0][:3] == [sys.executable, "-u", "main.py"] and pabrik.cmd[0][3:] == ["--tetap", "--no-open"]
    log = log_text(tmp_path)
    assert log.count("server dimulai") == 3 and "kode 1" in log and "kode 3" in log and "mulai ulang 10 detik" in log


def test_jeda_dibatasi_dan_kembali_awal_setelah_anak_sempat_sehat(tmp_path):
    pabrik, tidur = PabrikAnak(1, 1, 1, 1, 1), []
    jam = iter([0, 1,  2, 3,  4, 5,  6, 1000,  1001, 1002])   # (mulai, selesai) per putaran; putaran ke-4 hidup lama
    r = jaga.jalankan([], tmp_path, "main.py", jeda_awal=5, jeda_maks=12, sehat_setelah=300, popen=pabrik,
                      sleep=tidur.append, now=lambda: next(jam), maks_putaran=5)
    assert r == 1 and tidur == [5, 10, 12, 5, 10], "dibatasi 12; sehabis anak yang hidup 994 detik kembali ke 5"


def test_ctrl_c_dianggap_disengaja_anak_diberi_waktu_menutup_dan_tidak_dimulai_ulang(tmp_path):
    anak = AnakTiruan(None, mati=KeyboardInterrupt())
    pabrik, tidur = (lambda cmd, **kw: anak), []
    # wait() pertama (menunggu anak) melempar Ctrl+C; wait(10) berikutnya menutup dengan rapi.
    panggilan = []
    def wait(timeout=None):
        panggilan.append(timeout)
        if timeout is None:
            raise KeyboardInterrupt
        return 0
    anak.wait = wait
    assert jaga.jalankan([], tmp_path, "main.py", popen=pabrik, sleep=tidur.append) == 0
    assert panggilan == [None, 10] and tidur == [] and not anak.terminated


def test_ctrl_c_saat_menunggu_jeda_juga_berhenti(tmp_path):
    def tidur(s):
        raise KeyboardInterrupt
    assert jaga.jalankan([], tmp_path, "main.py", popen=PabrikAnak(1, 0), sleep=tidur) == 0


def test_anak_yang_tak_bisa_dijalankan_dicatat_dan_dicoba_lagi_bukan_menjatuhkan_penjaga(tmp_path):
    pabrik, tidur = PabrikAnak(OSError("tidak ada python"), 0), []
    assert jaga.jalankan([], tmp_path, "main.py", popen=pabrik, sleep=tidur.append) == 0
    assert tidur == [5.0] and "tidak bisa dijalankan: tidak ada python" in log_text(tmp_path)


def test_argumen_anak_tanpa_jaga_dan_tanpa_membuka_browser():
    assert jaga.anak_argv(["--tetap", "--jaga", "--port", "9"]) == ["--tetap", "--port", "9", "--no-open"]
    assert jaga.anak_argv(["--tetap", "--no-open"]) == ["--tetap", "--no-open"], "tidak ditambah dua kali"


def test_log_besar_dipindah_ke_cadangan_dan_yang_kecil_dibiarkan(tmp_path):
    f = tmp_path / jaga.LOG_NAME
    f.write_text("x" * 100)
    jaga.rotate_log(f, max_bytes=1000)
    assert f.read_text() == "x" * 100 and not (tmp_path / (jaga.LOG_NAME + ".1")).exists()
    jaga.rotate_log(f, max_bytes=50)
    assert not f.exists() and (tmp_path / (jaga.LOG_NAME + ".1")).read_text() == "x" * 100
    f.write_text("y" * 100)
    jaga.rotate_log(f, max_bytes=50)
    assert (tmp_path / (jaga.LOG_NAME + ".1")).read_text() == "y" * 100, "hanya satu cadangan"


def test_penjaga_sungguhan_menjalankan_proses_anak_menulis_log_utf8_dan_mengulang_sesudah_gagal(monkeypatch, tmp_path):
    """Tanpa tiruan: proses Python sungguhan yang gagal sekali, lalu berhasil. Lingkungan sengaja dibuat seperti Windows
    berkonsol lama (keluaran ke berkas berkode ASCII): tanpa pemaksaan UTF-8 oleh penjaga, QR dan teks Indonesia gagal tercetak."""
    monkeypatch.setenv("PYTHONIOENCODING", "ascii")
    monkeypatch.setenv("PYTHONUTF8", "0")
    penanda = tmp_path / "pernah-gagal"
    anak = tmp_path / "anak.py"
    anak.write_text(
        "import pathlib, sys\n"
        f"p = pathlib.Path({str(penanda)!r})\n"
        "print('halo \\u2713 dari anak', sys.argv[1:], flush=True)\n"
        "if not p.exists():\n    p.write_text('x'); sys.exit(7)\n", encoding="utf-8")
    log_dir = tmp_path / "log"
    assert jaga.jalankan(["--contoh"], log_dir, anak, jeda_awal=0.01, maks_putaran=6) == 0
    log = log_text(log_dir)
    assert log.count("halo ✓ dari anak ['--contoh', '--no-open']") == 2, "dua kali dijalankan, teks UTF-8 utuh"
    assert "kode 7" in log and log.count("server dimulai") == 2


# ================================================================= penjaga mati: anak ikut berhenti
def hidup(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:                                              # proses yang sudah berhenti tetapi belum dituai tampak "Z"
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return True


def test_pantau_induk_hanya_aktif_untuk_anak_penjaga(monkeypatch):
    monkeypatch.setattr(jaga.os, "_exit", lambda kode: None)           # bila terpasang keliru, jangan mematikan proses tes ini
    monkeypatch.delenv(jaga.ENV_PENJAGA, raising=False)
    assert jaga.pantau_induk() is False, "dijalankan biasa dari terminal: stdin milik terminal, jangan dipantau"
    monkeypatch.setenv(jaga.ENV_PENJAGA, "1")
    monkeypatch.setattr(sys, "stdin", None)
    assert jaga.pantau_induk() is False, "tanpa stdin (pythonw tanpa pipa) tidak ada yang bisa dipantau"


def test_penjaga_memberi_anak_pipa_dan_penanda_lalu_menutup_pipa_saat_anak_selesai(tmp_path):
    class Pipa:
        closed = False
        def close(self):
            self.closed = True
    pipa = Pipa()
    class Anak(AnakTiruan):
        stdin = pipa
    kw = []
    def popen(cmd, **k):
        kw.append(k)
        return Anak(0)
    assert jaga.jalankan([], tmp_path, "main.py", popen=popen) == 0
    assert kw[0]["stdin"] == subprocess.PIPE and kw[0]["env"][jaga.ENV_PENJAGA] == "1"
    assert pipa.closed, "pipa ditutup sesudah anak selesai"


@pytest.mark.skipif(sys.platform == "win32" or not Path("/proc").is_dir(), reason="memeriksa proses lewat os.kill(pid, 0) dan /proc")
def test_anak_berhenti_sendiri_bila_penjaga_dimatikan_paksa(tmp_path):
    """Penjaga dimatikan tanpa kesempatan membersihkan apa pun (seperti Penjadwal Tugas mengakhiri tugas): anak tidak boleh
    tertinggal memegang port."""
    pidfile = tmp_path / "pid"
    anak = tmp_path / "anak.py"
    anak.write_text(
        f"import os, pathlib, sys, time\nsys.path.insert(0, {str(ROOT)!r})\nfrom sidewalk_sentinel import jaga\n"
        f"assert jaga.pantau_induk()\npathlib.Path({str(pidfile)!r}).write_text(str(os.getpid()))\ntime.sleep(60)\n", encoding="utf-8")
    kode = (f"import pathlib, sys; sys.path.insert(0, {str(ROOT)!r}); from sidewalk_sentinel import jaga; "
            f"jaga.jalankan([], pathlib.Path({str(tmp_path / 'log')!r}), {str(anak)!r})")
    penjaga = subprocess.Popen([sys.executable, "-c", kode], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    pid = None
    try:
        assert tunggu(pidfile.exists, 15), "anak tidak berjalan"
        pid = int(pidfile.read_text())
        time.sleep(1.0)
        assert hidup(pid), "selama penjaga hidup, anak tetap hidup"
        penjaga.kill()
        penjaga.wait(5)
        assert tunggu(lambda: not hidup(pid), 10), "anak yatim masih berjalan setelah penjaganya mati"
    finally:
        penjaga.kill()
        if pid and hidup(pid):
            os.kill(pid, 9)
