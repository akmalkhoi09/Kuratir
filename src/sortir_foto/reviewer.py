from __future__ import annotations

import csv
import json
import os
from dataclasses import dataclass
from pathlib import Path

from sortir_foto.config import Category, OUTPUT_FOLDERS, PhotoUnit
from sortir_foto.mover import _resolve_unit_destinations, safe_move_file
from sortir_foto.scanner import scan_photos


def default_ui_state_file() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
    return base / "SortirFoto" / "ui_state.json"


def detect_sorted_root(folder: Path) -> Path | None:
    """Return folder (or its parent if user picked bagus/ragu/kurang directly) when sorted subfolders exist."""
    try:
        p = Path(folder)
        if not p.is_dir():
            return None
        if any((p / name).is_dir() for name in OUTPUT_FOLDERS):
            return p
        if p.name.lower() in OUTPUT_FOLDERS and p.parent.is_dir():
            if any((p.parent / name).is_dir() for name in OUTPUT_FOLDERS):
                return p.parent
    except OSError:
        return None
    return None


def save_ui_state(
    source_dir: str,
    output_dir: str,
    output_mode: str,
    state_file: Path | None = None,
    appearance_mode: str | None = None,
) -> None:
    target = state_file or default_ui_state_file()
    existing_mode = load_ui_state(target).get("appearance_mode") if appearance_mode is None else appearance_mode
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        payload: dict[str, str] = {
            "source_dir": source_dir,
            "output_dir": output_dir,
            "output_mode": output_mode,
        }
        if existing_mode in ("Dark", "Light"):
            payload["appearance_mode"] = existing_mode
        target.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def load_ui_state(state_file: Path | None = None) -> dict[str, str]:
    target = state_file or default_ui_state_file()
    try:
        if not target.is_file():
            return {}
        data = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {k: str(v) for k, v in data.items() if isinstance(k, str)}
    except Exception:
        pass
    return {}


@dataclass(frozen=True)
class ReassignRecord:
    moves: tuple[tuple[Path, Path], ...]
    from_category: Category
    to_category: Category
    unit_name: str


def list_category_units(output_dir: Path, category: Category) -> list[PhotoUnit]:
    folder = Path(output_dir) / category
    if not folder.is_dir():
        return []
    return scan_photos(folder, include_subfolders=False)


def count_category_units(output_dir: Path) -> dict[str, int]:
    out = Path(output_dir)
    return {
        cat: len(list_category_units(out, cat))  # type: ignore[arg-type]
        for cat in OUTPUT_FOLDERS
    }


def reassign_unit(
    unit: PhotoUnit,
    source_category: Category,
    target_category: Category,
    output_dir: Path,
) -> ReassignRecord | None:
    if source_category == target_category:
        return None
    dest_folder = Path(output_dir) / target_category
    dest_folder.mkdir(parents=True, exist_ok=True)
    pairs = _resolve_unit_destinations(unit.all_paths, dest_folder)
    moved: list[tuple[Path, Path]] = []
    for src, dst in pairs:
        safe_move_file(src, dst)
        moved.append((src, dst))
    return ReassignRecord(
        moves=tuple(moved),
        from_category=source_category,
        to_category=target_category,
        unit_name=unit.primary_path.name,
    )


def undo_reassign(record: ReassignRecord) -> bool:
    # Verify none of the original target paths are occupied before moving back
    for orig, dest in record.moves:
        if not dest.exists() or orig.exists():
            return False
    for orig, dest in reversed(record.moves):
        orig.parent.mkdir(parents=True, exist_ok=True)
        safe_move_file(dest, orig)
    return True


def load_latest_csv_reasons(output_dir: Path) -> dict[str, str]:
    out = Path(output_dir)
    if not out.is_dir():
        return {}
    logs = sorted(out.glob("sortir_log_*.csv"), key=lambda p: p.name, reverse=True)
    if not logs:
        return {}
    reasons: dict[str, str] = {}
    try:
        with logs[0].open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                fname = (row.get("filename") or "").strip().lower()
                reason = (row.get("reasons") or "").strip()
                if fname and reason:
                    reasons[fname] = reason
    except OSError:
        return {}
    return reasons
