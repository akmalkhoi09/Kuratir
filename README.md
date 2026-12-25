<p align="left">
  <img src="assets/kuratir_icon.png" alt="Logo Kuratir" width="64" height="64">
</p>

# Kuratir

Aplikasi desktop Windows untuk menyortir ribuan foto RAW multi-kamera dan JPG secara otomatis ke 3 folder (**`bagus`**, **`ragu`**, **`kurang`**) tanpa menghapus file asli, dilengkapi jendela **Preview & Koreksi Manual**.

## Download & Instalasi (Tanpa Python)

Untuk pengguna di PC Windows baru yang tidak memiliki Python:

1. Unduh installer terbaru **`KuratirSetup-1.0.0.exe`** dari halaman [GitHub Releases](https://github.com/akmalkhoi09/sortir-foto-event/releases/latest).
2. Klik ganda file installer. Jika muncul peringatan Windows SmartScreen (*"Windows protected your PC"*), klik **More info** lalu **Run anyway** (installer belum menggunakan sertifikat Code Signing berbayar).
3. Klik **Next** > **Install** > **Finish**. Shortcut **Kuratir** akan tersedia di Desktop dan Start Menu.
4. Tidak perlu memasang Python, virtual environment, atau menjalankan perintah terminal di PC tujuan. Microsoft Visual C++ Redistributable (x64) ikut terpasang otomatis bila dibundel di dalam installer dan belum tersedia di PC tujuan.

## Fitur Utama

- **Multi-kamera RAW & JPG:** `.CR2`, `.CR3`, `.NEF`, `.ARW`, `.RAF`, `.ORF`, `.RW2`, `.DNG`, `.PEF`, `.SRW`, dan format RAW lain yang didukung LibRaw + `.JPG`/`.JPEG`. Pasangan RAW+JPG dan sidecar (`.xmp`, `.thm`, `.aae`, `.dop`) di folder yang sama dipindahkan bersama sebagai 1 unit.
- **Deteksi Kualitas Offline (Multi-core CPU):**
  - Worker dibatasi 1 thread per proses dengan prioritas `BELOW_NORMAL` agar Windows tetap lancar saat memindai ribuan file.
  - Tahap analisis yang tidak dicentang otomatis dilewati untuk menghemat CPU.
  - **Blur (fokus tengah & aman bokeh):** Laplacian variance murni pada area wajah utama di tengah frame.
  - **Shaky / Motion Blur:** analisis directional anisotropy `float32`, 2D FFT `256x256`, dan EXIF shutter speed.
  - **Wajah jelas & pose 3D:** YuNet (input `640px`, penilaian ketajaman tetap `1024px`) + MediaPipe `FaceLandmarker`.
  - **Mata merem / berkedip:** MediaPipe blendshape `eyeBlinkLeft`/`eyeBlinkRight`.
  - **Duplikat / Burst:** `dHash` 64-bit + verifikasi `center_dhash` 256-bit (prioritas master RAW lintas subfolder).
- **Tampilan Studio Darkroom:**
  - Mode **Dark** dan **Light** yang tersimpan antar sesi.
  - **Pratinjau Cepat** (grid thumbnail `3x2` di layar lebar) saat idle dan monitor **Pemindaian Langsung** saat sortir berjalan, lengkap dengan thumbnail JPEG langsung dari memori worker.
  - Bar distribusi persentase nyata untuk hasil `Bagus`, `Ragu`, dan `Kurang`.
- **Aman untuk Drive Lokal & Eksternal:** move instan di satu drive, copy `.part` + verifikasi ukuran untuk lintas drive, manifest **Undo Terakhir**, dan log CSV.
- **Preview & Koreksi Manual:** klik kartu atau thumbnail hasil sortir untuk membuka jendela darkroom dengan sidebar daftar foto lipat (`B`), zoom/pan (`Scroll` / `+` / `-` / `0` / `200%` / `2x klik` / `Drag`), pindah kategori (`1`=Bagus, `2`=Ragu, `3`=Kurang), navigasi (`Panah` / `A` / `D` / `Spasi`), `Z`=Undo, `?`=daftar shortcut, dan `Esc`=Tutup.

## Menjalankan dari Source (Developer)

1. Pastikan Python 3.13+ terpasang di Windows.
2. Buat virtual environment dan pasang dependensi:
   ```powershell
   python -m venv .venv
   .venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
3. Jalankan aplikasi dengan klik ganda `SortirFoto.bat`.
4. Jalankan pengujian:
   ```powershell
   .venv\Scripts\pytest.exe -v
   ```

## Build `.exe` & Installer Windows

1. Pasang [Inno Setup 6](https://jrsoftware.org/isdl.php) (bisa lewat `winget install JRSoftware.InnoSetup`).
2. *(Opsional)* Simpan `vc_redist.x64.exe` di folder `installer/` bila ingin installer memasang Visual C++ Redistributable x64 secara offline pada PC baru.
3. Jalankan skrip build:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
   ```
4. Hasil build:
   - Aplikasi standalone: `dist\Kuratir\Kuratir.exe`
   - Installer siap bagikan: `dist\installer\KuratirSetup-<versi>.exe`

Versi aplikasi diambil otomatis dari `src/sortir_foto/__init__.py` (`__version__`).

> **Catatan distribusi:** File `KuratirSetup-*.exe` tidak di-commit ke Git karena melebihi batas 100 MB per file di GitHub. Unggah file installer melalui **GitHub Releases** agar pengguna dapat mengunduhnya langsung.
