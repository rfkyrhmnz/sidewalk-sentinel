"""Uji kamera perangkat: pendaftaran, validasi, frame masuk, deteksi langsung, lama kejadian, laporan."""
from __future__ import annotations

import json
import threading
import time
from datetime import timedelta
from pathlib import Path

import cv2
import numpy as np
import pytest
from support import ColorDetector, Client, FakeSegmenter, Phone, Street, jpeg, new_key

from sidewalk_sentinel.cameras import (DEFAULT_MAX_DEVICES, CameraManager, CameraSpec, apply_changes, jpeg_size)
from sidewalk_sentinel.server import make_server
from sidewalk_sentinel.store import now

BATAS = 8                                      # batas kecil untuk tes; bawaan sebenarnya jauh lebih besar
ROI = [[0.0, 0.64], [1.0, 0.64], [1.0, 0.99], [0.0, 0.99]]


# =========================================================================== murni
def _spec(**kw):
    base = dict(id="a" * 12, device="b" * 24, name="Ponsel")
    return CameraSpec(**{**base, **kw})


def test_perubahan_valid_diterapkan_dan_yang_tidak_disebut_tetap():
    s = apply_changes(_spec(), {"name": "  Gerbang depan  ", "roi": ROI, "settings": {"park_seconds": 20, "conf": 0.4},
                                "enabled": False})
    assert (s.name, s.enabled, s.settings) == ("Gerbang depan", False, {"park_seconds": 20, "conf": 0.4})
    assert s.roi == [list(p) for p in ROI]
    assert apply_changes(s, {}).roi == s.roi and apply_changes(s, {"roi": None}).roi is None


@pytest.mark.parametrize("data", [
    {"name": ""}, {"name": "x" * 41}, {"name": None},
    {"roi": [[0, 0], [1, 1]]}, {"roi": [[0, 0], [1, 0], [2, 1]]}, {"roi": "bukan daftar"}, {"roi": [[0, 0], [1, "a"], [1, 1]]},
    {"settings": {"tidak_ada": 1}}, {"settings": {"park_seconds": 0}}, {"settings": "bukan objek"},
    {"settings": {"diff_floor": 20}}, {"settings": {"conf": 0.99}}, {"settings": {"conf": 0.01}},
])
def test_perubahan_tidak_valid_ditolak(data):
    with pytest.raises(ValueError):
        apply_changes(_spec(), data)


def test_nama_dibersihkan_dari_karakter_kendali():
    assert apply_changes(_spec(), {"name": "A\x00B\nC"}).name == "ABC"


def test_ukuran_jpeg_dibaca_dari_header_tanpa_mendekode():
    img = np.zeros((90, 160, 3), np.uint8)
    assert jpeg_size(jpeg(img)) == (160, 90)
    assert jpeg_size(b"bukan jpeg") is None and jpeg_size(b"\xff\xd8\xff\xd9") is None


def test_spec_dimuat_dengan_mengabaikan_kolom_lama_dan_menolak_yang_rusak():
    lama = {"id": "a" * 12, "device": "b" * 24, "name": "X", "source": "rtsp://x", "max_loops": 3, "speed": 2.0}
    assert CameraSpec.from_dict(lama).name == "X"
    for bad in ({"id": "zzz", "device": "b" * 24, "name": "X"}, {"id": "a" * 12, "name": "X"},
                {"id": "a" * 12, "device": "pendek", "name": "X"}):
        with pytest.raises((ValueError, TypeError)):
            CameraSpec.from_dict(bad)


# ============================================================================= manajer
@pytest.fixture()
def mgr(tmp_path):
    m = CameraManager(tmp_path, detector=ColorDetector())
    m.start()
    yield m
    m.shutdown()


def test_perangkat_yang_sama_mendapat_kamera_yang_sama(mgr):
    key = new_key()
    cam, created = mgr.register(key, "Laptop Windows")
    again, created2 = mgr.register(key, "nama lain tidak dipakai")
    assert created and not created2 and again is cam and cam.spec.name == "Laptop Windows"
    assert len(mgr.list()) == 1


@pytest.mark.parametrize("key", ["", None, "pendek", "G" * 24, "a" * 65, "a" * 24 + "\n", "../" + "a" * 24])
def test_kunci_perangkat_tak_valid_ditolak(mgr, key):
    with pytest.raises(ValueError):
        mgr.register(key, "X")


def test_nama_kembar_diberi_nomor_dan_nama_kosong_diganti_bawaan(mgr):
    a, _ = mgr.register(new_key(), "Ponsel")
    b, _ = mgr.register(new_key(), "Ponsel")
    c, _ = mgr.register(new_key(), "")
    assert (a.spec.name, b.spec.name, c.spec.name) == ("Ponsel", "Ponsel 2", "Perangkat")
    with pytest.raises(ValueError, match="sudah ada"):
        mgr.update(b.spec.id, {"name": "Ponsel"})


def test_batas_bawaan_longgar_dan_dapat_diatur_dan_harus_masuk_akal(tmp_path):
    assert DEFAULT_MAX_DEVICES >= 32, "batas bawaan tidak boleh lagi menghalangi pemakaian wajar banyak HP"
    assert CameraManager(tmp_path, detector=ColorDetector()).max_devices == DEFAULT_MAX_DEVICES
    assert CameraManager(tmp_path, detector=ColorDetector(), max_devices=3).max_devices == 3
    with pytest.raises(ValueError, match="minimal 1"):
        CameraManager(tmp_path, detector=ColorDetector(), max_devices=0)


def test_batas_jumlah_perangkat(mgr):
    mgr.max_devices = BATAS
    for i in range(BATAS):
        mgr.register(new_key(), f"P{i}")
    with pytest.raises(ValueError, match="(?i)batas"):
        mgr.register(new_key(), "kelebihan")
    existing = mgr.list()[0].spec.device
    assert mgr.register(existing, "")[1] is False, "perangkat yang sudah terdaftar tidak terhitung kelebihan"


