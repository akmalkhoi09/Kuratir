# Aplikasi Desktop Windows Sortir Foto Event Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a fast, offline Windows desktop app in Python that scans local or external folders of multi-camera RAW & JPG event photos, evaluates duplicate/burst, unclear face, blur, and shaky metrics in parallel, safely moves photo units into `bagus`, `ragu`, and `kurang` folders, and supports 1-click Undo.

**Architecture:** Three-phase pipeline (`ProcessPoolExecutor` parallel preview decode + CV analysis -> sequential main-process duplicate clustering & bucket classification -> sequential safe file mover with append-only JSONL undo manifest & CSV report), driven by a lightweight CustomTkinter Windows UI polling a thread-safe progress queue.

**Tech Stack:** Python 3.13, CustomTkinter, OpenCV (`opencv-python`), `rawpy` (LibRaw), Pillow, NumPy, Pytest, PyInstaller.

**Spec:** `docs/superpowers/specs/2026-11-24-sortir-foto-design.md`

## Global Constraints

- Platform: Windows desktop, Python 3.13.0 (`tkinter 8.6`, 12 CPU threads), 100% offline at runtime after setup.
- Supported extensions (case-insensitive): RAW `{.cr2, .cr3, .nef, .nrw, .arw, .srf, .sr2, .raf, .orf, .rw2, .dng, .pef, .srw, .3fr, .x3f, .kdc, .dcr, .mrw, .iiq}`, JPG `{.jpg, .jpeg}`, sidecars `{.xmp, .thm, .aae, .dop}`.
- Output folder names are strictly `bagus`, `ragu`, `kurang` (flat layout); application **never deletes** any user photo file (only moves; cross-drive removes source only after `.part` copy + byte-size verify + atomic rename succeed).
- Always ignore output folders (`bagus`, `ragu`, `kurang`), `$RECYCLE.BIN`, `System Volume Information`, and dot-prefixed hidden directories during discovery.
- Analysis normalization: longest image edge resized to `1024 px` before CV scoring.
- Face detector: OpenCV `cv2.FaceDetectorYN` with bundled `assets/face_detection_yunet_2023mar.onnx`, automatic fallback to OpenCV Haar cascade if ONNX missing.
- Worker cap: `min(6, max(2, (os.cpu_count() or 4) - 2))` to avoid thrashing external USB HDDs.
- All user-facing UI labels, status messages, and CSV reason tags are in Indonesian.
- Note: `git` is not installed on this workstation; run verification tests at the end of each task and skip `git commit` unless git is available.

## Review Focus

1. **Windows non-ASCII / space file paths** (`D:\Foto Event\Malam Minggu\Évent\foto 1.JPG`) — `cv2.imread` fails silently on non-ASCII Windows paths; loader must decode via `np.fromfile` + `cv2.imdecode`. Pinned in Task 3.
2. **Corrupt / 0-byte / truncated photo mid-batch** — must never crash worker pool; unit routes cleanly to `ragu` with reason `gagal baca / korup`. Pinned in Task 3 & Task 7.
3. **Re-running sort when output folders already exist inside source** — scanner must skip `bagus`, `ragu`, `kurang` so prior outputs are never re-scanned or re-moved. Pinned in Task 2.
4. **Undo after user manually deletes files from `kurang/`** — `undo_last_session` must skip missing files gracefully, restore remaining files without overwriting existing files, and report counts. Pinned in Task 6.
5. **Mid-run Cancel & cross-drive copy failure** — interrupted cross-drive copy cleans up `.part` leaving source untouched; cancelling Phase 3 preserves all already-moved entries in `sortir_undo.jsonl` so Undo reverses the partial run cleanly. Pinned in Task 6 & Task 7.

---

## File Map

- `requirements.txt` — runtime & test dependencies.
- `pyproject.toml` — pytest `pythonpath = ["src"]` configuration.
- `assets/face_detection_yunet_2023mar.onnx` — bundled offline YuNet face detector (~230 KB).
- `src/sortir_foto/__init__.py` — package init & version.
- `src/sortir_foto/config.py` — extension constants, `Sensitivity` presets (`Longgar`/`Normal`/`Ketat`), `Thresholds`, `SortConfig`, `PhotoUnit`, `AnalysisResult`, `ClassificationResult`, `MoveRecord`, `SessionSummary`.
- `src/sortir_foto/scanner.py` — directory traversal, exclusion filters, same-folder RAW+JPG pairing & sidecar bundling.
- `src/sortir_foto/loader.py` — Unicode-safe JPG decode (EXIF-rotated), `rawpy` embedded thumb extraction + `half_size` fallback, 1024 px resize, EXIF `DateTimeOriginal` & `ExposureTime` reader.
- `src/sortir_foto/analyzer.py` — YuNet (+ Haar fallback) face detection & co-subject gating, face clarity scoring, bokeh-safe blur scoring, directional FFT/gradient shaky scoring + slow-shutter boost, 64-bit `dHash`.
- `src/sortir_foto/classifier.py` — Phase 2 duplicate clustering (burst window + global identical + RAW cross-subfolder priority), composite quality scoring, final `bagus`/`ragu`/`kurang` decision & Indonesian reasons.
- `src/sortir_foto/mover.py` — safe same-drive/cross-drive move, synchronized collision suffixing (`_1`, `_2`), incremental JSONL undo manifest, `%LOCALAPPDATA%\SortirFoto\last_session.json`, Undo engine, CSV session report.
- `src/sortir_foto/pipeline.py` — 3-phase orchestrator (`ProcessPoolExecutor` -> classify -> safe move) with cancel event & progress callbacks.
- `src/sortir_foto/app.py` — CustomTkinter Windows desktop window + `__main__` entry point.
- `SortirFoto.bat` — 1-click Windows launcher using `.venv`.
- `build_exe.ps1` — PyInstaller standalone `.exe` build script.
- `tests/` — `conftest.py` + `test_scanner.py`, `test_loader.py`, `test_analyzer.py`, `test_classifier.py`, `test_mover.py`, `test_pipeline.py`.

