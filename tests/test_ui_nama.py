"""Nama dan keterangan perangkat yang terbaca otomatis dari peramban, dan IP-nya di pusat.

Batas yang dijaga tes ini: Safari tidak membuka model iPhone, jadi yang tampil adalah daftar KEMUNGKINAN dari ukuran layar
(iPhone 12 dan 12 Pro sama-sama 390x844), bukan satu nama yang dikarang. Nama yang diketik pemilik tidak pernah ditimpa."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")
sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import Phone, Street  # noqa: E402
from test_ui_pantau import SCENE, api, browser, cams, server  # noqa: E402,F401  (fixture dipakai lewat nama)

IPHONE_SAFARI = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
                 "Version/17.4 Mobile/15E148 Safari/604.1")
IPHONE_CHROME = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
                 "CriOS/123.0.6312.52 Mobile/15E148 Safari/604.1")
ANDROID_REDUCED = ("Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/123.0.0.0 Mobile Safari/537.36")
ANDROID_OLD = ("Mozilla/5.0 (Linux; Android 13; SM-A546E Build/TP1A.220624.014) AppleWebKit/537.36 (KHTML, like Gecko) "
               "Chrome/110.0.0.0 Mobile Safari/537.36")
ANDROID_SAMSUNG_BROWSER = ("Mozilla/5.0 (Linux; Android 13; SM-A546E) AppleWebKit/537.36 (KHTML, like Gecko) "
                           "SamsungBrowser/24.0 Chrome/117.0.0.0 Mobile Safari/537.36")
MAC_SAFARI = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
              "Version/17.4 Safari/605.1.15")
WINDOWS_CHROME = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/123.0.0.0 Safari/537.36")
WINDOWS_EDGE = WINDOWS_CHROME + " Edg/123.0.0.0"
LINUX_FIREFOX = "Mozilla/5.0 (X11; Linux x86_64; rv:124.0) Gecko/20100101 Firefox/124.0"
CHROMEBOOK = ("Mozilla/5.0 (X11; CrOS x86_64 14541.0.0) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/123.0.0.0 Safari/537.36")


def env(ua, w=0, h=0, dpr=1, touch=0, model=""):
    return {"ua": ua, "w": w, "h": h, "dpr": dpr, "touch": touch, "model": model}


IPHONE_12_PRO = "Kemungkinan iPhone 12 / 12 Pro / 13 / 13 Pro / 14 / 16e"

CASES = [
    # (lingkungan, nama, keterangan)
    (env(IPHONE_SAFARI, 390, 844, 3, 5), "iPhone", f"{IPHONE_12_PRO} · Safari · layar 390×844"),
    (env(IPHONE_SAFARI, 844, 390, 3, 5), "iPhone", f"{IPHONE_12_PRO} · Safari · layar 390×844"),          # mendatar sama saja
    (env(IPHONE_SAFARI, 390, 844, 2.99, 5), "iPhone", f"{IPHONE_12_PRO} · Safari · layar 390×844"),
    (env(IPHONE_CHROME, 390, 844, 3, 5), "iPhone", f"{IPHONE_12_PRO} · Chrome · layar 390×844"),
    (env(IPHONE_SAFARI, 393, 852, 3, 5), "iPhone", "Kemungkinan iPhone 14 Pro / 15 / 15 Pro / 16 / 17 · Safari · layar 393×852"),
    (env(IPHONE_SAFARI, 428, 926, 3, 5), "iPhone", "Kemungkinan iPhone 12 Pro Max / 13 Pro Max / 14 Plus · Safari · layar 428×926"),
    (env(IPHONE_SAFARI, 375, 667, 2, 5), "iPhone", "Kemungkinan iPhone 6 / 6s / 7 / 8 / SE (2020) / SE (2022) · Safari · layar 375×667"),
    (env(IPHONE_SAFARI, 500, 900, 3, 5), "iPhone", "Safari · layar 500×900"),                           # ukuran tak dikenal: tanpa tebakan
    (env(IPHONE_SAFARI, 390, 844, 2, 5), "iPhone", "Safari · layar 390×844"),                            # dpr tak cocok: tanpa tebakan
    (env(IPHONE_SAFARI), "iPhone", "Safari"),                                                            # layar tak terbaca
    (env(MAC_SAFARI, 820, 1180, 2, 5), "iPad", "Safari · layar 820×1180"),                               # iPadOS mengaku Mac
    (env(MAC_SAFARI, 1440, 900, 2, 0), "Mac", "Safari · layar 1440×900"),
    (env(ANDROID_REDUCED, 360, 800, 3, 5, model="SM-A546E"), "Samsung SM-A546E", "Chrome · layar 360×800"),
    (env(ANDROID_REDUCED, 360, 800, 3, 5, model="Pixel 7"), "Google Pixel 7", "Chrome · layar 360×800"),
    (env(ANDROID_REDUCED, 360, 800, 3, 5, model="CPH2487"), "OPPO CPH2487", "Chrome · layar 360×800"),
    (env(ANDROID_REDUCED, 360, 800, 3, 5, model="RMX3511"), "realme RMX3511", "Chrome · layar 360×800"),
    (env(ANDROID_REDUCED, 360, 800, 3, 5, model="Redmi Note 11"), "Redmi Note 11", "Chrome · layar 360×800"),
    (env(ANDROID_REDUCED, 360, 800, 3, 5, model="M2101K6G"), "Android M2101K6G", "Chrome · layar 360×800"),
    (env(ANDROID_REDUCED, 800, 360, 3, 5, model="SM-A546E"), "Samsung SM-A546E", "Chrome · layar 360×800"),   # Android menukar lebar dan tinggi
    (env(ANDROID_OLD, 360, 800, 3, 5), "Samsung SM-A546E", "Chrome · layar 360×800"),                     # UA lama memuat modelnya
    (env(ANDROID_SAMSUNG_BROWSER, 360, 800, 3, 5), "Samsung SM-A546E", "Samsung Internet · layar 360×800"),
    (env(ANDROID_REDUCED, 360, 800, 3, 5), "Ponsel Android", "Chrome · layar 360×800"),                   # UA terbaru: hanya "K"
    (env(ANDROID_REDUCED.replace(" Mobile", ""), 800, 1280, 2, 5), "Tablet Android", "Chrome · layar 800×1280"),
    (env(WINDOWS_CHROME, 1920, 1080, 1), "Laptop Windows", "Chrome · layar 1920×1080"),
    (env(WINDOWS_EDGE, 1920, 1080, 1), "Laptop Windows", "Edge · layar 1920×1080"),
    (env(LINUX_FIREFOX, 1366, 768, 1), "Laptop Linux", "Firefox · layar 1366×768"),
    (env(CHROMEBOOK, 1366, 768, 1), "Chromebook", "Chrome · layar 1366×768"),
    (env("", 0, 0, 1), "Perangkat", ""),
]


def describe(page, envs):
    return page.evaluate("async (envs) => { const m = await import('/model.js'); return envs.map((e) => m.describeDevice(e)); }", envs)


@pytest.fixture()
def blank(browser, server):
    ctx = browser.new_context()
    pg = ctx.new_page()
    pg.base = server[1]
    pg.js_errors = []
    pg.on("pageerror", lambda e: pg.js_errors.append(str(e)))
    pg.goto(pg.base + "icon.svg")                          # halaman apa saja dari server ini agar import('/model.js') jalan
    yield pg
    ctx.close()
    assert not pg.js_errors, pg.js_errors


def test_nama_dan_keterangan_dari_berbagai_peramban(blank):
    got = describe(blank, [c[0] for c in CASES])
    for (e, name, detail), g in zip(CASES, got):
        assert (g["name"], g["detail"]) == (name, detail), e["ua"][:60]
        assert len(g["name"]) <= 40 and len(g["detail"]) <= 120, "batas yang diterima server"


def test_model_iphone_tidak_dikarang_dan_nama_aman_dikirim_ke_server(blank):
    iphone = describe(blank, [env(IPHONE_SAFARI, 390, 844, 3, 5)])[0]
    assert iphone["name"] == "iPhone", "Safari tidak memberi tahu model: namanya tidak boleh mengaku 12 Pro"
    assert " / 12 Pro / " in iphone["detail"] and iphone["detail"].startswith("Kemungkinan "), "kemungkinan, bukan kepastian"
    hostile = ["<img src=x onerror=alert(1)>", "x" * 500, "SM-A546E\n\x00‮<b>", "😀😀😀"]
    for g in describe(blank, [env(ANDROID_REDUCED, 360, 800, 3, 5, model=m) for m in hostile]):
        assert 1 <= len(g["name"]) <= 40, "lebih dari 40 karakter ditolak server dan jadi 'Perangkat'"
        assert not any(c in g["name"] for c in "<>=\n\x00‮"), g["name"]
        assert len(g["detail"]) <= 120


# ===================================================================== peramban sungguhan
def iphone_context(browser, ua=IPHONE_SAFARI, size=(390, 844), dpr=3):
    ctx = browser.new_context(user_agent=ua, viewport={"width": size[0], "height": size[1]},
                              screen={"width": size[0], "height": size[1]}, device_scale_factor=dpr, is_mobile=True, has_touch=True)
    ctx.add_init_script(SCENE)
    return ctx


def open_app(ctx, base, errors):
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(base)
    pg.wait_for_selector("#vf video", timeout=15000)
    return pg


def test_iphone_terdaftar_dengan_nama_iphone_dan_kemungkinan_modelnya_lalu_nama_buatan_pemilik_bertahan(browser, server, api):
    errors: list[str] = []
    ctx = iphone_context(browser)
    try:
        pg = open_app(ctx, server[1], errors)
        api.wait(lambda: cams(api), 15, "perangkat belum terdaftar")
        (cam,) = cams(api)
        assert cam["name"] == "iPhone" and cam["detail"] == f"{IPHONE_12_PRO} · Safari · layar 390×844", cam
        assert cam["ip"] == "127.0.0.1" and cam["ip_history"] == []

        pg.goto(server[1] + "#/setelan")
        pg.wait_for_selector("#sDetail:not([hidden])", timeout=10000)
        hint = pg.inner_text("#sDetail")
        assert hint.startswith("Terdeteksi: Kemungkinan iPhone 12 / 12 Pro") and "Safari tidak memberi tahu model iPhone" in hint, hint
        pg.fill("#sName", "iPhone 12 Pro")
        pg.click("#sNameSave")
        api.wait(lambda: cams(api)[0]["name"] == "iPhone 12 Pro", 10, "nama baru belum tersimpan")

        pg.reload()                                         # mendaftar ulang dengan tebakan "iPhone": jangan menimpa
        pg.wait_for_selector("#vf video, #sDetail", timeout=15000)
        pg.wait_for_timeout(1500)
        (cam,) = cams(api)
        assert cam["name"] == "iPhone 12 Pro" and cam["detail"].startswith("Kemungkinan iPhone 12 / 12 Pro"), cam
    finally:
        ctx.close()
    assert not errors, errors


def test_peramban_lain_di_hp_yang_sama_terlihat_sebagai_perangkat_kedua_dengan_keterangan_berbeda(browser, server, api):
    errors: list[str] = []
    safari, chrome = iphone_context(browser), iphone_context(browser, IPHONE_CHROME)
    try:
        open_app(safari, server[1], errors)
        api.wait(lambda: len(cams(api)) == 1, 15, "Safari belum terdaftar")
        open_app(chrome, server[1], errors)
        api.wait(lambda: len(cams(api)) == 2, 15, "Chrome belum terdaftar")
        by_name = {c["name"]: c["detail"] for c in cams(api)}
        assert set(by_name) == {"iPhone", "iPhone 2"}, by_name
        assert sorted(d.split(" · ")[1] for d in by_name.values()) == ["Chrome", "Safari"], "pusat bisa membedakan keduanya"
    finally:
        safari.close(), chrome.close()
    assert not errors, errors


ANDROID_HINTS = """
Object.defineProperty(navigator, 'userAgentData', { configurable: true, value: {
  brands: [{ brand: 'Chromium', version: '123' }], mobile: true, platform: 'Android',
  getHighEntropyValues: (keys) => %s } });