def _isi_penuh(mgr, umur=timedelta(hours=1)):
    """Semua slot terisi perangkat yang didaftarkan `umur` yang lalu; mengembalikan daftar kamera menurut urutan daftar."""
    mgr.max_devices = BATAS
    cams = [mgr.register(new_key(), f"P{i}")[0] for i in range(BATAS)]
    for i, cam in enumerate(cams):
        cam.spec.created = (now() - umur + timedelta(seconds=i)).isoformat(timespec="seconds")
    return cams


def test_slot_penuh_dipakai_ulang_oleh_perangkat_kosong_tertua_beserta_foldernya(mgr):
    cams = _isi_penuh(mgr)
    tertua = cams[0]
    assert tertua.dir.exists()
    baru, dibuat = mgr.register(new_key(), "Ponsel baru")
    assert dibuat and len(mgr.list()) == BATAS
    ids = {c.spec.id for c in mgr.list()}
    assert baru.spec.id in ids and tertua.spec.id not in ids, "yang tergusur harus yang paling lama kosong"
    assert all(c.spec.id in ids for c in cams[1:])
    assert not tertua.dir.exists() and tertua.removed
    assert {d["id"] for d in json.loads(mgr.file.read_text())} == ids, "tersimpan ke disk"


def test_slot_hanya_digusur_satu_per_pendaftaran_dan_perangkat_lama_tetap_dikenali(mgr):
    cams = _isi_penuh(mgr)
    mgr.register(new_key(), "A")
    mgr.register(new_key(), "B")
    ids = {c.spec.id for c in mgr.list()}
    assert len(ids) == BATAS and cams[0].spec.id not in ids and cams[1].spec.id not in ids and cams[2].spec.id in ids
    assert mgr.register(cams[5].spec.device, "")[1] is False, "perangkat yang sudah terdaftar tidak menggusur siapa pun"


def _beri_kejadian(mgr, cam):
    cam.events.append({"kind": "parkir", "label": "P", "reason": "uji", "track_id": 1}, b"\xff\xd8x")


def _beri_zona(mgr, cam):
    mgr.update(cam.spec.id, {"roi": ROI})


def _beri_pengaturan(mgr, cam):
    mgr.update(cam.spec.id, {"settings": {"park_seconds": 7}})


def _tutup(mgr, cam):
    mgr.update(cam.spec.id, {"closed": True})


def _jeda(mgr, cam):
    mgr.update(cam.spec.id, {"enabled": False})


def _sedang_mengirim(mgr, cam):
    cam.connected_since = time.time()
    cam._set("memantau")


@pytest.mark.parametrize("beri", [_beri_kejadian, _beri_zona, _beri_pengaturan, _tutup, _jeda, _sedang_mengirim],
                         ids=["punya-kejadian", "punya-zona", "punya-pengaturan", "ditutup-pemilik", "dijeda-pemilik", "sedang-mengirim"])
def test_slot_tidak_digusur_dari_perangkat_yang_masih_terpakai(mgr, beri):
    cams = _isi_penuh(mgr)
    for cam in cams:
        beri(mgr, cam)
    with pytest.raises(ValueError, match="(?i)batas 8.*semuanya masih terpakai.*--max-devices"):
        mgr.register(new_key(), "kelebihan")
    assert {c.spec.id for c in mgr.list()} == {c.spec.id for c in cams} and all(c.dir.exists() for c in cams)


def test_slot_tidak_digusur_dari_perangkat_yang_baru_terdaftar(mgr):
    cams = _isi_penuh(mgr, umur=timedelta(minutes=2))
    with pytest.raises(ValueError, match="(?i)batas"):
        mgr.register(new_key(), "kelebihan")
    assert len(mgr.list()) == BATAS and all(c.dir.exists() for c in cams)


def test_slot_hanya_menggusur_yang_kosong_dan_membiarkan_yang_berisi(mgr):
    cams = _isi_penuh(mgr)
    for cam in cams[:7]:
        _beri_kejadian(mgr, cam)
    mgr.register(new_key(), "Ponsel baru")
    ids = {c.spec.id for c in mgr.list()}
    assert cams[7].spec.id not in ids and all(c.spec.id in ids for c in cams[:7]), "hanya satu-satunya yang kosong yang tergusur"


def _tua(cam, umur):
    cam.spec.created = (now() - umur).isoformat(timespec="seconds")


def test_sisa_sesi_lama_yang_kosong_dibersihkan_saat_ada_pendaftar_baru_tanpa_menyentuh_yang_berisi(mgr):
    kosong = [mgr.register(new_key(), f"Sisa{i}")[0] for i in range(3)]
    berisi = mgr.register(new_key(), "Berisi")[0]
    bergambar = mgr.register(new_key(), "Bergambar")[0]
    muda = mgr.register(new_key(), "Muda")[0]
    for c in (*kosong, berisi, bergambar):
        _tua(c, timedelta(hours=30))
    _tua(muda, timedelta(hours=23))
    _beri_kejadian(mgr, berisi)
    _beri_zona(mgr, bergambar)
    sebelum = {c.spec.id for c in mgr.list()}
    baru, dibuat = mgr.register(new_key(), "Baru")
    ids = {c.spec.id for c in mgr.list()}
    assert dibuat and ids == (sebelum - {c.spec.id for c in kosong}) | {baru.spec.id}, "hanya tiga yang kosong dan tua yang hilang"
    assert all(c.removed and not c.dir.exists() for c in kosong)
    assert berisi.dir.exists() and bergambar.dir.exists() and muda.dir.exists()
    assert {d["id"] for d in json.loads(mgr.file.read_text())} == ids, "daftar di disk ikut dibersihkan"


