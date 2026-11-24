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
    summary = run_sort_pipeline(
        cfg,
        cancel_event=cancel,
        on_progress=stop_on_move,
        max_workers=2,
        state_file=tmp_path / "state.json",
    )
    assert summary.cancelled is True
    assert 1 <= summary.moved_units < 4
    assert summary.manifest_path is not None
    undo = undo_last_session(summary.manifest_path)
    assert undo.restored == summary.moved_units


def test_cancel_during_classify_skips_creating_folders_and_moving(tmp_path: Path, make_sharp_image, save_jpg):
    save_jpg(make_sharp_image(640, 480, seed=1), tmp_path / "a.jpg")
    cancel = threading.Event()

    def stop_on_cluster(update):
        if update.phase == "Mengelompokkan duplikat...":
            cancel.set()

    cfg = SortConfig(source_dir=tmp_path, output_dir=tmp_path)
    summary = run_sort_pipeline(
        cfg,
        cancel_event=cancel,
        on_progress=stop_on_cluster,
        max_workers=1,
        state_file=tmp_path / "state.json",
    )
    assert summary.cancelled is True
    assert summary.moved_units == 0
    assert (tmp_path / "a.jpg").exists()
    assert not (tmp_path / "bagus").exists()

