"""Kamera = perangkat yang membuka aplikasi.

Laptop memakai kamera laptop, HP memakai kamera HP. Tidak ada sumber lain: tidak ada alamat IP, RTSP, berkas video,
atau adegan contoh. Halaman web mengambil gambar dari kamera perangkatnya sendiri, mengirimnya ke server sekitar lima kali
per detik, dan server memantaunya secara langsung: YOLO mengenali kendaraan, aturan zona memutuskan parkir atau naik
trotoar, lalu kejadian dicatat ke disk. Satu perangkat punya satu "kamera" di server; perangkat dikenali dari kunci acak yang disimpan di
peramban, sehingga membuka aplikasi lagi melanjutkan kamera yang sama beserta area trotoar dan riwayatnya.
"""
from __future__ import annotations

import csv
import hmac
import io
import json
import logging
import os
import re
import shutil
import threading
import time
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import datetime, timedelta
from pathlib import Path

import cv2
import numpy as np

from .access import parse_ip
from .config import Config
from .detector import DetectorUnavailable, SidewalkSegmenter, VehicleDetector
from .engine import Engine
from .zone import AutoZone
from .report import compute_report
from .store import DurationTracker, EventStore, now
from .util import check_roi, new_id, valid_id

log = logging.getLogger("sidewalk")

DEFAULT_MAX_DEVICES = 64                        # pengaman agar pendaftaran tak terbatas tidak memenuhi disk; atur dengan --max-devices
IDLE_SLOT_AFTER = timedelta(minutes=10)         # perangkat kosong yang lebih tua dari ini boleh digusur saat slot habis
ABANDONED_AFTER = timedelta(hours=24)           # perangkat kosong dan tidak mengirim selama ini dibersihkan saat ada pendaftar baru
MAX_IP_HISTORY = 5                              # IP lama yang diingat per perangkat (terbaru dulu)
MAX_DETAIL = 120                                # panjang keterangan perangkat dari peramban
STATUS = ("perlu_area", "mencari_trotoar", "menunggu", "memuat", "model_galat", "memantau", "jeda", "ditutup")
DEVICE_KEY = re.compile(r"[0-9a-f]{16,64}")
MAX_FRAME_PIXELS = 8_000_000                   # sekitar 4K; lebih besar dari ini bukan frame kamera yang wajar
_SOF = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}


def jpeg_size(data: bytes) -> tuple[int, int] | None:
    """(lebar, tinggi) dari header JPEG tanpa mendekode. None bila bukan JPEG atau header tidak ditemukan.

    Dipakai untuk menolak 'bom dekompresi' (JPEG kecil yang menyatakan puluhan ribu piksel per sisi) sebelum
    cv2.imdecode mengalokasikan memori sebesar itu."""
    if data[:2] != b"\xff\xd8":
        return None
    i, n = 2, len(data)
    while i + 4 <= n:
        if data[i] != 0xFF:
            i += 1
            continue
        m = data[i + 1]
        if m == 0xFF:
            i += 1
            continue
        if m in (0x00, 0x01) or 0xD0 <= m <= 0xD8:
            i += 2
            continue
        if m in (0xD9, 0xDA):                    # akhir berkas / awal data tanpa SOF
            return None
        if m in _SOF:
            if i + 9 > n:
                return None
            return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
        i += 2 + int.from_bytes(data[i + 2:i + 4], "big")
    return None


class CameraClosed(Exception):
    """Kamera perangkat ditutup pemiliknya: tidak ada frame yang diterima, diproses, atau disimpan."""


