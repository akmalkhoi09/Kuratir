from __future__ import annotations

from pathlib import Path
import cv2
import numpy as np
import pytest


def _sharp_scene(width: int, height: int, seed: int = 42) -> np.ndarray:
    rng = np.random.default_rng(seed)
    img = np.full((height, width, 3), 120, dtype=np.uint8)
    # Crisp geometric shapes & fine high-frequency texture in all orientations
    for _ in range(90):
        x1, y1 = int(rng.integers(0, width)), int(rng.integers(0, height))
        x2 = int(np.clip(x1 + rng.integers(-140, 140), 0, width - 1))
        y2 = int(np.clip(y1 + rng.integers(-140, 140), 0, height - 1))
        color = tuple(int(c) for c in rng.integers(20, 240, size=3))
        cv2.line(img, (x1, y1), (x2, y2), color, thickness=int(rng.integers(1, 3)))
    for _ in range(50):
        cx, cy = int(rng.integers(20, width - 20)), int(rng.integers(20, height - 20))
        r = int(rng.integers(6, 32))
        color = tuple(int(c) for c in rng.integers(20, 240, size=3))
        cv2.circle(img, (cx, cy), r, color, thickness=2)
    return img


@pytest.fixture
def make_sharp_image():
    def _factory(width: int = 1024, height: int = 680, seed: int = 42) -> np.ndarray:
        return _sharp_scene(width, height, seed=seed)
    return _factory


@pytest.fixture
def make_blurry_image():
    def _factory(width: int = 1024, height: int = 680, seed: int = 42, ksize: int = 25) -> np.ndarray:
        base = _sharp_scene(width, height, seed=seed)
        return cv2.GaussianBlur(base, (ksize, ksize), sigmaX=7.0)
    return _factory


@pytest.fixture
def make_shaky_image():
    def _factory(width: int = 1024, height: int = 680, seed: int = 42, kernel_size: int = 21) -> np.ndarray:
        base = _sharp_scene(width, height, seed=seed)
        kernel = np.zeros((kernel_size, kernel_size), dtype=np.float32)
        kernel[kernel_size // 2, :] = 1.0 / kernel_size
        return cv2.filter2D(base, -1, kernel)
    return _factory


@pytest.fixture
def make_bokeh_image():
    def _factory(width: int = 1024, height: int = 680, seed: int = 7) -> np.ndarray:
        base = _sharp_scene(width, height, seed=seed)
        bg = cv2.GaussianBlur(base, (31, 31), sigmaX=10.0)
        # Sharp foreground subject occupying center ~28% area
        y0, y1 = height // 4, (3 * height) // 4
        x0, x1 = width // 3, (2 * width) // 3
        bg[y0:y1, x0:x1] = base[y0:y1, x0:x1]
        return bg
    return _factory


@pytest.fixture
def save_jpg():
    def _save(img: np.ndarray, path: Path, quality: int = 92) -> Path:
        ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
        assert ok
        path.write_bytes(buf.tobytes())
        return path
    return _save
