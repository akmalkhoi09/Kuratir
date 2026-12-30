<p align="left">
  <img src="assets/kuratir_icon.png" alt="Logo Kuratir" width="64" height="64">
</p>

# Kuratir

Aplikasi desktop lintas platform (Windows, Ubuntu/Linux, dan macOS) untuk menyortir ribuan foto RAW multi-kamera dan JPG secara otomatis ke 3 folder (**`bagus`**, **`ragu`**, **`kurang`**) tanpa menghapus file asli, dilengkapi jendela **Preview & Koreksi Manual**.

## Download & Instalasi (Tanpa Python)

Unduh file installer sesuai sistem operasi dari halaman [GitHub Releases](https://github.com/akmalkhoi09/Kuratir/releases/latest) (aplikasi juga mengecek pembaruan otomatis lewat tombol **Cek Update** di header):

### Windows (`.exe`)
1. Unduh **`KuratirSetup-<versi>.exe`**.
2. Klik ganda file installer. Jika muncul peringatan Windows SmartScreen (*"Windows protected your PC"*), klik **More info** lalu **Run anyway** (installer belum menggunakan sertifikat Code Signing berbayar).
3. Klik **Next** > **Install** > **Finish**. Shortcut **Kuratir** akan tersedia di Desktop dan Start Menu.
4. Microsoft Visual C++ Redistributable (x64) ikut terpasang otomatis bila dibundel di dalam installer dan belum tersedia di PC tujuan.

### Ubuntu / Linux (`.deb` atau `.AppImage`)
- **Format `.deb` (direkomendasikan):**
  ```bash
  sudo apt install ./kuratir_<versi>_amd64.deb
  ```
  atau klik ganda file `.deb` di Ubuntu App Center. Setelah terpasang, Kuratir bisa dibuka dari menu aplikasi atau perintah `kuratir`.
- **Format `.AppImage` (portable tanpa install):**
  ```bash
  chmod +x Kuratir-<versi>-x86_64.AppImage
  ./Kuratir-<versi>-x86_64.AppImage
  ```

### macOS (`.dmg`)
1. Unduh **`Kuratir-<versi>-macOS-arm64.dmg`** (untuk Mac Apple Silicon M1/M2/M3/M4).
2. Buka file `.dmg`, lalu seret **Kuratir.app** ke folder **Applications**.
3. Karena build belum ditandatangani sertifikat Apple Developer berbayar, saat pertama kali dibuka macOS Gatekeeper dapat memblokir aplikasi (*"cannot be opened because the developer cannot be verified"*). Cara membukanya:
   - Klik kanan **Kuratir.app** di Applications > **Open** > **Open**, atau
   - Jalankan sekali di Terminal:
     ```bash
     xattr -cr /Applications/Kuratir.app
     ```

## Fitur Utama

- **Multi-kamera RAW & JPG:** `.CR2`, `.CR3`, `.NEF`, `.ARW`, `.RAF`, `.ORF`, `.RW2`, `.DNG`, `.PEF`, `.SRW`, dan format RAW lain yang didukung LibRaw + `.JPG`/`.JPEG`. Pasangan RAW+JPG dan sidecar (`.xmp`, `.thm`, `.aae`, `.dop`) di folder yang sama dipindahkan bersama sebagai 1 unit. File metadata macOS (`._*`) otomatis diabaikan.
- **Deteksi Kualitas Offline (Multi-core CPU):**
  - Worker memakai mode proses `spawn`, dibatasi 1 thread per proses, dan prioritas rendah (`BELOW_NORMAL` di Windows, `nice 10` di Linux/macOS) agar perangkat tetap lancar saat memindai ribuan file.
  - Tahap analisis yang tidak dicentang otomatis dilewati untuk menghemat CPU.
  - **Blur (fokus tengah & aman bokeh):** Laplacian variance murni pada area wajah utama di tengah frame.
  - **Shaky / Motion Blur:** analisis directional anisotropy `float32`, 2D FFT `256x256`, dan EXIF shutter speed.
  - **Wajah jelas & pose 3D:** YuNet (input `640px`, penilaian ketajaman tetap `1024px`) + MediaPipe `FaceLandmarker`.
  - **Mata merem / berkedip:** MediaPipe blendshape `eyeBlinkLeft`/`eyeBlinkRight`.
  - **Duplikat / Burst:** `dHash` 64-bit + verifikasi `center_dhash` 256-bit (prioritas master RAW lintas subfolder).
- **Tampilan Studio Darkroom:**
  - Mode **Dark** dan **Light** yang tersimpan antar sesi (di Windows: `%LOCALAPPDATA%\SortirFoto`, macOS: `~/Library/Application Support/Kuratir`, Linux: `~/.local/share/kuratir`).
  - Font dan ikon otomatis menyesuaikan OS (Windows, macOS, Linux).
  - **Pratinjau Cepat** (grid thumbnail `3x2` di layar lebar) saat idle dan monitor **Pemindaian Langsung** saat sortir berjalan, lengkap dengan thumbnail JPEG langsung dari memori worker.
  - Bar distribusi persentase nyata untuk hasil `Bagus`, `Ragu`, dan `Kurang`.
- **Aman untuk Drive Lokal & Eksternal:** move instan di satu drive, copy `.part` + verifikasi ukuran untuk lintas drive, manifest **Undo Terakhir**, dan log CSV.
- **Preview & Koreksi Manual:** klik kartu atau thumbnail hasil sortir untuk membuka jendela darkroom dengan sidebar daftar foto lipat (`B`), zoom/pan (`Scroll` termasuk X11 Linux / `+` / `-` / `0` / `200%` / `2x klik` / `Drag`), pindah kategori (`1`=Bagus, `2`=Ragu, `3`=Kurang), navigasi (`Panah` / `A` / `D` / `Spasi`), `Z`=Undo, `?`=daftar shortcut, dan `Esc`=Tutup.

## Menjalankan dari Source (Developer)

1. Pastikan Python 3.12+ terpasang (di Ubuntu, pasang juga `sudo apt install python3-tk libgl1 libglib2.0-0`).
2. Buat virtual environment dan pasang dependensi:
   - Windows:
     ```powershell
     python -m venv .venv
     .venv\Scripts\python.exe -m pip install -r requirements.txt
     ```
   - Ubuntu / macOS:
     ```bash
     python3 -m venv .venv
     .venv/bin/python -m pip install -r requirements.txt
     ```
3. Jalankan aplikasi: klik ganda `SortirFoto.bat` (Windows) atau jalankan `PYTHONPATH=src .venv/bin/python -m sortir_foto.app`.
4. Jalankan pengujian:
   ```bash
   pytest -v
   ```

## Build Installer (Lokal & GitHub Actions)

PyInstaller tidak mendukung cross-compile antar OS, sehingga build resmi 3 platform diotomatisasi oleh **GitHub Actions** (`.github/workflows/release.yml`).

### Rilis Otomatis via GitHub Actions
Setiap kali push tag versi baru (atau jalankan manual dari tab **Actions > Release > Run workflow**):
```bash
git tag v1.1.0
git push origin v1.1.0
```
GitHub Actions akan menjalankan pengujian, mem-build **Windows `.exe`**, **Ubuntu `.deb` + `.AppImage`**, dan **macOS `.dmg`**, lalu mengunggah semuanya ke halaman **GitHub Releases**.

### Build Manual per OS
- **Windows:**
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
  ```
  Output: `dist\installer\KuratirSetup-<versi>.exe` (membutuhkan Inno Setup 6).
- **Ubuntu / Linux:**
  ```bash
  bash installer/build_linux.sh
  ```
  Output: `dist/installer/kuratir_<versi>_amd64.deb` dan `dist/installer/Kuratir-<versi>-x86_64.AppImage`. Tambahkan `--deb-only` jika hanya ingin membuat `.deb`.
- **macOS:**
  ```bash
  bash installer/build_macos.sh
  ```
  Output: `dist/installer/Kuratir-<versi>-macOS-<arch>.dmg`.

Versi aplikasi diambil otomatis dari `src/sortir_foto/__init__.py` (`__version__`).

> **Catatan distribusi:** File installer hasil build tidak di-commit ke Git agar ukuran repositori tetap kecil dan tidak terkena batas 100 MB per file di GitHub. Unggah file installer melalui **GitHub Releases** agar pengguna dapat mengunduhnya langsung.
