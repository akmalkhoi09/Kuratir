from __future__ import annotations

import sys
import tkinter as tk

from sortir_foto.config import Category, resource_path


def platform_fonts(platform: str | None = None) -> tuple[str, str]:
    plat = platform or sys.platform
    if plat == "win32":
        return ("Segoe UI", "Consolas")
    if plat == "darwin":
        return ("Helvetica Neue", "Menlo")
    return ("DejaVu Sans", "DejaVu Sans Mono")


UI_FONT, MONO_FONT = platform_fonts()

# Studio Darkroom color tokens: (light_mode, dark_mode)
BG_APP: tuple[str, str] = ("#F4F3F0", "#121316")
BG_CARD: tuple[str, str] = ("#FFFFFF", "#1A1C21")
BG_SUBTLE: tuple[str, str] = ("#F7F6F3", "#14161A")
BG_INPUT: tuple[str, str] = ("#FAF9F7", "#21242B")
BG_CONTROL: tuple[str, str] = ("#E7E5E0", "#262932")
BG_CONTROL_HOVER: tuple[str, str] = ("#D6D3CD", "#323642")
BORDER_SUBTLE: tuple[str, str] = ("#DCD9D2", "#2B2F3A")
BORDER_STRONG: tuple[str, str] = ("#A8A29E", "#444A59")

TEXT_PRIMARY: tuple[str, str] = ("#18181B", "#F4F4F5")
TEXT_SECONDARY: tuple[str, str] = ("#52525B", "#A1A7B3")
TEXT_MUTED: tuple[str, str] = ("#52525B", "#9CA3AF")

ACCENT_PRIMARY: tuple[str, str] = ("#B45309", "#F59E0B")
ACCENT_HOVER: tuple[str, str] = ("#92400E", "#D97706")
ACCENT_TEXT: tuple[str, str] = ("#FFFFFF", "#111214")
FOCUS_RING: tuple[str, str] = ("#B45309", "#F59E0B")

# Segmented controls share one text_color (TEXT_PRIMARY) across selected/unselected states
SEG_SELECTED: tuple[str, str] = ("#FCD34D", "#92400E")
SEG_SELECTED_HOVER: tuple[str, str] = ("#FBBF24", "#B45309")

# Neutral darkroom palette for unbiased photo inspection in PreviewWindow
DARKROOM_BG: str = "#0E1013"
DARKROOM_CHROME: str = "#15171C"
DARKROOM_CANVAS: str = "#090A0C"
DARKROOM_SURFACE: str = "#1C1F26"
DARKROOM_HOVER: str = "#272B35"
DARKROOM_BORDER: str = "#2A2E38"
DARKROOM_BORDER_STRONG: str = "#444A59"
DARKROOM_TEXT: str = "#F4F4F5"
DARKROOM_MUTED: str = "#A1A1AA"

# Category theme tokens for main result cards
CATEGORY_CARD_THEME: dict[Category, dict[str, tuple[str, str]]] = {
    "bagus": {
        "bg": ("#ECFDF5", "#132219"),
        "hover": ("#D1FAE5", "#193023"),
        "border": ("#15803D", "#22C55E"),
        "label": ("#166534", "#4ADE80"),
        "sub": ("#166534", "#86EFAC"),
    },
    "ragu": {
        "bg": ("#FFFBEB", "#241D11"),
        "hover": ("#FEF3C7", "#312716"),
        "border": ("#B45309", "#F59E0B"),
        "label": ("#92400E", "#FBBF24"),
        "sub": ("#92400E", "#FDE68A"),
    },
    "kurang": {
        "bg": ("#FEF2F2", "#261417"),
        "hover": ("#FEE2E2", "#351B20"),
        "border": ("#B91C1C", "#EF4444"),
        "label": ("#991B1B", "#F87171"),
        "sub": ("#991B1B", "#FCA5A5"),
    },
}

# Verified WCAG AA solid triage buttons for darkroom PreviewWindow
PREVIEW_CAT_BTN: dict[Category, dict[str, str]] = {
    "bagus": {
        "fg": "#15803D",
        "hover": "#166534",
        "text": "#FFFFFF",
        "badge_bg": "#132219",
        "badge_text": "#4ADE80",
    },
    "ragu": {
        "fg": "#F59E0B",
        "hover": "#D97706",
        "text": "#111214",
        "badge_bg": "#241D11",
        "badge_text": "#FBBF24",
    },
    "kurang": {
        "fg": "#B91C1C",
        "hover": "#991B1B",
        "text": "#FFFFFF",
        "badge_bg": "#261417",
        "badge_text": "#F87171",
    },
}

# Responsive breakpoints
WIDE_BREAKPOINT: int = 860
LEFT_RAIL_WIDTH: int = 420
SIDEBAR_AUTO_COLLAPSE_WIDTH: int = 860
THUMB_MAX_W: int = 244
THUMB_MAX_H: int = 166
GALLERY_THUMB_MAX_W: int = 196
GALLERY_THUMB_MAX_H: int = 128


def is_wide_layout(width: int) -> bool:
    return int(width) >= WIDE_BREAKPOINT


def criteria_column_count(container_width: int) -> int:
    return 3 if int(container_width) >= 460 else 2


def gallery_grid_dims(stage_width: int, stage_height: int = 400) -> tuple[int, int]:
    return (3, 6) if int(stage_width) >= 420 else (2, 4)


def compute_category_shares(counts: dict[str, int]) -> dict[Category, float]:
    total = max(0, counts.get("bagus", 0)) + max(0, counts.get("ragu", 0)) + max(0, counts.get("kurang", 0))
    if total <= 0:
        return {"bagus": 0.0, "ragu": 0.0, "kurang": 0.0}
    return {
        "bagus": max(0, counts.get("bagus", 0)) / total,
        "ragu": max(0, counts.get("ragu", 0)) / total,
        "kurang": max(0, counts.get("kurang", 0)) / total,
    }


def fit_thumbnail_size(
    src_w: int,
    src_h: int,
    max_w: int = THUMB_MAX_W,
    max_h: int = THUMB_MAX_H,
) -> tuple[int, int]:
    sw = max(1, int(src_w))
    sh = max(1, int(src_h))
    mw = max(1, int(max_w))
    mh = max(1, int(max_h))
    scale = min(mw / sw, mh / sh)
    return max(1, int(round(sw * scale))), max(1, int(round(sh * scale)))


def truncate_filename(name: str, max_chars: int = 38) -> str:
    if max_chars < 8 or len(name) <= max_chars:
        return name
    head = (max_chars - 3) // 2
    tail = max_chars - 3 - head
    return f"{name[:head]}...{name[-tail:]}"


def apply_window_icon(window: object) -> None:
    """Apply Kuratir icon to a Tk/CTk window on Windows (.ico) and Unix (.png)."""
    if sys.platform == "win32":
        ico_path = resource_path("assets/kuratir_icon.ico")
        if not ico_path.is_file():
            return
        try:
            window.iconbitmap(str(ico_path))  # type: ignore[attr-defined]
        except Exception:
            pass
        return
    png_path = resource_path("assets/kuratir_icon.png")
    if not png_path.is_file():
        return
    try:
        photo = tk.PhotoImage(file=str(png_path))
        setattr(window, "_kuratir_icon_photo", photo)
        window.iconphoto(True, photo)  # type: ignore[attr-defined]
    except Exception:
        pass
