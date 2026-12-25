from pathlib import Path
from unittest.mock import patch
import cv2
import numpy as np

from sortir_foto.analyzer import (
    analyze_unit,
    compute_dhash,
    detect_and_score_faces,
    hamming_distance,
    measure_bokeh_safe_sharpness,
    measure_shaky,
)
from sortir_foto.config import PhotoUnit


def test_blur_distinguishes_sharp_bokeh_from_blurry(make_sharp_image, make_blurry_image, make_bokeh_image):
    sharp_g = cv2.cvtColor(make_sharp_image(1024, 680), cv2.COLOR_BGR2GRAY)
    blur_g = cv2.cvtColor(make_blurry_image(1024, 680), cv2.COLOR_BGR2GRAY)
    bokeh_g = cv2.cvtColor(make_bokeh_image(1024, 680), cv2.COLOR_BGR2GRAY)

    s_sharp = measure_bokeh_safe_sharpness(sharp_g, None)
    s_bokeh = measure_bokeh_safe_sharpness(bokeh_g, None)
    s_blur = measure_bokeh_safe_sharpness(blur_g, None)

    assert s_sharp > s_blur * 3.0
    assert s_bokeh > s_blur * 2.5


def test_shaky_scores_motion_blur_higher_than_sharp_or_uniform_blur(
    make_sharp_image, make_shaky_image, make_blurry_image
):
    sharp_g = cv2.cvtColor(make_sharp_image(1024, 680), cv2.COLOR_BGR2GRAY)
    shaky_g = cv2.cvtColor(make_shaky_image(1024, 680, kernel_size=21), cv2.COLOR_BGR2GRAY)
    blur_g = cv2.cvtColor(make_blurry_image(1024, 680), cv2.COLOR_BGR2GRAY)

    sh_sharp = measure_shaky(sharp_g)
    sh_shaky = measure_shaky(shaky_g)
    sh_shaky_slow = measure_shaky(shaky_g, exposure_time=1 / 10)
    sh_blur = measure_shaky(blur_g)

    assert sh_shaky > sh_sharp * 1.5
    assert sh_shaky > sh_blur * 1.2
    assert sh_shaky_slow >= sh_shaky


def test_dhash_near_zero_for_identical_and_large_for_different(make_sharp_image, make_bokeh_image):
    g1 = cv2.cvtColor(make_sharp_image(640, 480, seed=1), cv2.COLOR_BGR2GRAY)
    g1_noisy = np.clip(g1.astype(np.int16) + 3, 0, 255).astype(np.uint8)
    g2 = cv2.cvtColor(make_bokeh_image(640, 480, seed=99), cv2.COLOR_BGR2GRAY)

    assert hamming_distance(compute_dhash(g1), compute_dhash(g1_noisy)) <= 4
    assert hamming_distance(compute_dhash(g1), compute_dhash(g2)) > 12


def test_face_cosubject_gating_ignores_small_background_faces(make_sharp_image):
    bgr = make_sharp_image(1000, 800, seed=12)
    # Draw blurred dark background region at (750, 100, 60, 60) -> height 60 < 50% of primary 200
    bgr[100:160, 750:810] = 10
    fake_faces = [
        (380, 220, 200, 200, 0.95),  # primary center face (ctr x=0.48, y=0.40)
        (590, 240, 140, 140, 0.90),  # center co-subject (ctr x=0.66, 70% of primary height)
        (750, 100, 60, 60, 0.85),    # background guest (30% of primary -> must be ignored)
        (850, 50, 12, 12, 0.80),     # tiny face (<2.5% height -> must be ignored)
    ]
    with patch("sortir_foto.analyzer._detect_raw_faces", return_value=fake_faces), \
         patch("sortir_foto.analyzer._measure_eye_blink_and_pose", return_value=(0.10, 12.0)):
        metrics = detect_and_score_faces(bgr)

    assert metrics.count == 2
    assert metrics.primary_bbox == (380, 220, 200, 200)
    assert metrics.worst_cosubject_brightness > 50.0