---

### Task 1: Project Setup, Dependencies, YuNet Model & Core Data Models

**Files:**
- Create: `requirements.txt`
- Create: `pyproject.toml`
- Create: `assets/face_detection_yunet_2023mar.onnx`
- Create: `src/sortir_foto/__init__.py`
- Create: `src/sortir_foto/config.py`
- Create: `tests/conftest.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Produces:
  - Constants in `sortir_foto.config`: `RAW_EXTENSIONS: frozenset[str]`, `JPG_EXTENSIONS: frozenset[str]`, `SIDECAR_EXTENSIONS: frozenset[str]`, `OUTPUT_FOLDERS: tuple[str, str, str] = ("bagus", "ragu", "kurang")`, `IGNORED_DIRS: frozenset[str]`, `MAX_ANALYSIS_EDGE: int = 1024`.
  - `Sensitivity` (`Literal["Longgar", "Normal", "Ketat"]`) and `get_thresholds(sensitivity: Sensitivity) -> Thresholds`.
  - Dataclasses in `sortir_foto.config`: `Thresholds`, `SortConfig`, `PhotoUnit`, `FaceMetrics`, `AnalysisResult`, `ClassificationResult`, `MoveRecord`, `UndoSummary`, `SessionSummary`.
  - `default_worker_count() -> int`.
  - Synthetic image builders in `tests/conftest.py`: `make_sharp_image()`, `make_blurry_image()`, `make_shaky_image()`, `make_bokeh_image()`, `save_jpg(img, path)`.

- [ ] **Step 1: Create `requirements.txt`, `pyproject.toml`, `.venv`, and install dependencies**

Write `requirements.txt` (`customtkinter>=5.2.2`, `opencv-python>=4.10.0`, `rawpy>=0.24.0`, `Pillow>=10.4.0`, `numpy>=1.26.0`, `pytest>=8.3.0`) and `pyproject.toml` (`[tool.pytest.ini_options]`, `pythonpath = ["src"]`, `testpaths = ["tests"]`).
Create `.venv` with `python -m venv .venv` and install via `.venv\Scripts\python.exe -m pip install -r requirements.txt`.

- [ ] **Step 2: Download offline YuNet ONNX model into `assets/face_detection_yunet_2023mar.onnx`**

Download from official OpenCV Zoo (`https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx`) into `assets/face_detection_yunet_2023mar.onnx` and verify file size > 100 KB and loads with `cv2.FaceDetectorYN.create`.

- [ ] **Step 3: Write failing test `tests/test_config.py`**

```python
from sortir_foto.config import (
    JPG_EXTENSIONS,
    OUTPUT_FOLDERS,
    RAW_EXTENSIONS,
    SIDECAR_EXTENSIONS,
    default_worker_count,
    get_thresholds,
)


def test_extensions_and_output_folders():
    assert {".cr2", ".cr3", ".nef", ".arw", ".raf", ".orf", ".rw2", ".dng"}.issubset(RAW_EXTENSIONS)
    assert JPG_EXTENSIONS == frozenset({".jpg", ".jpeg"})
    assert SIDECAR_EXTENSIONS == frozenset({".xmp", ".thm", ".aae", ".dop"})
    assert OUTPUT_FOLDERS == ("bagus", "ragu", "kurang")


def test_sensitivity_presets_are_monotonic():
    loose = get_thresholds("Longgar")
    normal = get_thresholds("Normal")
    strict = get_thresholds("Ketat")
    assert loose.blur_kurang < normal.blur_kurang < strict.blur_kurang
    assert loose.blur_ragu < normal.blur_ragu < strict.blur_ragu
    assert loose.shaky_kurang > normal.shaky_kurang > strict.shaky_kurang
    assert loose.dup_burst_hamming < normal.dup_burst_hamming < strict.dup_burst_hamming


def test_default_worker_count_bounded():
    w = default_worker_count()
    assert 2 <= w <= 6
```

- [ ] **Step 4: Run test to verify it fails**

Run: `.venv\Scripts\pytest.exe tests/test_config.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'sortir_foto'`).

- [ ] **Step 5: Implement `src/sortir_foto/__init__.py`, `src/sortir_foto/config.py`, and `tests/conftest.py`**

Define all dataclasses and exact extension/preset constants in `src/sortir_foto/config.py`:
- `PhotoUnit(unit_id: str, primary_path: Path, analysis_path: Path, all_paths: tuple[Path, ...], is_raw_unit: bool, stem: str, parent_dir: Path)`
- `FaceMetrics(count: int, primary_sharpness: float, primary_brightness: float, primary_contrast: float, primary_confidence: float, worst_cosubject_sharpness: float, worst_cosubject_brightness: float, worst_cosubject_contrast: float, primary_bbox: tuple[int, int, int, int] | None)`
- `AnalysisResult(unit: PhotoUnit, blur_score: float, shaky_score: float, dhash: int, timestamp: float, exposure_time: float | None, face: FaceMetrics, load_error: str | None = None)`
- `ClassificationResult(analysis: AnalysisResult, category: Literal["bagus", "ragu", "kurang"], reasons: tuple[str, ...], quality_score: float, duplicate_of: str | None = None)`
- `MoveRecord(original_path: str, dest_path: str, category: str, unit_id: str)`
- `SortConfig(source_dir: Path, output_dir: Path, include_subfolders: bool = True, check_duplicate: bool = True, check_face: bool = True, check_blur: bool = True, check_shaky: bool = True, sensitivity: Sensitivity = "Normal")`

Implement synthetic fixture helpers in `tests/conftest.py` (deterministic numpy/cv2 textures & face-like/high-contrast subjects) for downstream tests.

- [ ] **Step 6: Run test to verify it passes**

Run: `.venv\Scripts\pytest.exe tests/test_config.py -v`
Expected: PASS (3 passed).

---

### Task 2: File Scanner & Unit Bundler

**Files:**
- Create: `src/sortir_foto/scanner.py`
- Test: `tests/test_scanner.py`

**Interfaces:**
- Consumes: `PhotoUnit`, `RAW_EXTENSIONS`, `JPG_EXTENSIONS`, `SIDECAR_EXTENSIONS`, `IGNORED_DIRS`, `OUTPUT_FOLDERS` from `sortir_foto.config`.
- Produces: `scan_photos(source_dir: Path, include_subfolders: bool = True, output_dir: Path | None = None) -> list[PhotoUnit]`.

- [ ] **Step 1: Write failing tests in `tests/test_scanner.py`**

```python
from pathlib import Path
from sortir_foto.scanner import scan_photos


