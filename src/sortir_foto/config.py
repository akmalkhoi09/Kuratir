from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

RAW_EXTENSIONS: frozenset[str] = frozenset({
    ".cr2", ".cr3", ".nef", ".nrw", ".arw", ".srf", ".sr2",
    ".raf", ".orf", ".rw2", ".dng", ".pef", ".srw", ".3fr",
    ".x3f", ".kdc", ".dcr", ".mrw", ".iiq",
})
JPG_EXTENSIONS: frozenset[str] = frozenset({".jpg", ".jpeg"})
SIDECAR_EXTENSIONS: frozenset[str] = frozenset({".xmp", ".thm", ".aae", ".dop"})
OUTPUT_FOLDERS: tuple[str, str, str] = ("bagus", "ragu", "kurang")
IGNORED_DIRS: frozenset[str] = frozenset({
    "$recycle.bin",
    "system volume information",
    "bagus",
    "ragu",
    "kurang",
})
MAX_ANALYSIS_EDGE: int = 1024

Sensitivity = Literal["Longgar", "Normal", "Ketat"]
Category = Literal["bagus", "ragu", "kurang"]


@dataclass(frozen=True)
class Thresholds:
    blur_kurang: float
    blur_ragu: float
    shaky_kurang: float
    shaky_ragu: float
    face_sharp_kurang: float
    face_sharp_ragu: float
    face_dark_kurang: float
    face_dark_ragu: float
    face_bright_kurang: float
    face_bright_ragu: float
    face_contrast_kurang: float
    face_contrast_ragu: float
    face_conf_ragu: float
    face_pose_ragu: float
    face_pose_kurang: float
    face_yaw5_kurang: float
    eye_blink_ragu: float
    eye_blink_kurang: float
    dup_identical_hamming: int
    dup_burst_hamming: int
    dup_center_identical: int
    dup_center_burst: int
    dup_burst_window_sec: float


_PRESETS: dict[Sensitivity, Thresholds] = {
    "Longgar": Thresholds(
        blur_kurang=55.0,
        blur_ragu=105.0,
        shaky_kurang=0.78,
        shaky_ragu=0.58,
        face_sharp_kurang=65.0,
        face_sharp_ragu=135.0,
        face_dark_kurang=28.0,
        face_dark_ragu=42.0,
        face_bright_kurang=238.0,
        face_bright_ragu=225.0,
        face_contrast_kurang=14.0,
        face_contrast_ragu=20.0,
        face_conf_ragu=0.60,
        face_pose_ragu=34.0,
        face_pose_kurang=42.0,
        face_yaw5_kurang=0.78,
        eye_blink_ragu=0.48,
        eye_blink_kurang=0.68,
        dup_identical_hamming=3,
        dup_burst_hamming=5,
        dup_center_identical=8,
        dup_center_burst=18,
        dup_burst_window_sec=4.0,
    ),
    "Normal": Thresholds(
        blur_kurang=85.0,
        blur_ragu=145.0,
        shaky_kurang=0.65,
        shaky_ragu=0.46,
        face_sharp_kurang=100.0,
        face_sharp_ragu=200.0,
        face_dark_kurang=36.0,
        face_dark_ragu=52.0,
        face_bright_kurang=232.0,
        face_bright_ragu=218.0,
        face_contrast_kurang=18.0,
        face_contrast_ragu=25.0,
        face_conf_ragu=0.68,
        face_pose_ragu=30.0,
        face_pose_kurang=35.0,
        face_yaw5_kurang=0.58,
        eye_blink_ragu=0.40,
        eye_blink_kurang=0.58,
        dup_identical_hamming=4,
        dup_burst_hamming=7,
        dup_center_identical=10,
        dup_center_burst=22,
        dup_burst_window_sec=6.0,
    ),
    "Ketat": Thresholds(
        blur_kurang=130.0,
        blur_ragu=220.0,
        shaky_kurang=0.52,
        shaky_ragu=0.36,
        face_sharp_kurang=160.0,
        face_sharp_ragu=300.0,
        face_dark_kurang=44.0,
        face_dark_ragu=62.0,
        face_bright_kurang=226.0,
        face_bright_ragu=210.0,
        face_contrast_kurang=22.0,
        face_contrast_ragu=30.0,
        face_conf_ragu=0.75,
        face_pose_ragu=28.0,
        face_pose_kurang=34.0,
        face_yaw5_kurang=0.56,
        eye_blink_ragu=0.34,
        eye_blink_kurang=0.50,
        dup_identical_hamming=5,
        dup_burst_hamming=9,
        dup_center_identical=12,
        dup_center_burst=26,
        dup_burst_window_sec=8.0,
    ),
}


