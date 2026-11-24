from pathlib import Path
from sortir_foto.scanner import scan_photos


def test_pairs_same_folder_raw_jpg_and_sidecars(tmp_path: Path):
    (tmp_path / "DSC001.ARW").write_bytes(b"raw")
    (tmp_path / "DSC001.jpg").write_bytes(b"jpg")
    (tmp_path / "DSC001.xmp").write_bytes(b"xmp")
    (tmp_path / "IMG_002.CR3").write_bytes(b"raw2")
    (tmp_path / "IMG_003.JPEG").write_bytes(b"jpg3")
    (tmp_path / "orphan.xmp").write_bytes(b"orphan")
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


def test_skips_custom_output_dir_nested_in_source(tmp_path: Path):
    custom_out = tmp_path / "HasilSortir"
    custom_out.mkdir()
    (custom_out / "already.jpg").write_bytes(b"x")
    (tmp_path / "fresh.jpg").write_bytes(b"x")

    units = scan_photos(tmp_path, include_subfolders=True, output_dir=custom_out)
    assert [u.primary_path.name for u in units] == ["fresh.jpg"]


def test_respects_include_subfolders_false(tmp_path: Path):
    (tmp_path / "root.jpg").write_bytes(b"x")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "nested.jpg").write_bytes(b"x")

    units = scan_photos(tmp_path, include_subfolders=False)
    assert [u.primary_path.name for u in units] == ["root.jpg"]