def test_perangkat_tua_yang_mendaftar_ulang_dengan_kuncinya_sendiri_tidak_dibersihkan(mgr):
    cam, lain = mgr.register(new_key(), "Lama")[0], mgr.register(new_key(), "Lain")[0]
    _tua(cam, timedelta(hours=48))
    _tua(lain, timedelta(hours=48))
    got, dibuat = mgr.register(cam.spec.device, "")
    assert got is cam and dibuat is False and not cam.removed and cam.dir.exists(), "pemilik yang kembali tetap memakai kameranya"
    assert lain.spec.id in {c.spec.id for c in mgr.list()}, "mendaftar ulang bukan pendaftar baru: tidak ada pembersihan"


def test_pembersihan_tetap_berjalan_dan_tersimpan_bila_pendaftar_baru_akhirnya_ditolak(mgr):
    sisa = mgr.register(new_key(), "Sisa")[0]
    a, b = mgr.register(new_key(), "A")[0], mgr.register(new_key(), "B")[0]
    mgr.max_devices = 2
    for c in (sisa, a, b):
        _tua(c, timedelta(hours=30))
    _beri_kejadian(mgr, a)
    _beri_kejadian(mgr, b)
    assert len(mgr.list()) == 3
    with pytest.raises(ValueError, match="(?i)batas 2"):
        mgr.register(new_key(), "Kelebihan")
    assert {c.spec.id for c in mgr.list()} == {a.spec.id, b.spec.id}, "sisa dibersihkan walau pendaftar baru ditolak"
    assert sisa.removed and not sisa.dir.exists()
    assert {d["id"] for d in json.loads(mgr.file.read_text())} == {a.spec.id, b.spec.id}


def test_banyak_perangkat_aktif_tidak_pernah_ditolak_di_bawah_batas_bawaan(mgr):
    cams = [mgr.register(new_key(), f"Aktif{i}")[0] for i in range(DEFAULT_MAX_DEVICES)]
    assert len(mgr.list()) == DEFAULT_MAX_DEVICES and all(c.dir.exists() for c in cams)
    with pytest.raises(ValueError, match="(?i)batas 64"):
        mgr.register(new_key(), "ke-65")


def test_perangkat_dan_kejadian_dipulihkan_setelah_restart(tmp_path):
    m1 = CameraManager(tmp_path, detector=ColorDetector())
    m1.start()
    key = new_key()
    cam, _ = m1.register(key, "Gerbang")
    m1.update(cam.spec.id, {"roi": ROI, "settings": {"park_seconds": 7}})
    cam.events.append({"kind": "parkir", "label": "P", "reason": "uji", "track_id": 1}, b"\xff\xd8x")
    m1.shutdown()

    m2 = CameraManager(tmp_path, detector=ColorDetector())
    m2.start()
    try:
        back, created = m2.register(key, "")
        assert not created and back.spec.id == cam.spec.id
        assert back.spec.roi == [list(p) for p in ROI] and back.spec.settings == {"park_seconds": 7}
        assert back.events.seq == 1
    finally:
        m2.shutdown()


def test_berkas_perangkat_rusak_atau_berisi_entri_lama_tidak_menjatuhkan_server(tmp_path):
    (tmp_path / "devices.json").write_text("{bukan json", encoding="utf-8")
    m = CameraManager(tmp_path, detector=ColorDetector())
    m.start()
    assert m.list() == []
    m.shutdown()
    (tmp_path / "devices.json").write_text(json.dumps([
        {"id": "a" * 12, "source": "demo", "name": "lama"},                       # tanpa kunci perangkat: dibuang
        {"id": "c" * 12, "device": "d" * 24, "name": "sah", "source": "rtsp://x"},
        "bukan kamus", 42]), encoding="utf-8")
    m = CameraManager(tmp_path, detector=ColorDetector())
    m.start()
    try:
        assert [c.spec.name for c in m.list()] == ["sah"]
    finally:
        m.shutdown()


# ================================================================================ API
@pytest.fixture()
def srv(tmp_path):
    server, app = make_server("127.0.0.1", 0, tmp_path / "data", detector=ColorDetector(), sidewalk=FakeSegmenter())
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield app, Client(app.port)
    app.close()
    server.shutdown()
    server.server_close()


def test_daftar_perangkat_membuat_lalu_melanjutkan(srv):
    app, c = srv
    key = new_key()
    st, a = c.req("POST", "/api/device", {"key": key, "name": "Laptop"})
    st2, b = c.req("POST", "/api/device", {"key": key, "name": "Laptop"})
    assert (st, st2) == (201, 200) and a["id"] == b["id"]
    assert a["status"] in ("perlu_area", "menunggu") and a["roi"] is None and a["enabled"] is True
    assert "device" not in a and "key" not in a, "kunci perangkat tidak dibocorkan lewat API"
    st, lst = c.req("GET", "/api/cams")
    assert [x["id"] for x in lst["cams"]] == [a["id"]]


def test_api_menolak_masukan_buruk(srv):
    app, c = srv
    assert c.req("POST", "/api/device", {"key": "pendek"})[0] == 400
    assert c.req("POST", "/api/device", {})[0] == 400
    assert c.req("GET", "/api/device")[0] == 405
    assert c.req("POST", "/api/cams", {"source": "demo"})[0] == 405, "tidak ada lagi jalur membuat kamera dari sumber lain"
    ph = Phone(c)
    ph.register()
    for body in ({"roi": [[0, 0], [1, 1]]}, {"name": ""}, {"settings": {"x": 1}}, {"settings": {"diff_floor": 20}}):
        assert c.req("POST", f"/api/cams/{ph.id}", body)[0] == 400, body
    assert c.req("POST", f"/api/cams/{ph.id}", b"{bukan json", {"Content-Type": "application/json"})[0] == 400
    assert c.req("GET", f"/api/cams/{'f' * 12}")[0] == 404
    assert c.req("GET", "/api/cams/tidak-valid")[0] == 404
    assert c.req("GET", "/api/cams/%s/snapshot.jpg" % ph.id)[0] == 404, "tidak ada siaran gambar server"
    assert c.req("GET", "/api/cams/%s/stream.mjpg" % ph.id)[0] == 404


