from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from pathlib import Path

import cv2
import numpy as np
import rawpy
from PIL import Image

from sortir_foto.config import MAX_ANALYSIS_EDGE, RAW_EXTENSIONS


class LoadError(Exception):
    """Raised when an image or RAW file cannot be decoded."""


@dataclass(frozen=True)
class LoadedImage:
    bgr: np.ndarray
    timestamp: float
    exposure_time: float | None


def _parse_exif_from_bytes(data: bytes, fallback_ts: float) -> tuple[int, float, float | None]:
    orientation = 1
    timestamp = fallback_ts
    exposure_time: float | None = None
    try:
        with Image.open(BytesIO(data)) as im:
            exif = im.getexif()
            if not exif:
                return orientation, timestamp, exposure_time
            orient_val = exif.get(274)
            if isinstance(orient_val, int):
                orientation = orient_val

            exif_ifd = exif.get_ifd(0x8769)
            dt_str = exif_ifd.get(36867) or exif.get(306)
            if isinstance(dt_str, str):
                cleaned = dt_str.strip().rstrip("\x00")
                try:
                    timestamp = datetime.strptime(cleaned, "%Y:%m:%d %H:%M:%S").timestamp()
                except ValueError:
                    pass

            exp_val = exif_ifd.get(33434)
            if exp_val is not None:
                if isinstance(exp_val, tuple) and len(exp_val) == 2 and exp_val[1]:
                    exposure_time = float(exp_val[0]) / float(exp_val[1])
                else:
                    exp_f = float(exp_val)
                    if exp_f > 0:
                        exposure_time = exp_f
    except Exception:
        pass
    return orientation, timestamp, exposure_time


