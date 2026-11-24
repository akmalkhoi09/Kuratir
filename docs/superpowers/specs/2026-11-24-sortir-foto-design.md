# Design Spec: Aplikasi Desktop Windows Sortir Foto Event

**Date:** 2026-11-24  
**Workspace:** `D:\Aplikasi\Sortir foto`  
**Status:** Ready for approval (builder check passed)

---

## 1. Intent & Why

Fotografer event sering pulang dengan **ribuan file foto** dalam sekali acara — campuran RAW dari berbagai merek kamera dan JPG (bisa hanya RAW, hanya JPG, atau pasangan keduanya), tersimpan di folder lokal maupun drive eksternal (HDD eksternal / SD card).

Sortir manual ribuan file satu per satu sangat lambat. Aplikasi ini memisahkan foto secara otomatis dan cepat ke **3 folder (`bagus`, `ragu`, `kurang`)** dengan operasi **move**, sehingga pengguna bisa fokus review manual hanya pada hasil sortir dan **menghapus sendiri** foto di folder `kurang` secara aman.

---

## 2. Goals, Non-Goals, & Anti-Goals

### Goals
- Mendukung foto **RAW multi-kamera** (`.cr2`, `.cr3`, `.nef`, `.nrw`, `.arw`, `.srf`, `.sr2`, `.raf`, `.orf`, `.rw2`, `.dng`, `.pef`, `.srw`, `.3fr`, `.x3f`, `.kdc`, `.dcr`, `.mrw`, `.iiq`) dan **JPG** (`.jpg`, `.jpeg`), case-insensitive.
- Membaca dari **folder lokal maupun drive eksternal** (USB HDD / SD card / flash drive), dengan opsi menyertakan subfolder.
- Mendeteksi 4 kriteria kualitas secara offline di CPU:
  1. **Kemungkinan duplikat / burst**
  2. **Wajah tidak terlihat jelas**
  3. **Blur (out-of-focus / soft)**
  4. **Shaky (motion blur / goyang kamera)**
- Memindahkan file otomatis (**move**) ke 3 folder: `bagus`, `ragu`, `kurang`.
- Menyediakan **Undo 1 klik** untuk mengembalikan hasil pemindahan sesi terakhir, serta tombol **Batal** yang aman di tengah jalan.
- Cukup cepat untuk ribuan foto (memanfaatkan preview JPEG tertanam di file RAW + pemrosesan paralel multi-core).

### Non-Goals
- Galeri thumbnail / layar review manual di dalam aplikasi (pengguna memilih alur langsung-move lalu review di Windows Explorer / Lightroom / viewer sendiri).
- Editing foto, konversi RAW-to-JPG, atau penulisan rating XMP/Lightroom catalog.
- Face recognition (mengenali identitas orang — hanya menilai *kejelasan* wajah yang ada).
- Cloud sync atau fitur berbasis internet saat runtime.

### Anti-Goals (Hal yang Dianggap Gagal Total)
- **TIDAK PERNAH menghapus file foto pengguna** (folder `kurang` hanya dipindah; penghapusan selalu manual oleh pengguna).
- **TIDAK membuat file rusak/hilang** jika proses dibatalkan atau drive eksternal tercabut saat pemindahan lintas drive.
- **TIDAK menghukum foto bokeh bagus** (background blur tapi wajah/subjek tajam tidak boleh jatuh ke `kurang`).
- **TIDAK menghukum foto event tanpa wajah** (dekorasi, panggung, makanan, venue tetap dinilai dari ketajaman subjek & shaky, bukan gagal karena tidak ada wajah).

---

## 3. Approaches Considered

Lingkungan terpasang di mesin Windows: **Python 3.13.0** (`tkinter 8.6`, 12 CPU threads) dan **Node 24**. Tidak ada .NET SDK atau Rust.

1. **Pendekatan A — Python + CustomTkinter + OpenCV + `rawpy` *(Dipilih pengguna)***
   - **Cara kerja:** `rawpy` (LibRaw C++) mengekstrak preview JPEG tertanam di header RAW tanpa full demosaic; `opencv-python` + `numpy` menganalisis blur, shaky, wajah (YuNet ONNX offline), dan perceptual hash duplikat secara paralel multi-core; UI memakai `customtkinter`.
   - **Trade-off:** Cepat, ringan, dependensi kecil, pas untuk alur langsung-move; ukuran `.exe` standalone relatif ringkas (~90–120 MB). Kurang ideal jika suatu saat ingin membangun galeri ribuan thumbnail berat (saat ini di luar scope).
