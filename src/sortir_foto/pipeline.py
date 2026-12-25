from __future__ import annotations

import multiprocessing
import os
import sys
import threading
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from sortir_foto.analyzer import analyze_unit
from sortir_foto.classifier import classify_all
from sortir_foto.config import (
    AnalysisResult,
    ClassificationResult,
    MoveRecord,
    SessionSummary,
    SortConfig,
    default_worker_count,
)
from sortir_foto.mover import (
    ensure_output_folders,
    move_unit,
    save_last_session,
    write_csv_report,
)
from sortir_foto.scanner import scan_photos


_SINGLE_THREAD_ENV = (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
)
_BELOW_NORMAL_PRIORITY_CLASS = 0x00004000


def _init_worker_process() -> None:
    """Keep each worker single-threaded and below-normal priority so Windows stays responsive."""
    for key in _SINGLE_THREAD_ENV:
        os.environ[key] = "1"
    try:
        import cv2

        cv2.setNumThreads(1)
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.windll.kernel32
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            kernel32.SetPriorityClass.argtypes = (wintypes.HANDLE, wintypes.DWORD)
            kernel32.SetPriorityClass.restype = wintypes.BOOL
            kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), _BELOW_NORMAL_PRIORITY_CLASS)
        except Exception:
            pass
    elif hasattr(os, "nice"):
        try:
            os.nice(10)
        except OSError:
            pass


@dataclass(frozen=True)
class ProgressUpdate:
    phase: str
    processed: int
    total: int
    counts: dict[str, int]
    message: str | None = None
    current_path: Path | None = None
    current_name: str | None = None
    current_category: str | None = None
    current_thumb_jpeg: bytes | None = None


def _emit(
    cb: Callable[[ProgressUpdate], None] | None,
    phase: str,
    processed: int,
    total: int,
    counts: dict[str, int],
    message: str | None = None,
    current_path: Path | None = None,
    current_name: str | None = None,
    current_category: str | None = None,
    current_thumb_jpeg: bytes | None = None,
) -> None:
    if cb is not None:
        cb(
            ProgressUpdate(
                phase=phase,
                processed=processed,
                total=total,
                counts=dict(counts),
                message=message,
                current_path=current_path,
                current_name=current_name,
                current_category=current_category,
                current_thumb_jpeg=current_thumb_jpeg,
            )
        )


