from pathlib import Path

from sortir_foto.classifier import classify_all
from sortir_foto.config import AnalysisResult, FaceMetrics, PhotoUnit, SortConfig


def _mk(
    name: str,
    blur: float = 400.0,
    shaky: float = 0.1,
    dhash: int = 0,
    ts: float = 1000.0,
    is_raw: bool = False,
    face: FaceMetrics | None = None,
    load_error: str | None = None,
    folder: str = "A",
) -> AnalysisResult:
    p = Path(f"C:/ev/{folder}/{name}")
    u = PhotoUnit(f"{folder}/{name}", p, p, (p,), is_raw, p.stem, p.parent)
    fm = face or FaceMetrics(0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, None)
    return AnalysisResult(u, blur, shaky, dhash, ts, None, fm, load_error)


def test_classifies_sharp_blur_shaky_and_unreadable():
    cfg = SortConfig(Path("C:/ev"), Path("C:/ev"))
    items = [
        _mk("good.jpg", blur=500.0, shaky=0.1, dhash=0x1111111111111111),
        _mk("blur.jpg", blur=15.0, shaky=0.1, dhash=0x2222222222222222),
        _mk("shaky.jpg", blur=250.0, shaky=0.95, dhash=0x3333333333333333),
        _mk("bad.jpg", load_error="corrupt", dhash=0x4444444444444444),
    ]
    out = {c.analysis.unit.stem: c for c in classify_all(items, cfg)}
    assert out["good"].category == "bagus"
    assert out["blur"].category == "kurang" and any("blur" in r for r in out["blur"].reasons)
    assert out["shaky"].category == "kurang" and any("shaky" in r for r in out["shaky"].reasons)
    assert out["bad"].category == "ragu" and any("korup" in r or "gagal" in r for r in out["bad"].reasons)


def test_multiface_sharp_primary_soft_cosubject_routes_to_ragu_not_kurang():
    cfg = SortConfig(Path("C:/ev"), Path("C:/ev"))
    fm = FaceMetrics(
        count=2,
        primary_sharpness=450.0,
        primary_brightness=125.0,
        primary_contrast=45.0,
        primary_confidence=0.92,
        worst_cosubject_sharpness=20.0,
        worst_cosubject_brightness=120.0,
        worst_cosubject_contrast=40.0,
        primary_bbox=(100, 100, 120, 120),
    )
    out = classify_all([_mk("couple.jpg", blur=450.0, face=fm)], cfg)
    assert out[0].category == "ragu"


def test_duplicate_burst_keeps_best_and_cross_folder_raw_beats_identical_jpg():
    cfg = SortConfig(Path("C:/ev"), Path("C:/ev"))
    items = [
        _mk("burst1.jpg", blur=220.0, dhash=0xAAAA000000000001, ts=100.0),
        _mk("burst2.jpg", blur=550.0, dhash=0xAAAA000000000003, ts=101.0),
        # Dual-slot cross-folder identical shot: JPG slightly higher blur score than RAW thumb
        _mk("DSC01.ARW", blur=380.0, dhash=0xFFFF000000000000, ts=500.0, is_raw=True, folder="Slot1"),
        _mk("DSC01.JPG", blur=420.0, dhash=0xFFFF000000000001, ts=500.0, is_raw=False, folder="Slot2"),
    ]
    out = {c.analysis.unit.primary_path.name: c for c in classify_all(items, cfg)}
    assert out["burst2.jpg"].category == "bagus"
    assert out["burst1.jpg"].category in ("ragu", "kurang")
    assert out["burst1.jpg"].duplicate_of == "burst2.jpg"
    assert out["DSC01.ARW"].category == "bagus"
    assert out["DSC01.JPG"].category in ("ragu", "kurang")
    assert out["DSC01.JPG"].duplicate_of == "DSC01.ARW"


def test_respects_disabled_criteria_toggles():
    cfg = SortConfig(
        Path("C:/ev"),
        Path("C:/ev"),
        check_duplicate=False,
        check_face=False,
        check_blur=False,
        check_shaky=False,
    )
    items = [
        _mk("a.jpg", blur=5.0, shaky=0.99, dhash=0x1, ts=1.0),
        _mk("b.jpg", blur=5.0, shaky=0.99, dhash=0x1, ts=1.5),
    ]
    out = classify_all(items, cfg)
    assert all(c.category == "bagus" for c in out)


