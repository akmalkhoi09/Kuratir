from __future__ import annotations

import time
from pathlib import Path

from PIL import Image

from sortir_foto.config import SortConfig
from sortir_foto.mover import ensure_output_folders
from sortir_foto.pipeline import ProgressUpdate, run_sort_pipeline
from sortir_foto.reviewer import load_ui_state, save_ui_state
from sortir_foto.theme import (
    compute_category_shares,
    criteria_column_count,
    fit_thumbnail_size,
    gallery_grid_dims,
    is_wide_layout,
    truncate_filename,
)


def test_theme_responsive_and_thumbnail_helpers():
    assert is_wide_layout(640) is False
    assert is_wide_layout(859) is False
    assert is_wide_layout(860) is True
    assert is_wide_layout(1440) is True

    assert criteria_column_count(380) == 2
    assert criteria_column_count(459) == 2
    assert criteria_column_count(460) == 3

    assert gallery_grid_dims(900) == (3, 6)
    assert gallery_grid_dims(600) == (3, 6)
    assert gallery_grid_dims(380) == (2, 4)

    shares_empty = compute_category_shares({"bagus": 0, "ragu": 0, "kurang": 0})
    assert shares_empty == {"bagus": 0.0, "ragu": 0.0, "kurang": 0.0}
    shares = compute_category_shares({"bagus": 50, "ragu": 25, "kurang": 25})
    assert abs(shares["bagus"] - 0.5) < 1e-6
    assert abs(shares["ragu"] - 0.25) < 1e-6
    assert abs(shares["kurang"] - 0.25) < 1e-6

    # Landscape 3:2 fits inside 128x86
    w, h = fit_thumbnail_size(3000, 2000, max_w=128, max_h=86)
    assert w <= 128 and h <= 86 and w > h
    # Portrait 2:3 fits inside 128x86
    wp, hp = fit_thumbnail_size(2000, 3000, max_w=128, max_h=86)
    assert wp <= 128 and hp <= 86 and hp > wp

    # Long filename keeps extension visible
    long_name = "DSC_20261225_STAGE_CONCERT_MAIN_VOCAL_0421.CR3"
    short = truncate_filename(long_name, max_chars=26)
    assert len(short) == 26
    assert "..." in short
    assert short.endswith(".CR3")
    assert truncate_filename("IMG_1.JPG", max_chars=26) == "IMG_1.JPG"


def test_reviewer_persists_appearance_mode_backward_compat(tmp_path: Path):
    state_file = tmp_path / "ui_state.json"
    save_ui_state(str(tmp_path), "", "same", state_file=state_file, appearance_mode="Light")
    assert load_ui_state(state_file)["appearance_mode"] == "Light"

    # Subsequent call omitting appearance_mode must preserve previous theme preference
    save_ui_state(str(tmp_path), str(tmp_path / "out"), "custom", state_file=state_file)
    state = load_ui_state(state_file)
    assert state["appearance_mode"] == "Light"
    assert state["output_mode"] == "custom"


def test_pipeline_emits_current_preview_metadata(tmp_path: Path, make_sharp_image, save_jpg):
    save_jpg(make_sharp_image(640, 480, seed=11), tmp_path / "photo_a.jpg")
    save_jpg(make_sharp_image(640, 480, seed=22), tmp_path / "photo_b.jpg")
    updates: list[ProgressUpdate] = []

    cfg = SortConfig(source_dir=tmp_path, output_dir=tmp_path, include_subfolders=False)
    summary = run_sort_pipeline(
        cfg,
        on_progress=updates.append,
        max_workers=1,
        state_file=tmp_path / "state.json",
    )
    assert summary.moved_units == 2

    analyze_hits = [u for u in updates if u.phase == "Menganalisis foto..." and u.current_path is not None]
    assert len(analyze_hits) == 2
    assert {u.current_name for u in analyze_hits} == {"photo_a.jpg", "photo_b.jpg"}
    assert all(u.current_thumb_jpeg for u in analyze_hits)

    move_hits = [u for u in updates if u.phase == "Memindahkan file..." and u.current_category is not None]
    assert len(move_hits) == 2
    for upd in move_hits:
        assert upd.current_path is not None
        assert upd.current_path.exists()
        assert upd.current_category in ("bagus", "ragu", "kurang")
        assert upd.current_thumb_jpeg is not None


