from __future__ import annotations

import queue
import threading
import tkinter as tk
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import messagebox
from typing import Callable

import customtkinter as ctk
import cv2
from PIL import Image, ImageTk

from sortir_foto.config import Category, PhotoUnit, open_in_file_manager
from sortir_foto.loader import LoadError, load_preview
from sortir_foto.reviewer import (
    ReassignRecord,
    count_category_units,
    list_category_units,
    load_latest_csv_reasons,
    reassign_unit,
    undo_reassign,
)
from sortir_foto.theme import (
    ACCENT_PRIMARY,
    DARKROOM_BG,
    DARKROOM_BORDER,
    DARKROOM_BORDER_STRONG,
    DARKROOM_CANVAS,
    DARKROOM_CHROME,
    DARKROOM_HOVER,
    DARKROOM_MUTED,
    DARKROOM_SURFACE,
    DARKROOM_TEXT,
    MONO_FONT,
    PREVIEW_CAT_BTN,
    SIDEBAR_AUTO_COLLAPSE_WIDTH,
    UI_FONT,
    apply_window_icon,
    truncate_filename,
)

MIN_ZOOM: float = 1.0
MAX_ZOOM: float = 6.0
ZOOM_STEP: float = 1.25

_CAT_LABEL: dict[Category, str] = {
    "bagus": "Bagus",
    "ragu": "Ragu",
    "kurang": "Kurang",
}


def clamp_zoom(zoom: float) -> float:
    return float(max(MIN_ZOOM, min(MAX_ZOOM, zoom)))


def compute_zoom_crop(
    img_w: int,
    img_h: int,
    canvas_w: int,
    canvas_h: int,
    zoom: float,
    pan_x: float,
    pan_y: float,
) -> tuple[tuple[int, int, int, int], tuple[int, int], float, float]:
    """Compute source crop box and target display size for fast viewport-only zoom/pan."""
    z = clamp_zoom(zoom)
    cw = max(1, int(canvas_w))
    ch = max(1, int(canvas_h))
    iw = max(1, int(img_w))
    ih = max(1, int(img_h))

    fit_scale = min(cw / iw, ch / ih)
    eff_scale = fit_scale * z
    disp_w = iw * eff_scale
    disp_h = ih * eff_scale

    max_pan_x = max(0.0, (disp_w - cw) / 2.0)
    max_pan_y = max(0.0, (disp_h - ch) / 2.0)
    px = max(-max_pan_x, min(max_pan_x, float(pan_x)))
    py = max(-max_pan_y, min(max_pan_y, float(pan_y)))

    dst_w = max(1, min(cw, int(round(disp_w))))
    dst_h = max(1, min(ch, int(round(disp_h))))

    if z <= 1.0001:
        return (0, 0, iw, ih), (dst_w, dst_h), 0.0, 0.0

    src_span_w = min(float(iw), dst_w / eff_scale)
    src_span_h = min(float(ih), dst_h / eff_scale)
    cx = iw / 2.0 - px / eff_scale
    cy = ih / 2.0 - py / eff_scale

    x0 = int(round(max(0.0, min(iw - src_span_w, cx - src_span_w / 2.0))))
    y0 = int(round(max(0.0, min(ih - src_span_h, cy - src_span_h / 2.0))))
    x1 = max(x0 + 1, min(iw, int(round(x0 + src_span_w))))
    y1 = max(y0 + 1, min(ih, int(round(y0 + src_span_h))))

    return (x0, y0, x1, y1), (dst_w, dst_h), px, py