"""


@pytest.mark.parametrize("impl,name,detail", [
    ("Promise.resolve({ model: 'SM-A546E' })", "Samsung SM-A546E", "Chrome · layar 360×800"),
    ("Promise.reject(new Error('ditolak'))", "Ponsel Android", "Chrome · layar 360×800"),
    ("new Promise(() => {})", "Ponsel Android", "Chrome · layar 360×800"),                 # tak pernah dijawab: tunggu terbatas lalu lanjut
])
def test_model_android_dari_client_hints_dan_pendaftaran_tidak_macet_bila_hints_gagal(browser, server, api, impl, name, detail):
    errors: list[str] = []
    ctx = iphone_context(browser, ANDROID_REDUCED, (360, 800))
    ctx.add_init_script(ANDROID_HINTS % impl)
    try:
        open_app(ctx, server[1], errors)
        api.wait(lambda: cams(api), 15, "perangkat belum terdaftar")
        (cam,) = cams(api)
        assert (cam["name"], cam["detail"]) == (name, detail), cam
    finally:
        ctx.close()
    assert not errors, errors


# ===================================================================== tampilan di pusat
def test_setelan_pusat_menampilkan_nama_ip_keterangan_dan_riwayat_ip_perangkat_lain_sebagai_teks(browser, server, api):
    app = server[0]
    ayu = Phone(api, name="Gerbang depan")
    ayu.register()
    cam = app.cams.get(ayu.id)
    for ip in ("203.0.113.7", "203.0.113.9"):
        app.cams.note_ip(cam, ip)
    app.cams.note_detail(cam, "<img src=x onerror=window.__xss=1> Kemungkinan iPhone 12 · Safari · layar 390×844")
    errors: list[str] = []
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    ctx.add_init_script(SCENE)
    try:
        pg = ctx.new_page()
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(server[1] + "#/setelan")
        pg.wait_for_selector("#devs li", timeout=15000)
        li = pg.locator("#devs li", has_text="Gerbang depan")
        text = li.inner_text()
        assert "IP 203.0.113.9" in text and "IP sebelumnya: 203.0.113.7" in text, text
        assert "Kemungkinan iPhone 12 · Safari · layar 390×844" in text and "<img" in text, "keterangan tampil sebagai teks"
        assert li.locator("img").count() == 0 and pg.evaluate("window.__xss") is None
        assert "203.0.113.7:" in li.locator("[data-ips]").get_attribute("title")
        assert "Tidak mengirim" in text
    finally:
        ctx.close()
    assert not errors, errors


def test_halaman_hp_menyebut_nama_dan_ip_perangkat_yang_tersambung(browser, server, api):
    app = server[0]
    app.set_connect(mode="tunnel", state="siap", url="https://contoh.trycloudflare.com/?k=ABC", message="")
    phone = Phone(api, name="iPhone")
    phone.register()
    phone.push(Street().frame(0))
    app.cams.note_ip(app.cams.get(phone.id), "203.0.113.7")                # setelah kiriman gambar, yang mencatat IP lokal
    errors: list[str] = []
    ctx = browser.new_context()
    try:
        pg = ctx.new_page()
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(server[1] + "hp")
        pg.wait_for_function("document.body.innerText.includes('HP tersambung')", timeout=15000)
        assert "HP tersambung: iPhone · IP 203.0.113.7." in pg.inner_text("body"), pg.inner_text("body")
    finally:
        ctx.close()
        app.set_connect(state="off", url=None, svg=None, message="")
    assert not errors, errors


def test_keterangan_di_layar_perangkat_sendiri_tampil_sebagai_teks_walau_server_menerima_html(browser, server, api):
    hostile = "<img src=x onerror=window.__xss=1> Kemungkinan iPhone 12 / 12 Pro"
    errors: list[str] = []
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    ctx.add_init_script(SCENE)
    ctx.route("**/api/device", lambda route: route.continue_(
        post_data=json.dumps({**json.loads(route.request.post_data), "detail": hostile})))
    try:
        pg = ctx.new_page()
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(server[1] + "#/setelan")
        pg.wait_for_selector("#sDetail:not([hidden])", timeout=15000)
        assert pg.inner_text("#sDetail").startswith("Terdeteksi: <img src=x onerror=window.__xss=1>")
        assert pg.locator("#sDetail img").count() == 0 and pg.evaluate("window.__xss") is None
    finally:
        ctx.close()
    assert not errors, errors