def test_frame_menolak_masukan_buruk(srv):
    app, c = srv
    ph = Phone(c)
    ph.register()
    url = f"/api/cams/{ph.id}/frame"
    jpg_h = {"Content-Type": "image/jpeg"}
    assert c.req("POST", url, b"bukan gambar", jpg_h)[0] == 400
    assert c.req("POST", url, b"", jpg_h)[0] == 400
    assert c.req("POST", url, jpeg(np.zeros((8, 8, 3), np.uint8)), jpg_h)[0] == 400, "terlalu kecil"
    good = jpeg(np.zeros((90, 160, 3), np.uint8))
    i = good.index(b"\xff\xc0")                                                         # 'bom dekompresi': header menyatakan 30000x30000
    bomb = good[:i + 5] + (30000).to_bytes(2, "big") + (30000).to_bytes(2, "big") + good[i + 9:]
    st, err = c.req("POST", url, bomb, jpg_h)
    assert st == 400 and "terlalu besar" in err["error"], err
    assert c.req("POST", f"/api/cams/{'e' * 12}/frame", jpeg(np.zeros((90, 160, 3), np.uint8)), jpg_h)[0] == 404
    assert c.req("POST", url, jpeg(np.zeros((90, 160, 3), np.uint8)), jpg_h)[0] == 200


def test_batas_perangkat_dari_pengaturan_server_terlihat_di_api_dan_ditolak_dengan_saran(tmp_path):
    server, app = make_server("127.0.0.1", 0, tmp_path / "data", detector=ColorDetector(), sidewalk=FakeSegmenter(), max_devices=3)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        c = Client(app.port)
        for i in range(3):
            assert c.req("POST", "/api/device", {"key": new_key(), "name": f"P{i}"})[0] == 201
        assert c.req("GET", "/api/cams")[1]["max"] == 3
        st, err = c.req("POST", "/api/device", {"key": new_key(), "name": "ke-4"})
        assert st == 400 and "Batas 3 perangkat" in err["error"] and "--max-devices" in err["error"] and "Setelan" in err["error"]
        assert len(c.req("GET", "/api/cams")[1]["cams"]) == 3
    finally:
        app.close()
        server.shutdown()
        server.server_close()


def test_baris_perintah_max_devices_bawaan_64_dan_menolak_nilai_nol(monkeypatch, capsys):
    import importlib.util
    spec = importlib.util.spec_from_file_location("main_app", Path(__file__).resolve().parent.parent / "main.py")
    main = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(main)
    assert main.build_parser().parse_args([]).max_devices == DEFAULT_MAX_DEVICES == 64
    assert main.build_parser().parse_args(["--max-devices", "200"]).max_devices == 200
    with pytest.raises(SystemExit):
        main.main(["--max-devices", "0", "--no-open"])
    assert "minimal 1" in capsys.readouterr().err


def test_tanpa_model_trotoar_perangkat_meminta_area_lalu_langsung_memantau_setelah_area_diset(tmp_path):
    server, app = make_server("127.0.0.1", 0, tmp_path / "data", detector=ColorDetector(), sidewalk=None)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        c = Client(app.port)
        ph = Phone(c)
        ph.register()
        street = Street()
        ph.stream(street.frame, 5, until=lambda s: s["status"] == "perlu_area")
        assert ph.state["zone"] == "manual" or ph.state["roi"] is None
        assert c.req("GET", f"/api/cams/{ph.id}")[1]["auto_available"] is False
        assert c.req("POST", f"/api/cams/{ph.id}", {"roi": ROI})[0] == 200
        ph.stream(street.frame, 10, until=lambda s: s["status"] == "memantau")      # tanpa fase belajar latar
        assert ph.state["tracks"] == [] and ph.state["counts_today"] == {"parkir": 0, "naik_trotoar": 0}
    finally:
        app.close()
        server.shutdown()
        server.server_close()


def test_zona_otomatis_ditemukan_sendiri_tanpa_langkah_menandai(srv):
    app, c = srv
    ph = Phone(c)
    ph.register()
    street = Street()
    assert c.req("GET", f"/api/cams/{ph.id}")[1]["auto_available"] is True
    ph.stream(street.frame, 15, until=lambda s: s["status"] == "memantau")
    assert ph.state["zone"] == "auto" and ph.state["roi"], "zona dari model langsung dipakai"
    ys = [p[1] for p in ph.state["roi"]]
    assert min(ys) == pytest.approx(0.62, abs=0.03) and max(ys) == pytest.approx(0.95, abs=0.03)
    cam = c.req("GET", f"/api/cams/{ph.id}")[1]
    assert cam["roi"] == ph.state["roi"] and cam["zone"] == "auto"
    assert app.cams.get(ph.id).spec.roi is None, "zona otomatis tidak disimpan sebagai zona manual"


def test_kendaraan_parkir_di_zona_otomatis_dicatat_tanpa_pernah_menandai_zona(srv):
    app, c = srv
    ph = Phone(c)
    ph.register()
    assert c.req("POST", f"/api/cams/{ph.id}", {"settings": {"park_seconds": 2}})[0] == 200
    street = Street()
    ph.stream(street.frame, 15, until=lambda s: s["status"] == "memantau")
    ph.stream(lambda: street.frame(vehicle=True), 25, until=lambda s: s["counts_today"]["parkir"] == 1)


def test_trotoar_tak_terlihat_berstatus_mencari_lalu_memantau_begitu_muncul(srv):
    app, c = srv
    app.sidewalk.roi = None
    ph = Phone(c)
    ph.register()
    street = Street()
    ph.stream(street.frame, 10, until=lambda s: s["status"] == "mencari_trotoar")
    assert ph.state["roi"] is None and "trotoar" in ph.state["message"].lower()
    app.sidewalk.roi = FakeSegmenter().roi                                    # kamera diarahkan ke trotoar
    ph.stream(street.frame, 15, until=lambda s: s["status"] == "memantau")