def test_bagus_beats_higher_quality_ragu_in_duplicate_burst_and_raw_priority():
    cfg = SortConfig(Path("C:/ev"), Path("C:/ev"))
    items = [
        # Clean bagus shot with moderate blur score (150) vs shaky ragu burst-mate with blur=500
        _mk("clean.jpg", blur=150.0, shaky=0.10, dhash=0xBBBB000000000001, ts=10.0),
        _mk("ragu_shaky.jpg", blur=500.0, shaky=0.50, dhash=0xBBBB000000000002, ts=11.0),
        # Cross-folder identical shot: ragu RAW must NOT beat bagus JPG and push JPG to kurang
        _mk("dual.arw", blur=90.0, shaky=0.10, dhash=0xCCCC000000000001, ts=50.0, is_raw=True, folder="S1"),
        _mk("dual.jpg", blur=250.0, shaky=0.10, dhash=0xCCCC000000000001, ts=50.0, is_raw=False, folder="S2"),
    ]
    out = {c.analysis.unit.primary_path.name: c for c in classify_all(items, cfg)}
    assert out["clean.jpg"].category == "bagus"
    assert out["ragu_shaky.jpg"].duplicate_of == "clean.jpg"
    assert out["dual.jpg"].category == "bagus"
    assert out["dual.arw"].duplicate_of == "dual.jpg"


def test_negative_quality_tie_does_not_demote_ragu_to_kurang():
    cfg = SortConfig(Path("C:/ev"), Path("C:/ev"))
    # Both are ragu (shaky=0.50 -> quality = 140 - 200 = -60.0), identical quality tie
    items = [
        _mk("tie1.jpg", blur=140.0, shaky=0.50, dhash=0xDDDD000000000001, ts=1.0),
        _mk("tie2.jpg", blur=140.0, shaky=0.50, dhash=0xDDDD000000000001, ts=2.0),
    ]
    out = {c.analysis.unit.primary_path.name: c for c in classify_all(items, cfg)}
    assert out["tie1.jpg"].category == "ragu"
    assert out["tie2.jpg"].category == "ragu"


def test_face_sharp_thresholds_not_overridden_by_blur_thresholds():
    cfg = SortConfig(Path("C:/ev"), Path("C:/ev"))
    # Clear center face above face_sharp_ragu -> bagus
    fm = FaceMetrics(1, 250.0, 125.0, 40.0, 0.90, 250.0, 125.0, 40.0, (400, 200, 150, 150), eye_blink_score=0.15)
    out = classify_all([_mk("portrait.jpg", blur=250.0, shaky=0.1, face=fm)], cfg)
    assert out[0].category == "bagus"


def test_closed_eyes_route_to_ragu_or_kurang_and_respect_toggle():
    cfg = SortConfig(Path("C:/ev"), Path("C:/ev"), check_closed_eyes=True)
    fm_open = FaceMetrics(1, 400.0, 125.0, 40.0, 0.94, 400.0, 125.0, 40.0, (400, 200, 120, 120), eye_blink_score=0.18)
    fm_half = FaceMetrics(1, 400.0, 125.0, 40.0, 0.94, 400.0, 125.0, 40.0, (400, 200, 120, 120), eye_blink_score=0.46)
    fm_shut = FaceMetrics(1, 400.0, 125.0, 40.0, 0.94, 400.0, 125.0, 40.0, (400, 200, 120, 120), eye_blink_score=0.68)

    items = [
        _mk("open.jpg", blur=400.0, face=fm_open, dhash=0x1111111111111111),
        _mk("half.jpg", blur=400.0, face=fm_half, dhash=0x2222222222222222),
        _mk("shut.jpg", blur=400.0, face=fm_shut, dhash=0x3333333333333333),
    ]
    out = {c.analysis.unit.stem: c for c in classify_all(items, cfg)}
    assert out["open"].category == "bagus"
    assert out["half"].category == "ragu" and any("mata" in r for r in out["half"].reasons)
    assert out["shut"].category == "kurang" and any("mata" in r for r in out["shut"].reasons)

    cfg_off = SortConfig(Path("C:/ev"), Path("C:/ev"), check_closed_eyes=False)
    out_off = classify_all([_mk("shut.jpg", blur=400.0, face=fm_shut)], cfg_off)
    assert out_off[0].category == "bagus"


