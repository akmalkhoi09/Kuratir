from sortir_foto.preview import clamp_zoom, compute_zoom_crop


def test_clamp_zoom_stays_within_bounds():
    assert clamp_zoom(0.2) == 1.0
    assert clamp_zoom(1.0) == 1.0
    assert clamp_zoom(2.5) == 2.5
    assert clamp_zoom(15.0) == 6.0


def test_fit_zoom_returns_full_image_centered():
    # 2000x1000 image in 1000x1000 canvas at zoom=1.0 -> full source box, fitted 1000x500
    crop_box, dst_size, pan_x, pan_y = compute_zoom_crop(
        img_w=2000, img_h=1000, canvas_w=1000, canvas_h=1000, zoom=1.0, pan_x=50.0, pan_y=-40.0
    )
    assert crop_box == (0, 0, 2000, 1000)
    assert dst_size == (1000, 500)
    assert pan_x == 0.0 and pan_y == 0.0


def test_zoomed_crop_respects_bounds_and_clamps_pan():
    # 2000x1000 image in 1000x500 canvas at zoom=2.0 -> visible window is 1000x500 in source coords
    crop_box, dst_size, pan_x, pan_y = compute_zoom_crop(
        img_w=2000, img_h=1000, canvas_w=1000, canvas_h=500, zoom=2.0, pan_x=0.0, pan_y=0.0
    )
    assert crop_box == (500, 250, 1500, 750)
    assert dst_size == (1000, 500)

    # Extreme pan must clamp cleanly inside image edges without raising or leaving bounds
    crop_far, _, clamped_x, clamped_y = compute_zoom_crop(
        img_w=2000, img_h=1000, canvas_w=1000, canvas_h=500, zoom=2.0, pan_x=99999.0, pan_y=-99999.0
    )
    x0, y0, x1, y1 = crop_far
    assert x0 == 0 and x1 == 1000
    assert y0 == 500 and y1 == 1000
    assert abs(clamped_x) <= 500.0 and abs(clamped_y) <= 250.0