def test_pairs_same_folder_raw_jpg_and_sidecars(tmp_path: Path):
    (tmp_path / "DSC001.ARW").write_bytes(b"raw")
    (tmp_path / "DSC001.jpg").write_bytes(b"jpg")
    (tmp_path / "DSC001.xmp").write_bytes(b"xmp")
    (tmp_path / "IMG_002.CR3").write_bytes(b"raw2")
    (tmp_path / "IMG_003.JPEG").write_bytes(b"jpg3")
    (tmp_path / "notes.txt").write_text("ignore")

    units = scan_photos(tmp_path, include_subfolders=False)
    by_stem = {u.stem.lower(): u for u in units}
    assert set(by_stem) == {"dsc001", "img_002", "img_003"}
    assert by_stem["dsc001"].analysis_path.suffix.lower() == ".jpg"
    assert by_stem["dsc001"].is_raw_unit is True
    assert {p.name for p in by_stem["dsc001"].all_paths} == {"DSC001.ARW", "DSC001.jpg", "DSC001.xmp"}
    assert by_stem["img_002"].is_raw_unit is True
    assert by_stem["img_003"].is_raw_unit is False


def test_does_not_pair_across_different_subfolders(tmp_path: Path):
    (tmp_path / "Slot1").mkdir()
    (tmp_path / "Slot2").mkdir()
    (tmp_path / "Slot1" / "DSC001.ARW").write_bytes(b"raw")
    (tmp_path / "Slot2" / "DSC001.JPG").write_bytes(b"jpg")

    units = scan_photos(tmp_path, include_subfolders=True)
    assert len(units) == 2
    assert sum(1 for u in units if u.is_raw_unit) == 1


def test_skips_output_folders_and_system_dirs(tmp_path: Path):
    for d in ("bagus", "ragu", "kurang", "$RECYCLE.BIN", ".hidden", "EventA"):
        (tmp_path / d).mkdir()
        (tmp_path / d / "shot.jpg").write_bytes(b"x")

    units = scan_photos(tmp_path, include_subfolders=True)
    assert [u.primary_path.parent.name for u in units] == ["EventA"]


def test_respects_include_subfolders_false(tmp_path: Path):
    (tmp_path / "root.jpg").write_bytes(b"x")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "nested.jpg").write_bytes(b"x")

    units = scan_photos(tmp_path, include_subfolders=False)
    assert [u.primary_path.name for u in units] == ["root.jpg"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv\Scripts\pytest.exe tests/test_scanner.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'sortir_foto.scanner'`).

- [ ] **Step 3: Implement `scan_photos` in `src/sortir_foto/scanner.py`**

Walk with `os.walk` (pruning `dirnames` in-place to skip `OUTPUT_FOLDERS`, `IGNORED_DIRS`, dot-prefixed dirs, and resolved `output_dir` if nested inside `source_dir`). Group files per directory by `path.stem.lower()`. Only emit a `PhotoUnit` when at least one RAW or JPG exists for that stem (orphaned sidecars are ignored). Choose `analysis_path` = JPG if present else RAW; `primary_path` = RAW if present else JPG; `is_raw_unit` = any RAW file in bundle; sort units deterministically by `(str(parent_dir).lower(), stem.lower())`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv\Scripts\pytest.exe tests/test_scanner.py -v`
Expected: PASS (4 passed).

---

### Task 3: Fast Preview & EXIF Loader

**Files:**
- Create: `src/sortir_foto/loader.py`
- Test: `tests/test_loader.py`

**Interfaces:**
- Consumes: `MAX_ANALYSIS_EDGE`, `RAW_EXTENSIONS` from `sortir_foto.config`.
- Produces:
  - `LoadedImage(bgr: np.ndarray, timestamp: float, exposure_time: float | None)`
  - `LoadError(Exception)`
  - `load_preview(path: Path, max_edge: int = MAX_ANALYSIS_EDGE) -> LoadedImage`

- [ ] **Step 1: Write failing tests in `tests/test_loader.py`**

```python
from pathlib import Path
from unittest.mock import MagicMock, patch
import numpy as np
import pytest
import rawpy
from PIL import Image
from sortir_foto.loader import LoadError, load_preview


def test_loads_jpg_with_unicode_and_spaces_and_resizes(tmp_path: Path, make_sharp_image, save_jpg):
    folder = tmp_path / "Malam Minggu Évent"
    folder.mkdir()
    img_path = folder / "foto acara 1.JPG"
    save_jpg(make_sharp_image(2048, 1024), img_path)

    loaded = load_preview(img_path, max_edge=1024)
    assert max(loaded.bgr.shape[:2]) == 1024
    assert loaded.bgr.shape[:2] == (512, 1024)
    assert loaded.timestamp > 0


def test_loads_exif_orientation_timestamp_and_exposure(tmp_path: Path, make_sharp_image):
    img_path = tmp_path / "exif.jpg"
    pil_img = Image.fromarray(make_sharp_image(800, 400)[:, :, ::-1])
    exif = pil_img.getexif()
    exif[274] = 6  # Rotate 90 CW -> height becomes 800, width 400
    exif[306] = "2026:11:24 19:30:00"
    exif_ifd = exif.get_ifd(0x8769)
    exif_ifd[36867] = "2026:11:24 19:30:00"  # DateTimeOriginal
    exif_ifd[33434] = 1 / 15  # ExposureTime
    pil_img.save(img_path, format="JPEG", exif=exif)

    loaded = load_preview(img_path)
    assert loaded.bgr.shape[0] > loaded.bgr.shape[1]
    assert loaded.exposure_time == pytest.approx(1 / 15, rel=1e-2)


def test_raw_uses_embedded_jpeg_thumb_and_falls_back_to_postprocess(tmp_path: Path, make_sharp_image):
    raw_path = tmp_path / "shot.arw"
    raw_path.write_bytes(b"fake-raw")
    import cv2
    ok, buf = cv2.imencode(".jpg", make_sharp_image(1200, 800))
    assert ok

    mock_raw = MagicMock()
    mock_raw.__enter__.return_value = mock_raw
    thumb = MagicMock(format=rawpy.ThumbFormat.JPEG, data=buf.tobytes())
    mock_raw.extract_thumb.return_value = thumb

    with patch("sortir_foto.loader.rawpy.imread", return_value=mock_raw):
        loaded = load_preview(raw_path, max_edge=1024)
        assert max(loaded.bgr.shape[:2]) == 1024
        mock_raw.postprocess.assert_not_called()

    mock_raw.extract_thumb.side_effect = rawpy.LibRawNoThumbnailError()
    mock_raw.postprocess.return_value = make_sharp_image(1200, 800)[:, :, ::-1]
    with patch("sortir_foto.loader.rawpy.imread", return_value=mock_raw):
        loaded = load_preview(raw_path, max_edge=1024)
        assert max(loaded.bgr.shape[:2]) == 1024
        mock_raw.postprocess.assert_called_once()


def test_corrupt_or_empty_file_raises_load_error(tmp_path: Path):
    bad = tmp_path / "corrupt.jpg"
    bad.write_bytes(b"not-a-jpeg")
    with pytest.raises(LoadError):
        load_preview(bad)
    empty = tmp_path / "empty.cr3"
    empty.write_bytes(b"")
    with pytest.raises(LoadError):
        load_preview(empty)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv\Scripts\pytest.exe tests/test_loader.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'sortir_foto.loader'`).