def test_center_face_beats_larger_blurry_edge_face(make_sharp_image):
    bgr = make_sharp_image(1024, 682, seed=21)
    # Make right edge heavily blurred while center stays sharp (mirrors stage photo #2)
    bgr[:, 780:] = cv2.GaussianBlur(bgr[:, 780:], (31, 31), 9.0)
    fake_faces = [
        (430, 190, 70, 83, 0.94),   # sharp center face (ctr x=0.45, y=0.34)
        (810, 86, 67, 89, 0.93),    # slightly larger blurry right-edge face (ctr x=0.82)
    ]
    with patch("sortir_foto.analyzer._detect_raw_faces", return_value=fake_faces), \
         patch("sortir_foto.analyzer._measure_eye_blink_and_pose", return_value=(0.15, 14.0)):
        metrics = detect_and_score_faces(bgr)

    # Center face must win as primary, and right-edge bystander must NOT enter co-subjects
    assert metrics.primary_bbox == (430, 190, 70, 83)
    assert metrics.count == 1
    assert metrics.primary_sharpness > 150.0


def test_analyze_unit_handles_corrupt_file_gracefully(tmp_path: Path):
    bad = tmp_path / "broken.jpg"
    bad.write_bytes(b"corrupt")
    unit = PhotoUnit("u1", bad, bad, (bad,), False, "broken", tmp_path)
    res = analyze_unit(unit)
    assert res.load_error is not None


def test_shaky_does_not_false_positive_on_sharp_vertical_pillars():
    # Crisp architectural vertical bars/pillars must NOT trigger shaky
    img = np.full((680, 1024), 40, dtype=np.uint8)
    for x in range(40, 1000, 60):
        img[:, x : x + 24] = 220
    score = measure_shaky(img)
    assert score < 0.40


def test_yunet_loads_from_non_ascii_path(tmp_path: Path):
    from sortir_foto.analyzer import _get_yunet
    from sortir_foto.config import resource_path

    src_model = resource_path("assets/face_detection_yunet_2023mar.onnx")
    unicode_dir = tmp_path / "Évent_Folder_Ünicode"
    unicode_dir.mkdir()
    dst_model = unicode_dir / "yunet.onnx"
    dst_model.write_bytes(src_model.read_bytes())

    detector = _get_yunet(dst_model)
    assert detector is not None


def test_analyze_unit_skips_disabled_stages_and_encodes_thumb(tmp_path: Path, make_sharp_image, save_jpg):
    from io import BytesIO
    from PIL import Image
    from sortir_foto.pipeline import _init_worker_process

    img_path = tmp_path / "sample.jpg"
    save_jpg(make_sharp_image(800, 600, seed=7), img_path)
    unit = PhotoUnit("u1", img_path, img_path, (img_path,), False, "sample", tmp_path)

    # All optional checks off -> must skip face detector, landmarker, shaky, dhash
    with patch("sortir_foto.analyzer._detect_raw_faces") as m_face, \
         patch("sortir_foto.analyzer._measure_eye_blink_and_pose") as m_lm, \
         patch("sortir_foto.analyzer.measure_shaky") as m_shaky, \
         patch("sortir_foto.analyzer.compute_dhash") as m_dhash:
        res = analyze_unit(
            unit,
            check_face=False,
            require_face=False,
            check_closed_eyes=False,
            check_blur=True,
            check_shaky=False,
            check_duplicate=False,
            make_thumb=True,
        )
        m_face.assert_not_called()
        m_lm.assert_not_called()
        m_shaky.assert_not_called()
        m_dhash.assert_not_called()
    assert res.blur_score > 0.0
    assert res.thumb_jpeg is not None
    with Image.open(BytesIO(res.thumb_jpeg)) as im:
        assert max(im.size) <= 160

    # require_face=True only (check_face=False, check_closed_eyes=False) -> runs YuNet, skips MediaPipe
    with patch("sortir_foto.analyzer._detect_raw_faces", return_value=[(300, 200, 120, 120, 0.9, 0.1)]) as m_face, \
         patch("sortir_foto.analyzer._measure_eye_blink_and_pose") as m_lm:
        res_req = analyze_unit(
            unit,
            check_face=False,
            require_face=True,
            check_closed_eyes=False,
            check_blur=False,
            check_shaky=False,
            check_duplicate=False,
        )
        m_face.assert_called_once()
        m_lm.assert_not_called()
    assert res_req.face.count == 1

    # Worker initializer caps OpenCV threads cleanly
    import os
    import sys

    with patch.object(cv2, "setNumThreads", wraps=cv2.setNumThreads) as m_threads:
        _init_worker_process()
    m_threads.assert_called_once_with(1)
    assert os.environ["OMP_NUM_THREADS"] == "1"
    if sys.platform != "darwin":
        assert cv2.getNumThreads() == 1