def get_thresholds(sensitivity: Sensitivity) -> Thresholds:
    return _PRESETS[sensitivity]


def default_worker_count() -> int:
    return min(6, max(2, (os.cpu_count() or 4) - 2))


def resource_path(relative: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
    return base / relative


def app_data_dir(
    platform: str | None = None,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path:
    plat = platform or sys.platform
    env_map = os.environ if env is None else env
    home_dir = Path.home() if home is None else home
    if plat == "win32":
        return Path(env_map.get("LOCALAPPDATA") or str(home_dir)) / "SortirFoto"
    if plat == "darwin":
        return home_dir / "Library" / "Application Support" / "Kuratir"
    xdg = env_map.get("XDG_DATA_HOME", "").strip()
    base = Path(xdg) if xdg else (home_dir / ".local" / "share")
    return base / "kuratir"


def open_in_file_manager(target: Path, platform: str | None = None) -> None:
    plat = platform or sys.platform
    if plat == "win32":
        os.startfile(str(target))
    elif plat == "darwin":
        subprocess.Popen(["open", str(target)])
    else:
        subprocess.Popen(["xdg-open", str(target)])


@dataclass(frozen=True)
class SortConfig:
    source_dir: Path
    output_dir: Path
    include_subfolders: bool = True
    check_duplicate: bool = True
    check_face: bool = True
    require_face: bool = False
    check_closed_eyes: bool = True
    check_blur: bool = True
    check_shaky: bool = True
    sensitivity: Sensitivity = "Normal"


@dataclass(frozen=True)
class PhotoUnit:
    unit_id: str
    primary_path: Path
    analysis_path: Path
    all_paths: tuple[Path, ...]
    is_raw_unit: bool
    stem: str
    parent_dir: Path


@dataclass(frozen=True)
class FaceMetrics:
    count: int
    primary_sharpness: float
    primary_brightness: float
    primary_contrast: float
    primary_confidence: float
    worst_cosubject_sharpness: float
    worst_cosubject_brightness: float
    worst_cosubject_contrast: float
    primary_bbox: tuple[int, int, int, int] | None
    eye_blink_score: float = 0.0
    pose_angle: float = 0.0
    yaw_5pt: float = 0.0


@dataclass(frozen=True)
class AnalysisResult:
    unit: PhotoUnit
    blur_score: float
    shaky_score: float
    dhash: int
    timestamp: float
    exposure_time: float | None
    face: FaceMetrics
    load_error: str | None = None
    center_dhash: int = 0
    thumb_jpeg: bytes | None = None


@dataclass(frozen=True)
class ClassificationResult:
    analysis: AnalysisResult
    category: Category
    reasons: tuple[str, ...]
    quality_score: float
    duplicate_of: str | None = None


@dataclass(frozen=True)
class MoveRecord:
    original_path: str
    dest_path: str
    category: str
    unit_id: str


@dataclass(frozen=True)
class UndoSummary:
    restored: int = 0
    skipped_missing: int = 0
    skipped_conflict: int = 0
    errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class SessionSummary:
    total_units: int
    analyzed_units: int
    moved_units: int
    counts: dict[str, int] = field(default_factory=lambda: {"bagus": 0, "ragu": 0, "kurang": 0})
    errors: int = 0
    cancelled: bool = False
    manifest_path: Path | None = None
    csv_path: Path | None = None
    elapsed_sec: float = 0.0