- [ ] **Step 3: Implement `load_preview` in `src/sortir_foto/loader.py`**

- JPG path: read bytes via `path.read_bytes()`, extract EXIF (`Orientation`, `DateTimeOriginal`, `ExposureTime`) via `PIL.Image.open(BytesIO(data)).getexif()` (fallback to `path.stat().st_mtime`), decode via `cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)`, apply EXIF orientation transpose/rotate if needed, resize longest edge to `max_edge` with `cv2.INTER_AREA` when larger.
- RAW path: check file non-empty; open via `rawpy.imread(str(path))` (or `io.BytesIO` fallback if LibRaw struggles with Unicode Windows path — test/use `path.open("rb")` / `rawpy.imread(f)` which LibRaw supports cleanly for any Windows Unicode path!); try `extract_thumb()`:
  - `ThumbFormat.JPEG`: decode JPEG thumb bytes via `cv2.imdecode` + extract EXIF from thumb bytes if present.
  - `ThumbFormat.BITMAP`: convert RGB->BGR.
  - Catch `(rawpy.LibRawNoThumbnailError, rawpy.LibRawUnsupportedThumbnailError)` and fallback to `raw.postprocess(half_size=True, use_camera_wb=True, output_bps=8)` converted RGB->BGR.
- Wrap all decode exceptions into `LoadError(str(exc))`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv\Scripts\pytest.exe tests/test_loader.py -v`
Expected: PASS (4 passed).

---

### Task 4: Quality & Face Analyzer

**Files:**
- Create: `src/sortir_foto/analyzer.py`
- Test: `tests/test_analyzer.py`

**Interfaces:**
- Consumes: `AnalysisResult`, `FaceMetrics`, `PhotoUnit`, `MAX_ANALYSIS_EDGE` from `sortir_foto.config`; `load_preview`, `LoadError` from `sortir_foto.loader`.
- Produces:
  - `compute_dhash(gray: np.ndarray) -> int` (64-bit integer)
  - `hamming_distance(h1: int, h2: int) -> int`
  - `measure_sharpness(gray: np.ndarray) -> float`
  - `measure_bokeh_safe_sharpness(gray: np.ndarray, face_bbox: tuple[int, int, int, int] | None) -> float`
  - `measure_shaky(gray: np.ndarray, exposure_time: float | None = None) -> float`
  - `detect_and_score_faces(bgr: np.ndarray, model_path: Path | None = None) -> FaceMetrics`
  - `analyze_unit(unit: PhotoUnit, model_path: Path | None = None) -> AnalysisResult`

- [ ] **Step 1: Write failing tests in `tests/test_analyzer.py`**

```python
from pathlib import Path
import cv2
import numpy as np
from sortir_foto.analyzer import (
    analyze_unit,
    compute_dhash,
    hamming_distance,
    measure_bokeh_safe_sharpness,
    measure_shaky,
)
from sortir_foto.config import PhotoUnit


def test_blur_distinguishes_sharp_bokeh_from_blurry(make_sharp_image, make_blurry_image, make_bokeh_image):
    sharp_g = cv2.cvtColor(make_sharp_image(1024, 680), cv2.COLOR_BGR2GRAY)
    blur_g = cv2.cvtColor(make_blurry_image(1024, 680), cv2.COLOR_BGR2GRAY)
    bokeh_g = cv2.cvtColor(make_bokeh_image(1024, 680), cv2.COLOR_BGR2GRAY)

    s_sharp = measure_bokeh_safe_sharpness(sharp_g, None)
    s_bokeh = measure_bokeh_safe_sharpness(bokeh_g, None)
    s_blur = measure_bokeh_safe_sharpness(blur_g, None)

    assert s_sharp > s_blur * 3.0
    assert s_bokeh > s_blur * 2.5


