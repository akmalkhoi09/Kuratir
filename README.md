# Sortir Foto Event (RAW & JPG)

Aplikasi desktop Windows untuk menyortir ribuan foto event (RAW multi-kamera & JPG) secara otomatis ke 3 folder (**`bagus`**, **`ragu`**, **`kurang`**) tanpa menghapus file asli, dilengkapi jendela **Preview & Koreksi Manual** dengan zoom/pan dan shortcut keyboard.

## Fitur Utama
- **Multi-kamera RAW & JPG:** `.CR2`, `.CR3`, `.NEF`, `.ARW`, `.RAF`, `.ORF`, `.RW2`, `.DNG`, `.PEF`, `.SRW`, dll. + `.JPG`/`.JPEG`. Pasangan RAW+JPG dan sidecar (`.xmp`, `.thm`, `.aae`, `.dop`) dalam folder yang sama dipindah bersama sebagai 1 unit.
- **Deteksi Kualitas Offline (Multi-core CPU):**
  - **Blur (fokus center & aman bokeh):** Laplacian variance murni pada area wajah utama di tengah frame.
  - **Shaky / Motion Blur:** analisis directional anisotropy + 2D FFT + EXIF shutter speed.
  - **Wajah jelas & sudut wajah 3D:** YuNet + MediaPipe `FaceLandmarker` (wajah menoleh ekstrem / tertutup / tanpa wajah masuk `kurang`).
  - **Mata merem / berkedip:** MediaPipe blendshape `eyeBlinkLeft`/`eyeBlinkRight`.
  - **Duplikat / Burst:** 64-bit `dHash` + verifikasi `center_dhash` 256-bit (pose berbeda tidak salah dianggap duplikat; prioritas master RAW lintas subfolder).
- **Aman untuk Drive Lokal & Eksternal:** move instan di satu drive, copy `.part` + cek ukuran untuk lintas drive, manifest **Undo Terakhir**, log CSV.
- **Preview & Koreksi Manual:** klik kartu `Bagus`/`Ragu`/`Kurang` (termasuk folder yang sudah disortir sebelumnya), zoom in/out (`Scroll` / `+` / `-` / `2× klik`), geser (`Drag`), dan pindah cepat via keyboard (`1`=Bagus, `2`=Ragu, `3`=Kurang, `←`/`→`=Geser, `Z`=Undo).

## Cara Menjalankan
1. Pastikan Python 3.13 terpasang di Windows.
2. Buat virtual environment & pasang dependensi:
   ```powershell
   python -m venv .venv
   .venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
3. Jalankan aplikasi lewat klik ganda `SortirFoto.bat` (atau build `.exe` standalone lewat `.\build_exe.ps1`).

## Menjalankan Test
```powershell
.venv\Scripts\pytest.exe -v
```