class PushCapture:
    """Saluran frame yang didorong dari halaman web. Hanya frame terbaru yang disimpan: bila server lebih lambat
    dari pengirim, frame lama dibuang, bukan menumpuk (jeda tidak boleh bertambah seiring waktu)."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._frame: np.ndarray | None = None
        self._cur: np.ndarray | None = None
        self._seq = self._taken = 0
        self._closed = False
        self.last_push = 0.0

    def put(self, frame: np.ndarray) -> None:
        with self._cond:
            self._frame, self._seq = frame, self._seq + 1
            self.last_push = time.monotonic()
            self._cond.notify_all()

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()

    def grab(self, timeout: float = 1.0) -> bool:
        with self._cond:
            if self._seq == self._taken and not self._closed:
                self._cond.wait(timeout)
            if self._seq == self._taken:
                return False
            self._taken, self._cur = self._seq, self._frame
            return True

    def retrieve(self) -> np.ndarray | None:
        return self._cur

    def clear(self) -> None:
        """Buang frame yang masih tersimpan di memori (kamera ditutup). Frame yang belum diambil ikut hilang."""
        with self._cond:
            self._frame = self._cur = None
            self._taken = self._seq

    def latest(self) -> np.ndarray | None:
        """Salinan frame terbaru yang diterima (untuk usulan zona), atau None bila belum ada."""
        with self._cond:
            return None if self._frame is None else self._frame.copy()


# ===================================================================== spesifikasi
@dataclass
class CameraSpec:
    id: str
    device: str                       # kunci perangkat (acak, dari peramban)
    name: str
    roi: list | None = None
    settings: dict = field(default_factory=dict)
    enabled: bool = True
    closed: bool = False              # kamera ditutup pemiliknya (privasi): tetap tertutup sampai pemilik membukanya
    created: str = ""
    ip: str = ""                      # IP terakhir yang terlihat: penanda untuk pusat, BUKAN kunci akses
    ip_since: str = ""                # sejak kapan IP itu dipakai (ISO)
    ip_history: list = field(default_factory=list)   # IP sebelumnya, terbaru dulu: {"ip", "since", "until"}
    detail: str = ""                  # keterangan dari peramban (kemungkinan model, peramban, layar); bukan kunci akses

    @classmethod
    def from_dict(cls, item: dict) -> "CameraSpec":
        """Muat dari cameras.json. Kolom asing diabaikan; ValueError bila isinya tidak layak dipakai."""
        known = {f.name for f in fields(cls)}
        spec = cls(**{k: v for k, v in item.items() if k in known})
        if not valid_id(spec.id) or not DEVICE_KEY.fullmatch(str(spec.device or "")):
            raise ValueError("id atau kunci perangkat tidak valid")
        if not isinstance(spec.ip, str) or parse_ip(spec.ip) is None:      # berkas bisa diedit tangan
            spec.ip = spec.ip_since = ""
        spec.ip_since = spec.ip_since if isinstance(spec.ip_since, str) else ""
        spec.ip_history = _clean_history(spec.ip_history, spec.ip)
        spec.detail = _clean_detail(spec.detail)
        spec.closed = bool(spec.closed)             # nilai aneh dibaca sebagai tertutup: salah ke arah yang melindungi privasi
        return spec


def _clean_detail(value) -> str:
    """Keterangan perangkat dikirim peramban, jadi tidak dipercaya: bukan teks dibuang, kontrol dihapus, dipotong."""
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", value)).strip()[:MAX_DETAIL]


def _clean_history(value, current: str = "") -> list:
    """Riwayat IP dari berkas yang bisa diedit tangan: hanya entri dengan IP sah, satu per IP, tanpa IP yang sedang dipakai
    (itu bukan 'sebelumnya'), paling banyak MAX_IP_HISTORY."""
    out, seen = [], {current}
    for item in value if isinstance(value, list) else []:
        if not isinstance(item, dict):
            continue
        addr = parse_ip(item.get("ip")) if isinstance(item.get("ip"), str) else None
        if addr is None or str(addr) in seen:
            continue
        seen.add(str(addr))
        since, until = item.get("since"), item.get("until")
        out.append({"ip": str(addr), "since": since if isinstance(since, str) else "",
                    "until": until if isinstance(until, str) else ""})
    return out[:MAX_IP_HISTORY]


def _clean_name(value) -> str:
    name = re.sub(r"[\x00-\x1f\x7f]", "", str(value or "")).strip()
    if not 1 <= len(name) <= 40:
        raise ValueError("nama perangkat harus 1 sampai 40 karakter")
    return name


def apply_changes(spec: CameraSpec, data: dict) -> CameraSpec:
    """Salinan `spec` dengan perubahan dari `data`, tervalidasi. Yang tidak disebut tidak berubah."""
    new = CameraSpec(**asdict(spec))
    if "name" in data:
        new.name = _clean_name(data["name"])
    if "roi" in data:
        new.roi = None if data["roi"] is None else [list(p) for p in check_roi(data["roi"])]
    if "settings" in data:
        overrides = data["settings"] or {}
        if not isinstance(overrides, dict):
            raise ValueError("settings harus berupa objek")
        Config.from_overrides(overrides)            # menolak kunci tak dikenal / nilai di luar batas
        new.settings = dict(overrides)
    if "enabled" in data:
        new.enabled = bool(data["enabled"])
    if "closed" in data:
        if not isinstance(data["closed"], bool):
            raise ValueError("closed harus true atau false")
        new.closed = data["closed"]
    return new


# ======================================================================= gambar
def _cell(value):
    """Nama perangkat berasal dari pengguna. Sel yang diawali = + - @ dibaca Excel sebagai rumus, jadi diberi tanda petik."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def _ascii(text: str, limit: int = 24) -> str:
    return text.encode("ascii", "replace").decode()[:limit]


