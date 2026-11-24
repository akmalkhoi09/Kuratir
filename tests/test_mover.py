from pathlib import Path
from unittest.mock import patch

from sortir_foto.config import AnalysisResult, ClassificationResult, FaceMetrics, PhotoUnit
from sortir_foto.mover import (
    ensure_output_folders,
    load_last_session,
    move_unit,
    safe_move_file,
    save_last_session,
    undo_last_session,
    write_csv_report,
)


def _cls(paths: list[Path], category: str) -> ClassificationResult:
    u = PhotoUnit(
        paths[0].name,
        paths[0],
        paths[0],
        tuple(paths),
        paths[0].suffix.lower() == ".arw",
        paths[0].stem,
        paths[0].parent,
    )
    a = AnalysisResult(u, 300.0, 0.1, 0, 1.0, None, FaceMetrics(0, 0, 0, 0, 0, 0, 0, 0, None))
    return ClassificationResult(a, category, ("tajam",), 300.0, None)


def test_move_unit_handles_collisions_pairs_and_undo_after_manual_delete(tmp_path: Path):
    sub1, sub2 = tmp_path / "Cam1", tmp_path / "Cam2"
    sub1.mkdir()
    sub2.mkdir()
    a_raw, a_jpg, a_xmp = sub1 / "IMG_1.ARW", sub1 / "IMG_1.JPG", sub1 / "IMG_1.xmp"
    b_jpg = sub2 / "IMG_1.JPG"
    c_kurang = sub1 / "BAD_1.JPG"
    for f, content in [
        (a_raw, b"raw"),
        (a_jpg, b"jpg1"),
        (a_xmp, b"xmp"),
        (b_jpg, b"jpg2"),
        (c_kurang, b"bad"),
    ]:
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

    state_file = tmp_path / "state.json"
    save_last_session(manifest, state_file=state_file)
    assert load_last_session(state_file=state_file) == manifest

    csv_path = write_csv_report([(r1, m1), (r2, m2), (r3, m3)], out_dir)
    assert csv_path.exists() and "IMG_1_1.JPG" in csv_path.read_text(encoding="utf-8")

    # User manually deletes file in kurang before Undo, and creates a conflict file
    (out_dir / "kurang" / "BAD_1.JPG").unlink()
    b_jpg.write_bytes(b"do-not-overwrite")
    summary = undo_last_session(manifest)
    assert summary.restored == 3
    assert summary.skipped_missing == 1
    assert summary.skipped_conflict == 1
    assert a_raw.read_bytes() == b"raw"
    assert b_jpg.read_bytes() == b"do-not-overwrite"
    assert (out_dir / "bagus" / "IMG_1_1.JPG").read_bytes() == b"jpg2"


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


def test_cross_drive_move_succeeds_on_readonly_camera_file(tmp_path: Path):
    import errno
    import os
    import stat

    src = tmp_path / "protected.arw"
    dst = tmp_path / "dst" / "protected.arw"
    dst.parent.mkdir()
    src.write_bytes(b"protected-raw-bytes")
    os.chmod(src, stat.S_IREAD)

    real_replace = os.replace

    def exdev_first(a, b):
        if Path(a) == src:
            raise OSError(errno.EXDEV, "EXDEV")
        return real_replace(a, b)

    with patch("sortir_foto.mover.os.replace", side_effect=exdev_first):
        safe_move_file(src, dst)

    assert not src.exists()
    assert dst.read_bytes() == b"protected-raw-bytes"


def test_undo_keeps_manifest_retryable_when_errors_occur(tmp_path: Path):
    orig = tmp_path / "shot.jpg"
    moved = tmp_path / "bagus" / "shot.jpg"
    moved.parent.mkdir()
    moved.write_bytes(b"data")
    manifest = tmp_path / "sortir_undo.jsonl"
    manifest.write_text(
        f'{{"original_path": "{str(orig).replace(chr(92), chr(92)*2)}", "dest_path": "{str(moved).replace(chr(92), chr(92)*2)}", "category": "bagus", "unit_id": "shot.jpg"}}\n',
        encoding="utf-8",
    )

    with patch("sortir_foto.mover.safe_move_file", side_effect=PermissionError("locked")):
        res1 = undo_last_session(manifest)

    assert len(res1.errors) == 1
    assert manifest.exists()  # Must stay retryable!

    res2 = undo_last_session(manifest)
    assert res2.restored == 1
    assert orig.read_bytes() == b"data"
    assert not manifest.exists()

