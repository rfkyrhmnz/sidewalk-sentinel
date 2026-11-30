# Melatih YOLO dengan footage sendiri

Tutor ini membawa Anda dari footage lapangan sampai model baru yang bisa dipasang di aplikasi (`--weights`). Semua perintah
dijalankan di PowerShell dari folder utama proyek (yang berisi `main.py`), di lingkungan Python yang sama dengan aplikasi.

## 0. Baca dulu: apa yang realistis

- Footage yang ada sekarang kecil (37 gambar dari 3 lokasi, banyak yang nyaris kembar). Pedoman Ultralytics untuk model
  produksi: sekitar 1500 gambar per kelas. Dengan data sekecil ini model hanya membaik di tempat yang mirip dengan footage.
- Pelatihan bukan tuas pertama. Frame HP tegak (640x1138) masuk model sebagai 360x640 karena `imgsz` 640 berlaku untuk sisi
  terpanjang, dan model terkecil (`yolo11n`) memang lemah pada objek kecil. Mencoba `--weights yolo11s.pt` dan menaikkan
  `imgsz` sering memberi hasil lebih besar daripada melatih; langkah 3 dan 5 mengukurnya dengan footage Anda.
- Label menentukan segalanya. Label otomatis dari model besar ("guru") membuat murid meniru guru, bukan kenyataan.
  Angka ukur baru bermakna bila dihitung terhadap label yang Anda koreksi sendiri.
- Pelatihan tidak memperbaiki pelacakan. Pelacak di `sidewalk_sentinel\tracker.py` adalah pelacak centroid sederhana; bobot
  YOLO yang lebih baik hanya membuat kotak lebih stabil.

## 1. Persiapan

```powershell
pip install -r requirements.txt
python -c "import torch; print('GPU:', torch.cuda.is_available())"
```

Tanpa GPU pelatihan tetap jalan di CPU (lebih lambat; dengan data sekecil ini biasanya menit sampai puluhan menit, belum
diukur). Bila terlalu lambat, pakai Colab (langkah 9). Model `yolo11x.pt` (guru, sekitar 110 MB) diunduh ultralytics saat
pertama dipakai, jadi butuh internet.

## 2. Taruh footage

Ekstrak `footage_latih.zip` ke folder `latih\footage` sehingga isinya:

```
latih\footage\gambar\            gambar 1080 px (untuk melabel)
latih\footage\gambar_deploy\     gambar yang sama, 640 px JPEG 70 (persis yang diterima server; untuk melatih dan mengukur)
latih\footage\urutan_5fps\       frame video pada 5 fps (untuk menguji pelacak nanti)
latih\footage\manifest.csv       lokasi (A malam, B lapak siang, C trotoar bermural), kondisi, catatan isi tiap berkas
```

Folder ini tidak ikut git (`.gitignore`): footage memuat wajah dan plat nomor. Jangan dibagikan tanpa diburamkan.

## 3. Cek cepat tanpa label dan tanpa latihan

```powershell
python tools\uji_deteksi.py latih\footage\gambar_deploy\IMG_5055.jpg --weights yolo11s.pt
python tools\uji_deteksi.py latih\footage\gambar_deploy\IMG_5060_f001.jpg --weights yolo11s.pt
python tools\uji_deteksi.py latih\footage\gambar_deploy\IMG_3313.jpg --weights yolo11s.pt
```

Alat ini mencoba tiga ukuran masukan dan tiga ambang, lalu menulis kombinasi mana yang membuat kendaraan terlihat.
Bila `imgsz` 960 atau 1280 jelas lebih banyak menemukan kendaraan, itu perbaikan konfigurasi (ubah `imgsz` di
`sidewalk_sentinel\config.py`), bukan perkara pelatihan.

## 4. Label

Guru melabeli semua gambar, lalu Anda meninjau dan mengoreksinya:

```powershell
python latih\latih_otomatis.py --hanya-label
```