def test_zona_manual_menggantikan_otomatis_dan_bisa_kembali_ke_otomatis(srv):
    app, c = srv
    ph = Phone(c)
    ph.register()
    street = Street()
    ph.stream(street.frame, 15, until=lambda s: s["status"] == "memantau" and s["zone"] == "auto")
    assert c.req("POST", f"/api/cams/{ph.id}", {"roi": ROI})[0] == 200
    ph.stream(street.frame, 15, until=lambda s: s["status"] == "memantau" and s["zone"] == "manual")
    assert ph.state["roi"] == [list(p) for p in ROI]
    assert c.req("POST", f"/api/cams/{ph.id}", {"roi": None})[0] == 200
    ph.stream(street.frame, 15, until=lambda s: s["status"] == "memantau" and s["zone"] == "auto")


def test_model_trotoar_rusak_tidak_menjatuhkan_kamera_dan_meminta_zona_manual(srv):
    app, c = srv

    def rusak(frame, conf=0.25, imgsz=640):
        raise RuntimeError("bobot rusak")

    app.sidewalk.mask = rusak
    ph = Phone(c)
    ph.register()
    ph.stream(Street().frame, 10, until=lambda s: s["status"] == "perlu_area")
    assert "manual" in ph.state["message"]


def _durasi(c, ph):
    return c.req("GET", f"/api/cams/{ph.id}/events")[1]["events"][0].get("durasi_s")


def _siapkan(c, park_seconds=2):
    ph = Phone(c)
    ph.register()
    street = Street()
    assert c.req("POST", f"/api/cams/{ph.id}", {"roi": ROI, "settings": {"park_seconds": park_seconds}})[0] == 200
    ph.stream(street.frame, 20, until=lambda s: s["status"] == "memantau")
    return ph, street


def test_kendaraan_parkir_terdeteksi_langsung_lalu_durasinya_tercatat_saat_pergi(srv):
    app, c = srv
    ph, street = _siapkan(c)
    ph.stream(lambda: street.frame(vehicle=True), 25, until=lambda s: s["counts_today"]["parkir"] == 1)
    assert any(t["state"] in ("diam", "parkir") for t in ph.state["tracks"]), "jejak dikirim balik untuk digambar halaman"
    box = ph.state["tracks"][0]["box"]
    assert all(0 <= v <= 1 for v in box), "kotak dinormalisasi 0..1 agar halaman bisa menggambar di ukuran apa pun"

    ev = c.req("GET", f"/api/cams/{ph.id}/events")[1]["events"]
    assert [e["kind"] for e in ev] == ["parkir"] and "durasi_s" not in ev[0], "durasi baru diketahui saat kendaraan pergi"
    snap = c.req("GET", ev[0]["snapshot_url"], raw=True)
    assert snap[0].status == 200 and snap[1][:2] == b"\xff\xd8", "foto bukti tersedia"

    ph.stream(street.frame, 20, until=lambda s: _durasi(c, ph) is not None)
    dur = _durasi(c, ph)
    assert 1.5 <= dur <= 20, dur


def test_laporan_dan_csv_memuat_kejadian_dan_durasinya(srv):
    app, c = srv
    ph, street = _siapkan(c)
    ph.stream(lambda: street.frame(vehicle=True), 25, until=lambda s: s["counts_today"]["parkir"] == 1)
    ph.stream(street.frame, 20, until=lambda s: _durasi(c, ph) is not None)

    st, r = c.req("GET", "/api/report?periode=hari_ini")
    assert st == 200 and r["total"] == 1 and r["parkir"] == 1 and r["lama"]["semua"]["n"] == 1
    assert r["per_kamera"][0]["nama"] == "Ponsel uji" and r["terbaru"][0]["snapshot_url"]
    assert c.req("GET", f"/api/report?periode=7_hari&kamera={ph.id}")[1]["total"] == 1
    assert c.req("GET", "/api/report?periode=kemarin")[0] == 400
    assert c.req("GET", "/api/report?kamera=tidak-valid")[0] == 400
    assert c.req("GET", f"/api/report?kamera={'a' * 12}")[0] == 404

    st, body = c.req("GET", "/api/events.csv")
    text = body.decode("utf-8-sig")
    assert text.splitlines()[0] == "waktu,perangkat,jenis,alasan,nomor,durasi_detik"
    assert "Ponsel uji" in text and text.count("\n") == 2


def test_jeda_menghentikan_pemantauan_dan_lanjut_setelah_dilanjutkan(srv):
    app, c = srv
    ph, street = _siapkan(c)
    assert c.req("POST", f"/api/cams/{ph.id}", {"enabled": False})[0] == 200
    c.wait(lambda: c.req("GET", f"/api/cams/{ph.id}")[1]["status"] == "jeda", 5, "harus berstatus jeda")
    assert ph.push(street.frame())["status"] == "jeda"
    assert c.req("POST", f"/api/cams/{ph.id}", {"enabled": True})[0] == 200
    ph.stream(street.frame, 20, until=lambda s: s["status"] == "memantau" and s["enabled"])


def test_tangan_dan_benda_bukan_kendaraan_tidak_pernah_dicatat(srv):
    """Penyebab awal perubahan ke YOLO: pengurang latar menganggap tangan sebagai kendaraan. Di sini detektor hanya
    melihat 'kendaraan' berwarna; benda abu-abu besar di trotoar (tangan, orang) tidak menghasilkan kotak."""
    app, c = srv
    ph, street = _siapkan(c, park_seconds=1)

    def benda():
        img = street.frame()
        cv2.rectangle(img, (280, 250), (380, 340), (150, 160, 175), -1)      # 'tangan': besar, di trotoar, abu-abu
        return img

    ph.stream(benda, 8)
    assert ph.state["tracks"] == [] and ph.state["counts_today"] == {"parkir": 0, "naik_trotoar": 0}


