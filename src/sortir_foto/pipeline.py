from __future__ import annotations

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


@dataclass(frozen=True)
class ProgressUpdate:
    phase: str
    processed: int
    total: int
    counts: dict[str, int]
    message: str | None = None


def _emit(
    cb: Callable[[ProgressUpdate], None] | None,
    phase: str,
    processed: int,
    total: int,
    counts: dict[str, int],
    message: str | None = None,
) -> None:
    if cb is not None:
        cb(ProgressUpdate(phase=phase, processed=processed, total=total, counts=dict(counts), message=message))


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

    with ProcessPoolExecutor(max_workers=workers) as pool:
        future_to_idx = {pool.submit(analyze_unit, unit): idx for idx, unit in enumerate(units)}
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
            _emit(on_progress, "Menganalisis foto...", done_count, total, counts, msg)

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
            _emit(on_progress, "Memindahkan file...", idx, total, counts)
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
        f"{status_label} dalam {elapsed:.1f} dtk — "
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