def _apply_orientation(bgr: np.ndarray, orientation: int) -> np.ndarray:
    if orientation == 2:
        return cv2.flip(bgr, 1)
    if orientation == 3:
        return cv2.rotate(bgr, cv2.ROTATE_180)
    if orientation == 4:
        return cv2.flip(bgr, 0)
    if orientation == 5:
        return cv2.flip(cv2.rotate(bgr, cv2.ROTATE_90_CLOCKWISE), 1)
    if orientation == 6:
        return cv2.rotate(bgr, cv2.ROTATE_90_CLOCKWISE)
    if orientation == 7:
        return cv2.flip(cv2.rotate(bgr, cv2.ROTATE_90_COUNTERCLOCKWISE), 1)
    if orientation == 8:
        return cv2.rotate(bgr, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return bgr


def _resize_max_edge(bgr: np.ndarray, max_edge: int) -> np.ndarray:
    h, w = bgr.shape[:2]
    longest = max(h, w)
    if longest <= max_edge:
        return bgr
    scale = max_edge / float(longest)
    new_w = max(1, int(round(w * scale)))
    new_h = max(1, int(round(h * scale)))
    return cv2.resize(bgr, (new_w, new_h), interpolation=cv2.INTER_AREA)


_LIBRAW_FLIP_TO_EXIF: dict[int, int] = {0: 1, 3: 3, 5: 8, 6: 6}


def _extract_libraw_meta(raw: object, fallback_ts: float) -> tuple[int, float, float | None]:
    other = getattr(raw, "other", None)
    raw_ts = fallback_ts
    ts_val = getattr(other, "timestamp", None)
    if isinstance(ts_val, datetime):
        try:
            raw_ts = ts_val.timestamp()
        except (OSError, OverflowError, ValueError):
            pass
    elif isinstance(ts_val, (int, float)) and ts_val > 0:
        raw_ts = float(ts_val)

    raw_exp: float | None = None
    shutter_val = getattr(other, "shutter_speed", None)
    if shutter_val is None:
        shutter_val = getattr(other, "shutter", None)
    if isinstance(shutter_val, (int, float)) and shutter_val > 0:
        raw_exp = float(shutter_val)

    sizes = getattr(raw, "sizes", None)
    flip_val = getattr(sizes, "flip", 0)
    raw_orient = _LIBRAW_FLIP_TO_EXIF.get(int(flip_val), 1) if isinstance(flip_val, int) else 1
    return raw_orient, raw_ts, raw_exp


def _decode_jpeg_bytes(
    data: bytes,
    fallback_ts: float,
    max_edge: int,
    fallback_orientation: int = 1,
    fallback_exposure: float | None = None,
) -> LoadedImage:
    arr = np.frombuffer(data, dtype=np.uint8)
    # Ignore OpenCV auto-rotation so EXIF orientation is applied once deterministically.
    bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
    if bgr is None or bgr.size == 0:
        raise LoadError("Gagal decode data JPEG")
    orientation, timestamp, exposure_time = _parse_exif_from_bytes(data, fallback_ts)
    if orientation == 1 and fallback_orientation != 1:
        orientation = fallback_orientation
    if exposure_time is None and fallback_exposure is not None:
        exposure_time = fallback_exposure
    bgr = _apply_orientation(bgr, orientation)
    bgr = _resize_max_edge(bgr, max_edge)
    return LoadedImage(bgr=bgr, timestamp=timestamp, exposure_time=exposure_time)


def load_preview(path: Path, max_edge: int = MAX_ANALYSIS_EDGE) -> LoadedImage:
    file_path = Path(path)
    try:
        st = file_path.stat()
    except OSError as exc:
        raise LoadError(f"Tidak bisa mengakses file: {exc}") from exc

    if st.st_size == 0:
        raise LoadError("File kosong (0 byte)")

    fallback_ts = st.st_mtime
    ext = file_path.suffix.lower()

    if ext in RAW_EXTENSIONS:
        try:
            with file_path.open("rb") as fh:
                with rawpy.imread(fh) as raw:
                    # Extract thumb BEFORE touching raw.other — accessing raw.other first
                    # triggers an access violation (0xC0000005) in rawpy 0.28 on Canon CR3 file handles.
                    thumb = None
                    try:
                        thumb = raw.extract_thumb()
                    except (rawpy.LibRawNoThumbnailError, rawpy.LibRawUnsupportedThumbnailError):
                        thumb = None

                    if thumb is not None and thumb.format == rawpy.ThumbFormat.JPEG:
                        thumb_bytes = bytes(thumb.data)
                        raw_orient, raw_ts, raw_exp = _extract_libraw_meta(raw, fallback_ts)
                        return _decode_jpeg_bytes(
                            thumb_bytes,
                            raw_ts,
                            max_edge,
                            fallback_orientation=raw_orient,
                            fallback_exposure=raw_exp,
                        )
                    if thumb is not None and thumb.format == rawpy.ThumbFormat.BITMAP:
                        rgb = np.asarray(thumb.data)
                        raw_orient, raw_ts, raw_exp = _extract_libraw_meta(raw, fallback_ts)
                        if rgb.ndim == 3 and rgb.shape[2] >= 3:
                            bgr = cv2.cvtColor(rgb[:, :, :3], cv2.COLOR_RGB2BGR)
                            bgr = _apply_orientation(bgr, raw_orient)
                            return LoadedImage(
                                bgr=_resize_max_edge(bgr, max_edge),
                                timestamp=raw_ts,
                                exposure_time=raw_exp,
                            )

                    rgb = raw.postprocess(
                        half_size=True,
                        use_camera_wb=True,
                        output_bps=8,
                    )
                    _, raw_ts, raw_exp = _extract_libraw_meta(raw, fallback_ts)
                    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
                    return LoadedImage(
                        bgr=_resize_max_edge(bgr, max_edge),
                        timestamp=raw_ts,
                        exposure_time=raw_exp,
                    )
        except LoadError:
            raise
        except Exception as exc:
            raise LoadError(f"Gagal membaca RAW: {exc}") from exc

    try:
        data = file_path.read_bytes()
    except OSError as exc:
        raise LoadError(f"Gagal membaca file: {exc}") from exc
    return _decode_jpeg_bytes(data, fallback_ts, max_edge)
