"""Pemilihan model kendaraan: satu aturan untuk semua kamera (laptop dan HP lewat server yang sama).

--weights menang; bila tidak ada, models/kendaraan.pt (hasil latihan) dipakai otomatis; selain itu yolo11n.pt."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from sidewalk_sentinel import detector
from sidewalk_sentinel.detector import DEFAULT_WEIGHTS, pilih_bobot

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import main as aplikasi  # noqa: E402


def test_bawaan_bila_tidak_ada_apa_apa(tmp_path):
    assert pilih_bobot(None, tmp_path / "kendaraan.pt") == (DEFAULT_WEIGHTS, "bawaan") == ("yolo11n.pt", "bawaan")


def test_hasil_latihan_dipakai_otomatis_bila_ada(tmp_path):
    f = tmp_path / "kendaraan.pt"
    f.write_text("x")
    assert pilih_bobot(None, f) == (str(f), "latihan")
    assert pilih_bobot("", f) == (str(f), "latihan")                     # opsi kosong dianggap tidak diberikan


def test_opsi_weights_mengalahkan_hasil_latihan(tmp_path):
    f = tmp_path / "kendaraan.pt"
    f.write_text("x")
    assert pilih_bobot("yolo11s.pt", f) == ("yolo11s.pt", "diminta")


def test_folder_bernama_kendaraan_pt_bukan_model(tmp_path):
    (tmp_path / "kendaraan.pt").mkdir()
    assert pilih_bobot(None, tmp_path / "kendaraan.pt") == (DEFAULT_WEIGHTS, "bawaan")


def test_lokasi_bawaan_ada_di_folder_models_proyek():
    assert detector.MODEL_KENDARAAN == ROOT / "models" / "kendaraan.pt"
    assert pilih_bobot(None)[0] in (str(detector.MODEL_KENDARAAN), DEFAULT_WEIGHTS)


@pytest.fixture()
def serve_palsu(monkeypatch):
    panggilan = []
    import sidewalk_sentinel.server as server
    monkeypatch.setattr(server, "serve", lambda **kw: panggilan.append(kw))
    return panggilan


def test_main_memakai_hasil_latihan_tanpa_opsi_dan_memberi_tahu(monkeypatch, tmp_path, serve_palsu, capsys):
    f = tmp_path / "kendaraan.pt"
    f.write_text("x")
    monkeypatch.setattr(detector, "MODEL_KENDARAAN", f)
    for argv in (["--no-open"], ["--hp", "--no-open"]):                  # perilaku sama di mode laptop dan mode HP
        serve_palsu.clear()
        assert aplikasi.main(argv) == 0
        assert serve_palsu[0]["weights"] == str(f)
    teks = capsys.readouterr().out
    assert "hasil latihan Anda" in teks and "Hapus berkas itu untuk kembali ke yolo11n.pt" in teks


def test_main_tanpa_hasil_latihan_memakai_bawaan_dan_diam(monkeypatch, tmp_path, serve_palsu, capsys):
    monkeypatch.setattr(detector, "MODEL_KENDARAAN", tmp_path / "tidak_ada.pt")
    assert aplikasi.main(["--no-open", "--hp"]) == 0
    assert serve_palsu[0]["weights"] == "yolo11n.pt" and serve_palsu[0]["hp"] is True
    assert "hasil latihan" not in capsys.readouterr().out


def test_main_weights_eksplisit_menang_dan_tidak_berisik(monkeypatch, tmp_path, serve_palsu, capsys):
    f = tmp_path / "kendaraan.pt"
    f.write_text("x")
    monkeypatch.setattr(detector, "MODEL_KENDARAAN", f)
    assert aplikasi.main(["--no-open", "--weights", "yolo11m.pt"]) == 0
    assert serve_palsu[0]["weights"] == "yolo11m.pt"
    assert "hasil latihan" not in capsys.readouterr().out