# ======================================================================= kamera
class Camera:
    """Satu kamera perangkat: utas yang menerima frame, memantau, dan mencatat kejadian."""

    def __init__(self, spec: CameraSpec, root: Path, detector, sidewalk: SidewalkSegmenter | None = None):
        self.spec = spec
        self.detector, self.sidewalk = detector, sidewalk
        self.dir = root / spec.id
        self.events = EventStore(self.dir)
        self._durations = DurationTracker(self.events)
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._flags = {"reconf": False}
        self._thread: threading.Thread | None = None
        self.channel = PushCapture()
        self.removed = False
        # status publik
        self.status, self.message = "menunggu", "Menunggu gambar dari perangkat"
        self.fps = 0.0
        self._auto_roi: list | None = None          # zona otomatis terkini (hanya di memori; dihitung ulang tiap sesi)
        self.size: tuple[int, int] | None = None
        self.connected_since: float | None = None
        self._last_proc: float | None = None
        self._tracks: list[dict] = []

    # -------------------------------------------------------------- siklus hidup
    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name=f"cam-{self.spec.id}", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self.removed = True
        self._stop.set()
        self._wake.set()
        self.channel.close()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)

    def idle_slot(self, older_than: timedelta = IDLE_SLOT_AFTER) -> bool:
        """Perangkat yang jelas ditinggalkan: tidak sedang mengirim, belum punya kejadian, tanpa zona atau pengaturan
        buatan pemilik, tidak ditutup atau dijeda pemilik, dan sudah terdaftar cukup lama. Biasanya sisa tab yang
        dibuka sebentar (alamat tunnel berganti tiap dijalankan, jadi tiap alamat dihitung perangkat baru). Menggusurnya
        tidak menghilangkan data apa pun."""
        spec = self.spec
        with self._lock:
            if self.status != "menunggu" or self.connected_since is not None:
                return False
        if spec.closed or not spec.enabled or spec.roi is not None or spec.settings or not self.events.empty:
            return False
        try:
            return now() - datetime.fromisoformat(spec.created) >= older_than
        except ValueError:
            return False

    def reconfigure(self, spec: CameraSpec, restart: bool = True) -> None:
        """Terapkan spesifikasi baru. `restart` = bangun ulang mesin (jejak kendaraan dimulai dari awal)."""
        with self._lock:
            self.spec = spec
            if restart:
                self._flags["reconf"] = True
        self._wake.set()

    def _take(self, name: str) -> bool:
        with self._lock:
            v, self._flags[name] = self._flags[name], False
        return v

    def _set(self, status: str, message: str = "") -> None:
        with self._lock:
            self.status, self.message = status, message

    # ------------------------------------------------------------------ perangkat
    def push(self, jpeg: bytes) -> dict:
        """Terima satu frame dari halaman web. ValueError bila frame tidak wajar. Mengembalikan keadaan terkini
        (status, jejak kendaraan, hitungan) agar halaman bisa menggambarnya tanpa permintaan kedua."""
        if self.spec.closed:                          # tertutup: tolak sebelum mendekode atau menyimpan apa pun
            raise CameraClosed("kamera ditutup")
        size = jpeg_size(jpeg)
        if size is None:
            raise ValueError("frame bukan JPEG yang valid")
        if size[0] * size[1] > MAX_FRAME_PIXELS or min(size) < 16:
            raise ValueError(f"ukuran frame {size[0]}x{size[1]} terlalu besar atau terlalu kecil")
        frame = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if frame is None:
            raise ValueError("frame bukan JPEG yang valid")
        if self.spec.closed:
            raise CameraClosed("kamera ditutup")
        if self.spec.enabled:
            self.channel.put(frame)
            if self.spec.closed:                      # ditutup selagi frame ini diproses: jangan biarkan tersimpan
                self.channel.clear()
        return self.live_state()

    def live_state(self) -> dict:
        with self._lock:
            return {"status": self.status, "message": self.message, "enabled": self.spec.enabled, "closed": self.spec.closed,
                    "roi": self._effective_roi(), "zone": self._zone_mode(),
                    "detector": self._detector_status(),
                    "tracks": list(self._tracks), "seq": self.events.seq,
                    "counts_today": self.events.counts_since(now().replace(hour=0, minute=0, second=0, microsecond=0))}

    def _auto_available(self) -> bool:
        return self.sidewalk is not None and self.sidewalk.available

    def _zone_mode(self) -> str:
        """'manual' bila pengguna menggambar zona, selain itu 'auto' (zona dicari model trotoar)."""
        return "manual" if self.spec.roi else "auto"

    def _effective_roi(self):
        return self.spec.roi if self.spec.roi else self._auto_roi

    def _detector_status(self) -> dict:
        st = self.detector.status()
        return {"state": st["state"], "message": st["message"]}

    def propose_zone(self) -> dict:
        """Usulan poligon trotoar dari gambar terbaru perangkat. ValueError bila belum ada gambar,
        DetectorUnavailable bila model trotoar tidak ada. `roi` None bila trotoar tidak terlihat."""
        frame = self.channel.latest()
        if frame is None:
            raise ValueError("Belum ada gambar dari perangkat ini")
        if self.sidewalk is None or not self.sidewalk.available:
            raise DetectorUnavailable("Model trotoar tidak ditemukan. Tandai zona secara manual.")
        out = self.sidewalk.propose(frame)
        return out or {"roi": None, "coverage": 0.0,
                       "message": "Trotoar tidak terlihat jelas di gambar ini. Tandai zona secara manual."}

    def info(self, admin: bool = False) -> dict:
        """Keadaan kamera. `admin` (pusat) menambahkan IP penanda; perangkat lain tidak pernah melihatnya."""
        counts = self.events.counts_since(now().replace(hour=0, minute=0, second=0, microsecond=0))
        with self._lock:
            spec = self.spec
            last = self.events.records[-1] if self.events.records else None
            out = {
                "id": spec.id, "name": spec.name, "roi": self._effective_roi(), "zone": self._zone_mode(),
                "auto_available": self._auto_available(), "settings": spec.settings,
                "enabled": spec.enabled, "closed": spec.closed, "created": spec.created,
                "status": self.status, "message": self.message, "detector": self._detector_status(),
                "fps": round(self.fps, 1), "size": list(self.size) if self.size else None,
                "uptime_s": round(time.time() - self.connected_since) if self.connected_since else None,
                "counts_today": counts, "seq": self.events.seq, "detail": spec.detail,
                "last_event": ({"no": last["no"], "kind": last["kind"], "ts": last["ts"]} if last else None),
            }
            if admin:
                out["ip"], out["ip_since"], out["ip_history"] = spec.ip, spec.ip_since, [dict(h) for h in spec.ip_history]
            return out

    # ---------------------------------------------------------------- pekerja
    def _run(self) -> None:
        while not self._stop.is_set():
            if self.spec.closed:
                self._blank()
                self._set("ditutup", "Kamera ditutup oleh pemilik perangkat")
                self._wake.wait(0.5)
                self._wake.clear()
                continue
            if not self.spec.enabled:
                self._set("jeda", "Dijeda")
                self._wake.wait(0.5)
                self._wake.clear()
                continue
            outcome = self._session()
            if outcome == "stop":
                return
            self._wake.clear()

    def _blank(self) -> None:
        """Kamera ditutup: buang gambar terakhir dan semua turunannya dari memori. Dipanggil berulang selagi tertutup,
        jadi frame yang terlambat tiba pun terhapus dalam setengah detik."""
        self.channel.clear()
        with self._lock:
            self._tracks = []
            self._auto_roi = None
            self.connected_since = None
            self.size = None
            self.fps = 0.0
            self._last_proc = None

    def _session(self) -> str:
        """Satu rangkaian pemantauan dengan satu Engine. Berakhir saat konfigurasi berubah atau dijeda."""
        spec = self.spec
        self._take("reconf")                              # mesin baru ini sudah memakai spesifikasi terbaru
        try:
            cfg = Config.from_overrides(spec.settings)
        except ValueError:
            log.warning("perangkat %s: pengaturan tersimpan tidak valid; memakai bawaan", spec.name)
            cfg = Config()
        try:
            return self._loop(spec, cfg)
        except Exception:               # noqa: BLE001
            log.exception("perangkat %s: pemantauan berhenti karena galat", spec.name)
            self._set("menunggu", "Galat internal; memulai ulang")
            self._stop.wait(2.0)
            return "ulang"
        finally:
            self._durations.finish_all()                 # sesi berakhir (jeda, ubah area, hapus): tutup yang masih terbuka

    def _make_engine(self, roi, cfg: Config) -> Engine:
        eng = Engine(roi, self.detector, cfg)
        eng.header_fn = lambda t: (f"{_ascii(self.spec.name)}  {datetime.now():%Y-%m-%d %H:%M:%S}  "
                                   f"P:{eng.counts['parkir']} N:{eng.counts['naik_trotoar']}")
        return eng

    def _loop(self, spec: CameraSpec, cfg: Config) -> str:
        cap = self.channel
        wall0 = time.monotonic()
        last_proc = -1e9
        got = False
        errors = 0
        self._tracks = []
        self._auto_roi = None
        engine = self._make_engine(spec.roi, cfg) if spec.roi else None          # zona manual
        auto = AutoZone(self.sidewalk) if engine is None and self._auto_available() else None
        self._set("menunggu", "Menunggu gambar dari perangkat")

        while True:
            if self._stop.is_set():
                return "stop"
            if not self.spec.enabled or self.spec.closed or self._take("reconf"):
                return "ulang"
            if not cap.grab():
                # Perangkat berhenti mengirim (layar terkunci, tab ditutup): tunggu. Bila perangkat kembali,
                # pemantauan lanjut dari sana.
                if got and time.monotonic() - cap.last_push > 3.0:
                    got = False
                    self.connected_since = None
                    self._set("menunggu", "Perangkat berhenti mengirim gambar. Buka lagi aplikasi ini.")
                continue

            now_m = time.monotonic()
            if now_m - last_proc < 1.0 / cfg.target_fps:
                continue
            last_proc = now_m
            frame = cap.retrieve()
            if frame is None:
                continue
            if not got:
                got = True
                self.connected_since = time.time()
                if engine is not None:
                    engine.reset()                        # setelah jeda panjang, jejak lama tidak berlaku
            self._note_frame(frame)

            st = self.detector.status()
            if st["state"] != "siap":                     # model belum dimuat, atau gagal dimuat
                with self._lock:
                    self._tracks = []
                self._set("model_galat" if st["state"] == "galat" else "memuat", st["message"] or "Memuat model YOLO")
                continue

            if auto is not None:                          # zona otomatis: dicari dan diperbarui sendiri
                busy = engine is not None and any(v["in_roi"] for v in engine.last.get("tracks", ()))
                if not busy and auto.due(now_m):          # kendaraan di zona menutupi trotoar: jangan ubah zona saat itu
                    try:
                        changed, roi = auto.update(frame, now_m)
                    except Exception as e:                # noqa: BLE001 - model trotoar rusak: berhenti mencoba di sesi ini
                        log.warning("perangkat %s: zona otomatis dimatikan: %s", self.spec.name, e)
                        auto = None
                        self._set("perlu_area", "Model trotoar tidak bisa dipakai. Tandai zona secara manual.")
                        continue
                    if changed:
                        with self._lock:
                            self._auto_roi = roi
                        if roi is None:                   # trotoar hilang dari gambar (kamera berpaling)
                            self._durations.finish_all()
                            engine = None
                        elif engine is None:
                            engine = self._make_engine(roi, cfg)
                        else:
                            engine.set_roi(roi)
            if engine is None:
                with self._lock:
                    self._tracks = []
                if auto is None:
                    self._set("perlu_area", "Tandai area trotoar untuk mulai memantau")
                else:
                    self._set("mencari_trotoar", "Arahkan kamera ke trotoar. Zona dibuat otomatis.")
                continue
            try:
                result = engine.process(frame, now_m - wall0)
                errors = 0
            except Exception:           # noqa: BLE001 - satu frame buruk tidak boleh mematikan pemantauan
                errors += 1
                log.exception("perangkat %s: gagal memproses frame", self.spec.name)
                if errors >= 20:
                    self._set("menunggu", "Terlalu banyak galat saat memproses frame; memulai ulang")
                    return "ulang"
                continue
            self._apply(result, engine)

    def _note_frame(self, frame: np.ndarray) -> None:
        t = time.monotonic()
        with self._lock:
            self.size = (frame.shape[1], frame.shape[0])
            if self._last_proc is not None and t > self._last_proc:
                inst = 1.0 / (t - self._last_proc)
                self.fps = inst if self.fps == 0 else 0.9 * self.fps + 0.1 * inst
            self._last_proc = t

    def _apply(self, res, engine: Engine) -> None:
        self._set("memantau", "")
        W, H = engine.size
        with self._lock:
            self._tracks = [{"id": v["id"], "box": [v["bbox"][0] / W, v["bbox"][1] / H, v["bbox"][2] / W, v["bbox"][3] / H],
                             "state": v["state"], "dwell": round(v["dwell"], 1), "label": v["label"]} for v in res.tracks]
        for ev in res.events:
            rec = self.events.append(ev.as_dict(), ev.snapshot)
            self._durations.begin(ev.track_id, ev.kind, rec["no"], ev.t_start, ev.t)
            log.info("perangkat %s: %s (kejadian #%d)", self.spec.name, ev.kind, rec["no"])
        self._durations.update({v["id"] for v in res.tracks if v["in_roi"]}, res.t)


