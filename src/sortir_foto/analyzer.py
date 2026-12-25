from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from sortir_foto.config import AnalysisResult, FaceMetrics, MAX_ANALYSIS_EDGE, PhotoUnit, resource_path
from sortir_foto.loader import LoadError, load_preview

_YUNET_CACHE: dict[str, cv2.FaceDetectorYN | None] = {}
_LANDMARKER_CACHE: dict[str, object] = {}
_HAAR_CACHE: object = None
_HANNING_CACHE: dict[int, np.ndarray] = {}
_YUNET_MAX_EDGE: int = 640


def _get_hanning_2d(side: int) -> np.ndarray:
    win = _HANNING_CACHE.get(side)
    if win is None:
        h1d = np.hanning(side).astype(np.float32)
        win = np.outer(h1d, h1d)
        _HANNING_CACHE[side] = win
    return win


def _encode_thumb_jpeg(bgr: np.ndarray, max_edge: int = 160) -> bytes | None:
    h, w = bgr.shape[:2]
    longest = max(h, w)
    if longest <= 0:
        return None
    if longest > max_edge:
        scale = max_edge / float(longest)
        small = cv2.resize(
            bgr,
            (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
            interpolation=cv2.INTER_AREA,
        )
    else:
        small = bgr
    ok, buf = cv2.imencode(".jpg", small, [int(cv2.IMWRITE_JPEG_QUALITY), 72])
    return buf.tobytes() if ok else None


def compute_dhash(gray: np.ndarray) -> int:
    resized = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
    diff = resized[:, 1:] > resized[:, :-1]
    bits = diff.flatten()
    value = 0
    for b in bits:
        value = (value << 1) | int(b)
    return value


def compute_center_dhash(gray: np.ndarray) -> int:
    # 256-bit (16x16) center-crop hash distinguishes subject/hand pose changes
    # even when a static stage background keeps the 64-bit whole-frame hash similar.
    center = _center_crop(gray)
    resized = cv2.resize(center, (17, 16), interpolation=cv2.INTER_AREA)
    diff = resized[:, 1:] > resized[:, :-1]
    bits = diff.flatten()
    value = 0
    for b in bits:
        value = (value << 1) | int(b)
    return value


def hamming_distance(h1: int, h2: int) -> int:
    return (h1 ^ h2).bit_count()


def measure_sharpness(gray: np.ndarray) -> float:
    if gray.size == 0 or min(gray.shape[:2]) < 4:
        return 0.0
    # Pure Laplacian variance measures true high-frequency edge crispness without
    # getting inflated by blurry high-contrast hair/clothing boundaries.
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def _center_crop(gray: np.ndarray) -> np.ndarray:
    h, w = gray.shape[:2]
    if h < 32 or w < 32:
        return gray
    y0, y1 = int(h * 0.15), int(h * 0.85)
    x0, x1 = int(w * 0.20), int(w * 0.80)
    return gray[y0:y1, x0:x1]


def measure_bokeh_safe_sharpness(
    gray: np.ndarray,
    face_bbox: tuple[int, int, int, int] | None,
) -> float:
    h, w = gray.shape[:2]
    if face_bbox is not None:
        x, y, bw, bh = face_bbox
        x0 = max(0, x)
        y0 = max(0, y)
        x1 = min(w, x + bw)
        y1 = min(h, y + bh)
        if x1 - x0 >= 8 and y1 - y0 >= 8:
            return measure_sharpness(gray[y0:y1, x0:x1])

    # Focus on center subject region (60% width x 70% height) using top-2 sharpest 3x3 patches.
    center = _center_crop(gray)
    ch, cw_img = center.shape[:2]
    rows, cols = 3, 3
    patch_scores: list[float] = []
    rh = max(1, ch // rows)
    cw = max(1, cw_img // cols)
    for r in range(rows):
        y0 = r * rh
        y1 = ch if r == rows - 1 else (r + 1) * rh
        for c in range(cols):
            x0 = c * cw
            x1 = cw_img if c == cols - 1 else (c + 1) * cw
            patch_scores.append(measure_sharpness(center[y0:y1, x0:x1]))

    patch_scores.sort(reverse=True)
    top_k = patch_scores[:2]
    return float(sum(top_k) / max(1, len(top_k)))


def measure_shaky(gray: np.ndarray, exposure_time: float | None = None) -> float:
    if gray.size == 0 or min(gray.shape[:2]) < 16:
        return 0.0

    g = gray.astype(np.float32)
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)

    # Diagonal directional gradients (45 deg and 135 deg)
    inv_sqrt2 = np.float32(0.70710678)
    gd1 = (gx + gy) * inv_sqrt2
    gd2 = (gx - gy) * inv_sqrt2

    e_x = float(np.sqrt(np.mean(gx * gx)))
    e_y = float(np.sqrt(np.mean(gy * gy)))
    e_d1 = float(np.sqrt(np.mean(gd1 * gd1)))
    e_d2 = float(np.sqrt(np.mean(gd2 * gd2)))

    max_grad = max(e_x, e_y, e_d1, e_d2)
    if max_grad < 1.5:
        return 0.0

    # Directional 2nd-order derivatives along all 4 axes (0, 90, 45, 135 deg)
    d2x = cv2.Sobel(g, cv2.CV_32F, 2, 0, ksize=3)
    d2y = cv2.Sobel(g, cv2.CV_32F, 0, 2, ksize=3)
    dxy = cv2.Sobel(g, cv2.CV_32F, 1, 1, ksize=3)
    d2_avg = np.float32(0.5) * (d2x + d2y)
    d2_d1 = d2_avg + dxy
    d2_d2 = d2_avg - dxy

    s2_x = float(np.sqrt(np.mean(d2x * d2x)))
    s2_y = float(np.sqrt(np.mean(d2y * d2y)))
    s2_d1 = float(np.sqrt(np.mean(d2_d1 * d2_d1)))
    s2_d2 = float(np.sqrt(np.mean(d2_d2 * d2_d2)))

    eps = 1e-6
    # Compare orthogonal pairs; ignore pure-1D sharp scenes where weak axis has no edges at all
    # (e.g. vertical architectural pillars/curtains with razor-sharp step edges).
    pair_scores: list[float] = []
    for e_a, e_b, s2_a, s2_b in ((e_x, e_y, s2_x, s2_y), (e_d1, e_d2, s2_d1, s2_d2)):
        strong_e, weak_e = (e_a, e_b) if e_a >= e_b else (e_b, e_a)
        strong_s2, weak_s2 = (s2_a, s2_b) if e_a >= e_b else (s2_b, s2_a)
        if strong_e < 1.5:
            continue
        strong_crisp = strong_s2 / (strong_e + eps)
        if weak_e < max(1.5, 0.04 * strong_e) and strong_crisp >= 0.90:
            # Absent orthogonal edges + crisp dominant edges = directional architecture, not shake.
            continue
        grad_ratio = strong_e / (weak_e + eps)
        d2_ratio = strong_s2 / (weak_s2 + eps)
        # Motion blur smears the weak axis so its edge crispness drops below the strong axis.
        weak_crisp = weak_s2 / (weak_e + eps)
        crisp_drop = strong_crisp / (weak_crisp + eps)
        combined = 0.45 * grad_ratio + 0.35 * d2_ratio + 0.20 * crisp_drop
        pair_scores.append(float(np.clip((combined - 1.25) / 1.45, 0.0, 1.0)))

    if not pair_scores:
        return 0.0

    anisotropy_score = max(pair_scores)

    # 2D FFT high-frequency directional attenuation check on centered square crop
    h, w = gray.shape[:2]
    side = min(256, h, w)
    y0 = (h - side) // 2
    x0 = (w - side) // 2
    crop = g[y0 : y0 + side, x0 : x0 + side]
    win = _get_hanning_2d(side)
    mag = np.abs(np.fft.fftshift(np.fft.fft2((crop - crop.mean()) * win)))
    cy, cx = side // 2, side // 2
    r_inner = max(4, int(side * 0.14))
    r_outer = max(r_inner + 4, int(side * 0.46))
    band_hw = max(3, side // 85)
    band_h = float(np.mean(mag[cy - band_hw : cy + band_hw, cx + r_inner : cx + r_outer]))
    band_v = float(np.mean(mag[cy + r_inner : cy + r_outer, cx - band_hw : cx + band_hw]))
    fft_ratio = max(band_h, band_v) / (min(band_h, band_v) + eps)
    fft_boost = float(np.clip((fft_ratio - 1.3) / 2.2, 0.0, 1.0))

    # Global edge sharpness dampener: crisp scenes retain high Laplacian-to-gradient ratio
    lap_rms = float(np.sqrt(np.mean(cv2.Laplacian(g, cv2.CV_32F) ** 2)))
    grad_rms = float(np.sqrt(np.mean(gx * gx + gy * gy)))
    global_crisp = lap_rms / (grad_rms + eps)
    crisp_dampener = float(np.clip(1.45 - 0.65 * global_crisp, 0.25, 1.0))

    score = (0.75 * anisotropy_score + 0.25 * fft_boost) * crisp_dampener

    if exposure_time is not None and exposure_time >= (1.0 / 30.0) and score >= 0.25:
        score = min(1.0, score + 0.10)

    return float(np.clip(score, 0.0, 1.0))


def _get_yunet(model_path: Path | None) -> cv2.FaceDetectorYN | None:
    resolved = model_path or resource_path("assets/face_detection_yunet_2023mar.onnx")
    key = str(resolved)
    if key in _YUNET_CACHE:
        return _YUNET_CACHE[key]
    if not resolved.is_file():
        _YUNET_CACHE[key] = None
        return None
    try:
        # Load from in-memory bytes so non-ASCII Windows install paths always succeed.
        model_bytes = np.frombuffer(resolved.read_bytes(), dtype=np.uint8)
        detector = cv2.FaceDetectorYN.create(
            "onnx",
            model_bytes,
            np.array([], dtype=np.uint8),
            (320, 320),
            score_threshold=0.55,
            nms_threshold=0.3,
            top_k=50,
        )
    except Exception:
        detector = None
    _YUNET_CACHE[key] = detector
    return detector


def _get_haar() -> object | None:
    global _HAAR_CACHE
    if _HAAR_CACHE is not None:
        return _HAAR_CACHE
    if not hasattr(cv2, "CascadeClassifier") or not hasattr(cv2, "data"):
        return None
    haar_path = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
    if haar_path.is_file():
        clf = cv2.CascadeClassifier(str(haar_path))
        if not clf.empty():
            _HAAR_CACHE = clf
    return _HAAR_CACHE


def _get_landmarker(landmarker_path: Path | None = None) -> object | None:
    resolved = landmarker_path or resource_path("assets/face_landmarker.task")
    key = str(resolved)
    if key in _LANDMARKER_CACHE:
        return _LANDMARKER_CACHE[key]
    if not resolved.is_file():
        _LANDMARKER_CACHE[key] = None
        return None
    try:
        from mediapipe.tasks import python as mp_python
        from mediapipe.tasks.python import vision

        opts = vision.FaceLandmarkerOptions(
            base_options=mp_python.BaseOptions(model_asset_buffer=resolved.read_bytes()),
            running_mode=vision.RunningMode.IMAGE,
            num_faces=1,
            output_face_blendshapes=True,
            output_facial_transformation_matrixes=True,
        )
        lm = vision.FaceLandmarker.create_from_options(opts)
    except Exception:
        lm = None
    _LANDMARKER_CACHE[key] = lm
    return lm


def _measure_eye_blink_and_pose(
    bgr: np.ndarray,
    bbox: tuple[int, int, int, int],
    landmarker_path: Path | None = None,
) -> tuple[float, float | None]:
    lm = _get_landmarker(landmarker_path)
    if lm is None:
        return 0.0, None
    h, w = bgr.shape[:2]
    x, y, bw, bh = bbox
    pad = int(max(bw, bh) * 0.5)
    x0, y0 = max(0, x - pad), max(0, y - pad)
    x1, y1 = min(w, x + bw + pad), min(h, y + bh + pad)
    if x1 - x0 < 16 or y1 - y0 < 16:
        return 0.0, None
    try:
        import mediapipe as mp

        crop_rgb = np.ascontiguousarray(cv2.cvtColor(bgr[y0:y1, x0:x1], cv2.COLOR_BGR2RGB))
        mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=crop_rgb)
        res = lm.detect(mp_img)  # type: ignore[attr-defined]
        blink = 0.0
        if res.face_blendshapes:
            bs = {c.category_name: float(c.score) for c in res.face_blendshapes[0]}
            blink = float((bs.get("eyeBlinkLeft", 0.0) + bs.get("eyeBlinkRight", 0.0)) / 2.0)

        pose_deg: float | None = None
        if res.facial_transformation_matrixes:
            R = np.asarray(res.facial_transformation_matrixes[0])[:3, :3]
            sy = float(np.sqrt(R[0, 0] ** 2 + R[1, 0] ** 2))
            pitch = float(np.degrees(np.arctan2(R[2, 1], R[2, 2])))
            yaw = float(np.degrees(np.arctan2(-R[2, 0], sy)))
            roll = float(np.degrees(np.arctan2(R[1, 0], R[0, 0])))
            pose_deg = float(np.sqrt(yaw * yaw + pitch * pitch + (0.75 * roll) ** 2))
        return blink, pose_deg
    except Exception:
        return 0.0, None


def _measure_eye_blink(
    bgr: np.ndarray,
    bbox: tuple[int, int, int, int],
    landmarker_path: Path | None = None,
) -> float:
    blink, _ = _measure_eye_blink_and_pose(bgr, bbox, landmarker_path)
    return blink


def _detect_raw_faces(
    bgr: np.ndarray,
    model_path: Path | None = None,
) -> list[tuple[int, int, int, int, float] | tuple[int, int, int, int, float, float]]:
    h, w = bgr.shape[:2]
    detector = _get_yunet(model_path)
    if detector is not None:
        longest = max(h, w)
        if longest > _YUNET_MAX_EDGE:
            scale = _YUNET_MAX_EDGE / float(longest)
            sw = max(1, int(round(w * scale)))
            sh = max(1, int(round(h * scale)))
            det_img = cv2.resize(bgr, (sw, sh), interpolation=cv2.INTER_AREA)
        else:
            scale = 1.0
            sw, sh = w, h
            det_img = bgr
        detector.setInputSize((sw, sh))
        _, faces = detector.detect(det_img)
        if faces is None or len(faces) == 0:
            return []
        inv_scale = 1.0 / scale
        result: list[tuple[int, int, int, int, float, float]] = []
        for row in faces:
            x = int(round(float(row[0]) * inv_scale))
            y = int(round(float(row[1]) * inv_scale))
            bw = int(round(float(row[2]) * inv_scale))
            bh = int(round(float(row[3]) * inv_scale))
            conf = float(row[14]) if len(row) > 14 else 0.8
            re_x, le_x, nx = float(row[4]), float(row[6]), float(row[8])
            eye_mid_x = (re_x + le_x) * 0.5
            yaw_5pt = abs(nx - eye_mid_x) / (abs(le_x - re_x) * 0.5 + 1e-6)
            if bw > 0 and bh > 0:
                result.append((x, y, bw, bh, conf, float(yaw_5pt)))
        return result

    haar = _get_haar()
    if haar is None:
        return []
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    boxes = haar.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(24, 24))  # type: ignore[attr-defined]
    return [(int(x), int(y), int(bw), int(bh), 0.75, 0.0) for (x, y, bw, bh) in boxes]


def _center_prominence(face: tuple, img_w: int, img_h: int) -> float:
    x, y, bw, bh = face[0], face[1], face[2], face[3]
    cx_norm = (x + bw * 0.5) / max(1, img_w)
    cy_norm = (y + bh * 0.5) / max(1, img_h)
    dx = cx_norm - 0.50
    dy = cy_norm - 0.42
    center_weight = float(np.exp(-((dx / 0.28) ** 2 + (dy / 0.36) ** 2)))
    return float(bh) * (0.20 + 0.80 * center_weight)


def _in_center_zone(face: tuple, img_w: int, img_h: int) -> bool:
    x, y, bw, bh = face[0], face[1], face[2], face[3]
    cx_norm = (x + bw * 0.5) / max(1, img_w)
    cy_norm = (y + bh * 0.5) / max(1, img_h)
    return 0.25 <= cx_norm <= 0.75 and 0.12 <= cy_norm <= 0.82


def detect_and_score_faces(
    bgr: np.ndarray,
    model_path: Path | None = None,
    *,
    run_landmarker: bool = True,
    gray: np.ndarray | None = None,
) -> FaceMetrics:
    h, w = bgr.shape[:2]
    raw_faces = _detect_raw_faces(bgr, model_path=model_path)
    min_h = max(12.0, 0.025 * h)
    candidates = [f for f in raw_faces if f[3] >= min_h]
    if not candidates:
        return FaceMetrics(0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, None, 0.0, 0.0, 0.0)

    # Prioritize subject near center of frame so edge bystanders never override main subject.
    candidates.sort(key=lambda f: (_center_prominence(f, w, h), f[4]), reverse=True)
    primary_cand = candidates[0]
    primary_h = primary_cand[3]
    primary_yaw5 = float(primary_cand[5]) if len(primary_cand) > 5 else 0.0

    cosubjects = [primary_cand]
    for f in candidates[1:]:
        if len(cosubjects) >= 3:
            break
        if f[3] >= 0.50 * primary_h and _in_center_zone(f, w, h):
            cosubjects.append(f)

    gray_img = gray if gray is not None else cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    scored: list[tuple[float, float, float, float, tuple[int, int, int, int]]] = []
    for f in cosubjects:
        x, y, bw, bh, conf = int(f[0]), int(f[1]), int(f[2]), int(f[3]), float(f[4])
        x0 = max(0, x)
        y0 = max(0, y)
        x1 = min(w, x + bw)
        y1 = min(h, y + bh)
        if x1 - x0 < 8 or y1 - y0 < 8:
            continue
        roi = gray_img[y0:y1, x0:x1]
        sharp = measure_sharpness(roi)
        bright = float(np.mean(roi))
        contrast = float(np.std(roi))
        scored.append((sharp, bright, contrast, conf, (x0, y0, x1 - x0, y1 - y0)))

    if not scored:
        return FaceMetrics(0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, None, 0.0, 0.0, 0.0)

    p_sharp, p_bright, p_contrast, p_conf, p_bbox = scored[0]
    worst_sharp = min(s[0] for s in scored)
    worst_bright = max((s[1] for s in scored), key=lambda b: abs(b - 128.0))
    worst_contrast = min(s[2] for s in scored)
    if run_landmarker:
        blink_score, mp_pose = _measure_eye_blink_and_pose(bgr, p_bbox)
    else:
        blink_score, mp_pose = 0.0, None
    pose_angle = mp_pose if mp_pose is not None else float(primary_yaw5 * 45.0)

    return FaceMetrics(
        count=len(scored),
        primary_sharpness=p_sharp,
        primary_brightness=p_bright,
        primary_contrast=p_contrast,
        primary_confidence=p_conf,
        worst_cosubject_sharpness=worst_sharp,
        worst_cosubject_brightness=worst_bright,
        worst_cosubject_contrast=worst_contrast,
        primary_bbox=p_bbox,
        eye_blink_score=blink_score,
        pose_angle=pose_angle,
        yaw_5pt=primary_yaw5,
    )


def analyze_unit(
    unit: PhotoUnit,
    model_path: Path | None = None,
    *,
    check_face: bool = True,
    require_face: bool = False,
    check_closed_eyes: bool = True,
    check_blur: bool = True,
    check_shaky: bool = True,
    check_duplicate: bool = True,
    make_thumb: bool = False,
) -> AnalysisResult:
    try:
        loaded = load_preview(unit.analysis_path, max_edge=MAX_ANALYSIS_EDGE)
    except LoadError as exc:
        empty_face = FaceMetrics(0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, None, 0.0)
        return AnalysisResult(
            unit=unit,
            blur_score=0.0,
            shaky_score=0.0,
            dhash=0,
            timestamp=0.0,
            exposure_time=None,
            face=empty_face,
            load_error=str(exc),
        )

    need_face = check_face or require_face or check_closed_eyes
    need_landmarker = check_face or check_closed_eyes
    need_blur = check_blur or check_duplicate

    thumb_jpeg = _encode_thumb_jpeg(loaded.bgr) if make_thumb else None
    gray = cv2.cvtColor(loaded.bgr, cv2.COLOR_BGR2GRAY) if (need_face or need_blur or check_shaky or check_duplicate) else None

    if need_face and gray is not None:
        face = detect_and_score_faces(
            loaded.bgr,
            model_path=model_path,
            run_landmarker=need_landmarker,
            gray=gray,
        )
    else:
        face = FaceMetrics(0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, None, 0.0)

    blur_score = measure_bokeh_safe_sharpness(gray, face.primary_bbox) if (need_blur and gray is not None) else 0.0
    shaky_score = measure_shaky(_center_crop(gray), exposure_time=loaded.exposure_time) if (check_shaky and gray is not None) else 0.0
    dhash = compute_dhash(gray) if (check_duplicate and gray is not None) else 0
    center_dhash = compute_center_dhash(gray) if (check_duplicate and gray is not None) else 0

    return AnalysisResult(
        unit=unit,
        blur_score=blur_score,
        shaky_score=shaky_score,
        dhash=dhash,
        timestamp=loaded.timestamp,
        exposure_time=loaded.exposure_time,
        face=face,
        load_error=None,
        center_dhash=center_dhash,
        thumb_jpeg=thumb_jpeg,
    )