2. **Pendekatan B — Python + PySide6 (Qt) + OpenCV + `rawpy` *(Ditolak)***
   - Mesin analisis identik dengan A, tetapi membawa runtime Qt yang jauh lebih berat (~180–220 MB `.exe`) — tidak sepadan untuk UI form + progress bar.
3. **Pendekatan C — Electron (Node.js) + Python worker *(Ditolak)***
   - Tetap butuh Python/LibRaw/OpenCV di belakang karena ekosistem Node lemah untuk RAW multi-kamera & CV offline; dobel runtime, boros RAM, dan lebih rumit dirawat.

---

## 4. Functional Behavior & Decisions

### 4.1 Input Discovery & RAW+JPG Pairing
- **Scan folder sumber:** opsi checkbox `Sertakan subfolder` (default: aktif).
- **Folder yang selalu diabaikan saat scan:** folder output (`bagus`, `ragu`, `kurang`) serta folder sistem Windows (`$RECYCLE.BIN`, `System Volume Information`, folder tersembunyi berawalan `.`).
- **Pairing & file pendamping (keputusan desain / call kita):**
  - File dengan nama dasar (stem, case-insensitive) sama di **folder induk yang sama** (misal `DSC001.ARW` + `DSC001.JPG`) diperlakukan sebagai **1 unit**. Analisis memakai JPG (lebih cepat), dan saat move keduanya dipindahkan bersama ke folder kategori yang sama agar pasangan tidak terpecah. File RAW-only atau JPG-only diproses normal sebagai unit tunggal.
  - File **sidecar** yang sudah ada di folder induk yang sama dengan stem cocok (`.xmp`, `.thm`, `.aae`, `.dop`) otomatis ikut dibundel dalam unit foto yang sama — ikut dipindah, diberi suffix `_1`/`_2` yang sinkron jika ada tabrakan nama, dan ikut dikembalikan saat Undo. (Aplikasi tetap tidak membuat/menulis file `.xmp` baru.)

### 4.2 Fast Image Loading (Multi-Camera RAW & JPG)
- **JPG:** baca via OpenCV (`cv2.imdecode` dari buffer agar aman untuk path Unicode/spasi Windows) + hormati orientasi EXIF jika perlu, lalu resize sehingga sisi terpanjang = `1024 px` (skala seragam agar threshold blur/wajah/shaky konsisten lintas kamera 12MP–60MP).
- **RAW:** buka lewat `rawpy.imread(path)` → `extract_thumb()`:
  - `ThumbFormat.JPEG`: decode byte JPEG langsung (sangat cepat, <15 ms per file).
  - `ThumbFormat.BITMAP`: konversi array RGB langsung.
  - Tanpa thumbnail / `LibRawNoThumbnailError`: fallback ke `postprocess(half_size=True, use_camera_wb=True, output_bps=8)`.
  - Setelah dapat gambar RGB/BGR, resize sisi terpanjang ke `1024 px`.
- **File korup / gagal baca:** jangan hentikan batch. Catat error di log dan arahkan ke folder `ragu` dengan alasan `gagal baca / korup` (file tetap aman).

### 4.3 Analisis 4 Kriteria & Klasifikasi (`bagus` / `ragu` / `kurang`)

Semua kriteria dapat dicentang/matikan secara terpisah di UI (default: keempatnya aktif). Pengguna memilih 1 dari 3 preset sensitivitas: **`Longgar`**, **`Normal`** *(default)*, **`Ketat`**.

1. **Deteksi Wajah Tidak Jelas (`wajah`)**
   - Menggunakan **OpenCV `FaceDetectorYN` (YuNet ONNX ~230 KB, offline, dibundel di folder `assets/`)**, dengan fallback otomatis ke Haar Cascade bawaan OpenCV jika model tidak tersedia.
   - **Filter wajah latar belakang & agregasi multi-wajah (keputusan desain / call kita):**
     - Abaikan wajah sangat kecil (< 2,5% tinggi frame) DAN abaikan wajah yang tingginya `< 50%` dari wajah terbesar di frame (melindungi foto candid bokeh di mana ada tamu latar belakang yang masih agak besar tapi bukan subjek utama). Ambil hingga 3 wajah co-subject yang lolos filter.
     - Jika ada beberapa co-subject dan **wajah terbesar/utama tajam** sementara ada co-subject lain buram/gelap → turunkan maksimal ke **`ragu`** (tidak pernah langsung `kurang`), agar pengguna cek ulang manual. Hanya masuk **`kurang`** jika wajah utama / seluruh co-subject utama benar-benar buram/gelap/tidak jelas.
   - **Penilaian kejelasan tiap wajah utama:**
     - Ketajaman ROI wajah (Laplacian variance pada crop wajah).
     - Visibilitas / eksposur ROI wajah (rata-rata luminance terlalu gelap / terlalu terang silau, serta standar deviasi kontras sangat rendah).
     - Confidence deteksi YuNet (rendah + ROI lunak = wajah tertutup / menoleh ekstrem / buram).
   - **Tanpa wajah terdeteksi:** status wajah = `N/A` (netral, tidak dihukum).

