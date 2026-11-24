from __future__ import annotations

import csv
import errno
import json
import os
import shutil
import stat
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from sortir_foto.config import (
    ClassificationResult,
    MoveRecord,
    OUTPUT_FOLDERS,
    UndoSummary,
)


def default_state_file() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
    return base / "SortirFoto" / "last_session.json"


def ensure_output_folders(output_dir: Path) -> dict[str, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    folders: dict[str, Path] = {}
    for name in OUTPUT_FOLDERS:
        folder = out / name
        folder.mkdir(parents=True, exist_ok=True)
        folders[name] = folder
    return folders


def _is_cross_device_error(exc: OSError) -> bool:
    return exc.errno == errno.EXDEV or getattr(exc, "winerror", None) == 17


def _force_unlink(path: Path) -> None:
    try:
        path.unlink()
    except PermissionError:
        os.chmod(path, stat.S_IWRITE)
        path.unlink()


def safe_move_file(src: Path, dst: Path) -> None:
    src_path = Path(src)
    dst_path = Path(dst)
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(src_path, dst_path)
        return
    except OSError as exc:
        if not _is_cross_device_error(exc):
            raise

    part = dst_path.with_name(f".{dst_path.name}.part")
    try:
        expected_size = src_path.stat().st_size
        shutil.copy2(src_path, part)
        copied_size = part.stat().st_size
        if copied_size != expected_size:
            raise OSError(
                f"Ukuran file salinan tidak cocok ({copied_size} != {expected_size}) untuk {src_path.name}"
            )
        os.replace(part, dst_path)
    except Exception:
        if part.exists():
            try:
                _force_unlink(part)
            except OSError:
                pass
        raise

    _force_unlink(src_path)


def _resolve_unit_destinations(paths: tuple[Path, ...], dest_folder: Path) -> list[tuple[Path, Path]]:
    counter = 0
    while True:
        suffix = "" if counter == 0 else f"_{counter}"
        candidates: list[tuple[Path, Path]] = []
        collision = False
        for p in paths:
            target = dest_folder / f"{p.stem}{suffix}{p.suffix}"
            if target.exists():
                collision = True
                break
            candidates.append((p, target))
        if not collision:
            return candidates
        counter += 1


def move_unit(
    result: ClassificationResult,
    output_dir: Path,
    manifest_path: Path,
) -> list[MoveRecord]:
    unit = result.analysis.unit
    dest_folder = Path(output_dir) / result.category
    dest_folder.mkdir(parents=True, exist_ok=True)

    pairs = _resolve_unit_destinations(unit.all_paths, dest_folder)
    records: list[MoveRecord] = []

    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    with manifest_path.open("a", encoding="utf-8") as mf:
        for src, dst in pairs:
            safe_move_file(src, dst)
            rec = MoveRecord(
                original_path=str(src),
                dest_path=str(dst),
                category=result.category,
                unit_id=unit.unit_id,
            )
            mf.write(json.dumps(asdict(rec), ensure_ascii=False) + "\n")
            mf.flush()
            records.append(rec)

    return records


def write_csv_report(
    rows: list[tuple[ClassificationResult, list[MoveRecord]]],
    output_dir: Path,
) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_path = Path(output_dir) / f"sortir_log_{stamp}.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow([
            "filename",
            "category",
            "reasons",
            "blur_score",
            "shaky_score",
            "face_score",
            "eye_blink",
            "duplicate_of",
            "original_path",
            "dest_path",
        ])
        for cls, moves in rows:
            a = cls.analysis
            reasons_str = "; ".join(cls.reasons)
            face_val = f"{a.face.primary_sharpness:.1f}" if a.face.count > 0 else "N/A"
            blink_val = f"{a.face.eye_blink_score:.2f}" if a.face.count > 0 else "N/A"
            if moves:
                for m in moves:
                    writer.writerow([
                        Path(m.dest_path).name,
                        cls.category,
                        reasons_str,
                        f"{a.blur_score:.1f}",
                        f"{a.shaky_score:.3f}",
                        face_val,
                        blink_val,
                        cls.duplicate_of or "",
                        m.original_path,
                        m.dest_path,
                    ])
            else:
                writer.writerow([
                    a.unit.primary_path.name,
                    cls.category,
                    reasons_str,
                    f"{a.blur_score:.1f}",
                    f"{a.shaky_score:.3f}",
                    face_val,
                    blink_val,
                    cls.duplicate_of or "",
                    str(a.unit.primary_path),
                    "",
                ])
    return csv_path


def save_last_session(manifest_path: Path, state_file: Path | None = None) -> None:
    target = state_file or default_state_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "manifest_path": str(Path(manifest_path).resolve()),
        "saved_at": datetime.now().isoformat(),
    }
    target.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def load_last_session(state_file: Path | None = None) -> Path | None:
    target = state_file or default_state_file()
    try:
        if not target.is_file():
            return None
        data = json.loads(target.read_text(encoding="utf-8"))
        mp = Path(data["manifest_path"])
        return mp if mp.is_file() else None
    except Exception:
        return None


def undo_last_session(manifest_path: Path) -> UndoSummary:
    mp = Path(manifest_path)
    if not mp.is_file():
        return UndoSummary(errors=(f"Manifest Undo tidak ditemukan: {mp}",))

    lines = [ln.strip() for ln in mp.read_text(encoding="utf-8").splitlines() if ln.strip()]
    restored = 0
    skipped_missing = 0
    skipped_conflict = 0
    errors: list[str] = []
    remaining_failed_lines: list[str] = []

    for raw_line in reversed(lines):
        try:
            rec = json.loads(raw_line)
            orig = Path(rec["original_path"])
            dest = Path(rec["dest_path"])
        except Exception as exc:
            errors.append(f"Baris manifest rusak: {exc}")
            continue

        if not dest.exists():
            skipped_missing += 1
            continue
        if orig.exists():
            skipped_conflict += 1
            continue

        try:
            orig.parent.mkdir(parents=True, exist_ok=True)
            safe_move_file(dest, orig)
            restored += 1
        except Exception as exc:
            errors.append(f"Gagal kembalikan {dest.name}: {exc}")
            remaining_failed_lines.append(raw_line)

    # Remove empty category folders only if completely empty
    for folder_name in OUTPUT_FOLDERS:
        folder = mp.parent / folder_name
        if folder.is_dir():
            try:
                folder.rmdir()
            except OSError:
                pass

    if remaining_failed_lines:
        # Keep only unrestored records so user can retry Undo once lock/drive issue clears.
        tmp_mp = mp.with_suffix(".jsonl.tmp")
        tmp_mp.write_text("\n".join(reversed(remaining_failed_lines)) + "\n", encoding="utf-8")
        os.replace(tmp_mp, mp)
    elif not errors:
        # Mark manifest consumed only when no errors remain.
        done_path = mp.with_suffix(".jsonl.undone")
        if done_path.exists():
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            done_path = mp.with_name(f"{mp.stem}_{stamp}.jsonl.undone")
        try:
            os.replace(mp, done_path)
        except OSError:
            pass

    return UndoSummary(
        restored=restored,
        skipped_missing=skipped_missing,
        skipped_conflict=skipped_conflict,
        errors=tuple(errors),
    )