Label tersimpan di `latih\hasil\label_guru\` (satu `.txt` per gambar, baris `kelas cx cy w h` ternormalisasi, ID kelas COCO:
0 person, 1 bicycle, 2 car, 3 motorcycle, 5 bus, 7 truck; daftar lengkap di `latih\kelas_coco.txt`). Koreksi di alat
pelabel yang bisa membuka gambar dengan label format YOLO (mis. CVAT, Label Studio, X-AnyLabeling); cara impornya berbeda
tiap alat, jadi ikuti bagian "YOLO format" di dokumentasinya. Simpan hasil koreksi di `latih\footage\label\`.

Aturan label, supaya konsisten:
- Beri kotak pada setiap kendaraan yang **Anda sendiri bisa pastikan**, termasuk yang parkir, yang jauh, dan yang terpotong
  tepi gambar. Jangan menebak objek buram; jangan juga membiarkan kendaraan yang jelas tanpa kotak.
- `motorcycle` adalah kotak badan motor; pengendaranya kotak `person` terpisah (kebiasaan COCO, sama dengan model).
- `person` untuk semua orang yang terlihat jelas: pengendara, pejalan, pedagang. Membedakan "duduk di atas motor" dari
  "berdiri di sampingnya" adalah hubungan antar objek, bukan kelas; itu urusan tahap berikutnya.
- Gambar yang memang tidak berisi objek perlu berkas `.txt` **kosong**; tanpa berkas, gambar dilewati.
- Jangan menggeser kotak agar cocok dengan keluaran model. Label harus mencerminkan kenyataan.

## 5. Ukur setelan (tanpa melatih)

Setelah label koreksi ada:

```powershell
python latih\ukur.py --gambar latih\footage\gambar_deploy --label latih\footage\label --model yolo11n.pt --imgsz 640 960 1280
python latih\ukur.py --gambar latih\footage\gambar_deploy --label latih\footage\label --model yolo11s.pt --imgsz 640 960 1280
```

Keluarannya (bentuk contoh, bukan hasil nyata):

```
=== imgsz 640, conf 0.30 ===
[kendaraan] kotak benar 120  recall 0.58  presisi 0.81  positif palsu 11
    tinggi di masukan model (px)   0-16: 2/30   16-32: 14/35   32-64: 28/30   64-128: 26/28 ...
    lokasi                         A: ...   B: ...   C: ...
    kondisi                        hujan: ...   malam: ...   siang_mendung: ...