2. **Deteksi Blur (`blur`)**
   - Mengukur ketajaman dengan kombinasi Laplacian variance + Tenengrad (gradien Sobel).
   - **Perlindungan bokeh:**
     - Jika ada wajah utama terdeteksi → skor blur ditentukan dari **ketajaman area wajah utama** (bukan latar belakang).
     - Jika tidak ada wajah terdeteksi → bagi frame menjadi grid 4×4 (16 patch), ambil rata-rata **3 patch tertajam** sehingga foto benda/dekorasi dengan bokeh tetap dianggap tajam.

3. **Deteksi Shaky / Motion Blur (`shaky`)**
   - Mengukur blur berarah (anisotropy) menggunakan perbandingan energi spektrum FFT 2D / gradien berarah antar-orientasi (0°, 45°, 90°, 135°) dikombinasikan dengan penurunan energi frekuensi tinggi.
   - Membaca EXIF `ExposureTime` bila tersedia: shutter pelan (misal `> 1/30 dtk`) memberi bobot tambahan pada kasus shaky yang borderline, tanpa otomatis menjatuhkan foto tajam yang dipotret dengan tripod/IBIS.

4. **Deteksi Kemungkinan Duplikat / Burst (`duplikat`)**
   - Tiap unit foto menghasilkan **64-bit perceptual hash (`dHash`)** + timestamp EXIF (`DateTimeOriginal`, fallback `mtime`).
   - Dijalankan pada **Fase 2** (setelah seluruh foto selesai dianalisis paralel):
     - Kelompokkan foto dengan Hamming distance `dHash <= ambang_burst` dalam jendela waktu berdekatan (burst event), ATAU `dHash <= ambang_identik` tanpa batas waktu (menangkap duplikat lintas folder / copy ganda).
     - Dalam tiap grup duplikat, hitung skor kualitas gabungan (ketajaman + kejelasan wajah − penalti shaky).
     - **Prioritas RAW lintas subfolder (keputusan desain / call kita):** jika dalam grup duplikat identik (`dHash <= ambang_identik`) terdapat RAW dan JPG terpisah dari subfolder berbeda (misal kamera dual-slot `Slot1/RAW` + `Slot2/JPG`), **RAW diprioritaskan menjadi pemenang #1** selama kualitasnya tidak parah, sehingga file master RAW tidak pernah kalah dari salinan JPG yang lebih tajam karena sharpening kamera lalu berakhir di `kurang`.
     - **Foto terbaik #1** mempertahankan hasil evaluasi kualitasnya (misal tetap `bagus`).
     - Sisa foto dalam grup diturunkan: masuk **`kurang`** jika nyaris identik dan kualitasnya jelas lebih rendah dari #1; masuk **`ragu`** jika kualitasnya tipis/dekat dengan #1 (sehingga pengguna bisa cek ulang ekspresi wajah).

