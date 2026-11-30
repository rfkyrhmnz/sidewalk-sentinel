"""Uji alat latih (latih/ukur.py, bagi.py, latih_otomatis.py) dengan detektor dan pelatih tiruan.

Yang diuji: logika pencocokan dan pengukuran, pembagian menurut lokasi, penulisan label, urutan langkah dan argumen yang
diteruskan ke pelatih. Mutu YOLO sungguhan dan perilaku ultralytics yang sebenarnya tidak diuji di sini."""
import csv
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
KELAS = ROOT / "latih" / "kelas_coco.txt"
sys.path.insert(0, str(ROOT / "latih"))
import ukur  # noqa: E402


def kotak(cx, cy, w, h):
    return (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)


def test_iou():
    a = (0.0, 0.0, 0.5, 0.5)
    assert ukur.iou(a, a) == 1.0
    assert ukur.iou(a, (0.6, 0.6, 0.9, 0.9)) == 0.0
    assert abs(ukur.iou((0, 0, 1, 1), (0.5, 0, 1.5, 1)) - 1 / 3) < 1e-9
    assert ukur.iou((0, 0, 0, 0), (0, 0, 0, 0)) == 0.0                   # kotak kosong tidak membagi nol


def test_batas_pita():
    assert ukur.nama_pita(15.99) == "0-16"
    assert ukur.nama_pita(16) == "16-32"
    assert ukur.nama_pita(31.99) == "16-32"
    assert ukur.nama_pita(32) == "32-64"
    assert ukur.nama_pita(127.99) == "64-128"
    assert ukur.nama_pita(128) == ">=128"
    assert ukur.urutan_pita() == ["0-16", "16-32", "32-64", "64-128", ">=128"]