def test_shaky_scores_motion_blur_higher_than_sharp_or_uniform_blur(make_sharp_image, make_shaky_image, make_blurry_image):
    sharp_g = cv2.cvtColor(make_sharp_image(1024, 680), cv2.COLOR_BGR2GRAY)
    shaky_g = cv2.cvtColor(make_shaky_image(1024, 680, kernel_size=21), cv2.COLOR_BGR2GRAY)
    blur_g = cv2.cvtColor(make_blurry_image(1024, 680), cv2.COLOR_BGR2GRAY)

    sh_sharp = measure_shaky(sharp_g)
    sh_shaky = measure_shaky(shaky_g)
    sh_shaky_slow = measure_shaky(shaky_g, exposure_time=1 / 10)
    sh_blur = measure_shaky(blur_g)

    assert sh_shaky > sh_sharp * 1.5
    assert sh_shaky > sh_blur * 1.2
    assert sh_shaky_slow >= sh_shaky


def test_dhash_near_zero_for_identical_and_large_for_different(make_sharp_image, make_bokeh_image):
    g1 = cv2.cvtColor(make_sharp_image(640, 480, seed=1), cv2.COLOR_BGR2GRAY)
    g1_noisy = np.clip(g1.astype(np.int16) + 3, 0, 255).astype(np.uint8)
    g2 = cv2.cvtColor(make_bokeh_image(640, 480, seed=99), cv2.COLOR_BGR2GRAY)

    assert hamming_distance(compute_dhash(g1), compute_dhash(g1_noisy)) <= 4
    assert hamming_distance(compute_dhash(g1), compute_dhash(g2)) > 12


def test_analyze_unit_handles_corrupt_file_gracefully(tmp_path: Path):
    bad = tmp_path / "broken.jpg"
    bad.write_bytes(b"corrupt")
    unit = PhotoUnit("u1", bad, bad, (bad,), False, "broken", tmp_path)
    res = analyze_unit(unit)
    assert res.load_error is not None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv\Scripts\pytest.exe tests/test_analyzer.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'sortir_foto.analyzer'`).

- [ ] **Step 3: Implement `src/sortir_foto/analyzer.py`**

- `compute_dhash`: resize grayscale to `(9, 8)` via `cv2.INTER_AREA`, compare `resized[:, 1:] > resized[:, :-1]` packed into a 64-bit int; `hamming_distance(h1, h2) = (h1 ^ h2).bit_count()`.
- `measure_sharpness`: normalized combination of `cv2.Laplacian(gray, cv2.CV_64F).var()` and Tenengrad (`mean(Gx^2 + Gy^2)`) scaled cleanly so readable positive float values correspond to crispness.
- `measure_bokeh_safe_sharpness`: if `face_bbox` is given, crop ROI and return `measure_sharpness(roi)`; else split into 4×4 grid (16 tiles) and return mean of top 3 sharpest tiles.
- `measure_shaky`: compute 2D FFT log-magnitude on centered square crop (e.g. 512×512) and directional Sobel gradient energies at 0°, 45°, 90°, 135°. Motion blur creates strong directional anisotropy (`max_dir / (min_dir + eps)`) coupled with attenuated high-frequency ratio; combine into a `0.0–1.0+` shaky index (higher = shakier). Apply a small additive boost (e.g., `+0.08`) when `exposure_time is not None and exposure_time >= 1/30` and base shaky score is above noise floor.
- `detect_and_score_faces`: cache a per-process `cv2.FaceDetectorYN` loaded from `assets/face_detection_yunet_2023mar.onnx` (fallback to `cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")`). Filter detections: `h >= 0.025 * img_h`, then sort by height descending and keep up to 3 co-subjects with `h >= 0.50 * largest_h`. Compute sharpness, mean luminance, luminance std (contrast), and confidence for primary (largest) face and worst co-subject.
- `analyze_unit`: calls `load_preview(unit.analysis_path)`; on `LoadError`, returns `AnalysisResult` with `load_error=str(e)` and neutral zero metrics.

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv\Scripts\pytest.exe tests/test_analyzer.py -v`
Expected: PASS (4 passed).

---

### Task 5: Duplicate Clustering & Bucket Classifier

**Files:**
- Create: `src/sortir_foto/classifier.py`
- Test: `tests/test_classifier.py`

**Interfaces:**
- Consumes: `AnalysisResult`, `ClassificationResult`, `SortConfig`, `get_thresholds` from `sortir_foto.config`; `hamming_distance` from `sortir_foto.analyzer`.
- Produces: `classify_all(results: list[AnalysisResult], config: SortConfig) -> list[ClassificationResult]`.

- [ ] **Step 1: Write failing tests in `tests/test_classifier.py`**

```python
from pathlib import Path
from sortir_foto.classifier import classify_all
from sortir_foto.config import AnalysisResult, FaceMetrics, PhotoUnit, SortConfig


def _mk(name: str, blur: float = 400.0, shaky: float = 0.1, dhash: int = 0, ts: float = 1000.0,
        is_raw: bool = False, face: FaceMetrics | None = None, load_error: str | None = None,
        folder: str = "A") -> AnalysisResult:
    p = Path(f"C:/ev/{folder}/{name}")
    u = PhotoUnit(f"{folder}/{name}", p, p, (p,), is_raw, p.stem, p.parent)
    fm = face or FaceMetrics(0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, None)
    return AnalysisResult(u, blur, shaky, dhash, ts, None, fm, load_error)


