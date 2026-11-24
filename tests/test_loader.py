from pathlib import Path
from unittest.mock import MagicMock, patch
import cv2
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


def test_raw_falls_back_to_libraw_metadata_and_flip(tmp_path: Path, make_sharp_image):
    from datetime import datetime

    raw_path = tmp_path / "portrait.cr3"
    raw_path.write_bytes(b"fake-raw")
    # Thumb JPEG with NO EXIF tags, while LibRaw reports datetime timestamp, shutter_speed, flip=6
    ok, buf = cv2.imencode(".jpg", make_sharp_image(800, 400))
    assert ok

    call_order: list[str] = []

    class _FakeRaw:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_thumb(self):
            call_order.append("extract_thumb")
            return MagicMock(format=rawpy.ThumbFormat.JPEG, data=buf.tobytes())

        @property
        def other(self):
            call_order.append("other")
            return MagicMock(timestamp=datetime(2026, 11, 21, 17, 51, 25), shutter_speed=0.002)

        @property
        def sizes(self):
            return MagicMock(flip=6)

    with patch("sortir_foto.loader.rawpy.imread", return_value=_FakeRaw()):
        loaded = load_preview(raw_path, max_edge=1024)

    # extract_thumb MUST run before raw.other (prevents rawpy 0.28 CR3 segfault on Windows)
    assert call_order[:2] == ["extract_thumb", "other"]
    assert loaded.timestamp == pytest.approx(datetime(2026, 11, 21, 17, 51, 25).timestamp())
    assert loaded.exposure_time == pytest.approx(0.002)
    assert loaded.bgr.shape[0] > loaded.bgr.shape[1]

