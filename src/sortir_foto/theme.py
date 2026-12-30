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

# Clearday color tokens (DESIGN.md v1.0.1): (light_mode, dark_mode)
BG_APP: tuple[str, str] = ("#FCFCFE", "#0B1220")
BG_CARD: tuple[str, str] = ("#FFFFFF", "#111A2C")
BG_SUBTLE: tuple[str, str] = ("#EEF2F8", "#152036")
BG_INPUT: tuple[str, str] = ("#FFFFFF", "#152036")
BG_CONTROL: tuple[str, str] = ("#EEF2F8", "#1B2740")
BG_CONTROL_HOVER: tuple[str, str] = ("#DCEBFD", "#243454")
BORDER_SUBTLE: tuple[str, str] = ("#E2E7F0", "#22304C")
BORDER_STRONG: tuple[str, str] = ("#7C8799", "#4B5D7E")

TEXT_PRIMARY: tuple[str, str] = ("#0B1220", "#F4F7FC")
TEXT_SECONDARY: tuple[str, str] = ("#5A6475", "#9BA8BF")
TEXT_MUTED: tuple[str, str] = ("#5A6475", "#9BA8BF")

ACCENT_PRIMARY: tuple[str, str] = ("#1257E3", "#2563EB")
ACCENT_HOVER: tuple[str, str] = ("#0E46BD", "#1D4ED8")
ACCENT_TEXT: tuple[str, str] = ("#FFFFFF", "#FFFFFF")
FOCUS_RING: tuple[str, str] = ("#1257E3", "#60A5FA")

# Segmented controls share one text_color (TEXT_PRIMARY) across selected/unselected states
SEG_SELECTED: tuple[str, str] = ("#DCEBFD", "#1E3A7A")
SEG_SELECTED_HOVER: tuple[str, str] = ("#C7E0FC", "#1D4ED8")

# Inverse ink darkroom palette for unbiased photo inspection in PreviewWindow
DARKROOM_BG: str = "#0B1220"
DARKROOM_CHROME: str = "#111A2C"
DARKROOM_CANVAS: str = "#070B14"
DARKROOM_SURFACE: str = "#1B2740"
DARKROOM_HOVER: str = "#243454"
DARKROOM_BORDER: str = "#24324E"
DARKROOM_BORDER_STRONG: str = "#4B5D7E"
DARKROOM_TEXT: str = "#F4F7FC"
DARKROOM_MUTED: str = "#9BA8BF"

# Category theme tokens for main result cards (Clearday semantic tones)
CATEGORY_CARD_THEME: dict[Category, dict[str, tuple[str, str]]] = {
    "bagus": {
        "bg": ("#DFF5E4", "#0F241A"),
        "hover": ("#CBEED4", "#163325"),
        "border": ("#176B39", "#22C55E"),
        "label": ("#176B39", "#4ADE80"),
        "sub": ("#176B39", "#86EFAC"),
    },
    "ragu": {
        "bg": ("#DCEBFD", "#162544"),
        "hover": ("#C7E0FC", "#1E325C"),
        "border": ("#1257E3", "#3B82F6"),
        "label": ("#1257E3", "#93C5FD"),
        "sub": ("#1257E3", "#BFDBFE"),
    },
    "kurang": {
        "bg": ("#FDE7E5", "#2A1418"),
        "hover": ("#FAD2CE", "#3B1C22"),
        "border": ("#C5221F", "#EF4444"),
        "label": ("#C5221F", "#FCA5A5"),
        "sub": ("#C5221F", "#FECACA"),
    },
}

# Verified WCAG AA solid triage buttons for darkroom PreviewWindow
PREVIEW_CAT_BTN: dict[Category, dict[str, str]] = {
    "bagus": {
        "fg": "#176B39",
        "hover": "#12562E",
        "text": "#FFFFFF",
        "badge_bg": "#0F241A",
        "badge_text": "#4ADE80",
    },
    "ragu": {
        "fg": "#1257E3",
        "hover": "#0E46BD",
        "text": "#FFFFFF",
        "badge_bg": "#162544",
        "badge_text": "#93C5FD",
    },
    "kurang": {
        "fg": "#C5221F",
        "hover": "#A31B18",
        "text": "#FFFFFF",
        "badge_bg": "#2A1418",
        "badge_text": "#FCA5A5",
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