def test_classifies_sharp_blur_shaky_and_unreadable():
    cfg = SortConfig(Path("C:/ev"), Path("C:/ev"))
    items = [
        _mk("good.jpg", blur=500.0, shaky=0.1, dhash=0x1111111111111111),
        _mk("blur.jpg", blur=15.0, shaky=0.1, dhash=0x2222222222222222),
        _mk("shaky.jpg", blur=250.0, shaky=0.95, dhash=0x3333333333333333),
        _mk("bad.jpg", load_error="corrupt", dhash=0x4444444444444444),
    ]
    out = {c.analysis.unit.stem: c for c in classify_all(items, cfg)}
    assert out["good"].category == "bagus"
    assert out["blur"].category == "kurang" and any("blur" in r for r in out["blur"].reasons)
    assert out["shaky"].category == "kurang" and any("shaky" in r for r in out["shaky"].reasons)
    assert out["bad"].category == "ragu" and any("korup" in r or "gagal" in r for r in out["bad"].reasons)


def test_multiface_sharp_primary_soft_cosubject_routes_to_ragu_not_kurang():
    cfg = SortConfig(Path("C:/ev"), Path("C:/ev"))
    fm = FaceMetrics(
        count=2, primary_sharpness=450.0, primary_brightness=125.0, primary_contrast=45.0,
        primary_confidence=0.92, worst_cosubject_sharpness=20.0, worst_cosubject_brightness=120.0,
        worst_cosubject_contrast=40.0, primary_bbox=(100, 100, 120, 120),
    )
    out = classify_all([_mk("couple.jpg", blur=450.0, face=fm)], cfg)
    assert out[0].category == "ragu"


def test_duplicate_burst_keeps_best_and_cross_folder_raw_beats_identical_jpg():
    cfg = SortConfig(Path("C:/ev"), Path("C:/ev"))
    items = [
        _mk("burst1.jpg", blur=220.0, dhash=0xAAAA000000000001, ts=100.0),
        _mk("burst2.jpg", blur=550.0, dhash=0xAAAA000000000003, ts=101.0),
        # Dual-slot cross-folder identical shot: JPG slightly higher blur score than RAW thumb
        _mk("DSC01.ARW", blur=380.0, dhash=0xFFFF000000000000, ts=500.0, is_raw=True, folder="Slot1"),
        _mk("DSC01.JPG", blur=420.0, dhash=0xFFFF000000000001, ts=500.0, is_raw=False, folder="Slot2"),
    ]
    out = {c.analysis.unit.primary_path.name: c for c in classify_all(items, cfg)}
    assert out["burst2.jpg"].category == "bagus"
    assert out["burst1.jpg"].category in ("ragu", "kurang")
    assert out["burst1.jpg"].duplicate_of == "burst2.jpg"
    assert out["DSC01.ARW"].category == "bagus"
    assert out["DSC01.JPG"].category in ("ragu", "kurang")
    assert out["DSC01.JPG"].duplicate_of == "DSC01.ARW"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv\Scripts\pytest.exe tests/test_classifier.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'sortir_foto.classifier'`).

- [ ] **Step 3: Implement `classify_all` in `src/sortir_foto/classifier.py`**

- Step A: Evaluate per-photo base category (`bagus`/`ragu`/`kurang`) & Indonesian reasons using active toggles (`check_blur`, `check_shaky`, `check_face`) and `get_thresholds(config.sensitivity)`:
  - `load_error` -> immediately `ragu` (`"gagal baca / korup"`).
  - Multi-face rule: if `face.count >= 2` and primary face passes cleanly while worst co-subject fails sharpness/exposure -> cap demotion at `ragu` (`"wajah pendamping kurang jelas"`). If primary face fails severely -> `kurang` (`"wajah tidak jelas"`). If `face.count == 0` -> neutral (`N/A`).
- Step B: If `config.check_duplicate`:
  - Sort non-error items by `(timestamp, unit_id)`.
  - Cluster with Union-Find: link `(i, j)` if `hamming_distance <= thresholds.dup_identical_hamming` (global across all folders) OR (`abs(ts_i - ts_j) <= thresholds.dup_burst_window_sec` and `hamming_distance <= thresholds.dup_burst_hamming`).
  - Within each cluster of size > 1: pick winner #1 by `(not is_severe_kurang, has_raw_priority_for_identical_pair, quality_score)` where RAW gets priority over JPG when both are within `dup_identical_hamming` and RAW itself is not severely blurry/shaky.
  - Demote non-winners: `kurang` if `hamming_distance <= dup_identical_hamming` and quality clearly below winner (or RAW vs JPG copy); else `ragu` (`f"duplikat dari {winner_name}"`).
- Return `list[ClassificationResult]` preserving input order.

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv\Scripts\pytest.exe tests/test_classifier.py -v`
Expected: PASS (3 passed).

---

### Task 6: Safe Mover, Undo Manifest & CSV Session Log

**Files:**
- Create: `src/sortir_foto/mover.py`
- Test: `tests/test_mover.py`

**Interfaces:**
- Consumes: `ClassificationResult`, `MoveRecord`, `OUTPUT_FOLDERS`, `UndoSummary` from `sortir_foto.config`.
- Produces:
  - `ensure_output_folders(output_dir: Path) -> dict[str, Path]`
  - `safe_move_file(src: Path, dst: Path) -> None`
  - `move_unit(result: ClassificationResult, output_dir: Path, manifest_path: Path) -> list[MoveRecord]`
  - `write_csv_report(rows: list[tuple[ClassificationResult, list[MoveRecord]]], output_dir: Path) -> Path`
  - `save_last_session(manifest_path: Path, state_file: Path | None = None) -> None`
  - `load_last_session(state_file: Path | None = None) -> Path | None`
  - `undo_last_session(manifest_path: Path) -> UndoSummary`

- [ ] **Step 1: Write failing tests in `tests/test_mover.py`**