def test_usulan_zona_dari_model_trotoar_dan_semua_keadaan_gagalnya(srv):
    app, c = srv
    ph = Phone(c)
    ph.register()
    url = f"/api/cams/{ph.id}/propose-zone"
    st, err = c.req("POST", url)
    assert st == 409 and "gambar" in err["error"], "belum ada gambar dari perangkat"
    ph.push(Street().frame())
    st, out = c.req("POST", url)
    assert st == 200 and out["roi"] == app.sidewalk.roi and 0 < out["coverage"] <= 1
    app.sidewalk.roi = None                                                   # trotoar tidak terlihat
    st, out = c.req("POST", url)
    assert st == 200 and out["roi"] is None and "manual" in out["message"]
    assert c.req("GET", url)[0] == 404, "hanya POST yang dikenal"
    assert c.req("POST", f"/api/cams/{'f' * 12}/propose-zone")[0] == 404
    app.sidewalk = app.cams.sidewalk = None
    app.cams.get(ph.id).sidewalk = None
    st, err = c.req("POST", url)
    assert st == 503 and "manual" in err["error"], "model trotoar tidak ada"


def test_status_model_memuat_galat_lalu_siap_tampil_di_kamera_dan_info(srv):
    app, c = srv
    det = app.detector
    det.state, det.message = "memuat", "Memuat model YOLO"
    ph = Phone(c)
    ph.register()
    street = Street()
    assert c.req("POST", f"/api/cams/{ph.id}", {"roi": ROI})[0] == 200
    ph.stream(street.frame, 10, until=lambda s: s["status"] == "memuat")
    assert ph.state["detector"]["state"] == "memuat"
    assert c.req("GET", "/api/info")[1]["detector"] == {"state": "memuat", "message": "Memuat model YOLO",
                                                         "weights": "tiruan.pt", "sidewalk_model": True}

    det.state, det.message = "galat", "Paket ultralytics belum terpasang. Jalankan: pip install ultralytics"
    ph.stream(street.frame, 10, until=lambda s: s["status"] == "model_galat")
    assert "pip install ultralytics" in ph.state["message"], "alasan galat sampai ke pengguna"
    assert ph.state["tracks"] == [] and ph.state["counts_today"] == {"parkir": 0, "naik_trotoar": 0}

    assert c.req("POST", "/api/detector/retry")[0] == 200 and det.retried == 1
    assert c.req("GET", "/api/detector/retry")[0] == 405
    ph.stream(street.frame, 10, until=lambda s: s["status"] == "memantau")


def test_pengaturan_tersimpan_dari_versi_lama_tidak_menjatuhkan_pemantauan(tmp_path):
    key = new_key()
    (tmp_path / "devices.json").write_text(json.dumps([{
        "id": "a" * 12, "device": key, "name": "Lama", "roi": ROI, "learn": "normal",
        "settings": {"diff_floor": 20, "min_area_frac": 0.002, "filter_pedestrians": True, "park_seconds": 7}}]),
        encoding="utf-8")
    m = CameraManager(tmp_path, detector=ColorDetector())
    m.start()
    try:
        cam = m.list()[0]
        t0 = time.time()
        while cam.status != "memantau" and time.time() < t0 + 10:
            cam.push(jpeg(Street().frame()))
            time.sleep(0.15)
        assert cam.status == "memantau", cam.message                       # kembali ke pengaturan bawaan
    finally:
        m.shutdown()


def test_menghapus_perangkat_membersihkan_data_dan_frame_berikutnya_404(srv):
    app, c = srv
    ph, street = _siapkan(c)
    folder = app.cams.get(ph.id).dir
    assert folder.exists()
    assert c.req("DELETE", f"/api/cams/{ph.id}")[1] == {"deleted": True}
    assert not folder.exists() and c.req("GET", "/api/cams")[1]["cams"] == []
    st, _ = c.req("POST", f"/api/cams/{ph.id}/frame", jpeg(street.frame()), {"Content-Type": "image/jpeg"})
    assert st == 404, "halaman memakai 404 ini untuk mendaftar ulang"
    assert Phone(c, key=ph.key).register()["id"] != ph.id


def test_berhenti_mengirim_lalu_kembali_melanjutkan_pemantauan(srv):
    app, c = srv
    ph, street = _siapkan(c)
    c.wait(lambda: c.req("GET", f"/api/cams/{ph.id}")[1]["status"] == "menunggu", 8, "tanpa frame, kamera menunggu perangkat")
    ph.stream(street.frame, 6, until=lambda s: s["status"] == "memantau")


def test_dua_perangkat_dipantau_terpisah_dan_laporan_menggabungkannya(srv):
    app, c = srv
    a, street = _siapkan(c)
    b = Phone(c, name="Laptop uji")
    b.register()
    assert a.id != b.id
    cam_a = app.cams.get(a.id)
    cam_a.events.append({"kind": "parkir", "label": "P", "reason": "uji", "track_id": 1}, None)
    cam_b = app.cams.get(b.id)
    cam_b.events.append({"kind": "naik_trotoar", "label": "N", "reason": "uji", "track_id": 1}, None)
    r = c.req("GET", "/api/report?periode=hari_ini")[1]
    assert r["total"] == 2 and {x["nama"] for x in r["per_kamera"]} == {"Ponsel uji", "Laptop uji"}
    assert c.req("GET", f"/api/report?periode=hari_ini&kamera={b.id}")[1]["naik_trotoar"] == 1
    feed = c.req("GET", "/api/events?limit=10")[1]["events"]
    assert {e["camera"]["name"] for e in feed} == {"Ponsel uji", "Laptop uji"}
    assert c.req("GET", "/api/events?kind=salah")[0] == 400