def test_gui_smoke_responsive_live_preview_and_preview_window(
    tmp_path: Path, make_sharp_image, save_jpg, monkeypatch
):
    import numpy as np
    from sortir_foto import app as app_mod
    from sortir_foto.loader import LoadedImage
    from sortir_foto.preview import PreviewWindow
    from sortir_foto.theme import ACCENT_PRIMARY, BG_CONTROL

    ensure_output_folders(tmp_path)
    img_a = tmp_path / "bagus" / "EVENT_0001.jpg"
    img_b = tmp_path / "ragu" / "EVENT_0002.jpg"
    save_jpg(make_sharp_image(800, 600, seed=5), img_a)
    save_jpg(make_sharp_image(600, 800, seed=6), img_b)

    burst_photos = []
    for i in range(6):
        p = tmp_path / f"IMG_{i:04d}.jpg"
        save_jpg(make_sharp_image(640, 480, seed=100 + i), p)
        burst_photos.append(p)

    state_file = tmp_path / "ui_state.json"
    app = app_mod.SortirFotoApp(ui_state_file=state_file, check_updates_on_start=False)
    try:
        app.withdraw()
        app.update_idletasks()

        # Responsive layout transitions (fullscreen wide <-> half-screen <-> compact)
        app._apply_responsive_layout(1920)
        assert app._is_wide is True
        assert app._criteria_cols == 2
        assert app._gallery_cols == 3

        app._apply_responsive_layout(960)
        assert app._is_wide is True
        assert app._gallery_cols == 3

        app._apply_responsive_layout(680)
        assert app._is_wide is False
        assert app._criteria_cols == 3

        # Pratinjau Cepat contact sheet + distribution bar
        app.source_var.set(str(tmp_path))
        app._sync_existing_output_counts()
        assert "Bagus 50%" in app._dist_label.cget("text")
        deadline = time.perf_counter() + 3.0
        while not app._gallery_loaded_indices and time.perf_counter() < deadline:
            app.update()
            time.sleep(0.02)
        assert len(app._gallery_loaded_indices) >= 1

        # Regression: resizing across breakpoints must NOT rescan disk or re-decode cached thumbnails
        orig_list_units = app_mod.list_category_units
        orig_load_preview = app_mod.load_preview

        def fail_rescan(*_args, **_kwargs):
            raise AssertionError("list_category_units must not be called on window resize")

        def fail_redecode(*_args, **_kwargs):
            raise AssertionError("load_preview must not be called for cached gallery tiles on resize")

        app_mod.list_category_units = fail_rescan
        app_mod.load_preview = fail_redecode
        try:
            for w in (1920, 1160, 960, 680, 1920):
                app._apply_responsive_layout(w)
            assert len(app._gallery_loaded_indices) >= 1
            assert app._gallery_cols == 3
        finally:
            app_mod.list_category_units = orig_list_units
            app_mod.load_preview = orig_load_preview

        app._on_gallery_cat_change("Ragu")
        assert app._gallery_category == "ragu"
        app._on_gallery_cat_change("Bagus")

        # Fresh state defaults to Clearday Light mode; toggle persists to ui_state.json
        assert app._appearance_mode == "Light"
        app._on_theme_change("Dark")
        assert load_ui_state(state_file)["appearance_mode"] == "Dark"
        app._on_theme_change("Light")
        assert load_ui_state(state_file)["appearance_mode"] == "Light"

        # Log toggle and clear
        assert app._log_visible is True
        app._toggle_log()
        assert app._log_visible is False
        app._toggle_log()
        assert app._log_visible is True
        app._log("Test entry")
        app._clear_log()
        assert app.log_box.get("1.0", "end").strip() == ""

        # Live scan preview thumbnail update (real decode)
        app._handle_progress(
            ProgressUpdate(
                phase="Menganalisis foto...",
                processed=1,
                total=2,
                counts={"bagus": 0, "ragu": 0, "kurang": 0},
                current_path=img_a,
                current_name=img_a.name,
            )
        )
        assert app._has_scan_preview is True
        deadline = time.perf_counter() + 3.0
        while app._scan_ctk_image is None and time.perf_counter() < deadline:
            app.update()
            time.sleep(0.03)
        assert app._scan_ctk_image is not None

        # Regression: rapid burst faster than slow RAW decode must never starve or drop frames
        rendered_names: list[str] = []

        def slow_load_preview(path: Path, max_edge: int = 240) -> LoadedImage:
            time.sleep(0.05)
            rendered_names.append(path.name)
            arr = np.full((120, 160, 3), 120, dtype=np.uint8)
            return LoadedImage(bgr=arr, timestamp=0.0, exposure_time=None)

        monkeypatch.setattr(app_mod, "load_preview", slow_load_preview)
        app._set_running(True)
        assert app.start_btn.cget("fg_color") == BG_CONTROL

        # Rapid updates without yielding to Tk event loop (simulates fast multi-core burst)
        for idx, p in enumerate(burst_photos[:5], start=1):
            app._handle_progress(
                ProgressUpdate(
                    phase="Menganalisis foto...",
                    processed=idx,
                    total=6,
                    counts={"bagus": 0, "ragu": 0, "kurang": 0},
                    current_path=p,
                    current_name=p.name,
                )
            )
        app._handle_progress(
            ProgressUpdate(
                phase="Memindahkan file...",
                processed=6,
                total=6,
                counts={"bagus": 4, "ragu": 1, "kurang": 1},
                current_path=burst_photos[5],
                current_name=burst_photos[5].name,
                current_category="bagus",
            )
        )
        assert app._scan_cat_badge.cget("text") == "Bagus"

        deadline = time.perf_counter() + 3.0
        while (
            (app._last_preview_source != burst_photos[5] or app._thumb_in_flight)
            and time.perf_counter() < deadline
        ):
            app.update()
            time.sleep(0.02)

        assert app._scan_ctk_image is not None
        assert app._last_preview_source == burst_photos[5]
        assert app._scan_thumb_label.cget("text") == ""
        assert burst_photos[5].name in rendered_names
        # Intermediate frames were coalesced instead of queueing all 6 decodes
        assert len(rendered_names) <= 3

        app._set_running(False)
        assert app.start_btn.cget("fg_color") == ACCENT_PRIMARY

        # Inline JPEG thumbnail renders immediately without touching load_preview on disk
        from io import BytesIO
        buf = BytesIO()
        Image.new("RGB", (160, 120), color=(200, 120, 40)).save(buf, format="JPEG")
        inline_jpg = buf.getvalue()

        def fail_load_preview(_path: Path, max_edge: int = 240):
            raise AssertionError("load_preview must not be called when current_thumb_jpeg is provided")

        monkeypatch.setattr(app_mod, "load_preview", fail_load_preview)
        app._handle_progress(
            ProgressUpdate(
                phase="Menganalisis foto...",
                processed=6,
                total=6,
                counts={"bagus": 0, "ragu": 0, "kurang": 0},
                current_path=tmp_path / "inline_only.jpg",
                current_name="inline_only.jpg",
                current_thumb_jpeg=inline_jpg,
            )
        )
        assert app._last_preview_source == tmp_path / "inline_only.jpg"
        assert app._scan_ctk_image is not None
        assert app._scan_thumb_label.cget("text") == ""

        # PreviewWindow controls: zoom 200%, sidebar toggle, help bar toggle, reassign & undo
        win = PreviewWindow(app, output_dir=tmp_path, initial_category="bagus")
        win.withdraw()
        win._current_pil = Image.new("RGB", (800, 600), color=(40, 80, 120))
        win.toggle_focus_zoom()
        assert abs(win._zoom - 2.0) < 1e-6
        assert win.zoom_label_btn.cget("text") == "200%"
        win.toggle_focus_zoom()
        assert abs(win._zoom - 1.0) < 1e-6
        assert win.zoom_label_btn.cget("text") == "Fit"

        win.toggle_sidebar()
        assert win._sidebar_visible is False
        win.toggle_sidebar()
        assert win._sidebar_visible is True

        win.toggle_help_bar()
        assert win._help_visible is True
        win._handle_escape()
        assert win._help_visible is False

        win.assign_current("ragu")
        assert (tmp_path / "ragu" / "EVENT_0001.jpg").exists()
        win.undo_last_action()
        assert (tmp_path / "bagus" / "EVENT_0001.jpg").exists()

        # Linux X11 mouse wheel events (<Button-4>/<Button-5>) zoom in/out
        from types import SimpleNamespace
        win._current_pil = Image.new("RGB", (800, 600), color=(40, 80, 120))
        win.reset_zoom()
        win._on_mouse_wheel(SimpleNamespace(num=4, delta=0, x=400, y=300))
        assert win._zoom > 1.1
        zoomed = win._zoom
        win._on_mouse_wheel(SimpleNamespace(num=5, delta=0, x=400, y=300))
        assert win._zoom < zoomed
        win._on_mouse_wheel(SimpleNamespace(num=0, delta=0, x=400, y=300))
        assert abs(win._zoom - 1.0) < 1e-4

        # Kuratir branding, version label & icon assets
        from sortir_foto import __version__
        from sortir_foto.config import resource_path
        from sortir_foto import preview as preview_mod
        from sortir_foto.loader import LoadedImage

        assert "Kuratir" in app.title()
        assert f"v{__version__}" in app.title()
        assert app.version_label.cget("text") == f"v{__version__}"
        assert app.update_btn.cget("text") == "Cek Update"
        assert "Kuratir" in win.title()

        from sortir_foto.updater import UpdateInfo
        monkeypatch.setattr(app_mod.messagebox, "askyesno", lambda *_a, **_kw: False)
        newer = UpdateInfo(
            current_version=__version__,
            latest_version="1.2.0",
            is_newer=True,
            html_url="https://github.com/akmalkhoi09/Kuratir/releases/latest",
            asset_name="KuratirSetup-1.2.0.exe",
            asset_url="https://github.com/akmalkhoi09/Kuratir/releases/download/v1.2.0/KuratirSetup-1.2.0.exe",
            asset_size=1024 * 1024,
        )
        app._handle_update_checked(manual=True, info=newer, err=None)
        assert app.update_btn.cget("text") == "Update v1.2.0"
        ico_path = resource_path("assets/kuratir_icon.ico")
        png_path = resource_path("assets/kuratir_icon.png")
        assert ico_path.is_file() and png_path.is_file()
        with Image.open(png_path) as im:
            assert im.size == (256, 256)

        repo_root = Path(__file__).resolve().parents[1]
        iss_text = (repo_root / "installer" / "Kuratir.iss").read_text(encoding="utf-8")
        ps1_text = (repo_root / "build_exe.ps1").read_text(encoding="utf-8")
        assert "Kuratir.exe" in iss_text and "kuratir_icon.ico" in iss_text
        assert "Kuratir.exe" in ps1_text and "kuratir_icon.ico" in ps1_text

        # Fast-scroll regression: rapid stepping across 8 uncached photos skips intermediate decodes
        scroll_dir = tmp_path / "kurang"
        scroll_paths = []
        for i in range(8):
            sp = scroll_dir / f"SCROLL_{i:02d}.jpg"
            save_jpg(make_sharp_image(320, 240, seed=200 + i), sp)
            scroll_paths.append(sp)

        loaded_names: list[str] = []

        def timed_load_preview(path: Path, max_edge: int = 2048) -> LoadedImage:
            time.sleep(0.04)
            loaded_names.append(path.name)
            arr = np.full((120, 160, 3), 90, dtype=np.uint8)
            return LoadedImage(bgr=arr, timestamp=0.0, exposure_time=None)

        monkeypatch.setattr(preview_mod, "load_preview", timed_load_preview)
        win.switch_category("kurang")
        for _ in range(7):
            win.next_photo()

        final_path = scroll_paths[-1]
        deadline = time.perf_counter() + 3.0
        while (final_path.name not in loaded_names or win._current_pil is None) and time.perf_counter() < deadline:
            win.update()
            time.sleep(0.02)

        assert final_path.name in loaded_names
        assert win._current_pil is not None
        assert len(loaded_names) < len(scroll_paths)

        win._on_close()
    finally:
        app._on_close()