```python
from pathlib import Path
from unittest.mock import patch
from sortir_foto.config import AnalysisResult, ClassificationResult, FaceMetrics, PhotoUnit
from sortir_foto.mover import ensure_output_folders, move_unit, safe_move_file, undo_last_session, write_csv_report


def _cls(paths: list[Path], category: str) -> ClassificationResult:
    u = PhotoUnit(paths[0].name, paths[0], paths[0], tuple(paths), paths[0].suffix.lower() == ".arw", paths[0].stem, paths[0].parent)
    a = AnalysisResult(u, 300.0, 0.1, 0, 1.0, None, FaceMetrics(0, 0, 0, 0, 0, 0, 0, 0, None))
    return ClassificationResult(a, category, ("tajam",), 300.0, None)


def test_move_unit_handles_collisions_pairs_and_undo_after_manual_delete(tmp_path: Path):
    sub1, sub2 = tmp_path / "Cam1", tmp_path / "Cam2"
    sub1.mkdir(); sub2.mkdir()
    a_raw, a_jpg, a_xmp = sub1 / "IMG_1.ARW", sub1 / "IMG_1.JPG", sub1 / "IMG_1.xmp"
    b_jpg = sub2 / "IMG_1.JPG"
    c_kurang = sub1 / "BAD_1.JPG"
    for f, content in [(a_raw, b"raw"), (a_jpg, b"jpg1"), (a_xmp, b"xmp"), (b_jpg, b"jpg2"), (c_kurang, b"bad")]:
        f.write_bytes(content)

    out_dir = tmp_path
    ensure_output_folders(out_dir)
    manifest = out_dir / "sortir_undo.jsonl"

    r1 = _cls([a_raw, a_jpg, a_xmp], "bagus")
    r2 = _cls([b_jpg], "bagus")
    r3 = _cls([c_kurang], "kurang")

    m1 = move_unit(r1, out_dir, manifest)
    m2 = move_unit(r2, out_dir, manifest)
    m3 = move_unit(r3, out_dir, manifest)

    assert (out_dir / "bagus" / "IMG_1.ARW").exists()
    assert (out_dir / "bagus" / "IMG_1.JPG").exists()
    assert (out_dir / "bagus" / "IMG_1.xmp").exists()
    assert (out_dir / "bagus" / "IMG_1_1.JPG").read_bytes() == b"jpg2"
    assert (out_dir / "kurang" / "BAD_1.JPG").exists()

    csv_path = write_csv_report([(r1, m1), (r2, m2), (r3, m3)], out_dir)
    assert csv_path.exists() and "IMG_1_1.JPG" in csv_path.read_text(encoding="utf-8")

    # User manually deletes file in kurang before Undo
    (out_dir / "kurang" / "BAD_1.JPG").unlink()
    summary = undo_last_session(manifest)
    assert summary.restored == 4
    assert summary.skipped_missing == 1
    assert a_raw.read_bytes() == b"raw"
    assert b_jpg.read_bytes() == b"jpg2"


def test_cross_drive_fallback_cleans_part_on_failure(tmp_path: Path):
    src = tmp_path / "src.jpg"
    dst = tmp_path / "dst" / "src.jpg"
    dst.parent.mkdir()
    src.write_bytes(b"important-photo-bytes")

    with patch("sortir_foto.mover.os.replace", side_effect=OSError(17, "EXDEV")), \
         patch("sortir_foto.mover.shutil.copy2", side_effect=OSError("USB unplugged")):
        try:
            safe_move_file(src, dst)
        except OSError:
            pass

    assert src.exists() and src.read_bytes() == b"important-photo-bytes"
    assert not dst.exists()
    assert not list(dst.parent.glob("*.part"))
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv\Scripts\pytest.exe tests/test_mover.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'sortir_foto.mover'`).

- [ ] **Step 3: Implement `src/sortir_foto/mover.py`**

- `safe_move_file(src, dst)`: try `os.replace(src, dst)`; on cross-device `OSError` (`errno.EXDEV` or WinError 17), copy to `dst.with_name(f".{dst.name}.part")` via `shutil.copy2`, verify `part.stat().st_size == src.stat().st_size`, `os.replace(part, dst)`, then `src.unlink()`. On any error during copy/verify, unlink `part` if it exists and re-raise (source remains intact).
- Collision resolution in `move_unit`: find smallest suffix (`""`, `"_1"`, `"_2"`, ...) where none of the unit's destination filenames exist in `output_dir / category`. Move each file, immediately append JSON line (`MoveRecord`) + `flush()` to `manifest_path`.
- `undo_last_session(manifest_path)`: read JSONL lines in reverse; if `dest_path` missing -> increment `skipped_missing`; if `original_path` already exists -> increment `skipped_conflict`; else `original_path.parent.mkdir(parents=True, exist_ok=True)` + `safe_move_file(dest, orig)` + increment `restored`. Remove `bagus`/`ragu`/`kurang` only if empty. Rename manifest to `.undone` so double-clicking Undo is safe.
- Default `state_file` = `Path(os.environ.get("LOCALAPPDATA", Path.home())) / "SortirFoto" / "last_session.json"`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv\Scripts\pytest.exe tests/test_mover.py -v`
Expected: PASS (2 passed).

---

### Task 7: Multi-Core Pipeline, CustomTkinter Windows UI & Packaging

**Files:**
- Create: `src/sortir_foto/pipeline.py`
- Create: `src/sortir_foto/app.py`
- Create: `SortirFoto.bat`
- Create: `build_exe.ps1`
- Test: `tests/test_pipeline.py`

**Interfaces:**
- Consumes: `SortConfig`, `SessionSummary`, `default_worker_count` from `sortir_foto.config`; `scan_photos` from `sortir_foto.scanner`; `analyze_unit` from `sortir_foto.analyzer`; `classify_all` from `sortir_foto.classifier`; `ensure_output_folders`, `move_unit`, `write_csv_report`, `save_last_session`, `load_last_session`, `undo_last_session` from `sortir_foto.mover`.
- Produces:
  - `ProgressUpdate(phase: str, processed: int, total: int, counts: dict[str, int], message: str | None = None)`
  - `run_sort_pipeline(config: SortConfig, cancel_event: threading.Event | None = None, on_progress: Callable[[ProgressUpdate], None] | None = None, max_workers: int | None = None, state_file: Path | None = None) -> SessionSummary`
  - `SortirFotoApp(ctk.CTk)` and `main()` in `src/sortir_foto/app.py`.

- [ ] **Step 1: Write failing integration tests in `tests/test_pipeline.py`**

```python
import threading
from pathlib import Path
from sortir_foto.config import SortConfig
from sortir_foto.mover import undo_last_session
from sortir_foto.pipeline import run_sort_pipeline