def test_nama_perangkat_berawalan_rumus_dinetralkan_di_csv(srv):
    app, c = srv
    ph = Phone(c, name="=HYPERLINK(\"http://x\")")
    ph.register()
    app.cams.get(ph.id).events.append({"kind": "parkir", "label": "P", "reason": "uji", "track_id": 1}, None)
    text = c.req("GET", "/api/events.csv")[1].decode("utf-8-sig")
    assert "'=HYPERLINK" in text and ",=HYPERLINK" not in text


def test_api_tertutup_tanpa_kunci_pada_mode_lan(tmp_path):
    server, app = make_server("127.0.0.1", 0, tmp_path / "data", lan=True, token="kunci-uji", detector=ColorDetector())
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        anon = Client(app.port)
        for method, path in (("GET", "/api/report"), ("GET", "/api/cams"), ("GET", "/api/events.csv"), ("POST", "/api/device")):
            assert anon.req(method, path, {"key": new_key()} if method == "POST" else None)[0] == 403, path
        authed = Client(app.port, cookie="ss_key=kunci-uji")
        assert authed.req("GET", "/api/report")[1]["total"] == 0
        assert authed.req("POST", "/api/device", {"key": new_key(), "name": "HP"})[0] == 201
    finally:
        app.close()
        server.shutdown()
        server.server_close()


def test_semua_perangkat_dihentikan_bersih_saat_server_ditutup(tmp_path):
    server, app = make_server("127.0.0.1", 0, tmp_path / "data", detector=ColorDetector())
    threading.Thread(target=server.serve_forever, daemon=True).start()
    c = Client(app.port)
    phones = [Phone(c, name=f"HP{i}") for i in range(3)]
    for p in phones:
        p.register()
    threads = [cam._thread for cam in app.cams.list()]
    app.close()
    server.shutdown()
    server.server_close()
    assert all(not t.is_alive() for t in threads), "utas kamera harus berhenti saat aplikasi ditutup"


def test_id_dan_kunci_tidak_menerima_baris_baru_di_ujung():
    from sidewalk_sentinel.util import valid_id
    assert valid_id("a" * 12) and not valid_id("a" * 12 + "\n") and not valid_id("")


def test_api_hapus_kejadian_membuang_dari_laporan_umpan_csv_dan_foto(srv):
    app, c = srv
    ph, _ = _siapkan(c)
    store = app.cams.get(ph.id).events
    a = store.append({"kind": "parkir", "label": "P", "reason": "uji", "track_id": 1}, b"\xff\xd8a")
    b = store.append({"kind": "naik_trotoar", "label": "N", "reason": "uji", "track_id": 2}, b"\xff\xd8b")
    base = f"/api/cams/{ph.id}/events"
    assert c.req("GET", f"{base}/{a['no']}.jpg", raw=True)[0].status == 200

    st, body = c.req("DELETE", f"{base}/{a['no']}")
    assert (st, body) == (200, {"deleted": True, "no": a["no"]})
    assert c.req("GET", f"{base}/{a['no']}.jpg", raw=True)[0].status == 404, "foto buktinya ikut hilang"
    assert c.req("GET", f"{base}/{b['no']}.jpg", raw=True)[0].status == 200, "kejadian lain tidak tersentuh"
    r = c.req("GET", "/api/report?periode=hari_ini")[1]
    assert (r["total"], r["parkir"], r["naik_trotoar"]) == (1, 0, 1) and [x["no"] for x in r["terbaru"]] == [b["no"]]
    assert [e["no"] for e in c.req("GET", "/api/events?limit=10")[1]["events"]] == [b["no"]]
    assert [e["no"] for e in c.req("GET", f"{base}?limit=10")[1]["events"]] == [b["no"]]
    assert c.req("GET", f"/api/cams/{ph.id}")[1]["counts_today"] == {"parkir": 0, "naik_trotoar": 1}
    csv_text = c.req("GET", "/api/events.csv")[1].decode("utf-8-sig")
    assert f",{a['no']}," not in csv_text and f",{b['no']}," in csv_text


@pytest.mark.parametrize("tail", ["999", "0", "abc", "-1", "1.jpg.x", "1234567890", "1/2"])
def test_api_hapus_kejadian_yang_tidak_ada_atau_tidak_valid_dijawab_404(srv, tail):
    app, c = srv
    ph, _ = _siapkan(c)
    app.cams.get(ph.id).events.append({"kind": "parkir", "label": "P", "reason": "uji", "track_id": 1}, None)
    assert c.req("DELETE", f"/api/cams/{ph.id}/events/{tail}")[0] == 404
    assert c.req("GET", "/api/report?periode=hari_ini")[1]["total"] == 1, "tidak ada yang terhapus"


def test_api_hapus_kejadian_perangkat_lain_atau_tak_dikenal_ditolak(srv):
    app, c = srv
    ph, _ = _siapkan(c)
    other = Phone(c, name="Laptop uji")
    other.register()
    app.cams.get(ph.id).events.append({"kind": "parkir", "label": "P", "reason": "uji", "track_id": 1}, None)
    assert c.req("DELETE", f"/api/cams/{other.id}/events/1")[0] == 404, "nomor 1 milik perangkat lain"
    assert c.req("DELETE", "/api/cams/tidakada/events/1")[0] == 404
    assert c.req("GET", "/api/report?periode=hari_ini")[1]["total"] == 1
    assert c.req("POST", f"/api/cams/{ph.id}/events/1")[0] == 404, "hanya DELETE dan GET yang dikenal"


# ======================================================================== tutup kamera (privasi)
@pytest.mark.parametrize("nilai", ["false", "true", 1, 0, None, "", [], {}])
def test_closed_harus_benar_benar_boolean(nilai):
    with pytest.raises(ValueError):
        apply_changes(_spec(), {"closed": nilai})