def run_sort_pipeline(
    config: SortConfig,
    cancel_event: threading.Event | None = None,
    on_progress: Callable[[ProgressUpdate], None] | None = None,
    max_workers: int | None = None,
    state_file: Path | None = None,
) -> SessionSummary:
    t0 = time.perf_counter()
    counts = {"bagus": 0, "ragu": 0, "kurang": 0}

    _emit(on_progress, "Memindai file...", 0, 0, counts, f"Memindai folder: {config.source_dir}")
    units = scan_photos(
        config.source_dir,
        include_subfolders=config.include_subfolders,
        output_dir=config.output_dir,
    )
    total = len(units)
    if total == 0:
        _emit(on_progress, "Selesai", 0, 0, counts, "Tidak ada file foto RAW/JPG ditemukan.")
        return SessionSummary(
            total_units=0,
            analyzed_units=0,
            moved_units=0,
            counts=counts,
            elapsed_sec=time.perf_counter() - t0,
        )

    _emit(on_progress, "Menganalisis foto...", 0, total, counts, f"Ditemukan {total} unit foto. Mulai analisis...")

    workers = max_workers or default_worker_count()
    workers = max(1, min(workers, total))

    analyzed_map: dict[int, AnalysisResult] = {}
    cancelled = False
    error_count = 0

    for key in _SINGLE_THREAD_ENV:
        os.environ.setdefault(key, "1")

    with ProcessPoolExecutor(
        max_workers=workers,
        mp_context=multiprocessing.get_context("spawn"),
        initializer=_init_worker_process,
    ) as pool:
        future_to_idx = {
            pool.submit(
                analyze_unit,
                unit,
                check_face=config.check_face,
                require_face=config.require_face,
                check_closed_eyes=config.check_closed_eyes,
                check_blur=config.check_blur,
                check_shaky=config.check_shaky,
                check_duplicate=config.check_duplicate,
                make_thumb=(on_progress is not None),
            ): idx
            for idx, unit in enumerate(units)
        }
        done_count = 0
        for fut in as_completed(future_to_idx):
            idx = future_to_idx[fut]
            try:
                res = fut.result()
            except Exception as exc:
                # Never crash batch if a worker raises unexpectedly
                from sortir_foto.config import FaceMetrics
                res = AnalysisResult(
                    unit=units[idx],
                    blur_score=0.0,
                    shaky_score=0.0,
                    dhash=0,
                    timestamp=0.0,
                    exposure_time=None,
                    face=FaceMetrics(0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, None),
                    load_error=str(exc),
                )
            if res.load_error:
                error_count += 1
            analyzed_map[idx] = res
            done_count += 1

            msg = f"Peringatan: {res.unit.primary_path.name} ({res.load_error})" if res.load_error else None
            _emit(
                on_progress,
                "Menganalisis foto...",
                done_count,
                total,
                counts,
                msg,
                current_path=None if res.load_error else res.unit.analysis_path,
                current_name=res.unit.primary_path.name,
                current_thumb_jpeg=res.thumb_jpeg,
            )

            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                for pending in future_to_idx:
                    pending.cancel()
                break

    if cancelled:
        _emit(on_progress, "Dibatalkan", len(analyzed_map), total, counts, "Proses dibatalkan sebelum pemindahan file.")
        return SessionSummary(
            total_units=total,
            analyzed_units=len(analyzed_map),
            moved_units=0,
            counts=counts,
            errors=error_count,
            cancelled=True,
            elapsed_sec=time.perf_counter() - t0,
        )

    ordered_results = [analyzed_map[i] for i in range(total)]

    _emit(on_progress, "Mengelompokkan duplikat...", total, total, counts, "Mengelompokkan duplikat dan menentukan kategori...")
    if cancel_event is not None and cancel_event.is_set():
        _emit(on_progress, "Dibatalkan", len(ordered_results), total, counts, "Proses dibatalkan sebelum pemindahan file.")
        return SessionSummary(
            total_units=total,
            analyzed_units=len(ordered_results),
            moved_units=0,
            counts=counts,
            errors=error_count,
            cancelled=True,
            elapsed_sec=time.perf_counter() - t0,
        )

    classified = classify_all(ordered_results, config)

    if cancel_event is not None and cancel_event.is_set():
        _emit(on_progress, "Dibatalkan", len(ordered_results), total, counts, "Proses dibatalkan sebelum pemindahan file.")
        return SessionSummary(
            total_units=total,
            analyzed_units=len(ordered_results),
            moved_units=0,
            counts=counts,
            errors=error_count,
            cancelled=True,
            elapsed_sec=time.perf_counter() - t0,
        )

    ensure_output_folders(config.output_dir)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    manifest_path = Path(config.output_dir) / f"sortir_undo_{stamp}.jsonl"

    moved_units = 0
    session_saved = False
    report_rows: list[tuple[ClassificationResult, list[MoveRecord]]] = []

    _emit(on_progress, "Memindahkan file...", 0, total, counts, "Memindahkan file ke folder bagus / ragu / kurang...")
    for idx, cls_res in enumerate(classified, start=1):
        try:
            moves = move_unit(cls_res, config.output_dir, manifest_path)
            moved_units += 1
            counts[cls_res.category] += 1
            report_rows.append((cls_res, moves))
            analysis_orig = str(cls_res.analysis.unit.analysis_path)
            moved_preview_path = next(
                (Path(m.dest_path) for m in moves if m.original_path == analysis_orig),
                Path(moves[0].dest_path) if moves else None,
            )
            _emit(
                on_progress,
                "Memindahkan file...",
                idx,
                total,
                counts,
                current_path=moved_preview_path,
                current_name=cls_res.analysis.unit.primary_path.name,
                current_category=cls_res.category,
                current_thumb_jpeg=cls_res.analysis.thumb_jpeg,
            )
        except Exception as exc:
            error_count += 1
            report_rows.append((cls_res, []))
            _emit(
                on_progress,
                "Memindahkan file...",
                idx,
                total,
                counts,
                f"Gagal memindahkan {cls_res.analysis.unit.primary_path.name}: {exc}",
            )
        finally:
            if not session_saved and manifest_path.is_file():
                save_last_session(manifest_path, state_file=state_file)
                session_saved = True

        if cancel_event is not None and cancel_event.is_set():
            cancelled = True
            break

    csv_path: Path | None = None
    if report_rows:
        try:
            csv_path = write_csv_report(report_rows, config.output_dir)
        except OSError as exc:
            error_count += 1
            _emit(on_progress, "Memindahkan file...", moved_units, total, counts, f"Peringatan: gagal tulis log CSV ({exc})")
    final_manifest = manifest_path if manifest_path.is_file() else None
    elapsed = time.perf_counter() - t0

    status_label = "Dibatalkan" if cancelled else "Selesai"
    summary_msg = (
        f"{status_label} dalam {elapsed:.1f} dtk: "
        f"Bagus: {counts['bagus']}, Ragu: {counts['ragu']}, Kurang: {counts['kurang']}"
        + (f", Error: {error_count}" if error_count else "")
    )
    _emit(on_progress, status_label, moved_units, total, counts, summary_msg)

    return SessionSummary(
        total_units=total,
        analyzed_units=len(ordered_results),
        moved_units=moved_units,
        counts=counts,
        errors=error_count,
        cancelled=cancelled,
        manifest_path=final_manifest,
        csv_path=csv_path,
        elapsed_sec=elapsed,
    )