5. **Aturan Keputusan Akhir Kategori**
   - **`kurang`**: kena tingkat parah pada salah satu kriteria aktif (blur parah, shaky parah, wajah utama sangat buram/gelap, atau duplikat identik yang jelas kalah tajam).
   - **`ragu`**: kena tingkat sedang/borderline pada kriteria aktif, atau runner-up duplikat yang masih mirip kualitasnya, atau file gagal dibaca/korup.
   - **`bagus`**: lolos bersih semua kriteria aktif (atau foto #1 terbaik dalam grup burst yang lolos kualitas).

### 4.4 Output Folders, Safe Move, & Undo
- **Lokasi output (keputusan desain, disetujui user secara default):**
  - Default: buat 3 folder `bagus`, `ragu`, `kurang` langsung di dalam **folder sumber** → `move` di drive yang sama berlangsung instan (rename metadata, 0 copy).
  - Opsional: pengguna bisa pilih **folder tujuan lain** lewat radio button + browse.
- **Struktur folder output (keputusan desain):** file ditaruh **datar (flat)** di dalam `bagus/`, `ragu/`, `kurang/` agar mudah langsung dibuka dan disortir ulang di Windows Explorer/Lightroom. Jika ada tabrakan nama file (misal dari subfolder berbeda), tambahkan suffix `_1`, `_2`, dst secara konsisten untuk pasangan RAW+JPG.
- **Pemindahan aman (local & external drive):**
  - Satu drive: `os.replace()` (instan & atomik).
  - Beda drive: salin ke file sementara `.<nama>.part` di tujuan → verifikasi ukuran byte cocok → `os.replace()` ke nama final → baru hapus file sumber. Jika gagal/dibatalkan, hapus `.part` dan file sumber tetap utuh.
- **Manifest Undo & Log Sesi:**
  - Setiap operasi move langsung dicatat (append-only JSONL) ke `sortir_undo.jsonl` di folder output (dan path manifest terakhir disimpan di `%LOCALAPPDATA%\SortirFoto\last_session.json`) agar **Undo tetap jalan meski dibatalkan di tengah jalan atau aplikasi ditutup lalu dibuka lagi**.
  - Saat **Undo Terakhir** diklik: baca manifest secara terbalik, kembalikan tiap file ke path aslinya (buat ulang subfolder asal jika perlu; jangan timpa jika sudah ada file di path asal; lewati dengan aman jika file di `kurang` sudah telanjur dihapus manual oleh pengguna).
  - Buat juga ringkasan `sortir_log_YYYYMMDD_HHMMSS.csv` di folder output berisi: `filename, category, reasons, blur_score, shaky_score, face_score, duplicate_of, original_path, dest_path`.

### 4.5 Arsitektur Pipeline & Performa (Ribuan Foto)
Tiga fase berurutan untuk keseimbangan CPU & I/O drive eksternal:
1. **Fase 1 — Scan & Analisis Paralel:** `ProcessPoolExecutor` dengan jumlah worker adaptif (default `min(6, max(2, cpu_count - 2))` — cukup cepat memanfaatkan multi-core tanpa membuat antrean seek harddisk eksternal melambat). Mengirim progres ke UI via queue.
2. **Fase 2 — Clustering Duplikat & Penentuan Kategori:** berjalan di main thread (hitungan milidetik untuk ribuan hash).
3. **Fase 3 — Eksekusi Move Sekuensial:** dijalankan berurutan agar I/O drive eksternal stabil & manifest undo konsisten. Jika user menekan **Batal**, hentikan bersih setelah file saat ini selesai dipindah; tombol **Undo Terakhir** langsung aktif untuk file yang sudah telanjur pindah.

### 4.6 Desktop UI (CustomTkinter)
Jendela tunggal Windows yang bersih & responsif (worker di background thread, UI poll queue tiap ~100 ms):
- **Baris Folder Sumber:** input path + tombol `Pilih Folder...` + checkbox `Sertakan subfolder`.
- **Baris Tujuan Output:** radio `Di dalam folder sumber (instan)` vs `Folder lain` + input path + tombol `Pilih...`.
- **Kriteria Aktif:** 4 checkbox (`Duplikat`, `Wajah tidak jelas`, `Blur`, `Shaky`).
- **Sensitivitas:** segmented button (`Longgar` | `Normal` | `Ketat`).
- **Tombol Aksi:** `Mulai Sortir`, `Batal`, `Undo Terakhir`.
- **Status & Progres:** label fase aktif, progress bar + persentase, hitungan `diproses / total`, kecepatan (`foto/dtk`) + estimasi sisa waktu, kartu ringkas jumlah `Bagus` / `Ragu` / `Kurang`.
- **Tombol Hasil:** `Buka Bagus`, `Buka Ragu`, `Buka Kurang` (membuka Windows Explorer via `os.startfile`).
- **Log Ringkas:** kotak teks scrollable menampilkan peringatan/ringkasan akhir.

---

## 5. Packaging & Cara Menjalankan

- Dijalankan langsung lewat `SortirFoto.bat` (memakai Python virtual environment lokal `.venv` di folder proyek).
- Disediakan skrip `build_exe.ps1` (PyInstaller) untuk membangun `SortirFoto.exe` standalone Windows (termasuk bundling model YuNet ONNX + aset CustomTkinter).

---

## 6. Left to the Builder

Hal berikut diserahkan kepada implementer saat menyusun plan & kode:
- Struktur folder/modul internal (misal `src/sortir_foto/...`) dan desain test suite (`pytest` dengan fixture gambar sintetis: tajam, Gaussian blur, motion blur, bokeh, wajah jelas/buram/gelap, duplikat, pasangan RAW+JPG, safe move + cancel + undo).
- Kalibrasi angka threshold eksak untuk preset `Longgar`, `Normal`, `Ketat` (wajib terpusat di satu konfigurasi agar mudah di-tune dan teruji terhadap fixture sintetis).
- Detail estetika visual CustomTkinter (palet warna dark/light, ukuran jendela, tipografi, spacing).
- Mekanisme download/penyimpanan model `face_detection_yunet_2023mar.onnx` ke `assets/` saat setup proyek.