def test_closed_diterapkan_dan_nilai_aneh_di_berkas_dibaca_sebagai_tertutup():
    assert apply_changes(_spec(), {"closed": True}).closed is True
    assert apply_changes(_spec(closed=True), {"closed": False}).closed is False
    assert apply_changes(_spec(closed=True), {"name": "Baru"}).closed is True, "yang tidak disebut tidak berubah"
    item = {"id": "a" * 12, "device": "b" * 24, "name": "X"}
    assert CameraSpec.from_dict(item).closed is False, "berkas lama tanpa kolom ini: terbuka seperti biasa"
    assert CameraSpec.from_dict({**item, "closed": "salah-ketik"}).closed is True, "ragu berarti tertutup"


def test_tutup_menolak_frame_menghapus_gambar_di_memori_dan_buka_melanjutkan(srv):
    app, c = srv
    ph, street = _siapkan(c)
    cam = app.cams.get(ph.id)
    assert cam.channel.latest() is not None, "syarat awal: ada gambar terakhir di memori"

    st, info = c.req("POST", f"/api/cams/{ph.id}", {"closed": True})
    assert st == 200 and info["closed"] is True
    c.wait(lambda: c.req("GET", f"/api/cams/{ph.id}")[1]["status"] == "ditutup", 5, "status harus ditutup")

    st, body = c.req("POST", f"/api/cams/{ph.id}/frame", jpeg(street.frame()), {"Content-Type": "image/jpeg"})
    assert st == 409 and body == {"error": "kamera ditutup"}, "frame ditolak, bukan diterima lalu diabaikan"
    st, body = c.req("POST", f"/api/cams/{ph.id}/frame", b"bukan jpeg sama sekali", {"Content-Type": "image/jpeg"})
    assert st == 409 and body == {"error": "kamera ditutup"}, "ditolak sebelum isinya dibaca: isi rusak pun dijawab tertutup, bukan 400"
    assert cam.channel.latest() is None, "gambar terakhir harus hilang dari memori server"
    now = c.req("GET", f"/api/cams/{ph.id}")[1]
    assert now["fps"] == 0 and now["size"] is None and now["uptime_s"] is None
    assert cam.live_state()["tracks"] == [] and cam.live_state()["closed"] is True
    assert c.req("POST", f"/api/cams/{ph.id}/propose-zone")[0] == 409, "tanpa gambar tidak ada usulan zona"

    assert c.req("POST", f"/api/cams/{ph.id}", {"closed": False})[1]["closed"] is False
    ph.stream(street.frame, 20, until=lambda s: s["status"] == "memantau" and not s["closed"])


def test_tutup_tidak_mengubah_jeda_dan_membuka_kembali_ke_keadaan_semula(srv):
    app, c = srv
    ph, street = _siapkan(c)
    assert c.req("POST", f"/api/cams/{ph.id}", {"enabled": False})[0] == 200
    c.wait(lambda: c.req("GET", f"/api/cams/{ph.id}")[1]["status"] == "jeda", 5)
    c.req("POST", f"/api/cams/{ph.id}", {"closed": True})
    c.wait(lambda: c.req("GET", f"/api/cams/{ph.id}")[1]["status"] == "ditutup", 5, "tertutup menang atas jeda")
    c.req("POST", f"/api/cams/{ph.id}", {"closed": False})
    c.wait(lambda: c.req("GET", f"/api/cams/{ph.id}")[1]["status"] == "jeda", 5, "dibuka: kembali ke jeda, bukan memantau")
    assert c.req("GET", f"/api/cams/{ph.id}")[1]["enabled"] is False


def test_frame_yang_terlambat_tiba_setelah_tutup_ikut_terhapus(srv):
    app, c = srv
    ph, street = _siapkan(c)
    cam = app.cams.get(ph.id)
    c.req("POST", f"/api/cams/{ph.id}", {"closed": True})
    c.wait(lambda: c.req("GET", f"/api/cams/{ph.id}")[1]["status"] == "ditutup", 5)
    cam.channel.put(street.frame())                          # menyusup lewat jalur yang tidak melewati push()
    c.wait(lambda: cam.channel.latest() is None, 3, "pekerja harus membuang gambar yang tersisa")


def test_tutup_bertahan_setelah_server_dimulai_ulang(tmp_path):
    m = CameraManager(tmp_path, detector=ColorDetector())
    m.start()
    cam, _ = m.register(new_key(), "Ponsel")
    m.update(cam.spec.id, {"closed": True})
    m.shutdown()
    m2 = CameraManager(tmp_path, detector=ColorDetector())
    m2.start()
    try:
        (again,) = m2.list()
        assert again.spec.closed is True, "tertutup harus tetap tertutup sampai pemilik membukanya"
        deadline = time.time() + 5
        while again.status != "ditutup" and time.time() < deadline:
            time.sleep(0.05)
        assert again.status == "ditutup"
    finally:
        m2.shutdown()


def test_frame_yang_berpapasan_dengan_penutupan_tidak_tertinggal_di_memori(tmp_path):
    """Penutupan masuk di antara 'frame diterima' dan 'frame disimpan'. Pekerja tidak dijalankan di sini, jadi hanya
    pemeriksaan sesudah penyimpanan di push() yang bisa menghapusnya (tanpa menunggu putaran pekerja berikutnya)."""
    from dataclasses import replace

    from sidewalk_sentinel.cameras import Camera
    cam = Camera(_spec(), tmp_path, ColorDetector())
    asli = cam.channel.put

    def put_lalu_ditutup(frame):
        asli(frame)
        cam.spec = replace(cam.spec, closed=True)           # pemilik menekan Tutup tepat sesudah frame disimpan

    cam.channel.put = put_lalu_ditutup
    cam.push(jpeg(Street().frame()))
    assert cam.channel.latest() is None, "frame yang tersimpan sesudah penutupan harus langsung dihapus"