def test_cross_platform_helpers_and_packaging_assets(tmp_path: Path, monkeypatch):
    from sortir_foto import config as cfg_mod
    from sortir_foto.scanner import scan_photos
    from sortir_foto.theme import platform_fonts

    fake_home = tmp_path / "home"
    assert cfg_mod.app_data_dir("win32", {"LOCALAPPDATA": str(tmp_path / "local")}, fake_home) == (
        tmp_path / "local" / "SortirFoto"
    )
    assert cfg_mod.app_data_dir("darwin", {}, fake_home) == (
        fake_home / "Library" / "Application Support" / "Kuratir"
    )
    assert cfg_mod.app_data_dir("linux", {}, fake_home) == (
        fake_home / ".local" / "share" / "kuratir"
    )
    assert cfg_mod.app_data_dir("linux", {"XDG_DATA_HOME": str(tmp_path / "xdg")}, fake_home) == (
        tmp_path / "xdg" / "kuratir"
    )

    assert platform_fonts("win32") == ("Segoe UI", "Consolas")
    assert platform_fonts("darwin") == ("Helvetica Neue", "Menlo")
    assert platform_fonts("linux") == ("DejaVu Sans", "DejaVu Sans Mono")

    calls: list[tuple[str, object]] = []
    monkeypatch.setattr(cfg_mod.os, "startfile", lambda p: calls.append(("startfile", p)), raising=False)
    monkeypatch.setattr(cfg_mod.subprocess, "Popen", lambda cmd: calls.append(("popen", cmd)))
    target = tmp_path / "bagus"
    cfg_mod.open_in_file_manager(target, platform="win32")
    cfg_mod.open_in_file_manager(target, platform="darwin")
    cfg_mod.open_in_file_manager(target, platform="linux")
    assert calls == [
        ("startfile", str(target)),
        ("popen", ["open", str(target)]),
        ("popen", ["xdg-open", str(target)]),
    ]

    # macOS AppleDouble dotfiles must be ignored during photo scan
    (tmp_path / "IMG_0001.CR3").write_bytes(b"raw")
    (tmp_path / "._IMG_0001.CR3").write_bytes(b"appledouble")
    units = scan_photos(tmp_path, include_subfolders=False)
    assert [u.primary_path.name for u in units] == ["IMG_0001.CR3"]

    # Cross-platform icon & scripts exist with Unix LF line endings
    repo_root = Path(__file__).resolve().parents[1]
    icns_path = repo_root / "assets" / "kuratir_icon.icns"
    assert icns_path.is_file()
    with Image.open(icns_path) as im:
        assert im.format == "ICNS"

    for rel in (
        "installer/build_linux.sh",
        "installer/build_macos.sh",
    ):
        raw = (repo_root / rel).read_bytes()
        assert b"\r\n" not in raw, f"{rel} must use LF line endings"
    assert (repo_root / ".github/workflows/release.yml").is_file()

    # Clearday theme tokens (and local DESIGN.md check when present)
    from sortir_foto.theme import ACCENT_PRIMARY, BG_APP

    design_md_path = repo_root / "DESIGN.md"
    if design_md_path.is_file():
        design_md = design_md_path.read_text(encoding="utf-8")
        assert design_md.startswith("---\nversion: alpha\nname: Clearday\n")
        assert "https://foldline.co/license -->" in design_md
    assert ACCENT_PRIMARY[0] == "#1257E3"
    assert BG_APP[0] == "#FCFCFE"
