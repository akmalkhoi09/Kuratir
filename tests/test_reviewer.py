from pathlib import Path

from sortir_foto.mover import ensure_output_folders
from sortir_foto.reviewer import (
    count_category_units,
    list_category_units,
    load_latest_csv_reasons,
    reassign_unit,
    undo_reassign,
)


def test_list_count_reassign_and_undo_with_raw_jpg_pair_and_collision(tmp_path: Path):
    ensure_output_folders(tmp_path)
    ragu = tmp_path / "ragu"
    bagus = tmp_path / "bagus"

    # Unit in ragu: RAW + JPG + sidecar
    (ragu / "IMG_10.CR3").write_bytes(b"raw10")
    (ragu / "IMG_10.JPG").write_bytes(b"jpg10")
    (ragu / "IMG_10.xmp").write_bytes(b"xmp10")
    # Existing colliding filename in bagus
    (bagus / "IMG_10.JPG").write_bytes(b"existing-bagus")

    assert count_category_units(tmp_path) == {"bagus": 1, "ragu": 1, "kurang": 0}
    ragu_units = list_category_units(tmp_path, "ragu")
    assert len(ragu_units) == 1
    unit = ragu_units[0]
    assert {p.name for p in unit.all_paths} == {"IMG_10.CR3", "IMG_10.JPG", "IMG_10.xmp"}

    # No-op when target == source
    assert reassign_unit(unit, "ragu", "ragu", tmp_path) is None

    # Move ragu -> bagus (must disambiguate with _1 across all 3 bundled files)
    rec = reassign_unit(unit, "ragu", "bagus", tmp_path)
    assert rec is not None
    assert count_category_units(tmp_path) == {"bagus": 2, "ragu": 0, "kurang": 0}
    assert (bagus / "IMG_10.JPG").read_bytes() == b"existing-bagus"
    assert (bagus / "IMG_10_1.CR3").read_bytes() == b"raw10"
    assert (bagus / "IMG_10_1.JPG").read_bytes() == b"jpg10"
    assert (bagus / "IMG_10_1.xmp").read_bytes() == b"xmp10"

    # Undo reassignment restores all 3 files back to ragu
    assert undo_reassign(rec) is True
    assert count_category_units(tmp_path) == {"bagus": 1, "ragu": 1, "kurang": 0}
    assert (ragu / "IMG_10.CR3").read_bytes() == b"raw10"
    assert (ragu / "IMG_10.JPG").read_bytes() == b"jpg10"
    assert (ragu / "IMG_10.xmp").read_bytes() == b"xmp10"


def test_load_latest_csv_reasons_reads_most_recent_log(tmp_path: Path):
    (tmp_path / "sortir_log_20261124_100000.csv").write_text(
        "filename,category,reasons\nIMG_1.JPG,kurang,old reason\n",
        encoding="utf-8-sig",
    )
    (tmp_path / "sortir_log_20261124_120000.csv").write_text(
        "filename,category,reasons\nIMG_1.JPG,ragu,mata merem / berkedip\nIMG_2.CR3,kurang,wajah menoleh\n",
        encoding="utf-8-sig",
    )

    reasons = load_latest_csv_reasons(tmp_path)
    assert reasons["img_1.jpg"] == "mata merem / berkedip"
    assert reasons["img_2.cr3"] == "wajah menoleh"


def test_detect_sorted_root_and_ui_state_persistence(tmp_path: Path):
    from sortir_foto.reviewer import detect_sorted_root, load_ui_state, save_ui_state

    unsorted = tmp_path / "FreshEvent"
    unsorted.mkdir()
    assert detect_sorted_root(unsorted) is None

    sorted_dir = tmp_path / "SortedEvent"
    ensure_output_folders(sorted_dir)
    assert detect_sorted_root(sorted_dir) == sorted_dir
    # Even if user selects the 'bagus' subfolder directly, resolve its sorted parent root
    assert detect_sorted_root(sorted_dir / "bagus") == sorted_dir

    state_file = tmp_path / "ui_state.json"
    save_ui_state(str(sorted_dir), "", "same", state_file=state_file)
    loaded = load_ui_state(state_file=state_file)
    assert loaded["source_dir"] == str(sorted_dir)
    assert loaded["output_mode"] == "same"