def test_different_center_pose_not_flagged_as_duplicate():
    # Whole-frame 64-bit dHash differs by 5 (same stage background), but 256-bit center_dhash
    # differs by 29 bits (different hand pose, like IMG_0033 vs IMG_0034) -> BOTH must stay bagus.
    p1 = Path("C:/ev/A/IMG_0033.JPG")
    p2 = Path("C:/ev/A/IMG_0034.JPG")
    u1 = PhotoUnit("A/IMG_0033.JPG", p1, p1, (p1,), False, "IMG_0033", p1.parent)
    u2 = PhotoUnit("A/IMG_0034.JPG", p2, p2, (p2,), False, "IMG_0034", p2.parent)
    fm = FaceMetrics(1, 350.0, 90.0, 45.0, 0.94, 350.0, 90.0, 45.0, (460, 165, 73, 100), 0.12)
    a1 = AnalysisResult(u1, 332.7, 0.0, 0xAAAA000000000000, 100.0, None, fm, None, center_dhash=0)
    a2 = AnalysisResult(u2, 460.0, 0.0, 0xAAAA00000000001F, 101.0, None, fm, None, center_dhash=(1 << 29) - 1)

    for preset in ("Longgar", "Normal", "Ketat"):
        cfg = SortConfig(Path("C:/ev"), Path("C:/ev"), sensitivity=preset)
        out = {c.analysis.unit.stem: c for c in classify_all([a1, a2], cfg)}
        assert out["IMG_0033"].category == "bagus"
        assert out["IMG_0034"].category == "bagus"
        assert out["IMG_0033"].duplicate_of is None


def test_sharp_same_pose_burst_demotes_to_ragu_not_kurang():
    # True same-pose burst (center_dist=18 > identical 10, <= burst 22) where runner-up is still sharp
    # must go to 'ragu' (never 'kurang') so user can compare expressions.
    p1 = Path("C:/ev/A/burst_a.jpg")
    p2 = Path("C:/ev/A/burst_b.jpg")
    u1 = PhotoUnit("A/burst_a.jpg", p1, p1, (p1,), False, "burst_a", p1.parent)
    u2 = PhotoUnit("A/burst_b.jpg", p2, p2, (p2,), False, "burst_b", p2.parent)
    fm_a = FaceMetrics(1, 330.0, 95.0, 45.0, 0.94, 330.0, 95.0, 45.0, (450, 180, 80, 95), 0.12)
    fm_b = FaceMetrics(1, 520.0, 95.0, 45.0, 0.94, 520.0, 95.0, 45.0, (450, 180, 80, 95), 0.12)
    a1 = AnalysisResult(u1, 330.0, 0.0, 0xBBBB000000000000, 100.0, None, fm_a, None, center_dhash=0)
    a2 = AnalysisResult(u2, 520.0, 0.0, 0xBBBB000000000003, 101.0, None, fm_b, None, center_dhash=(1 << 18) - 1)

    cfg = SortConfig(Path("C:/ev"), Path("C:/ev"), sensitivity="Normal")
    out = {c.analysis.unit.stem: c for c in classify_all([a1, a2], cfg)}
    assert out["burst_b"].category == "bagus"
    assert out["burst_a"].category == "ragu"
    assert out["burst_a"].duplicate_of == "burst_b.jpg"


def test_turned_or_side_profile_face_routes_to_kurang():
    cfg = SortConfig(Path("C:/ev"), Path("C:/ev"), sensitivity="Normal")
    fm_front = FaceMetrics(1, 500.0, 110.0, 45.0, 0.94, 500.0, 110.0, 45.0, (450, 180, 80, 95), 0.12, pose_angle=27.0, yaw_5pt=0.49)
    fm_mid = FaceMetrics(1, 500.0, 110.0, 45.0, 0.91, 500.0, 110.0, 45.0, (450, 180, 80, 95), 0.12, pose_angle=32.0, yaw_5pt=0.50)
    fm_side = FaceMetrics(1, 500.0, 110.0, 45.0, 0.88, 500.0, 110.0, 45.0, (450, 180, 80, 95), 0.12, pose_angle=38.0, yaw_5pt=0.60)

    items = [
        _mk("front.jpg", blur=500.0, face=fm_front, dhash=0x1111111111111111),
        _mk("mid.jpg", blur=500.0, face=fm_mid, dhash=0x2222222222222222),
        _mk("side.jpg", blur=500.0, face=fm_side, dhash=0x3333333333333333),
    ]
    out = {c.analysis.unit.stem: c for c in classify_all(items, cfg)}
    assert out["front"].category == "bagus"
    assert out["mid"].category == "ragu"
    assert out["side"].category == "kurang" and any("wajah" in r for r in out["side"].reasons)


def test_require_face_routes_no_face_photo_to_kurang():
    # Sharp back-of-head photo with face.count == 0 (like IMG_2124.CR3)
    item = _mk("back_head.cr3", blur=250.0, shaky=0.1, is_raw=True)

    cfg_require = SortConfig(Path("C:/ev"), Path("C:/ev"), require_face=True)
    out_req = classify_all([item], cfg_require)
    assert out_req[0].category == "kurang"
    assert any("wajah tidak terlihat" in r for r in out_req[0].reasons)

    cfg_optional = SortConfig(Path("C:/ev"), Path("C:/ev"), require_face=False)
    out_opt = classify_all([item], cfg_optional)
    assert out_opt[0].category == "bagus"