class PreviewWindow(ctk.CTkToplevel):
    def __init__(
        self,
        master: ctk.CTk,
        output_dir: Path,
        initial_category: Category = "ragu",
        on_counts_changed: Callable[[dict[str, int]], None] | None = None,
        initial_index: int = 0,
    ) -> None:
        super().__init__(master)
        self.output_dir = Path(output_dir)
        self.current_category: Category = initial_category
        self._on_counts_changed = on_counts_changed

        self.title("Preview & Koreksi Manual - Kuratir")
        self.geometry("1180x760")
        self.minsize(720, 520)
        self.configure(fg_color=DARKROOM_BG)
        apply_window_icon(self)

        self._units: list[PhotoUnit] = []
        self._index: int = 0
        self._undo_stack: list[ReassignRecord] = []
        self._reasons: dict[str, str] = load_latest_csv_reasons(self.output_dir)

        self._cache_lock = threading.Lock()
        self._img_cache: OrderedDict[Path, Image.Image] = OrderedDict()
        self._max_cache = 20
        self._current_pil: Image.Image | None = None
        self._tk_image: ImageTk.PhotoImage | None = None
        self._render_token: int = 0
        self._resize_after_id: str | None = None
        self._win_resize_after_id: str | None = None
        self._hq_after_id: str | None = None
        self._load_after_id: str | None = None
        self._prefetch_after_id: str | None = None
        self._img_queue: queue.Queue[tuple[int, Image.Image | None, str | None]] = queue.Queue()
        self._loader_pool = ThreadPoolExecutor(max_workers=1)
        self._closed = False

        # Responsive shell state
        self._sidebar_visible: bool = True
        self._auto_collapsed_zone: bool = False
        self._help_visible: bool = False

        # Zoom & pan state
        self._zoom: float = 1.0
        self._pan_x: float = 0.0
        self._pan_y: float = 0.0
        self._drag_start: tuple[int, int, float, float] | None = None

        self._build_ui()
        self._bind_shortcuts()
        self.bind("<Configure>", self._on_window_configure, add="+")
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self.switch_category(initial_category, keep_index=initial_index)
        # Re-apply after CTk's delayed default icon call (after(200, ...))
        self.after(250, lambda: None if self._closed else apply_window_icon(self))
        self.after(25, self._poll_img_queue)
        self.after(60, self._focus_window)

    def _focus_window(self) -> None:
        if not self._closed:
            self.lift()
            self.focus_force()

    def _build_ui(self) -> None:
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # Top toolbar
        top = ctk.CTkFrame(
            self,
            fg_color=DARKROOM_CHROME,
            border_width=1,
            border_color=DARKROOM_BORDER,
            corner_radius=10,
        )
        top.grid(row=0, column=0, columnspan=2, padx=12, pady=(10, 6), sticky="ew")
        top.grid_columnconfigure(4, weight=1)

        self.sidebar_btn = ctk.CTkButton(
            top,
            text="Daftar",
            width=66,
            height=34,
            corner_radius=8,
            fg_color=DARKROOM_SURFACE,
            hover_color=DARKROOM_HOVER,
            text_color=DARKROOM_TEXT,
            border_width=1,
            border_color=DARKROOM_BORDER,
            font=ctk.CTkFont(family=UI_FONT, size=12, weight="bold"),
            cursor="hand2",
            command=self.toggle_sidebar,
        )
        self.sidebar_btn.grid(row=0, column=0, padx=(10, 6), pady=8)

        self._tab_btns: dict[Category, ctk.CTkButton] = {}
        for i, cat in enumerate(("bagus", "ragu", "kurang")):
            btn = ctk.CTkButton(
                top,
                text=_CAT_LABEL[cat],
                width=106,
                height=34,
                corner_radius=8,
                cursor="hand2",
                command=lambda c=cat: self.switch_category(c),
            )
            btn.grid(row=0, column=1 + i, padx=3, pady=8)
            self._tab_btns[cat] = btn

        # Flexible spacer at column 4
        ctk.CTkFrame(top, fg_color="transparent", height=1).grid(row=0, column=4, sticky="ew")

        zoom_bar = ctk.CTkFrame(
            top,
            fg_color=DARKROOM_SURFACE,
            corner_radius=8,
            border_width=1,
            border_color=DARKROOM_BORDER,
        )
        zoom_bar.grid(row=0, column=5, padx=6, pady=8)

        ctk.CTkButton(
            zoom_bar,
            text="-",
            width=30,
            height=28,
            corner_radius=6,
            fg_color="transparent",
            hover_color=DARKROOM_HOVER,
            text_color=DARKROOM_TEXT,
            font=ctk.CTkFont(family=UI_FONT, size=15, weight="bold"),
            cursor="hand2",
            command=self.zoom_out,
        ).pack(side="left", padx=(3, 1), pady=2)

        self.zoom_label_btn = ctk.CTkButton(
            zoom_bar,
            text="Fit",
            width=54,
            height=28,
            corner_radius=6,
            fg_color="transparent",
            hover_color=DARKROOM_HOVER,
            text_color=DARKROOM_TEXT,
            font=ctk.CTkFont(family=MONO_FONT, size=11, weight="bold"),
            cursor="hand2",
            command=self.reset_zoom,
        )
        self.zoom_label_btn.pack(side="left", padx=1, pady=2)

        ctk.CTkButton(
            zoom_bar,
            text="+",
            width=30,
            height=28,
            corner_radius=6,
            fg_color="transparent",
            hover_color=DARKROOM_HOVER,
            text_color=DARKROOM_TEXT,
            font=ctk.CTkFont(family=UI_FONT, size=15, weight="bold"),
            cursor="hand2",
            command=self.zoom_in,
        ).pack(side="left", padx=(1, 2), pady=2)

        ctk.CTkButton(
            zoom_bar,
            text="200%",
            width=46,
            height=28,
            corner_radius=6,
            fg_color=DARKROOM_HOVER,
            hover_color=DARKROOM_BORDER_STRONG,
            text_color=DARKROOM_TEXT,
            font=ctk.CTkFont(family=MONO_FONT, size=11, weight="bold"),
            cursor="hand2",
            command=self.toggle_focus_zoom,
        ).pack(side="left", padx=(2, 4), pady=2)

        self.explorer_btn = ctk.CTkButton(
            top,
            text="Buka Folder",
            width=94,
            height=34,
            corner_radius=8,
            fg_color=DARKROOM_SURFACE,
            hover_color=DARKROOM_HOVER,
            text_color=DARKROOM_TEXT,
            border_width=1,
            border_color=DARKROOM_BORDER,
            font=ctk.CTkFont(family=UI_FONT, size=12),
            cursor="hand2",
            command=self._open_current_folder,
        )
        self.explorer_btn.grid(row=0, column=6, padx=4, pady=8)

        self.help_btn = ctk.CTkButton(
            top,
            text="?",
            width=34,
            height=34,
            corner_radius=8,
            fg_color=DARKROOM_SURFACE,
            hover_color=DARKROOM_HOVER,
            text_color=DARKROOM_TEXT,
            border_width=1,
            border_color=DARKROOM_BORDER,
            font=ctk.CTkFont(family=UI_FONT, size=13, weight="bold"),
            cursor="hand2",
            command=self.toggle_help_bar,
        )
        self.help_btn.grid(row=0, column=7, padx=(4, 10), pady=8)

        # Collapsible left sidebar file list
        self._list_frame = ctk.CTkFrame(
            self,
            width=240,
            fg_color=DARKROOM_CHROME,
            border_width=1,
            border_color=DARKROOM_BORDER,
            corner_radius=10,
        )
        self._list_frame.grid(row=1, column=0, padx=(12, 6), pady=2, sticky="nsew")
        self._list_frame.grid_rowconfigure(1, weight=1)
        self._list_frame.grid_columnconfigure(0, weight=1)
        self._list_frame.grid_propagate(False)

        ctk.CTkLabel(
            self._list_frame,
            text="Daftar Foto",
            font=ctk.CTkFont(family=UI_FONT, size=12, weight="bold"),
            text_color=DARKROOM_MUTED,
            anchor="w",
        ).grid(row=0, column=0, columnspan=2, padx=12, pady=(10, 4), sticky="ew")

        self.listbox = tk.Listbox(
            self._list_frame,
            bg=DARKROOM_CHROME,
            fg=DARKROOM_TEXT,
            selectbackground=ACCENT_PRIMARY[0],
            selectforeground="#FFFFFF",
            borderwidth=0,
            highlightthickness=0,
            activestyle="none",
            font=(UI_FONT, 10),
            exportselection=False,
        )
        self.listbox.grid(row=1, column=0, sticky="nsew", padx=(8, 0), pady=(2, 10))
        self.listbox.bind("<<ListboxSelect>>", self._on_listbox_select)

        sb = ctk.CTkScrollbar(
            self._list_frame,
            orientation="vertical",
            command=self.listbox.yview,
            button_color=DARKROOM_HOVER,
            button_hover_color=DARKROOM_BORDER_STRONG,
            fg_color=DARKROOM_CHROME,
        )
        sb.grid(row=1, column=1, sticky="ns", pady=(2, 10), padx=(2, 6))
        self.listbox.configure(yscrollcommand=sb.set)

        # Right studio photo canvas
        self._viewer_frame = ctk.CTkFrame(
            self,
            fg_color=DARKROOM_CANVAS,
            border_width=1,
            border_color=DARKROOM_BORDER,
            corner_radius=10,
        )
        self._viewer_frame.grid(row=1, column=1, padx=(6, 12), pady=2, sticky="nsew")
        self._viewer_frame.grid_rowconfigure(1, weight=1)
        self._viewer_frame.grid_columnconfigure(0, weight=1)

        # Top slim info strip inside viewer card
        file_bar = ctk.CTkFrame(self._viewer_frame, fg_color=DARKROOM_CHROME, corner_radius=7)
        file_bar.grid(row=0, column=0, padx=8, pady=(8, 2), sticky="ew")
        file_bar.grid_columnconfigure(0, weight=1)

        self.info_label = ctk.CTkLabel(
            file_bar,
            text="",
            font=ctk.CTkFont(family=UI_FONT, size=12, weight="bold"),
            text_color=DARKROOM_TEXT,
            anchor="w",
        )
        self.info_label.grid(row=0, column=0, padx=10, pady=5, sticky="ew")

        self.unit_label = ctk.CTkLabel(
            file_bar,
            text="",
            font=ctk.CTkFont(family=MONO_FONT, size=11),
            text_color=DARKROOM_MUTED,
            anchor="e",
        )
        self.unit_label.grid(row=0, column=1, padx=(6, 10), pady=5, sticky="e")

        self.canvas = tk.Canvas(
            self._viewer_frame,
            bg=DARKROOM_CANVAS,
            highlightthickness=0,
            borderwidth=0,
        )
        self.canvas.grid(row=1, column=0, sticky="nsew", padx=8, pady=4)
        self.canvas.bind("<Configure>", self._on_canvas_resize)
        self.canvas.bind("<MouseWheel>", self._on_mouse_wheel)
        self.canvas.bind("<Button-4>", self._on_mouse_wheel)
        self.canvas.bind("<Button-5>", self._on_mouse_wheel)
        self.canvas.bind("<ButtonPress-1>", self._on_drag_start)
        self.canvas.bind("<B1-Motion>", self._on_drag_move)
        self.canvas.bind("<ButtonRelease-1>", self._on_drag_end)
        self.canvas.bind("<Double-Button-1>", self._on_double_click)

        # Bottom slim meta strip inside viewer card
        meta_bar = ctk.CTkFrame(self._viewer_frame, fg_color=DARKROOM_CHROME, corner_radius=7)
        meta_bar.grid(row=2, column=0, padx=8, pady=(2, 8), sticky="ew")
        meta_bar.grid_columnconfigure(0, weight=1)

        self.reason_bar = ctk.CTkLabel(
            meta_bar,
            text="",
            text_color=DARKROOM_TEXT,
            font=ctk.CTkFont(family=UI_FONT, size=11),
            anchor="w",
            justify="left",
        )
        self.reason_bar.grid(row=0, column=0, padx=10, pady=6, sticky="ew")

        self.zoom_hint = ctk.CTkLabel(
            meta_bar,
            text="Scroll: Zoom · Drag: Geser · 2x Klik: 200%",
            text_color=DARKROOM_MUTED,
            font=ctk.CTkFont(family=UI_FONT, size=11),
            anchor="e",
        )
        self.zoom_hint.grid(row=0, column=1, padx=(6, 10), pady=6, sticky="e")

        # Optional inline shortcut guide bar (hidden by default)
        self._help_bar = ctk.CTkFrame(
            self,
            fg_color=DARKROOM_SURFACE,
            border_width=1,
            border_color=DARKROOM_BORDER,
            corner_radius=8,
        )
        ctk.CTkLabel(
            self._help_bar,
            text="Shortcut:  1=Bagus · 2=Ragu · 3=Kurang · Panah / A / D / Spasi=Geser · +/-/0/F=Zoom · B=Daftar · Z=Undo · ?=Bantuan · Esc=Tutup",
            font=ctk.CTkFont(family=UI_FONT, size=11),
            text_color=DARKROOM_TEXT,
            justify="left",
            wraplength=920,
        ).pack(padx=12, pady=7, anchor="w")

        # Two-row responsive bottom triage dock (prevents crowding/clipping at 720px)
        bottom = ctk.CTkFrame(
            self,
            fg_color=DARKROOM_CHROME,
            border_width=1,
            border_color=DARKROOM_BORDER,
            corner_radius=10,
        )
        bottom.grid(row=3, column=0, columnspan=2, padx=12, pady=(6, 10), sticky="ew")
        bottom.grid_columnconfigure(1, weight=1)

        left_btns = ctk.CTkFrame(bottom, fg_color="transparent")
        left_btns.grid(row=0, column=0, padx=(10, 6), pady=(10, 4), sticky="w")
        ctk.CTkButton(
            left_btns,
            text="Prev",
            width=72,
            height=36,
            corner_radius=8,
            fg_color=DARKROOM_SURFACE,
            hover_color=DARKROOM_HOVER,
            text_color=DARKROOM_TEXT,
            border_width=1,
            border_color=DARKROOM_BORDER,
            cursor="hand2",
            command=self.prev_photo,
        ).pack(side="left", padx=(0, 6))
        ctk.CTkButton(
            left_btns,
            text="Next",
            width=72,
            height=36,
            corner_radius=8,
            fg_color=DARKROOM_SURFACE,
            hover_color=DARKROOM_HOVER,
            text_color=DARKROOM_TEXT,
            border_width=1,
            border_color=DARKROOM_BORDER,
            cursor="hand2",
            command=self.next_photo,
        ).pack(side="left")

        mid_btns = ctk.CTkFrame(bottom, fg_color="transparent")
        mid_btns.grid(row=0, column=1, padx=6, pady=(10, 4))
        for key, cat in (("1", "bagus"), ("2", "ragu"), ("3", "kurang")):
            st = PREVIEW_CAT_BTN[cat]
            ctk.CTkButton(
                mid_btns,
                text=f"[{key}] {_CAT_LABEL[cat]}",
                width=112,
                height=38,
                corner_radius=19,
                fg_color=st["fg"],
                hover_color=st["hover"],
                text_color=st["text"],
                font=ctk.CTkFont(family=UI_FONT, size=12, weight="bold"),
                cursor="hand2",
                command=lambda c=cat: self.assign_current(c),
            ).pack(side="left", padx=4)

        self.undo_btn = ctk.CTkButton(
            bottom,
            text="Undo (Z)",
            width=96,
            height=36,
            corner_radius=8,
            fg_color=DARKROOM_SURFACE,
            hover_color=DARKROOM_HOVER,
            text_color=DARKROOM_TEXT,
            border_width=1,
            border_color=DARKROOM_BORDER,
            cursor="hand2",
            state="disabled",
            command=self.undo_last_action,
        )
        self.undo_btn.grid(row=0, column=2, padx=(6, 10), pady=(10, 4), sticky="e")

        status_strip = ctk.CTkFrame(bottom, fg_color=DARKROOM_SURFACE, corner_radius=6)
        status_strip.grid(row=1, column=0, columnspan=3, padx=10, pady=(2, 8), sticky="ew")
        self.status_label = ctk.CTkLabel(
            status_strip,
            text="Siap: tekan 1 (Bagus), 2 (Ragu), 3 (Kurang), atau ? untuk daftar shortcut.",
            text_color=DARKROOM_MUTED,
            font=ctk.CTkFont(family=UI_FONT, size=11),
            anchor="w",
        )
        self.status_label.pack(fill="x", padx=10, pady=4)

    def _bind_shortcuts(self) -> None:
        def _bind_break(seq: str, fn: Callable[[], object]) -> None:
            def _handler(_e: object) -> str:
                fn()
                return "break"

            self.bind(seq, _handler)

        _bind_break("1", lambda: self.assign_current("bagus"))
        _bind_break("<KP_1>", lambda: self.assign_current("bagus"))
        _bind_break("2", lambda: self.assign_current("ragu"))
        _bind_break("<KP_2>", lambda: self.assign_current("ragu"))
        _bind_break("3", lambda: self.assign_current("kurang"))
        _bind_break("<KP_3>", lambda: self.assign_current("kurang"))
        _bind_break("<Left>", self.prev_photo)
        _bind_break("<Up>", self.prev_photo)
        _bind_break("a", self.prev_photo)
        _bind_break("A", self.prev_photo)
        _bind_break("<Right>", self.next_photo)
        _bind_break("<Down>", self.next_photo)
        _bind_break("d", self.next_photo)
        _bind_break("D", self.next_photo)
        _bind_break("<space>", self.next_photo)
        _bind_break("+", self.zoom_in)
        _bind_break("=", self.zoom_in)
        _bind_break("<KP_Add>", self.zoom_in)
        _bind_break("-", self.zoom_out)
        _bind_break("<KP_Subtract>", self.zoom_out)
        _bind_break("0", self.reset_zoom)
        _bind_break("<KP_0>", self.reset_zoom)
        _bind_break("f", self.reset_zoom)
        _bind_break("F", self.reset_zoom)
        _bind_break("b", self.toggle_sidebar)
        _bind_break("B", self.toggle_sidebar)
        _bind_break("?", self.toggle_help_bar)
        _bind_break("h", self.toggle_help_bar)
        _bind_break("H", self.toggle_help_bar)
        _bind_break("z", self.undo_last_action)
        _bind_break("Z", self.undo_last_action)
        _bind_break("<Control-z>", self.undo_last_action)
        _bind_break("<Control-Z>", self.undo_last_action)
        self.bind("<Escape>", lambda _e: self._handle_escape())

    def _handle_escape(self) -> None:
        if self._help_visible:
            self.toggle_help_bar()
        else:
            self._on_close()

    def _on_window_configure(self, event: object) -> None:
        if getattr(event, "widget", None) is not self or self._closed:
            return
        if self._win_resize_after_id is not None:
            self.after_cancel(self._win_resize_after_id)
        width = int(getattr(event, "width", self.winfo_width()))
        self._win_resize_after_id = self.after(90, lambda w=width: self._apply_responsive_chrome(w))

    def _apply_responsive_chrome(self, width: int) -> None:
        self._win_resize_after_id = None
        if self._closed:
            return
        narrow = width < SIDEBAR_AUTO_COLLAPSE_WIDTH
        if narrow != self._auto_collapsed_zone:
            self._auto_collapsed_zone = narrow
            self._set_sidebar_visible(not narrow)

    def _set_sidebar_visible(self, visible: bool) -> None:
        self._sidebar_visible = visible
        if visible:
            self._list_frame.grid(row=1, column=0, padx=(12, 6), pady=2, sticky="nsew")
            self._viewer_frame.grid(row=1, column=1, columnspan=1, padx=(6, 12), pady=2, sticky="nsew")
            self.sidebar_btn.configure(fg_color=DARKROOM_HOVER)
        else:
            self._list_frame.grid_forget()
            self._viewer_frame.grid(row=1, column=0, columnspan=2, padx=12, pady=2, sticky="nsew")
            self.sidebar_btn.configure(fg_color=DARKROOM_SURFACE)

    def toggle_sidebar(self) -> None:
        self._set_sidebar_visible(not self._sidebar_visible)

    def toggle_help_bar(self) -> None:
        self._help_visible = not self._help_visible
        if self._help_visible:
            self._help_bar.grid(row=2, column=0, columnspan=2, padx=12, pady=(4, 0), sticky="ew")
            self.help_btn.configure(fg_color=DARKROOM_HOVER)
        else:
            self._help_bar.grid_forget()
            self.help_btn.configure(fg_color=DARKROOM_SURFACE)

    def _update_zoom_ui(self) -> None:
        if self._zoom <= 1.01:
            self.zoom_label_btn.configure(text="Fit")
            self.canvas.configure(cursor="arrow")
        else:
            self.zoom_label_btn.configure(text=f"{int(round(self._zoom * 100))}%")
            self.canvas.configure(cursor="fleur")

    def reset_zoom(self) -> None:
        self._zoom = 1.0
        self._pan_x = 0.0
        self._pan_y = 0.0
        self._update_zoom_ui()
        self._draw_current_image(fast=False)

    def _set_zoom(
        self,
        new_zoom: float,
        anchor_x: float | None = None,
        anchor_y: float | None = None,
        fast: bool = False,
    ) -> None:
        if self._current_pil is None:
            return
        old_zoom = self._zoom
        clamped = clamp_zoom(new_zoom)
        if abs(clamped - old_zoom) < 1e-4:
            return
        cw = max(1, self.canvas.winfo_width())
        ch = max(1, self.canvas.winfo_height())
        if clamped <= 1.01:
            self._zoom = 1.0
            self._pan_x = 0.0
            self._pan_y = 0.0
        else:
            ratio = clamped / old_zoom
            dx = (anchor_x - cw / 2.0) if anchor_x is not None else 0.0
            dy = (anchor_y - ch / 2.0) if anchor_y is not None else 0.0
            self._pan_x = dx - (dx - self._pan_x) * ratio
            self._pan_y = dy - (dy - self._pan_y) * ratio
            self._zoom = clamped
        self._update_zoom_ui()
        self._draw_current_image(fast=fast)
        if fast:
            self._schedule_hq_redraw()

    def zoom_in(self) -> None:
        self._set_zoom(self._zoom * ZOOM_STEP, fast=False)

    def zoom_out(self) -> None:
        self._set_zoom(self._zoom / ZOOM_STEP, fast=False)

    def toggle_focus_zoom(self, anchor_x: float | None = None, anchor_y: float | None = None) -> None:
        if self._zoom > 1.2:
            self.reset_zoom()
        else:
            self._set_zoom(2.0, anchor_x=anchor_x, anchor_y=anchor_y, fast=False)

    def _on_mouse_wheel(self, event: tk.Event) -> None:
        num = getattr(event, "num", None)
        delta = getattr(event, "delta", 0)
        if num == 4 or delta > 0:
            factor = ZOOM_STEP
        elif num == 5 or delta < 0:
            factor = 1.0 / ZOOM_STEP
        else:
            return
        self._set_zoom(self._zoom * factor, anchor_x=float(event.x), anchor_y=float(event.y), fast=True)

    def _on_double_click(self, event: tk.Event) -> None:
        self.toggle_focus_zoom(anchor_x=float(event.x), anchor_y=float(event.y))

    def _on_drag_start(self, event: tk.Event) -> None:
        if self._zoom <= 1.01 or self._current_pil is None:
            self._drag_start = None
            return
        self._drag_start = (event.x, event.y, self._pan_x, self._pan_y)

    def _on_drag_move(self, event: tk.Event) -> None:
        if self._drag_start is None:
            return
        sx, sy, orig_px, orig_py = self._drag_start
        self._pan_x = orig_px + (event.x - sx)
        self._pan_y = orig_py + (event.y - sy)
        self._draw_current_image(fast=True)

    def _on_drag_end(self, _event: tk.Event) -> None:
        if self._drag_start is not None:
            self._drag_start = None
            self._schedule_hq_redraw()

    def _schedule_hq_redraw(self) -> None:
        if self._hq_after_id is not None:
            self.after_cancel(self._hq_after_id)
        self._hq_after_id = self.after(120, lambda: self._draw_current_image(fast=False))

    def _refresh_counts(self) -> dict[str, int]:
        counts = count_category_units(self.output_dir)
        for cat in ("bagus", "ragu", "kurang"):
            active = cat == self.current_category
            st = PREVIEW_CAT_BTN[cat]
            self._tab_btns[cat].configure(
                text=f"{_CAT_LABEL[cat]} ({counts[cat]:,})",
                fg_color=st["fg"] if active else DARKROOM_SURFACE,
                hover_color=st["hover"] if active else DARKROOM_HOVER,
                text_color=st["text"] if active else DARKROOM_TEXT,
                border_width=0 if active else 1,
                border_color=DARKROOM_BORDER,
                font=ctk.CTkFont(family=UI_FONT, size=12, weight="bold" if active else "normal"),
            )
        if self._on_counts_changed is not None:
            self._on_counts_changed(counts)
        return counts

    def switch_category(self, category: Category, keep_index: int = 0) -> None:
        self.current_category = category
        self._units = list_category_units(self.output_dir, category)
        self._refresh_counts()
        self._rebuild_listbox()
        if self._units:
            self._index = max(0, min(keep_index, len(self._units) - 1))
            self._select_current()
        else:
            self._index = 0
            self._show_empty()

    def _rebuild_listbox(self) -> None:
        self.listbox.delete(0, tk.END)
        for u in self._units:
            suffix = " [+]" if len(u.all_paths) > 1 else ""
            self.listbox.insert(tk.END, f" {u.primary_path.name}{suffix}")

    def _select_current(self) -> None:
        if not self._units:
            self._show_empty()
            return
        self._index = max(0, min(self._index, len(self._units) - 1))
        self.listbox.selection_clear(0, tk.END)
        self.listbox.selection_set(self._index)
        self.listbox.see(self._index)
        self._zoom = 1.0
        self._pan_x = 0.0
        self._pan_y = 0.0
        self._update_zoom_ui()
        self._load_and_display(self._units[self._index])

    def _on_listbox_select(self, _event: object) -> None:
        sel = self.listbox.curselection()
        if not sel:
            return
        idx = int(sel[0])
        if idx != self._index and 0 <= idx < len(self._units):
            self._index = idx
            self._zoom = 1.0
            self._pan_x = 0.0
            self._pan_y = 0.0
            self._update_zoom_ui()
            self._load_and_display(self._units[self._index])

    def _show_empty(self) -> None:
        self._current_pil = None
        self._tk_image = None
        self._zoom = 1.0
        self._pan_x = 0.0
        self._pan_y = 0.0
        self._update_zoom_ui()
        self.canvas.delete("all")
        cw = max(240, self.canvas.winfo_width())
        ch = max(200, self.canvas.winfo_height())
        self.canvas.create_text(
            cw // 2,
            ch // 2 - 12,
            text=f"Folder {_CAT_LABEL[self.current_category]} kosong.",
            fill=DARKROOM_TEXT,
            font=(UI_FONT, 14, "bold"),
        )
        self.canvas.create_text(
            cw // 2,
            ch // 2 + 16,
            text="Pilih tab kategori lain di atas atau tekan Esc untuk kembali.",
            fill=DARKROOM_MUTED,
            font=(UI_FONT, 11),
        )
        self.info_label.configure(text=f"{_CAT_LABEL[self.current_category]}: 0 foto")
        self.unit_label.configure(text="")
        self.reason_bar.configure(text="")

    def _load_pil(self, path: Path) -> Image.Image:
        with self._cache_lock:
            cached = self._img_cache.get(path)
            if cached is not None:
                self._img_cache.move_to_end(path)
                return cached
        loaded = load_preview(path, max_edge=2048)
        rgb = cv2.cvtColor(loaded.bgr, cv2.COLOR_BGR2RGB)
        pil_img = Image.fromarray(rgb)
        with self._cache_lock:
            self._img_cache[path] = pil_img
            while len(self._img_cache) > self._max_cache:
                self._img_cache.popitem(last=False)
        return pil_img

    def _cancel_pending_loads(self) -> None:
        for attr in ("_load_after_id", "_prefetch_after_id"):
            after_id = getattr(self, attr)
            if after_id is not None:
                try:
                    self.after_cancel(after_id)
                except Exception:
                    pass
                setattr(self, attr, None)

    def _load_and_display(self, unit: PhotoUnit) -> None:
        self._cancel_pending_loads()
        self._render_token += 1
        token = self._render_token
        files_text = " + ".join(p.name for p in unit.all_paths)
        short_name = truncate_filename(unit.primary_path.name, 42)
        self.info_label.configure(text=f"{short_name}   ({self._index + 1:,} / {len(self._units):,})")
        self.unit_label.configure(text=truncate_filename(files_text, 34) if len(unit.all_paths) > 1 else "")

        reason = (
            self._reasons.get(unit.primary_path.name.lower())
            or self._reasons.get(unit.analysis_path.name.lower())
            or ""
        )
        self.reason_bar.configure(text=f"Alasan: {reason}" if reason else "Tidak ada catatan alasan di log CSV.")

        with self._cache_lock:
            cached = self._img_cache.get(unit.analysis_path)
            if cached is not None:
                self._img_cache.move_to_end(unit.analysis_path)
        if cached is not None:
            self._current_pil = cached
            self._draw_current_image(fast=True)
            self._schedule_hq_redraw()
            self._schedule_prefetch(token)
            return

        self.canvas.delete("all")
        cw = max(240, self.canvas.winfo_width())
        ch = max(200, self.canvas.winfo_height())
        self.canvas.create_text(
            cw // 2,
            ch // 2,
            text=f"Memuat preview {truncate_filename(unit.primary_path.name, 36)}...",
            fill=DARKROOM_MUTED,
            font=(UI_FONT, 12),
        )

        target_path = unit.analysis_path
        self._load_after_id = self.after(
            35, lambda t=token, p=target_path: self._submit_foreground_load(t, p)
        )

    def _submit_foreground_load(self, token: int, path: Path) -> None:
        self._load_after_id = None
        if self._closed or token != self._render_token:
            return

        def _job() -> None:
            if self._closed or token != self._render_token:
                return
            try:
                pil_img = self._load_pil(path)
                err = None
            except LoadError as exc:
                pil_img = None
                err = str(exc)
            except Exception as exc:
                pil_img = None
                err = str(exc)
            if not self._closed and token == self._render_token:
                self._img_queue.put((token, pil_img, err))

        self._loader_pool.submit(_job)

    def _poll_img_queue(self) -> None:
        if self._closed:
            return
        try:
            while True:
                token, pil_img, err = self._img_queue.get_nowait()
                self._on_image_loaded(token, pil_img, err)
        except queue.Empty:
            pass
        if not self._closed:
            self.after(25, self._poll_img_queue)

    def _on_image_loaded(self, token: int, pil_img: Image.Image | None, err: str | None) -> None:
        if self._closed or token != self._render_token:
            return
        if pil_img is None:
            self._current_pil = None
            self.canvas.delete("all")
            cw = max(240, self.canvas.winfo_width())
            ch = max(200, self.canvas.winfo_height())
            self.canvas.create_text(
                cw // 2,
                ch // 2 - 14,
                text="Gagal memuat preview",
                fill="#FFE4E1",
                font=(UI_FONT, 13, "bold"),
            )
            self.canvas.create_text(
                cw // 2,
                ch // 2 + 16,
                text=f"{err or 'File tidak dapat dibaca.'}\nGunakan tombol 1 / 2 / 3 untuk memindahkan atau Buka Folder untuk cek file asli.",
                fill=DARKROOM_MUTED,
                font=(UI_FONT, 11),
                justify="center",
            )
            return
        self._current_pil = pil_img
        self._draw_current_image(fast=True)
        self._schedule_hq_redraw()
        self._schedule_prefetch(token)

    def _schedule_prefetch(self, token: int) -> None:
        if self._prefetch_after_id is not None:
            try:
                self.after_cancel(self._prefetch_after_id)
            except Exception:
                pass
        self._prefetch_after_id = self.after(80, lambda t=token: self._prefetch_neighbors(t))

    def _prefetch_neighbors(self, token: int) -> None:
        self._prefetch_after_id = None
        if self._closed or not self._units or token != self._render_token:
            return
        for offset in (1, 2, -1):
            nxt = self._index + offset
            if 0 <= nxt < len(self._units):
                path = self._units[nxt].analysis_path
                with self._cache_lock:
                    already = path in self._img_cache
                if not already:
                    self._loader_pool.submit(self._safe_prefetch, path, token)

    def _safe_prefetch(self, path: Path, token: int) -> None:
        if self._closed or token != self._render_token:
            return
        with self._cache_lock:
            if path in self._img_cache:
                return
        try:
            self._load_pil(path)
        except Exception:
            pass

    def _draw_current_image(self, fast: bool = False) -> None:
        if self._current_pil is None:
            return
        cw = self.canvas.winfo_width()
        ch = self.canvas.winfo_height()
        if cw < 20 or ch < 20:
            cw, ch = 840, 560
        iw, ih = self._current_pil.size
        pad = 12 if self._zoom <= 1.01 else 0
        crop_box, dst_size, px, py = compute_zoom_crop(
            iw, ih, max(1, cw - pad), max(1, ch - pad), self._zoom, self._pan_x, self._pan_y
        )
        self._pan_x, self._pan_y = px, py

        region = self._current_pil if crop_box == (0, 0, iw, ih) else self._current_pil.crop(crop_box)
        resample = Image.Resampling.BILINEAR if fast else Image.Resampling.LANCZOS
        fitted = region.resize(dst_size, resample)
        self._tk_image = ImageTk.PhotoImage(fitted)
        self.canvas.delete("all")
        self.canvas.create_image(cw // 2, ch // 2, image=self._tk_image, anchor="center")

    def _on_canvas_resize(self, _event: object) -> None:
        cw = self.canvas.winfo_width()
        if cw < 560:
            self.zoom_hint.grid_remove()
        else:
            self.zoom_hint.grid(row=0, column=1, padx=(6, 10), pady=6, sticky="e")
        if self._resize_after_id is not None:
            self.after_cancel(self._resize_after_id)
        self._resize_after_id = self.after(70, lambda: self._draw_current_image(fast=False))

    def prev_photo(self) -> None:
        if not self._units:
            return
        if self._index > 0:
            self._index -= 1
            self._select_current()

    def next_photo(self) -> None:
        if not self._units:
            return
        if self._index < len(self._units) - 1:
            self._index += 1
            self._select_current()

    def assign_current(self, target: Category) -> None:
        if not self._units:
            return
        unit = self._units[self._index]
        if target == self.current_category:
            self.status_label.configure(text=f"Tetap di {_CAT_LABEL[target]}: {unit.primary_path.name}")
            self.next_photo()
            return

        try:
            rec = reassign_unit(unit, self.current_category, target, self.output_dir)
        except OSError as exc:
            messagebox.showerror(
                "Gagal Memindahkan",
                f"Tidak bisa memindahkan {unit.primary_path.name}:\n{exc}",
                parent=self,
            )
            return

        if rec is None:
            return

        with self._cache_lock:
            self._img_cache.pop(unit.analysis_path, None)
        self._undo_stack.append(rec)
        self.undo_btn.configure(state="normal")
        self.status_label.configure(text=f"Dipindah ke {_CAT_LABEL[target]}: {rec.unit_name}")

        self._units.pop(self._index)
        self.listbox.delete(self._index)
        self._refresh_counts()
        if self._units:
            self._index = min(self._index, len(self._units) - 1)
            self._select_current()
        else:
            self._show_empty()

    def undo_last_action(self) -> None:
        if not self._undo_stack:
            return
        rec = self._undo_stack.pop()
        if not self._undo_stack:
            self.undo_btn.configure(state="disabled")

        ok = undo_reassign(rec)
        if not ok:
            messagebox.showwarning(
                "Undo Gagal",
                f"File {rec.unit_name} tidak dapat dikembalikan (sudah hilang atau nama asal sudah terpakai).",
                parent=self,
            )
            self._refresh_counts()
            return

        self.status_label.configure(text=f"Undo: {rec.unit_name} dikembalikan ke {_CAT_LABEL[rec.from_category]}")
        self.switch_category(rec.from_category)
        for i, u in enumerate(self._units):
            if u.primary_path.name.lower() == rec.unit_name.lower():
                self._index = i
                self._select_current()
                break

    def _open_current_folder(self) -> None:
        target = self.output_dir / self.current_category
        if target.is_dir():
            open_in_file_manager(target)

    def _on_close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._cancel_pending_loads()
        for after_id in (self._resize_after_id, self._win_resize_after_id, self._hq_after_id):
            if after_id is not None:
                try:
                    self.after_cancel(after_id)
                except Exception:
                    pass
        self._loader_pool.shutdown(wait=False, cancel_futures=True)
        self.destroy()