# ====================================================================== manajer
class CameraManager:
    def __init__(self, data_root: str | Path, retention_days: int = 30, max_events: int = 5000,
                 detector=None, sidewalk: SidewalkSegmenter | None = None, max_devices: int = DEFAULT_MAX_DEVICES):
        if max_devices < 1:
            raise ValueError("max_devices harus minimal 1")
        self.max_devices = max_devices
        self.detector = detector if detector is not None else VehicleDetector()
        self.sidewalk = sidewalk
        self.root = Path(data_root) / "devices"
        self.root.mkdir(parents=True, exist_ok=True)
        self.file = Path(data_root) / "devices.json"
        self.retention_days, self.max_events = retention_days, max_events
        self._cams: dict[str, Camera] = {}
        self._lock = threading.RLock()
        self._stop = threading.Event()

    # ------------------------------------------------------------------- mulai
    def start(self) -> None:
        loader = getattr(self.detector, "start_loading", None)
        if loader is not None:
            loader()                                      # model dimuat di latar; kamera menampilkan "memuat" sampai siap
        if self.file.exists():
            try:
                items = json.loads(self.file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                log.warning("%s rusak; perangkat tidak dipulihkan", self.file.name)
                items = []
            for item in items if isinstance(items, list) else []:
                try:
                    spec = CameraSpec.from_dict(item)
                except (TypeError, ValueError, AttributeError):
                    continue
                cam = Camera(spec, self.root, self.detector, self.sidewalk)
                self._cams[spec.id] = cam
                cam.start()
        threading.Thread(target=self._janitor, name="cam-janitor", daemon=True).start()

    def shutdown(self) -> None:
        self._stop.set()
        with self._lock:
            cams = list(self._cams.values())
        for cam in cams:
            cam.stop()

    def _save(self) -> None:
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps([asdict(c.spec) for c in self._cams.values()], ensure_ascii=False, indent=1),
                       encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)              # kunci perangkat mengenali pemiliknya: batasi pembacaan
        except OSError:
            pass
        tmp.replace(self.file)

    def _janitor(self) -> None:
        while not self._stop.is_set():
            cutoff = now() - timedelta(days=self.retention_days)
            with self._lock:
                cams = list(self._cams.values())
            for cam in cams:
                try:
                    n = cam.events.prune(cutoff, self.max_events)
                    if n:
                        log.info("perangkat %s: %d kejadian lama dihapus", cam.spec.name, n)
                except OSError:
                    log.exception("gagal merapikan kejadian %s", cam.spec.name)
            self._stop.wait(6 * 3600)

    # ------------------------------------------------------------------- akses
    def get(self, cid: str) -> Camera | None:
        with self._lock:
            return self._cams.get(cid)

    def list(self) -> list[Camera]:
        with self._lock:
            return list(self._cams.values())

    def by_key(self, key: str | None) -> Camera | None:
        """Kamera milik pemegang kunci perangkat `key`, atau None. Kunci dibandingkan dengan waktu tetap."""
        if not DEVICE_KEY.fullmatch(str(key or "")):
            return None
        found = None
        with self._lock:
            for cam in self._cams.values():
                if hmac.compare_digest(cam.spec.device, key):
                    found = cam
        return found

    def note_ip(self, cam: Camera, ip: str) -> None:
        """Catat IP terakhir perangkat sebagai penanda untuk pusat dan ingat IP sebelumnya (paling banyak MAX_IP_HISTORY,
        satu entri per IP). Ditulis ke disk hanya saat IP-nya berubah."""
        if not ip or cam.spec.ip == ip or parse_ip(ip) is None:
            return
        with self._lock:
            spec = cam.spec
            if spec.ip == ip or self._cams.get(spec.id) is not cam:    # sudah tercatat, atau baru dihapus
                return
            stamp = now().isoformat(timespec="seconds")
            history = [h for h in spec.ip_history if h["ip"] != ip]          # IP sekarang tidak pernah ada di riwayat
            if spec.ip:
                history.insert(0, {"ip": spec.ip, "since": spec.ip_since, "until": stamp})
            cam.reconfigure(replace(spec, ip=ip, ip_since=stamp, ip_history=history[:MAX_IP_HISTORY]), restart=False)
            self._save_quietly(cam, "IP")

    def note_detail(self, cam: Camera, detail) -> None:
        """Perbarui keterangan perangkat dari peramban. Kosong atau tidak sah tidak menghapus yang sudah ada."""
        detail = _clean_detail(detail)
        if not detail or cam.spec.detail == detail:
            return
        with self._lock:
            if cam.spec.detail == detail or self._cams.get(cam.spec.id) is not cam:
                return
            cam.reconfigure(replace(cam.spec, detail=detail), restart=False)
            self._save_quietly(cam, "keterangan")

    def _save_quietly(self, cam: Camera, what: str) -> None:
        try:
            self._save()
        except OSError:
            log.exception("gagal menyimpan %s perangkat %s", what, cam.spec.name)

    def register(self, key: str, name: str = "", detail: str = "") -> tuple[Camera, bool]:
        """Kamera milik perangkat dengan kunci `key`; dibuat bila belum ada. Mengembalikan (kamera, baru?).

        Nama bawaan dari peramban hanya dipakai saat pertama kali; sesudah itu nama yang diubah pemilik tetap."""
        if not DEVICE_KEY.fullmatch(str(key or "")):
            raise ValueError("kunci perangkat tidak valid")
        with self._lock:
            for cam in self._cams.values():
                if cam.spec.device == key:
                    return cam, False
            freed = [c for c in self._cams.values() if c.idle_slot(ABANDONED_AFTER)]       # sisa sesi lama: tidak berisi apa pun
            for c in freed:
                del self._cams[c.spec.id]
            full = None
            if len(self._cams) >= self.max_devices:
                idle = sorted((c for c in self._cams.values() if c.idle_slot()), key=lambda c: c.spec.created)
                if idle:
                    freed.append(self._cams.pop(idle[0].spec.id))       # slot terlama yang kosong dipakai ulang
                else:
                    full = ValueError(f"Batas {self.max_devices} perangkat tercapai dan semuanya masih terpakai. Di laptop yang "
                                      "menjalankan server, buka Setelan lalu hapus perangkat yang tidak dipakai, atau jalankan "
                                      "ulang dengan --max-devices yang lebih besar.")
            cam = None
            if full is None:
                try:
                    base = _clean_name(name)
                except ValueError:
                    base = "Perangkat"
                taken = {c.spec.name for c in self._cams.values()}
                final, n = base, 1
                while final in taken:                          # nama kembar menyulitkan membaca laporan
                    n += 1
                    final = f"{base[:36]} {n}"
                spec = CameraSpec(id=new_id(), device=key, name=final, created=now().isoformat(timespec="seconds"),
                                 detail=_clean_detail(detail))
                cam = Camera(spec, self.root, self.detector, self.sidewalk)
                self._cams[spec.id] = cam
            if cam is not None or freed:
                self._save()                                       # juga bila hanya membersihkan, lalu menolak
        for gone in freed:
            gone.stop()
            shutil.rmtree(gone.dir, ignore_errors=True)
        if full is not None:
            raise full
        cam.start()
        return cam, True

    def update(self, cid: str, data: dict) -> Camera | None:
        with self._lock:
            cam = self._cams.get(cid)
            if cam is None:
                return None
            spec = apply_changes(cam.spec, data)
            if "name" in data and any(c.spec.name == spec.name for c in self._cams.values() if c is not cam):
                raise ValueError("sudah ada perangkat dengan nama itu")
            old, new = asdict(cam.spec), asdict(spec)
            if new != old:
                light = {"name", "enabled", "closed"}     # tidak perlu membangun ulang mesin; pekerja memeriksa tiap putaran
                cam.reconfigure(spec, restart=any(new[k] != old[k] for k in new if k not in light))
                self._save()
            return cam

    def delete(self, cid: str) -> bool:
        with self._lock:
            cam = self._cams.pop(cid, None)
            if cam is None:
                return False
            self._save()
        cam.stop()
        shutil.rmtree(cam.dir, ignore_errors=True)
        return True

    # ---------------------------------------------------------------- kejadian
    def feed(self, limit: int = 50, offset: int = 0, kind: str | None = None, cams: list[Camera] | None = None) -> list[dict]:
        """Kejadian perangkat, terbaru dulu (`cams` membatasi perangkat yang boleh dilihat; bawaannya semua). Paginasi
        `offset` (kursor waktu bisa melewatkan dua kejadian yang jatuh pada detik yang sama di batas halaman)."""
        rows: list[tuple[datetime, dict]] = []
        for cam in (self.list() if cams is None else cams):
            for dt, r in cam.events.pairs():
                if kind is None or r["kind"] == kind:
                    rows.append((dt, {**r, "camera": {"id": cam.spec.id, "name": cam.spec.name},
                                      "snapshot_url": (f"/api/cams/{cam.spec.id}/{r['snapshot']}" if r["snapshot"] else None)}))
        rows.sort(key=lambda x: (x[0], x[1]["no"]), reverse=True)
        return [r for _, r in rows[offset:offset + limit]]

    def report(self, periode: str, camera_id: str | None = None, at: datetime | None = None,
               cams: list[Camera] | None = None) -> dict:
        """Laporan ringkasan atas `cams` (bawaannya semua perangkat). ValueError bila periode tidak dikenal, KeyError
        bila perangkat yang diminta tidak ada di antara `cams`."""
        cams = self.list() if cams is None else list(cams)
        if camera_id is not None:
            cams = [c for c in cams if c.spec.id == camera_id]
            if not cams:
                raise KeyError(camera_id)
        entries = [(c.spec.id, c.spec.name, c.events.pairs()) for c in cams]
        return compute_report(entries, periode, at or now(), camera_id)

    def csv(self, cams: list[Camera] | None = None) -> str:
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["waktu", "perangkat", "jenis", "alasan", "nomor", "durasi_detik"])
        for r in reversed(self.feed(limit=100000, cams=cams)):
            w.writerow([_cell(c) for c in (r["ts"], r["camera"]["name"], r["label"], r["reason"], r["no"],
                                           r.get("durasi_s", ""))])
        return out.getvalue()