```

Setiap sel adalah `ditemukan/jumlah kotak benar`. Bandingkan antar `imgsz` dan antar model: bila recall pita 16-32 px naik
tajam, hambatannya resolusi masukan. Ukur pada `gambar_deploy` (apa yang dilihat server) dan bandingkan dengan `gambar`.

## 6. Latih

Dengan label guru (cepat, hasilnya kesesuaian dengan guru):

```powershell
python latih\latih_otomatis.py
```

Dengan label koreksi sendiri (dianjurkan):

```powershell
python latih\latih_otomatis.py --label latih\footage\label
```

Pilihan yang sering dipakai: `--murid yolo11s.pt` (model yang akan Anda pasang di aplikasi), `--imgsz 960` (samakan dengan
`imgsz` aplikasi), `--epochs 80`, `--batch 4` (bila memori habis), `--device 0` (GPU), `--val A` (lokasi lain untuk uji).
Skrip membagi data menurut **lokasi**, bukan menurut frame, karena frame berdekatan hampir identik dan pembagian acak membuat
angka uji menipu. Bawaannya lokasi B menjadi uji, dan lokasi A dan C dipakai melatih. Bobot awal dibekukan sebagian
(`--freeze 10`) agar pengetahuan COCO tidak tertimpa data sekecil ini.

## 7. Baca hasilnya

Akhir keluaran memuat dua blok, `MURID SEBELUM` (bobot asli) dan `MURID SESUDAH` (hasil latihan), diukur pada lokasi uji.
- Pakai model baru hanya bila recall naik (terutama pita 16-32 dan 32-64 px) tanpa presisi turun tajam.
- Gambar uji hanya beberapa; selisih satu atau dua kotak adalah derau, bukan peningkatan.
- Bila `sesudah` tidak lebih baik, itu hasil yang wajar untuk data segini. Jangan dipaksa; tambah footage (langkah 10).
- Dengan label guru, angkanya adalah kesesuaian dengan guru, bukan ketepatan terhadap kenyataan.

## 8. Pasang di aplikasi

Model kendaraan dipilih dengan satu aturan untuk semua kamera: HP hanya mengirim frame, YOLO selalu berjalan di laptop.
Urutannya `--weights` bila diberikan, lalu `models\kendaraan.pt` bila ada, lalu `yolo11n.pt`. Jadi cukup memasang sekali:

```powershell
python latih\latih_otomatis.py --label latih\footage\label --pasang
python main.py --hp
```

`--pasang` menyalin bobot terbaik ke `models\kendaraan.pt` (berkas lama dicadangkan sebagai `kendaraan.lama.pt`). Sesudah itu
`python main.py` dan `python main.py --hp` memakai model baru tanpa opsi tambahan, dan aplikasi menulis di terminal bahwa ia
memakai hasil latihan Anda.

Tanpa `--pasang` aplikasi tidak berubah (jalan yang aman bila hasil ukurnya belum meyakinkan). Coba dulu tanpa memasang:

```powershell
python main.py --weights latih\hasil\latih\murid\weights\best.pt
```

Bila sudah yakin: `Copy-Item latih\hasil\latih\murid\weights\best.pt models\kendaraan.pt`.

Kembali ke model bawaan: hapus `models\kendaraan.pt`. Bila melatih dengan `--imgsz` selain 640, ubah juga `imgsz` di
`sidewalk_sentinel\config.py` agar aplikasi memakai ukuran yang sama dengan latihan.

## 9. Bila laptop lambat: Colab

1. Colab: Runtime, Change runtime type, GPU.
2. Di sel: `!git clone -b latih-yolo https://github.com/rfkyrhmnz/sidewalk-sentinel` lalu `%cd sidewalk-sentinel`
   (repositori privat butuh token; atau pindahkan folder `latih` sebagai zip lewat panel Files).
3. `!pip install -r requirements.txt`
4. Seret `footage_latih.zip` ke panel Files, lalu `!unzip -q ../footage_latih.zip -d latih/footage`
5. `!python latih/latih_otomatis.py --device 0` (tambahkan `--label ...` bila label koreksi sudah dipindahkan ke sana)
6. Unduh `latih/hasil/latih/murid/weights/best.pt` dari panel Files, lalu salin ke `models\kendaraan.pt` di laptop (langkah 8).

## 10. Menambah footage (yang paling menentukan)

- Variasi lebih penting daripada jumlah: banyak lokasi, siang, malam, hujan, jarak dekat dan jauh, sudut berbeda.
- Kasus yang belum ada di footage sekarang dan wajib dikumpulkan: kendaraan yang **melintas** di atas trotoar, pengemudi yang
  turun dan meninggalkan motor, motor parkir tanpa orang di dekatnya, dan banyak kendaraan bertumpuk.
- Rekam video, lalu ambil frame tiap 0,5 sampai 1 detik. Frame yang berdekatan hampir identik, jadi lebih baik banyak
  klip pendek di tempat berbeda daripada satu klip panjang.
- Tambahkan lokasi baru ke `manifest.csv` (kolom `lokasi`) supaya pembagian menurut lokasi tetap benar.

## Yang belum diverifikasi

- `latih_otomatis.py`, `ukur.py`, dan `bagi.py` diuji dengan detektor dan pelatih tiruan (`python -m pytest tests\test_latih.py`).
  Belum pernah dijalankan dengan YOLO sungguhan karena lingkungan pengembangan tidak punya torch atau ultralytics.
- Nama argumen pelatihan (`freeze`, `lr0`, `patience`, `batch`) mengikuti dokumentasi ultralytics; bila ada versi yang
  menolaknya, pesan galatnya menunjuk argumen yang bermasalah.
- Lamanya pelatihan di CPU dan keuntungan nyata dari fine-tune pada footage ini belum diukur.