def test_end_to_end_sort_and_undo(tmp_path: Path, make_sharp_image, make_blurry_image, make_shaky_image, save_jpg):
    save_jpg(make_sharp_image(1024, 680, seed=1), tmp_path / "sharp_1.jpg")
    save_jpg(make_sharp_image(1024, 680, seed=1), tmp_path / "sharp_1_dup.jpg")
    save_jpg(make_blurry_image(1024, 680, seed=2), tmp_path / "blurry.jpg")
    save_jpg(make_shaky_image(1024, 680, seed=3, kernel_size=21), tmp_path / "shaky.jpg")
    (tmp_path / "corrupt.jpg").write_bytes(b"broken")

    cfg = SortConfig(source_dir=tmp_path, output_dir=tmp_path, include_subfolders=True)
    summary = run_sort_pipeline(cfg, max_workers=2, state_file=tmp_path / "state.json")

    assert summary.total_units == 5
    assert summary.counts["bagus"] >= 1
    assert summary.counts["kurang"] >= 2
    assert (tmp_path / "ragu" / "corrupt.jpg").exists()
    assert summary.manifest_path and summary.manifest_path.exists()
    assert summary.csv_path and summary.csv_path.exists()

    undo = undo_last_session(summary.manifest_path)
    assert undo.restored == 5
    assert (tmp_path / "sharp_1.jpg").exists()


def test_cancel_mid_run_stops_cleanly_and_preserves_undo(tmp_path: Path, make_sharp_image, save_jpg):
    for i in range(4):
        save_jpg(make_sharp_image(640, 480, seed=i + 10), tmp_path / f"img_{i}.jpg")
    cancel = threading.Event()

    def stop_on_move(update):
        if update.phase == "Memindahkan file..." and update.processed >= 1:
            cancel.set()

    cfg = SortConfig(source_dir=tmp_path, output_dir=tmp_path)
    summary = run_sort_pipeline(cfg, cancel_event=cancel, on_progress=stop_on_move, max_workers=2, state_file=tmp_path / "state.json")
    assert summary.cancelled is True
    assert 1 <= summary.moved_units < 4
    undo = undo_last_session(summary.manifest_path)
    assert undo.restored == summary.moved_units
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv\Scripts\pytest.exe tests/test_pipeline.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'sortir_foto.pipeline'`).

- [ ] **Step 3: Implement `src/sortir_foto/pipeline.py`**

Implement 3 phases:
1. Scan via `scan_photos`; if 0 units, return empty `SessionSummary`.
2. Parallel analysis with `ProcessPoolExecutor(max_workers=max_workers or default_worker_count())` submitting `analyze_unit`; check `cancel_event` between futures (`future.cancel()` remaining if cancelled). Emit progress updates.
3. Classify via `classify_all`.
4. `ensure_output_folders`, create `manifest_path = output_dir / "sortir_undo.jsonl"`, move units sequentially via `move_unit`, checking `cancel_event` after each unit completes; `save_last_session(manifest_path, state_file=state_file)` as soon as at least 1 unit moved; write CSV log via `write_csv_report`.

- [ ] **Step 4: Implement CustomTkinter UI in `src/sortir_foto/app.py`, `SortirFoto.bat`, and `build_exe.ps1`**

In `src/sortir_foto/app.py`:
- Clean single-window `SortirFotoApp(ctk.CTk)` matching the spec sketch:
  - Source folder input + `Pilih Folder...` (`filedialog.askdirectory`) + `Sertakan subfolder` checkbox (default checked).
  - Output mode radios: `Di dalam folder sumber (instan)` vs `Folder tujuan lain` + input & browse button (disabled when default selected).
  - Criteria checkboxes: `Duplikat`, `Wajah tidak jelas`, `Blur`, `Shaky` (all checked by default).
  - Sensitivity `CTkSegmentedButton`: `["Longgar", "Normal", "Ketat"]` (default `"Normal"`).
  - Action buttons: `Mulai Sortir`, `Batal` (disabled when idle), `Undo Terakhir` (enabled when `load_last_session()` finds an existing manifest).
  - Progress label, `CTkProgressBar`, processed/total + speed (`foto/dtk`) + ETA, summary badges (`Bagus`, `Ragu`, `Kurang`).
  - Quick-open buttons (`Buka Bagus`, `Buka Ragu`, `Buka Kurang`) opening Windows Explorer via `os.startfile`.
  - Scrollable read-only log box at bottom.
- Must call `multiprocessing.freeze_support()` in `if __name__ == "__main__":` so PyInstaller `.exe` spawns `ProcessPoolExecutor` workers safely on Windows!
- Run pipeline/undo in daemon `threading.Thread`, communicate via `queue.Queue`, poll with `self.after(100, ...)`.

In `SortirFoto.bat`: launch `".venv\Scripts\pythonw.exe" -m sortir_foto.app` (with fallback message if `.venv` missing).
In `build_exe.ps1`: run PyInstaller `--noconfirm --onedir --windowed --name SortirFoto --add-data "assets;assets" --collect-all customtkinter src/sortir_foto/app.py`.

- [ ] **Step 5: Run full test suite and smoke-test UI instantiation**

Run:
```powershell
.venv\Scripts\pytest.exe -v
.venv\Scripts\python.exe -c "from sortir_foto.app import SortirFotoApp; app = SortirFotoApp(); app.update(); app.destroy(); print('UI_SMOKE_OK')"
```
Expected: All pytest tests PASS and `UI_SMOKE_OK` printed cleanly.