def test_baca_label(tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("3 0.5 0.5 0.2 0.4\n\n0 0.1 0.2 0.1 0.1 0.87\nrusak baris\n9 0.5 0.5 0.1 0.1\n2 0.5\n", encoding="utf-8")
    kot, rusak = ukur.baca_label(f)
    assert [c for c, _ in kot] == [3, 0]                                 # kelas 9 (di luar daftar) diabaikan; kolom keyakinan dilewati
    assert rusak == 2                                                    # "rusak baris" dan "2 0.5"
    assert kot[0][1] == (0.4, 0.3, 0.6, 0.7)
    assert ukur.baca_label(tmp_path / "tidak_ada.txt") == ([], 0)


def test_cocokkan_ambang_dan_duplikat():
    gt = [(0.0, 0.0, 1.0, 1.0)]
    ketemu, palsu = ukur.cocokkan(gt, [(0.9, (0.0, 0.0, 1.0, 0.5))])     # IoU tepat 0,5 -> cocok
    assert ketemu == [True] and palsu == 0
    ketemu, palsu = ukur.cocokkan(gt, [(0.9, (0.0, 0.0, 1.0, 0.49))])    # di bawah 0,5 -> tidak
    assert ketemu == [False] and palsu == 1
    ketemu, palsu = ukur.cocokkan(gt, [(0.9, gt[0]), (0.8, gt[0])])      # dua prediksi untuk satu kotak: satu benar, satu palsu
    assert ketemu == [True] and palsu == 1


def test_cocokkan_pilih_iou_terbaik_dan_urutan_keyakinan():
    g1, g2 = (0.0, 0.0, 0.4, 0.4), (0.3, 0.0, 0.7, 0.4)
    # prediksi yang jelas milik g2 tidak boleh "mencuri" g1
    ketemu, palsu = ukur.cocokkan([g1, g2], [(0.9, g2), (0.5, g1)])
    assert ketemu == [True, True] and palsu == 0
    # keyakinan tinggi dulu: yang lebih yakin mendapat pasangan, sisanya palsu
    ketemu, palsu = ukur.cocokkan([g1], [(0.2, g1), (0.9, (0.0, 0.0, 0.4, 0.45))])
    assert ketemu == [True] and palsu == 1


def test_ukur_gambar_skala_imgsz():
    # tinggi ternormalisasi 0,04 pada gambar 640x1138: masukan 640 -> 0,04*1138*(640/1138)=25,6 px; masukan 1280 -> 51,2 px
    gt = [(3, kotak(0.5, 0.5, 0.05, 0.04))]
    pred = [(3, 0.9, kotak(0.5, 0.5, 0.05, 0.04))]
    r640 = ukur.ukur_gambar(640, 1138, gt, pred, 640)
    r1280 = ukur.ukur_gambar(640, 1138, gt, pred, 1280)
    assert r640["kendaraan"]["gt"] == [("16-32", True)]
    assert r1280["kendaraan"]["gt"] == [("32-64", True)]
    assert r640["orang"]["gt"] == [] and r640["orang"]["palsu"] == 0


def test_kelompok_dipisah():
    # sepeda motor tidak boleh dianggap cocok dengan prediksi 'person' pada kotak yang sama
    gt = [(3, kotak(0.5, 0.5, 0.2, 0.2))]
    pred = [(0, 0.9, kotak(0.5, 0.5, 0.2, 0.2))]
    r = ukur.ukur_gambar(640, 640, gt, pred, 640)
    assert r["kendaraan"]["gt"][0][1] is False
    assert r["orang"]["palsu"] == 1 and r["kendaraan"]["pred"] == 0


def _data(tmp_path):
    """Dua gambar 640x1138: satu lokasi A malam, satu lokasi B siang. Detektor tiruan hanya melihat kotak >= 32 px di masukan model.
    Tinggi di masukan 640: 0,12 -> 76,8 px; 0,06 -> 38,4 px; 0,03 -> 19,2 px; 0,02 -> 12,8 px (di masukan 1280 semuanya dua kali lipat)."""
    gt = {
        "a.jpg": [(3, kotak(0.3, 0.6, 0.20, 0.12)), (3, kotak(0.7, 0.3, 0.03, 0.03)), (3, kotak(0.5, 0.1, 0.02, 0.02))],
        "b.jpg": [(2, kotak(0.5, 0.5, 0.30, 0.06)), (0, kotak(0.2, 0.2, 0.05, 0.06))],
    }
    manifest = {"a.jpg": {"lokasi": "A", "kondisi": "malam"}, "b.jpg": {"lokasi": "B", "kondisi": "siang"}}
    return gt, manifest


def tiruan(gt_per_citra, tambah_palsu=False):
    def predict(citra, imgsz, conf):
        skala = imgsz / 1138
        out = [(c, 0.9, b) for c, b in gt_per_citra[citra] if (b[3] - b[1]) * 1138 * skala >= 32]
        if tambah_palsu and citra == "a.jpg":
            out.append((3, 0.5, (0.0, 0.0, 0.05, 0.05)))
        return out
    return predict


def test_jalankan_per_pita_lokasi_kondisi():
    gt, manifest = _data(None)
    daftar = [(n, 640, 1138, g, n) for n, g in gt.items()]
    h = ukur.jalankan(daftar, tiruan(gt, tambah_palsu=True), 640, 0.3, manifest)
    t = h["total"]
    assert t[("kendaraan", "semua")]["semua"] == [2, 4]                  # hanya kotak 76,8 px dan 38,4 px yang terlihat
    assert t[("kendaraan", "pita")]["0-16"] == [0, 1]
    assert t[("kendaraan", "pita")]["16-32"] == [0, 1]
    assert t[("kendaraan", "pita")]["32-64"] == [1, 1]
    assert t[("kendaraan", "pita")]["64-128"] == [1, 1]
    assert t[("kendaraan", "lokasi")]["A"] == [1, 3] and t[("kendaraan", "lokasi")]["B"] == [1, 1]
    assert t[("kendaraan", "kondisi")]["malam"] == [1, 3] and t[("kendaraan", "kondisi")]["siang"] == [1, 1]
    assert t[("orang", "semua")]["semua"] == [1, 1]                      # orang 38,4 px -> terlihat
    assert h["palsu"]["kendaraan"] == 1 and h["pred"]["kendaraan"] == 3
    assert h["palsu"]["orang"] == 0
    # imgsz 1280 melipatduakan semua tinggi: kotak 0,03 (19,2 -> 38,4 px) kini terlihat, kotak 0,02 (25,6 px) masih tidak
    h2 = ukur.jalankan(daftar, tiruan(gt), 1280, 0.3, manifest)
    assert h2["total"][("kendaraan", "semua")]["semua"] == [3, 4]
    assert h2["total"][("kendaraan", "pita")]["32-64"] == [1, 1]         # 0,03 -> 38,4 px
    assert h2["total"][("kendaraan", "pita")]["16-32"] == [0, 1]         # 0,02 -> 25,6 px


def test_main_ujung_ke_ujung(tmp_path, monkeypatch, capsys):
    gt, manifest = _data(tmp_path)
    gdir, ldir = tmp_path / "g", tmp_path / "l"
    gdir.mkdir(); ldir.mkdir()
    for n, g in gt.items():
        cv2.imwrite(str(gdir / n), np.zeros((1138, 640, 3), np.uint8))
        (ldir / n.replace(".jpg", ".txt")).write_text(
            "\n".join(f"{c} {(b[0] + b[2]) / 2:.6f} {(b[1] + b[3]) / 2:.6f} {b[2] - b[0]:.6f} {b[3] - b[1]:.6f}" for c, b in g) + "\n")
    cv2.imwrite(str(gdir / "c.jpg"), np.zeros((1138, 640, 3), np.uint8))                 # tanpa label -> dilewati
    mf = tmp_path / "m.csv"
    with open(mf, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh); w.writerow(["berkas", "lokasi", "kondisi"])
        for n, m in manifest.items():
            w.writerow([n, m["lokasi"], m["kondisi"]])
    bacaan = {n: g for n, g in gt.items()}

    def palsu_prediktor(_bobot):
        def predict(citra, imgsz, conf):
            return []                                                    # tidak dipakai: ganti jalankan lewat citra->nama di bawah
        return predict
    monkeypatch.setattr(ukur, "prediktor_ultralytics", palsu_prediktor)
    # sisipkan detektor tiruan berbasis nama berkas: gambar dibaca ulang main() sebagai array, jadi kenali lewat urutan panggilan
    urutan = iter(["a.jpg", "b.jpg"])
    asli = ukur.jalankan

    def jalankan_tiruan(daftar, predict, imgsz, conf, manifest_):
        return asli([(n, w_, h_, g, n) for n, w_, h_, g, _ in daftar], tiruan(bacaan), imgsz, conf, manifest_)
    monkeypatch.setattr(ukur, "jalankan", jalankan_tiruan)
    keluar = tmp_path / "hasil.csv"
    kode = ukur.main(["--gambar", str(gdir), "--label", str(ldir), "--manifest", str(mf), "--imgsz", "640", "1280", "--csv", str(keluar)])
    teks = capsys.readouterr().out
    assert kode == 0
    assert "1 gambar dilewati" in teks and "c.jpg" in teks
    assert "imgsz 640, conf 0.30" in teks and "imgsz 1280, conf 0.30" in teks
    assert "[kendaraan] kotak benar 4  recall 0.50" in teks and "[kendaraan] kotak benar 4  recall 0.75" in teks
    baris = list(csv.reader(open(keluar, encoding="utf-8")))
    assert baris[0][0] == "imgsz" and any(r[2] == "kendaraan" and r[3] == "pita" and r[4] == "0-16" for r in baris)


def test_main_tanpa_label(tmp_path, capsys):
    (tmp_path / "g").mkdir(); (tmp_path / "l").mkdir()
    cv2.imwrite(str(tmp_path / "g" / "x.jpg"), np.zeros((10, 10, 3), np.uint8))
    assert ukur.main(["--gambar", str(tmp_path / "g"), "--label", str(tmp_path / "l")]) == 2


def test_cetak_presisi_dan_csv(capsys):
    from collections import defaultdict
    total = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    total[("kendaraan", "semua")]["semua"] = [3, 4]
    total[("kendaraan", "pita")]["32-64"] = [3, 4]
    h = {"total": total, "palsu": {"kendaraan": 1}, "pred": {"kendaraan": 4}}
    baris = []
    ukur.cetak(h, 640, 0.3, baris)
    teks = capsys.readouterr().out
    assert "recall 0.75  presisi 0.75  positif palsu 1" in teks
    assert "32-64: 3/4" in teks
    assert [640, 0.3, "kendaraan", "semua", "semua", 4, 3, 1] in baris
    assert "[orang]" not in teks                                         # kelompok tanpa kotak benar tidak dicetak


def test_urutan_keyakinan_menentukan_pasangan():
    """Prediksi yakin harus memilih dulu. P_rendah cocok ke A (0,67) dan B (0,54); P_tinggi hanya cocok ke A.
    Dengan urutan benar: P_tinggi->A lalu P_rendah->B (2 benar, 0 palsu). Tanpa urutan, P_rendah merebut A dan P_tinggi jadi palsu."""
    A, B = (0.0, 0.0, 0.4, 0.4), (0.2, 0.0, 0.6, 0.4)
    p_rendah, p_tinggi = (0.2, (0.08, 0.0, 0.48, 0.4)), (0.9, A)
    assert ukur.iou(p_rendah[1], A) > ukur.iou(p_rendah[1], B) >= 0.5 > ukur.iou(p_tinggi[1], B)
    ketemu, palsu = ukur.cocokkan([A, B], [p_rendah, p_tinggi])
    assert ketemu == [True, True] and palsu == 0


# ---------------------------------------------------------------- bagi.py
def test_kelas_coco_sesuai_kelompok_ukur():
    import bagi
    nama = bagi.baca_kelas(KELAS)
    assert [nama[i] for i in (0, 1, 2, 3, 5, 7)] == ["person", "bicycle", "car", "motorcycle", "bus", "truck"]
    assert set(ukur.KELOMPOK) == {0, 1, 2, 3, 5, 7}


def test_bagi_per_lokasi(tmp_path, capsys):
    import bagi
    g, lb = tmp_path / "g", tmp_path / "l"
    g.mkdir(); lb.mkdir()
    mf = tmp_path / "m.csv"
    with open(mf, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh); w.writerow(["berkas", "lokasi"])
        for n, lok in (("a1.jpg", "A"), ("a2.jpg", "A"), ("b1.jpg", "B"), ("c1.jpg", "C"), ("c2.jpg", "C")):
            w.writerow([n, lok])
    for n in ("a1", "a2", "b1", "c1", "c2", "asing"):
        cv2.imwrite(str(g / f"{n}.jpg"), np.zeros((8, 8, 3), np.uint8))
    for n in ("a1", "a2", "b1", "c1", "asing"):                          # c2 belum berlabel; asing tak ada di manifest
        (lb / f"{n}.txt").write_text("3 0.5 0.5 0.1 0.1\n")
    kel = KELAS
    h = bagi.bagi(g, lb, mf, {"C"}, tmp_path / "ds", kel)
    assert h["jumlah"] == {"train": 3, "val": 1}
    assert sorted(p.name for p in (tmp_path / "ds/images/val").iterdir()) == ["c1.jpg"]
    assert sorted(p.name for p in (tmp_path / "ds/labels/train").iterdir()) == ["a1.txt", "a2.txt", "b1.txt"]
    assert h["tanpa_label"] == ["c2.jpg"] and h["tak_dikenal"] == ["asing.jpg"]
    y = (tmp_path / "ds/data.yaml").read_text(encoding="utf-8")
    assert f'path: "{(tmp_path / "ds").resolve().as_posix()}"' in y and "nc: 80" in y and "  3: motorcycle" in y
    assert "val: images/val" in y and "train: images/train" in y
    # menjalankan ulang tidak menumpuk berkas lama
    bagi.bagi(g, lb, mf, {"A"}, tmp_path / "ds", kel)
    assert sorted(p.name for p in (tmp_path / "ds/images/val").iterdir()) == ["a1.jpg", "a2.jpg"]


def test_bagi_menolak_split_kosong(tmp_path, capsys):
    import bagi
    g, lb = tmp_path / "g", tmp_path / "l"
    g.mkdir(); lb.mkdir()
    mf = tmp_path / "m.csv"
    mf.write_text("berkas,lokasi\na.jpg,A\n", encoding="utf-8")
    cv2.imwrite(str(g / "a.jpg"), np.zeros((8, 8, 3), np.uint8))
    (lb / "a.txt").write_text("3 0.5 0.5 0.1 0.1\n")
    kode = bagi.main(["--gambar", str(g), "--label", str(lb), "--manifest", str(mf), "--val", "Z", "--keluar", str(tmp_path / "ds")])
    assert kode == 2 and "kedua bagian harus berisi gambar" in capsys.readouterr().err


def test_yaml_memakai_path_mutlak_walau_keluar_relatif(tmp_path, monkeypatch):
    """ultralytics menafsirkan `path` relatif terhadap folder datasets miliknya, bukan folder kerja: harus mutlak."""
    import bagi
    g, lb = tmp_path / "g", tmp_path / "l"
    g.mkdir(); lb.mkdir()
    mf = tmp_path / "m.csv"
    mf.write_text("berkas,lokasi\na.jpg,A\nb.jpg,B\n", encoding="utf-8")
    for n in ("a", "b"):
        cv2.imwrite(str(g / f"{n}.jpg"), np.zeros((8, 8, 3), np.uint8))
        (lb / f"{n}.txt").write_text("3 0.5 0.5 0.1 0.1\n")
    monkeypatch.chdir(tmp_path)
    bagi.bagi(g, lb, mf, {"B"}, Path("ds"), KELAS)
    baris = (tmp_path / "ds/data.yaml").read_text(encoding="utf-8").splitlines()[0]
    nilai = baris.split(": ", 1)[1].strip('"')
    assert Path(nilai).is_absolute() and nilai == (tmp_path / "ds").resolve().as_posix()


def test_daftar_kelas_harus_80(tmp_path):
    import bagi
    f = tmp_path / "k.txt"
    f.write_text("\n".join(["x"] * 79) + "\n", encoding="utf-8")
    try:
        bagi.baca_kelas(f)
    except ValueError as e:
        assert "80" in str(e) and "79" in str(e)
    else:
        raise AssertionError("daftar 79 kelas seharusnya ditolak")


# ---------------------------------------------------------------- latih_otomatis.py
import latih_otomatis as L  # noqa: E402


def test_tulis_label_format_klip_dan_kotak_rusak(tmp_path):
    f = tmp_path / "a.txt"
    n = L.tulis_label(f, [(3, 0.9, (0.1, 0.2, 0.5, 0.6)), (0, 0.8, (-0.1, 0.9, 0.2, 1.2)), (2, 0.7, (0.5, 0.5, 0.5, 0.9))])
    assert n == 2                                                        # kotak lebar nol dibuang
    baris = f.read_text().splitlines()
    assert baris[0] == "3 0.300000 0.400000 0.400000 0.400000"
    assert baris[1] == "0 0.100000 0.950000 0.200000 0.100000"           # dijepit ke 0..1
    kosong = tmp_path / "b.txt"
    assert L.tulis_label(kosong, []) == 0 and kosong.read_text() == "" and kosong.is_file()


def _gambar(dir_: Path, nama: list[str], w=64, h=114):
    dir_.mkdir(parents=True, exist_ok=True)
    for n in nama:
        cv2.imwrite(str(dir_ / f"{n}.jpg"), np.zeros((h, w, 3), np.uint8))


def test_pralabel_meneruskan_argumen_dan_menulis_kosong(tmp_path):
    _gambar(tmp_path / "g", ["a", "b"])
    panggilan = []

    def predict(citra, imgsz, conf):
        panggilan.append((citra.shape[:2], imgsz, conf))
        return [(3, 0.9, (0.1, 0.1, 0.5, 0.5))] if len(panggilan) == 1 else []
    jml = L.pralabel(tmp_path / "g", tmp_path / "out", predict, 1280, 0.35)
    assert jml == {"a.jpg": 1, "b.jpg": 0}
    assert panggilan == [((114, 64), 1280, 0.35)] * 2
    assert (tmp_path / "out" / "a.txt").read_text().startswith("3 ")
    assert (tmp_path / "out" / "b.txt").is_file() and (tmp_path / "out" / "b.txt").read_text() == ""


def test_pralabel_menolak_gambar_rusak(tmp_path):
    (tmp_path / "g").mkdir()
    (tmp_path / "g" / "x.jpg").write_bytes(b"bukan gambar")
    try:
        L.pralabel(tmp_path / "g", tmp_path / "out", lambda *a: [], 640, 0.3)
    except ValueError as e:
        assert "x.jpg" in str(e)
    else:
        raise AssertionError("gambar rusak seharusnya ditolak")


def _footage(tmp_path):
    """Footage mini: lokasi A (a1,a2), B (b1,b2), C (c1)."""
    nama = {"a1": "A", "a2": "A", "b1": "B", "b2": "B", "c1": "C"}
    ft = tmp_path / "footage"
    _gambar(ft / "gambar", list(nama), 108, 192)
    _gambar(ft / "gambar_deploy", list(nama), 64, 114)
    with open(ft / "manifest.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["berkas", "lokasi", "kondisi"])
        for n, lok in nama.items():
            w.writerow([f"{n}.jpg", lok, "siang"])
    return ft


class Pelacak:
    """Merekam panggilan ke guru, pelatih, dan pembanding."""
    def __init__(self):
        self.prediktor_bobot, self.latih, self.banding, self.guru = [], [], [], []

    def prediktor(self, bobot):
        self.prediktor_bobot.append(bobot)

        def predict(citra, imgsz, conf):
            self.guru.append((imgsz, conf))
            return [(3, 0.9, (0.2, 0.2, 0.6, 0.6))]
        return predict

    def pelatih(self, murid, data, project, name, **argumen):
        self.latih.append((murid, data, project, name, argumen))
        best = project / name / "weights" / "best.pt"
        best.parent.mkdir(parents=True, exist_ok=True)
        best.write_text("bobot")
        return best

    def pembanding(self, val_g, val_l, manifest, awal, baru, imgsz, conf, prediktor):
        self.banding.append((val_g, val_l, awal, baru, imgsz, conf, sorted(p.name for p in val_g.iterdir())))
        return {}


def _args(tmp_path, ft, *tambahan):
    return _parse(["--footage", str(ft), "--keluar", str(tmp_path / "hasil"), *tambahan])


def _parse(argv):
    return L.buat_parser().parse_args(argv)


def test_alur_penuh_dengan_label_guru(tmp_path, capsys):
    ft = _footage(tmp_path)
    p = Pelacak()
    a = _args(tmp_path, ft, "--device", "cpu", "--epochs", "5", "--murid", "yolo11s.pt")
    kode = L.jalankan_semua(a, prediktor=p.prediktor, pelatih=p.pelatih, pembanding=p.pembanding)
    teks = capsys.readouterr().out
    assert kode == 0
    assert p.prediktor_bobot == ["yolo11x.pt"]                           # hanya guru yang dimuat; murid dimuat oleh pembanding
    assert p.guru == [(1280, 0.35)] * 5                                  # guru: imgsz besar dan ambang tinggi (label bersih)
    assert sorted(x.name for x in (tmp_path / "hasil" / "label_guru").iterdir()) == [f"{n}.txt" for n in ("a1", "a2", "b1", "b2", "c1")]
    murid, data, project, name, arg = p.latih[0]
    assert (murid, name) == ("yolo11s.pt", "murid") and data == tmp_path / "hasil" / "dataset" / "data.yaml"
    assert project == tmp_path / "hasil" / "latih"
    assert arg == {"imgsz": 640, "epochs": 5, "patience": 20, "batch": 8, "freeze": 10, "lr0": 0.002, "device": "cpu"}
    val_g, val_l, awal, baru, imgsz, conf, val_nama = p.banding[0]
    assert val_nama == ["b1.jpg", "b2.jpg"]                              # val bawaan = lokasi B
    assert val_g == tmp_path / "hasil" / "dataset" / "images" / "val" and val_l == tmp_path / "hasil" / "dataset" / "labels" / "val"
    assert awal == "yolo11s.pt" and baru.endswith("best.pt") and imgsz == [640, 960] and conf == 0.30
    assert "train 3 gambar, val 2 gambar (label guru)" in teks
    assert "kesesuaian dengan label guru, bukan ketepatan lapangan" in teks
    best = tmp_path / "hasil" / "latih" / "murid" / "weights" / "best.pt"
    assert f"bobot terbaik: {best}" in teks
    assert "belum dipasang; aplikasi masih memakai model lama" in teks and f'python main.py --weights "{best}"' in teks


def test_device_tidak_diteruskan_bila_kosong(tmp_path):
    ft = _footage(tmp_path)
    p = Pelacak()
    L.jalankan_semua(_args(tmp_path, ft), prediktor=p.prediktor, pelatih=p.pelatih, pembanding=p.pembanding)
    assert "device" not in p.latih[0][4]


def test_hanya_label_berhenti_sebelum_bagi_dan_latih(tmp_path, capsys):
    ft = _footage(tmp_path)
    p = Pelacak()
    kode = L.jalankan_semua(_args(tmp_path, ft, "--hanya-label"), prediktor=p.prediktor, pelatih=p.pelatih, pembanding=p.pembanding)
    assert kode == 0 and p.latih == [] and p.banding == []
    assert not (tmp_path / "hasil" / "dataset").exists()
    assert "--label" in capsys.readouterr().out


def test_label_sendiri_melewati_guru_dan_mengubah_catatan(tmp_path, capsys):
    ft = _footage(tmp_path)
    lab = tmp_path / "koreksi"
    lab.mkdir()
    for n in ("a1", "a2", "b1", "b2", "c1"):
        (lab / f"{n}.txt").write_text("3 0.5 0.5 0.2 0.2\n")
    p = Pelacak()
    kode = L.jalankan_semua(_args(tmp_path, ft, "--label", str(lab), "--val", "A"), prediktor=p.prediktor, pelatih=p.pelatih,
                            pembanding=p.pembanding)
    teks = capsys.readouterr().out
    assert kode == 0 and p.prediktor_bobot == []                         # guru tidak dimuat
    assert not (tmp_path / "hasil" / "label_guru").exists()
    assert p.banding[0][6] == ["a1.jpg", "a2.jpg"]
    assert "label koreksi sendiri" in teks and "dihitung terhadap label koreksi Anda" in teks
    assert "kesesuaian dengan label guru" not in teks


def test_footage_tidak_lengkap(tmp_path, capsys):
    p = Pelacak()
    kode = L.jalankan_semua(_args(tmp_path, tmp_path / "kosong"), prediktor=p.prediktor, pelatih=p.pelatih, pembanding=p.pembanding)
    err = capsys.readouterr().err
    assert kode == 2 and "footage belum lengkap" in err and "gambar_deploy" in err and "TUTOR.md" in err
    assert p.prediktor_bobot == [] and p.latih == []


def test_lokasi_val_tidak_ada_gagal_sebelum_melatih(tmp_path, capsys):
    ft = _footage(tmp_path)
    p = Pelacak()
    kode = L.jalankan_semua(_args(tmp_path, ft, "--val", "Z"), prediktor=p.prediktor, pelatih=p.pelatih, pembanding=p.pembanding)
    assert kode == 2 and p.latih == [] and "gagal membagi" in capsys.readouterr().err


def test_bandingkan_sebelum_dan_sesudah_memakai_bobot_masing_masing(tmp_path, capsys):
    g, lb = tmp_path / "g", tmp_path / "l"
    _gambar(g, ["v1"], 64, 114)
    lb.mkdir()
    (lb / "v1.txt").write_text("3 0.5 0.5 0.4 0.4\n")
    dimuat = []

    def prediktor(bobot):
        dimuat.append(bobot)
        # bobot lama buta, bobot baru melihat kotak yang sama
        return (lambda citra, imgsz, conf: []) if bobot == "lama.pt" else (lambda citra, imgsz, conf: [(3, 0.9, (0.3, 0.3, 0.7, 0.7))])
    hasil = L.bandingkan(g, lb, {}, "lama.pt", "baru.pt", [640, 960], 0.3, prediktor)
    teks = capsys.readouterr().out
    assert dimuat == ["lama.pt", "baru.pt"]
    assert hasil["sebelum"]["total"][("kendaraan", "semua")]["semua"] == [0, 1]
    assert hasil["sesudah"]["total"][("kendaraan", "semua")]["semua"] == [1, 1]
    assert "MURID SEBELUM (lama.pt): imgsz 640" in teks and "MURID SESUDAH (baru.pt): imgsz 960" in teks


def test_bandingkan_menolak_val_tanpa_label(tmp_path):
    _gambar(tmp_path / "g", ["v1"])
    (tmp_path / "l").mkdir()
    try:
        L.bandingkan(tmp_path / "g", tmp_path / "l", {}, "a.pt", "b.pt", [640], 0.3, lambda b: None)
    except ValueError as e:
        assert "tidak ada gambar berlabel" in str(e)
    else:
        raise AssertionError("val tanpa label seharusnya ditolak")


def _ultralytics_palsu(monkeypatch, tulis_best=True, save_dir=None):
    import types
    rekam = {}

    class YOLO:
        def __init__(self, bobot):
            rekam["bobot"] = bobot
            self.trainer = types.SimpleNamespace(save_dir=save_dir) if save_dir else None

        def train(self, **kw):
            rekam["train"] = kw
            if tulis_best:
                akhir = Path(save_dir or kw["project"]) / ("" if save_dir else kw["name"]) / "weights" / "best.pt"
                akhir.parent.mkdir(parents=True, exist_ok=True)
                akhir.write_text("x")

    monkeypatch.setitem(sys.modules, "ultralytics", types.SimpleNamespace(YOLO=YOLO))
    return rekam


def test_latih_ultralytics_meneruskan_argumen_dan_mencari_best(tmp_path, monkeypatch):
    rekam = _ultralytics_palsu(monkeypatch)
    best = L.latih_ultralytics("yolo11n.pt", tmp_path / "data.yaml", tmp_path / "proj", "murid", imgsz=640, epochs=3, freeze=10)
    assert rekam["bobot"] == "yolo11n.pt"
    assert rekam["train"] == {"data": str(tmp_path / "data.yaml"), "project": str(tmp_path / "proj"), "name": "murid",
                              "exist_ok": True, "imgsz": 640, "epochs": 3, "freeze": 10}
    assert best == tmp_path / "proj" / "murid" / "weights" / "best.pt" and best.is_file()


def test_latih_ultralytics_memakai_save_dir_milik_pelatih(tmp_path, monkeypatch):
    sd = tmp_path / "runs" / "detect" / "train7"
    _ultralytics_palsu(monkeypatch, save_dir=sd)
    best = L.latih_ultralytics("yolo11n.pt", tmp_path / "d.yaml", tmp_path / "proj", "murid")
    assert best == sd / "weights" / "best.pt"


def test_latih_ultralytics_galat_bila_best_tidak_ada(tmp_path, monkeypatch):
    _ultralytics_palsu(monkeypatch, tulis_best=False)
    try:
        L.latih_ultralytics("yolo11n.pt", tmp_path / "d.yaml", tmp_path / "proj", "murid")
    except FileNotFoundError as e:
        assert "best.pt" in str(e)
    else:
        raise AssertionError("best.pt hilang seharusnya galat")


def test_footage_tanpa_manifest_ditolak_dan_disebut(tmp_path, capsys):
    ft = _footage(tmp_path)
    (ft / "manifest.csv").unlink()
    p = Pelacak()
    kode = L.jalankan_semua(_args(tmp_path, ft), prediktor=p.prediktor, pelatih=p.pelatih, pembanding=p.pembanding)
    err = capsys.readouterr().err
    assert kode == 2 and "manifest.csv" in err and "gambar_deploy" not in err
    assert p.prediktor_bobot == [] and p.latih == []


def test_muat_daftar_menghitung_baris_rusak_dan_gambar_tanpa_label(tmp_path):
    g, lb = tmp_path / "g", tmp_path / "l"
    _gambar(g, ["a", "b", "c"])
    lb.mkdir()
    (lb / "a.txt").write_text("3 0.5 0.5 0.2 0.2\nrusak\n")
    (lb / "b.txt").write_text("rusak lagi\n9 x\n")
    daftar, rusak, tanpa = ukur.muat_daftar(g, lb)
    assert [d[0] for d in daftar] == ["a.jpg", "b.jpg"] and rusak == 3 and tanpa == ["c.jpg"]
    assert daftar[0][1:3] == (64, 114) and len(daftar[0][3]) == 1


def test_ukur_main_memperingatkan_label_rusak(tmp_path, monkeypatch, capsys):
    g, lb = tmp_path / "g", tmp_path / "l"
    _gambar(g, ["a"])
    lb.mkdir()
    (lb / "a.txt").write_text("3 0.5 0.5 0.2 0.2\nrusak\n")
    monkeypatch.setattr(ukur, "prediktor_ultralytics", lambda bobot: (lambda citra, imgsz, conf: []))
    assert ukur.main(["--gambar", str(g), "--label", str(lb), "--manifest", str(tmp_path / "tidak_ada.csv")]) == 0
    assert "peringatan: 1 baris label rusak diabaikan" in capsys.readouterr().out


# ---------------------------------------------------------------- konversi keluaran ultralytics
def _modul_yolo_palsu(monkeypatch, hasil):
    import types
    rekam = {}

    class Arr:
        def __init__(self, a):
            self.a = np.asarray(a, dtype=float)

        def cpu(self):
            return self

        def numpy(self):
            return self.a

    class Boxes:
        def __init__(self, xyxyn, cls, conf):
            self.xyxyn, self.cls, self.conf, self._n = Arr(xyxyn), Arr(cls), Arr(conf), len(cls)

        def __len__(self):
            return self._n

    class Res:
        def __init__(self, boxes):
            self.boxes = boxes

    class YOLO:
        def __init__(self, bobot):
            rekam["bobot"] = bobot

        def predict(self, citra, **kw):
            rekam["kw"], rekam["bentuk"] = kw, citra.shape
            return [Res(None if hasil is None else Boxes(*hasil))]

    monkeypatch.setitem(sys.modules, "ultralytics", types.SimpleNamespace(YOLO=YOLO))
    return rekam


def test_prediktor_ultralytics_konversi_dan_argumen(monkeypatch):
    rekam = _modul_yolo_palsu(monkeypatch, ([[0.1, 0.2, 0.5, 0.6], [0.3, 0.3, 0.4, 0.5]], [3, 0], [0.91, 0.42]))
    predict = ukur.prediktor_ultralytics("w.pt")
    hasil = predict(np.zeros((114, 64, 3), np.uint8), 960, 0.2)
    assert rekam["bobot"] == "w.pt" and rekam["bentuk"] == (114, 64, 3)
    assert rekam["kw"] == {"conf": 0.2, "imgsz": 960, "classes": [0, 1, 2, 3, 5, 7], "verbose": False}
    assert hasil == [(3, 0.91, (0.1, 0.2, 0.5, 0.6)), (0, 0.42, (0.3, 0.3, 0.4, 0.5))]
    assert isinstance(hasil[0][0], int) and isinstance(hasil[0][1], float)


def test_prediktor_ultralytics_tanpa_deteksi(monkeypatch):
    _modul_yolo_palsu(monkeypatch, ([], [], []))
    assert ukur.prediktor_ultralytics("w.pt")(np.zeros((8, 8, 3), np.uint8), 640, 0.3) == []
    _modul_yolo_palsu(monkeypatch, None)                                 # res.boxes bisa None
    assert ukur.prediktor_ultralytics("w.pt")(np.zeros((8, 8, 3), np.uint8), 640, 0.3) == []


def test_cetak_presisi_strip_bila_tanpa_prediksi(capsys):
    from collections import defaultdict
    total = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    total[("kendaraan", "semua")]["semua"] = [0, 5]
    ukur.cetak({"total": total, "palsu": {}, "pred": {}}, 640, 0.3, [])
    teks = capsys.readouterr().out
    assert "recall 0.00  presisi -  positif palsu 0" in teks and "nan" not in teks


# ---------------------------------------------------------------- memasang hasil latihan ke aplikasi
def test_tujuan_pasang_sama_dengan_yang_dibaca_aplikasi():
    from sidewalk_sentinel import detector
    assert L.MODEL_KENDARAAN is detector.MODEL_KENDARAAN
    assert L.MODEL_KENDARAAN.parts[-2:] == ("models", "kendaraan.pt")


def test_pasang_menyalin_dan_mencadangkan_berkas_lama(tmp_path):
    best = tmp_path / "best.pt"
    best.write_text("baru")
    tujuan = tmp_path / "models" / "kendaraan.pt"
    assert L.pasang(best, tujuan) is None                                # belum ada berkas lama: tidak ada cadangan
    assert tujuan.read_text() == "baru"
    best.write_text("lebih baru")
    cadangan = L.pasang(best, tujuan)
    assert tujuan.read_text() == "lebih baru" and cadangan == tmp_path / "models" / "kendaraan.lama.pt"
    assert cadangan.read_text() == "baru"                                # berkas sebelumnya, bukan yang terbaru
    best.write_text("terbaru")
    L.pasang(best, tujuan)
    assert cadangan.read_text() == "lebih baru"                          # cadangan selalu satu langkah di belakang


def test_pasang_lewat_alur_penuh(tmp_path, capsys):
    ft = _footage(tmp_path)
    tujuan = tmp_path / "models" / "kendaraan.pt"
    p = Pelacak()
    kode = L.jalankan_semua(_args(tmp_path, ft, "--pasang"), prediktor=p.prediktor, pelatih=p.pelatih, pembanding=p.pembanding,
                            tujuan_pasang=tujuan)
    teks = capsys.readouterr().out
    assert kode == 0 and tujuan.read_text() == "bobot"
    assert f"terpasang: {tujuan}" in teks and "berkas lama dicadangkan" not in teks
    assert "python main.py` dan `python main.py --hp` memakainya otomatis" in teks and f"hapus {tujuan}" in teks
    assert "belum dipasang" not in teks
    L.jalankan_semua(_args(tmp_path, ft, "--pasang"), prediktor=p.prediktor, pelatih=p.pelatih, pembanding=p.pembanding,
                     tujuan_pasang=tujuan)
    assert "berkas lama dicadangkan di kendaraan.lama.pt" in capsys.readouterr().out


def test_tanpa_pasang_tidak_menyentuh_models(tmp_path, capsys):
    ft = _footage(tmp_path)
    tujuan = tmp_path / "models" / "kendaraan.pt"
    p = Pelacak()
    L.jalankan_semua(_args(tmp_path, ft), prediktor=p.prediktor, pelatih=p.pelatih, pembanding=p.pembanding, tujuan_pasang=tujuan)
    teks = capsys.readouterr().out
    assert not tujuan.exists() and not tujuan.parent.exists()
    assert f'Copy-Item "{tmp_path / "hasil" / "latih" / "murid" / "weights" / "best.pt"}" "{tujuan}"' in teks
