from __future__ import annotations

import multiprocessing
import os
import queue
import sys
import threading
import time
import tkinter as tk
import webbrowser
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk
import cv2
from PIL import Image, ImageTk

from sortir_foto import __version__
from sortir_foto.config import (
    Category,
    PhotoUnit,
    Sensitivity,
    SessionSummary,
    SortConfig,
    UndoSummary,
    open_in_file_manager,
    resource_path,
)
from sortir_foto.loader import load_preview
from sortir_foto.mover import load_last_session, undo_last_session
from sortir_foto.pipeline import ProgressUpdate, run_sort_pipeline
from sortir_foto.preview import PreviewWindow
from sortir_foto.reviewer import (
    count_category_units,
    detect_sorted_root,
    list_category_units,
    load_ui_state,
    save_ui_state,
)
from sortir_foto.updater import (
    UpdateInfo,
    check_for_update,
    download_update_asset,
    launch_installer,
)
from sortir_foto.theme import (
    ACCENT_HOVER,
    ACCENT_PRIMARY,
    ACCENT_TEXT,
    BG_APP,
    BG_CARD,
    BG_CONTROL,
    BG_CONTROL_HOVER,
    BG_INPUT,
    BG_SUBTLE,
    BORDER_STRONG,
    BORDER_SUBTLE,
    CATEGORY_CARD_THEME,
    DARKROOM_CANVAS,
    FOCUS_RING,
    GALLERY_THUMB_MAX_H,
    GALLERY_THUMB_MAX_W,
    LEFT_RAIL_WIDTH,
    MONO_FONT,
    PREVIEW_CAT_BTN,
    SEG_SELECTED,
    SEG_SELECTED_HOVER,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    THUMB_MAX_H,
    THUMB_MAX_W,
    UI_FONT,
    apply_window_icon,
    compute_category_shares,
    criteria_column_count,
    fit_thumbnail_size,
    gallery_grid_dims,
    is_wide_layout,
    truncate_filename,
)

_PRESET_DESC: dict[str, str] = {
    "Longgar": "Toleran: cocok untuk candid cepat dan pencahayaan panggung redup.",
    "Normal": "Seimbang: rekomendasi utama untuk event dan konser.",
    "Ketat": "Selektif: hanya foto paling tajam dan menghadap kamera masuk Bagus.",
}

_CAT_LABEL: dict[Category, str] = {
    "bagus": "Bagus",
    "ragu": "Ragu",
    "kurang": "Kurang",
}

_LABEL_TO_CAT: dict[str, Category] = {
    "Bagus": "bagus",
    "Ragu": "ragu",
    "Kurang": "kurang",
}

_OUTPUT_SAME_LABEL = "Di Folder Sumber"
_OUTPUT_CUSTOM_LABEL = "Folder Tujuan Lain"
_THUMB_MIN_INTERVAL_SEC = 0.14


def _ensure_tk_env() -> None:
    if getattr(sys, "frozen", False):
        return
    tcl_root = Path(sys.base_prefix) / "tcl"
    tcl_dir = tcl_root / "tcl8.6"
    tk_dir = tcl_root / "tk8.6"
    if tcl_dir.is_dir():
        os.environ.setdefault("TCL_LIBRARY", str(tcl_dir))
    if tk_dir.is_dir():
        os.environ.setdefault("TK_LIBRARY", str(tk_dir))


class SortirFotoApp(ctk.CTk):
    def __init__(self, ui_state_file: Path | None = None, check_updates_on_start: bool = True) -> None:
        _ensure_tk_env()
        super().__init__()

        self._ui_state_file: Path | None = ui_state_file
        saved_state = load_ui_state(self._ui_state_file)
        saved_mode = saved_state.get("appearance_mode", "Light")
        self._appearance_mode: str = saved_mode if saved_mode in ("Dark", "Light") else "Light"
        ctk.set_appearance_mode(self._appearance_mode)
        ctk.set_default_color_theme("blue")

        self.title(f"Kuratir v{__version__} - Sortir Foto")
        self.geometry("1160x740")
        self.minsize(860, 600)
        self.configure(fg_color=BG_APP)
        apply_window_icon(self)

        # Theme registry for lightweight native tk widgets (avoids 50+ nested CTkCanvas HWNDs)
        self._tk_themed: list[tuple[tk.Widget, dict[str, tuple[str, str]]]] = []
        self._gallery_tile_refs: list[tuple[tk.Frame, tk.Label, tk.Label]] = []
        self._gallery_empty_refs: list[tuple[tk.Widget, dict[str, tuple[str, str]]]] = []

        self._queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self._cancel_event = threading.Event()
        self._worker_thread: threading.Thread | None = None
        self._thumb_pool = ThreadPoolExecutor(max_workers=1)
        self._thumb_session: int = 0
        self._thumb_in_flight: bool = False
        self._last_thumb_dispatch: float = 0.0
        self._pending_thumb: tuple[Path, str] | None = None
        self._thumb_flush_after_id: str | None = None
        self._scan_ctk_image: ImageTk.PhotoImage | None = None
        self._has_scan_preview: bool = False
        self._last_preview_source: Path | None = None

        # Quick gallery contact-sheet state
        self._gallery_category: Category = "bagus"
        self._gallery_session: int = 0
        self._gallery_cols: int = 3
        self._gallery_max_items: int = 6
        self._gallery_thumb_cache: OrderedDict[Path, ImageTk.PhotoImage] = OrderedDict()
        self._gallery_max_cache: int = 32
        self._gallery_tiles: dict[int, tk.Label] = {}
        self._gallery_tile_frames: list[tk.Frame] = []
        self._gallery_units: list[PhotoUnit] = []
        self._gallery_loaded_indices: set[int] = set()
        self._last_counts: dict[str, int] = {"bagus": 0, "ragu": 0, "kurang": 0}

        self._phase_started_at: float = 0.0
        self._current_phase: str = ""
        self._active_output_dir: Path | None = None
        self._last_detected_dir: Path | None = None
        self._detect_after_id: str | None = None
        self._resize_after_id: str | None = None
        self._last_layout_width: int = 0
        self._last_sens_wrap: int = 0
        self._last_phase_wrap: int = 0
        self._is_wide: bool | None = None
        self._criteria_cols: int | None = None
        self._log_visible: bool = True
        self._is_running: bool = False
        self._closed: bool = False
        self._update_busy: bool = False
        self._update_after_id: str | None = None
        self._available_update: UpdateInfo | None = None
        self._preview_win: PreviewWindow | None = None
        self._result_cards: dict[Category, dict[str, object]] = {}
        self._brand_icon: ImageTk.PhotoImage | None = None

        self._build_ui()
        self._bind_folder_watchers()
        self._restore_last_folder(saved_state)
        self._refresh_undo_button()
        self._apply_responsive_layout(1160)

        self.bind("<Configure>", self._on_window_configure, add="+")
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        # Re-apply after CTk's delayed default icon call (after(200, ...))
        self.after(250, lambda: None if self._closed else apply_window_icon(self))
        if check_updates_on_start:
            self._update_after_id = self.after(2000, lambda: self._start_update_check(manual=False))
        self.after(100, self._poll_queue)

    def _mode_color(self, pair: tuple[str, str]) -> str:
        return pair[0] if self._appearance_mode == "Light" else pair[1]

    def _tk_theme(self, widget: tk.Widget, **pairs: tuple[str, str]) -> tk.Widget:
        self._tk_themed.append((widget, pairs))
        cfg = {k: self._mode_color(v) for k, v in pairs.items()}
        widget.configure(**cfg)
        return widget

    def _apply_tk_theme(self) -> None:
        for widget, pairs in self._tk_themed:
            if widget.winfo_exists():
                widget.configure(**{k: self._mode_color(v) for k, v in pairs.items()})
        for widget, pairs in self._gallery_empty_refs:
            if widget.winfo_exists():
                widget.configure(**{k: self._mode_color(v) for k, v in pairs.items()})
        tile_bg = self._mode_color(BG_SUBTLE)
        tile_border = self._mode_color(BORDER_SUBTLE)
        tile_fg = self._mode_color(TEXT_SECONDARY)
        for tile, matte_lbl, name_lbl in self._gallery_tile_refs:
            if tile.winfo_exists():
                tile.configure(bg=tile_bg, highlightbackground=tile_border, highlightcolor=tile_border)
                name_lbl.configure(bg=tile_bg, fg=tile_fg)
                matte_lbl.configure(fg=self._mode_color(TEXT_MUTED))
        self._apply_result_card_colors()
        self._redraw_distribution_bar()

    def _tk_frame(self, parent: tk.Misc, bg_pair: tuple[str, str]) -> tk.Frame:
        fr = tk.Frame(parent, bd=0, highlightthickness=0)
        self._tk_theme(fr, bg=bg_pair)
        return fr

    def _tk_label(
        self,
        parent: tk.Misc,
        text: str,
        font: tuple[object, ...],
        fg_pair: tuple[str, str],
        bg_pair: tuple[str, str] = BG_CARD,
        **kwargs: object,
    ) -> tk.Label:
        kwargs.setdefault("padx", 0)
        kwargs.setdefault("pady", 0)
        lbl = tk.Label(parent, text=text, font=font, bd=0, **kwargs)  # type: ignore[arg-type]
        self._tk_theme(lbl, fg=fg_pair, bg=bg_pair)
        return lbl

    def _card(self, parent: tk.Misc) -> ctk.CTkFrame:
        return ctk.CTkFrame(
            parent,
            fg_color=BG_CARD,
            bg_color=BG_APP,
            border_width=1,
            border_color=BORDER_SUBTLE,
            corner_radius=16,
        )

    def _section_title(self, parent: tk.Misc, text: str) -> tk.Label:
        return self._tk_label(
            parent,
            text=text,
            font=(UI_FONT, 11, "bold"),
            fg_pair=TEXT_PRIMARY,
            bg_pair=BG_CARD,
            anchor="w",
        )

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # Fixed header bar (native tk.Frame avoids CTkCanvas redraw overhead)
        header = self._tk_frame(self, BG_CARD)
        header.grid(row=0, column=0, sticky="ew")
        header.grid_columnconfigure(0, weight=1)

        header_border = self._tk_frame(header, BORDER_SUBTLE)
        header_border.configure(height=1)
        header_border.grid(row=1, column=0, columnspan=2, sticky="ew")

        title_col = self._tk_frame(header, BG_CARD)
        title_col.grid(row=0, column=0, padx=20, pady=12, sticky="w")

        icon_path = resource_path("assets/kuratir_icon.png")
        if icon_path.is_file():
            try:
                with Image.open(icon_path) as raw_icon:
                    icon_img = raw_icon.convert("RGBA").resize((36, 36), Image.Resampling.LANCZOS)
                self._brand_icon = ImageTk.PhotoImage(icon_img)
                icon_lbl = tk.Label(title_col, image=self._brand_icon, bd=0, padx=0, pady=0)
                self._tk_theme(icon_lbl, bg=BG_CARD)
                icon_lbl.pack(side="left", padx=(0, 12))
            except Exception:
                self._brand_icon = None

        text_col = self._tk_frame(title_col, BG_CARD)
        text_col.pack(side="left")

        title_row = self._tk_frame(text_col, BG_CARD)
        title_row.pack(anchor="w")

        self._tk_label(
            title_row,
            text="Kuratir",
            font=(UI_FONT, 16, "bold"),
            fg_pair=TEXT_PRIMARY,
            bg_pair=BG_CARD,
        ).pack(side="left")

        self.version_label = self._tk_label(
            title_row,
            text=f"v{__version__}",
            font=(MONO_FONT, 9),
            fg_pair=TEXT_SECONDARY,
            bg_pair=BG_SUBTLE,
            padx=6,
            pady=1,
        )
        self.version_label.pack(side="left", padx=(8, 0), pady=(4, 0))

        self._tk_label(
            text_col,
            text="Sortir foto RAW dan JPG",
            font=(UI_FONT, 9),
            fg_pair=TEXT_SECONDARY,
            bg_pair=BG_CARD,
        ).pack(anchor="w", pady=(1, 0))

        header_actions = self._tk_frame(header, BG_CARD)
        header_actions.grid(row=0, column=1, padx=20, pady=12, sticky="e")

        self.update_btn = ctk.CTkButton(
            header_actions,
            text="Cek Update",
            width=104,
            height=32,
            corner_radius=16,
            fg_color=BG_CARD,
            bg_color=BG_CARD,
            hover_color=BG_CONTROL_HOVER,
            text_color=TEXT_PRIMARY,
            border_width=1,
            border_color=BORDER_STRONG,
            font=ctk.CTkFont(family=UI_FONT, size=11, weight="bold"),
            cursor="hand2",
            command=lambda: self._start_update_check(manual=True),
        )
        self.update_btn.pack(side="left", padx=(0, 8))

        self.theme_var = ctk.StringVar(value=self._appearance_mode)
        self.theme_seg = ctk.CTkSegmentedButton(
            header_actions,
            values=["Light", "Dark"],
            variable=self.theme_var,
            width=118,
            height=32,
            corner_radius=16,
            fg_color=BG_CONTROL,
            bg_color=BG_CARD,
            unselected_color=BG_CONTROL,
            unselected_hover_color=BG_CONTROL_HOVER,
            selected_color=SEG_SELECTED,
            selected_hover_color=SEG_SELECTED_HOVER,
            text_color=TEXT_PRIMARY,
            command=self._on_theme_change,
        )
        self.theme_seg.pack(side="left")

        # Pure native body container: zero nested Canvas HWNDs during Maximize/Restore
        self._body = self._tk_frame(self, BG_APP)
        self._body.grid(row=1, column=0, sticky="nsew")
        self._body.grid_columnconfigure(0, weight=1)

        self._left_col = self._tk_frame(self._body, BG_APP)
        self._left_col.grid_columnconfigure(0, weight=1)
        self._left_col.grid_rowconfigure(3, weight=1)

        self._right_col = self._tk_frame(self._body, BG_APP)
        self._right_col.grid_columnconfigure(0, weight=1)
        self._right_col.grid_rowconfigure(1, weight=1)

        self._build_left_column(self._left_col)
        self._build_right_column(self._right_col)

    def _build_left_column(self, parent: tk.Frame) -> None:
        # Card 1: Source & Output
        folder_frame = self._card(parent)
        folder_frame.grid(row=0, column=0, pady=(4, 8), sticky="ew")
        folder_frame.grid_columnconfigure(0, weight=1)

        self._section_title(folder_frame, "Sumber & Tujuan").grid(
            row=0, column=0, columnspan=2, padx=16, pady=(14, 8), sticky="w"
        )

        self._tk_label(
            folder_frame,
            text="Folder Foto",
            font=(UI_FONT, 9, "bold"),
            fg_pair=TEXT_PRIMARY,
            bg_pair=BG_CARD,
        ).grid(row=1, column=0, columnspan=2, padx=16, pady=(0, 3), sticky="w")

        self.source_var = ctk.StringVar()
        self.source_entry = ctk.CTkEntry(
            folder_frame,
            textvariable=self.source_var,
            height=36,
            corner_radius=12,
            fg_color=BG_INPUT,
            bg_color=BG_CARD,
            border_color=BORDER_STRONG,
            text_color=TEXT_PRIMARY,
            placeholder_text="Pilih folder lokal atau drive eksternal (SD Card / HDD)",
        )
        self.source_entry.grid(row=2, column=0, padx=(16, 8), pady=(0, 6), sticky="ew")

        self.browse_src_btn = ctk.CTkButton(
            folder_frame,
            text="Pilih Folder...",
            width=110,
            height=36,
            corner_radius=18,
            fg_color=BG_CARD,
            bg_color=BG_CARD,
            hover_color=BG_CONTROL_HOVER,
            text_color=TEXT_PRIMARY,
            border_width=1,
            border_color=BORDER_STRONG,
            cursor="hand2",
            command=self._pick_source,
        )
        self.browse_src_btn.grid(row=2, column=1, padx=(0, 16), pady=(0, 6))

        self.subfolder_var = ctk.BooleanVar(value=True)
        self.subfolder_chk = ctk.CTkSwitch(
            folder_frame,
            text="Sertakan subfolder di dalamnya",
            variable=self.subfolder_var,
            font=ctk.CTkFont(family=UI_FONT, size=12),
            text_color=TEXT_SECONDARY,
            bg_color=BG_CARD,
            progress_color=ACCENT_PRIMARY,
        )
        self.subfolder_chk.grid(row=3, column=0, columnspan=2, padx=16, pady=(2, 10), sticky="w")

        self._tk_label(
            folder_frame,
            text="Lokasi Hasil Sortir",
            font=(UI_FONT, 9, "bold"),
            fg_pair=TEXT_PRIMARY,
            bg_pair=BG_CARD,
        ).grid(row=4, column=0, columnspan=2, padx=16, pady=(2, 4), sticky="w")

        self.output_mode_var = ctk.StringVar(value="same")
        self._output_seg_var = ctk.StringVar(value=_OUTPUT_SAME_LABEL)
        self.out_mode_seg = ctk.CTkSegmentedButton(
            folder_frame,
            values=[_OUTPUT_SAME_LABEL, _OUTPUT_CUSTOM_LABEL],
            variable=self._output_seg_var,
            height=34,
            corner_radius=8,
            fg_color=BG_CONTROL,
            bg_color=BG_CARD,
            unselected_color=BG_CONTROL,
            unselected_hover_color=BG_CONTROL_HOVER,
            selected_color=SEG_SELECTED,
            selected_hover_color=SEG_SELECTED_HOVER,
            text_color=TEXT_PRIMARY,
            command=self._on_output_seg_change,
        )
        self.out_mode_seg.grid(row=5, column=0, columnspan=2, padx=16, pady=(0, 8), sticky="ew")

        self.output_var = ctk.StringVar()
        self.output_entry = ctk.CTkEntry(
            folder_frame,
            textvariable=self.output_var,
            height=36,
            corner_radius=12,
            fg_color=BG_INPUT,
            bg_color=BG_CARD,
            border_color=BORDER_STRONG,
            text_color=TEXT_PRIMARY,
            placeholder_text="Pilih folder tujuan khusus...",
            state="disabled",
        )
        self.output_entry.grid(row=6, column=0, padx=(16, 8), pady=(0, 14), sticky="ew")

        self.browse_out_btn = ctk.CTkButton(
            folder_frame,
            text="Pilih...",
            width=110,
            height=36,
            corner_radius=18,
            fg_color=BG_CARD,
            bg_color=BG_CARD,
            hover_color=BG_CONTROL_HOVER,
            text_color=TEXT_PRIMARY,
            border_width=1,
            border_color=BORDER_STRONG,
            cursor="hand2",
            command=self._pick_output,
            state="disabled",
        )
        self.browse_out_btn.grid(row=6, column=1, padx=(0, 16), pady=(0, 14))

        # Card 2: Criteria & Sensitivity
        opt_frame = self._card(parent)
        opt_frame.grid(row=1, column=0, pady=8, sticky="ew")
        opt_frame.grid_columnconfigure(0, weight=1)

        self._section_title(opt_frame, "Kriteria Analisis").grid(
            row=0, column=0, padx=16, pady=(14, 8), sticky="w"
        )

        self._chk_container = self._tk_frame(opt_frame, BG_CARD)
        self._chk_container.grid(row=1, column=0, padx=16, pady=(0, 10), sticky="ew")

        self.chk_dup_var = ctk.BooleanVar(value=True)
        self.chk_face_var = ctk.BooleanVar(value=True)
        self.chk_req_face_var = ctk.BooleanVar(value=True)
        self.chk_eyes_var = ctk.BooleanVar(value=True)
        self.chk_blur_var = ctk.BooleanVar(value=True)
        self.chk_shaky_var = ctk.BooleanVar(value=True)

        self.chk_dup = ctk.CTkCheckBox(
            self._chk_container, text="Duplikat / Burst", variable=self.chk_dup_var, fg_color=ACCENT_PRIMARY, hover_color=ACCENT_HOVER, bg_color=BG_CARD
        )
        self.chk_face = ctk.CTkCheckBox(
            self._chk_container, text="Wajah jelas & lurus", variable=self.chk_face_var, fg_color=ACCENT_PRIMARY, hover_color=ACCENT_HOVER, bg_color=BG_CARD
        )
        self.chk_req_face = ctk.CTkCheckBox(
            self._chk_container, text="Wajib ada wajah", variable=self.chk_req_face_var, fg_color=ACCENT_PRIMARY, hover_color=ACCENT_HOVER, bg_color=BG_CARD
        )
        self.chk_eyes = ctk.CTkCheckBox(
            self._chk_container, text="Mata merem", variable=self.chk_eyes_var, fg_color=ACCENT_PRIMARY, hover_color=ACCENT_HOVER, bg_color=BG_CARD
        )
        self.chk_blur = ctk.CTkCheckBox(
            self._chk_container, text="Blur", variable=self.chk_blur_var, fg_color=ACCENT_PRIMARY, hover_color=ACCENT_HOVER, bg_color=BG_CARD
        )
        self.chk_shaky = ctk.CTkCheckBox(
            self._chk_container, text="Shaky / Goyang", variable=self.chk_shaky_var, fg_color=ACCENT_PRIMARY, hover_color=ACCENT_HOVER, bg_color=BG_CARD
        )
        self._criteria_widgets = (
            self.chk_dup,
            self.chk_face,
            self.chk_req_face,
            self.chk_eyes,
            self.chk_blur,
            self.chk_shaky,
        )

        self._tk_label(
            opt_frame,
            text="Sensitivitas",
            font=(UI_FONT, 9, "bold"),
            fg_pair=TEXT_PRIMARY,
            bg_pair=BG_CARD,
        ).grid(row=2, column=0, padx=16, pady=(2, 4), sticky="w")

        self.sens_var = ctk.StringVar(value="Normal")
        self.sens_seg = ctk.CTkSegmentedButton(
            opt_frame,
            values=["Longgar", "Normal", "Ketat"],
            variable=self.sens_var,
            height=34,
            corner_radius=8,
            fg_color=BG_CONTROL,
            bg_color=BG_CARD,
            unselected_color=BG_CONTROL,
            unselected_hover_color=BG_CONTROL_HOVER,
            selected_color=SEG_SELECTED,
            selected_hover_color=SEG_SELECTED_HOVER,
            text_color=TEXT_PRIMARY,
            command=self._on_sens_change,
        )
        self.sens_seg.grid(row=3, column=0, padx=16, pady=(0, 6), sticky="ew")

        self.sens_desc = self._tk_label(
            opt_frame,
            text=_PRESET_DESC["Normal"],
            font=(UI_FONT, 8),
            fg_pair=TEXT_SECONDARY,
            bg_pair=BG_CARD,
            anchor="w",
            justify="left",
            wraplength=360,
        )
        self.sens_desc.grid(row=4, column=0, padx=16, pady=(0, 14), sticky="ew")

        # Action bar
        action_frame = self._tk_frame(parent, BG_APP)
        action_frame.grid(row=2, column=0, pady=(4, 8), sticky="ew")
        action_frame.grid_columnconfigure(0, weight=1)

        left_actions = self._tk_frame(action_frame, BG_APP)
        left_actions.grid(row=0, column=0, sticky="w")

        self.start_btn = ctk.CTkButton(
            left_actions,
            text="Mulai Sortir",
            width=144,
            height=42,
            corner_radius=20,
            fg_color=ACCENT_PRIMARY,
            bg_color=BG_APP,
            hover_color=ACCENT_HOVER,
            text_color=ACCENT_TEXT,
            text_color_disabled=TEXT_MUTED,
            font=ctk.CTkFont(family=UI_FONT, size=13, weight="bold"),
            cursor="hand2",
            command=self._start_sort,
        )
        self.start_btn.pack(side="left", padx=(0, 8))

        self.cancel_btn = ctk.CTkButton(
            left_actions,
            text="Batalkan",
            width=96,
            height=42,
            corner_radius=20,
            fg_color=BG_CARD,
            bg_color=BG_APP,
            hover_color=BG_CONTROL_HOVER,
            text_color=TEXT_PRIMARY,
            border_width=1,
            border_color=BORDER_STRONG,
            cursor="hand2",
            state="disabled",
            command=self._cancel_sort,
        )
        self.cancel_btn.pack(side="left")

        self.undo_btn = ctk.CTkButton(
            action_frame,
            text="Undo Terakhir",
            width=126,
            height=42,
            corner_radius=20,
            fg_color=BG_CARD,
            bg_color=BG_APP,
            hover_color=BG_CONTROL_HOVER,
            border_width=1,
            border_color=BORDER_STRONG,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(family=UI_FONT, size=12, weight="bold"),
            cursor="hand2",
            state="disabled",
            command=self._start_undo,
        )
        self.undo_btn.grid(row=0, column=1, padx=(8, 0), sticky="e")

        # Card 4: Native tk.Text log (zero CTkScrollbar re-entrant update_idletasks() during resize!)
        self._log_frame = self._card(parent)
        self._log_frame.grid(row=3, column=0, pady=(4, 4), sticky="nsew")
        self._log_frame.grid_columnconfigure(0, weight=1)
        self._log_frame.grid_rowconfigure(1, weight=1)

        log_header = self._tk_frame(self._log_frame, BG_CARD)
        log_header.grid(row=0, column=0, padx=14, pady=(10, 4), sticky="ew")
        log_header.grid_columnconfigure(0, weight=1)

        self._section_title(log_header, "Log Aktivitas").grid(row=0, column=0, sticky="w")

        self.clear_log_btn = ctk.CTkButton(
            log_header,
            text="Bersihkan",
            width=76,
            height=26,
            corner_radius=6,
            fg_color="transparent",
            bg_color=BG_CARD,
            hover_color=BG_CONTROL_HOVER,
            text_color=TEXT_SECONDARY,
            font=ctk.CTkFont(family=UI_FONT, size=11),
            cursor="hand2",
            command=self._clear_log,
        )
        self.clear_log_btn.grid(row=0, column=1, padx=(0, 4))

        self.toggle_log_btn = ctk.CTkButton(
            log_header,
            text="Sembunyikan",
            width=92,
            height=26,
            corner_radius=6,
            fg_color=BG_CONTROL,
            bg_color=BG_CARD,
            hover_color=BG_CONTROL_HOVER,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(family=UI_FONT, size=11),
            cursor="hand2",
            command=self._toggle_log,
        )
        self.toggle_log_btn.grid(row=0, column=2)

        self._log_wrap = tk.Frame(self._log_frame, bd=0, highlightthickness=1)
        self._tk_theme(
            self._log_wrap,
            bg=BG_SUBTLE,
            highlightbackground=BORDER_SUBTLE,
            highlightcolor=BORDER_SUBTLE,
        )
        self._log_wrap.grid(row=1, column=0, padx=12, pady=(2, 12), sticky="nsew")
        self._log_wrap.grid_columnconfigure(0, weight=1)
        self._log_wrap.grid_rowconfigure(0, weight=1)

        self.log_box = tk.Text(
            self._log_wrap,
            height=6,
            wrap="word",
            bd=0,
            highlightthickness=0,
            padx=8,
            pady=6,
            font=(MONO_FONT, 9),
            state="disabled",
        )
        self._tk_theme(self.log_box, bg=BG_SUBTLE, fg=TEXT_PRIMARY, insertbackground=TEXT_PRIMARY)
        self.log_box.grid(row=0, column=0, sticky="nsew")

        log_sb = tk.Scrollbar(self._log_wrap, orient="vertical", command=self.log_box.yview)
        log_sb.grid(row=0, column=1, sticky="ns")
        self.log_box.configure(yscrollcommand=log_sb.set)

    def _build_right_column(self, parent: tk.Frame) -> None:
        # Card 3: Status, Progress, Distribution Bar, Result Cards
        prog_frame = self._card(parent)
        prog_frame.grid(row=0, column=0, pady=(4, 8), sticky="ew")
        prog_frame.grid_columnconfigure((0, 1, 2), weight=1, uniform="rescards")

        top_prog = self._tk_frame(prog_frame, BG_CARD)
        top_prog.grid(row=0, column=0, columnspan=3, padx=16, pady=(14, 4), sticky="ew")
        top_prog.grid_columnconfigure(0, weight=1)

        self.phase_label = self._tk_label(
            top_prog,
            text="Siap menyortir foto.",
            font=(UI_FONT, 10, "bold"),
            fg_pair=TEXT_PRIMARY,
            bg_pair=BG_CARD,
            anchor="w",
            justify="left",
            wraplength=420,
        )
        self.phase_label.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self.speed_label = self._tk_label(
            top_prog,
            text="",
            font=(MONO_FONT, 9),
            fg_pair=TEXT_SECONDARY,
            bg_pair=BG_CARD,
            anchor="e",
        )
        self.speed_label.grid(row=0, column=1, sticky="e")

        self.progress_bar = ctk.CTkProgressBar(
            prog_frame,
            height=8,
            corner_radius=4,
            fg_color=BG_CONTROL,
            bg_color=BG_CARD,
            progress_color=ACCENT_PRIMARY,
        )
        self.progress_bar.grid(row=1, column=0, columnspan=3, padx=16, pady=(4, 10), sticky="ew")
        self.progress_bar.set(0.0)

        self.bagus_label = self._make_counter_card(prog_frame, 0, "Bagus", "bagus")
        self.ragu_label = self._make_counter_card(prog_frame, 1, "Ragu", "ragu")
        self.kurang_label = self._make_counter_card(prog_frame, 2, "Kurang", "kurang")

        # Real category distribution bar
        dist_row = self._tk_frame(prog_frame, BG_CARD)
        dist_row.grid(row=3, column=0, columnspan=3, padx=16, pady=(6, 4), sticky="ew")
        dist_row.grid_columnconfigure(0, weight=1)

        self._dist_canvas = tk.Canvas(
            dist_row,
            height=6,
            bg=self._mode_color(BG_CARD),
            highlightthickness=0,
            borderwidth=0,
        )
        self._dist_canvas.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        self._dist_canvas.bind("<Configure>", lambda _e: self._redraw_distribution_bar())

        self._dist_label = self._tk_label(
            dist_row,
            text="",
            font=(UI_FONT, 8),
            fg_pair=TEXT_SECONDARY,
            bg_pair=BG_CARD,
            anchor="w",
        )
        self._dist_label.grid(row=1, column=0, sticky="w")

        open_row = self._tk_frame(prog_frame, BG_CARD)
        open_row.grid(row=4, column=0, columnspan=3, padx=12, pady=(2, 12), sticky="ew")
        open_row.grid_columnconfigure((0, 1, 2), weight=1, uniform="openbtns")

        self.open_bagus_btn = self._make_explorer_btn(open_row, 0, "Folder Bagus", "bagus")
        self.open_ragu_btn = self._make_explorer_btn(open_row, 1, "Folder Ragu", "ragu")
        self.open_kurang_btn = self._make_explorer_btn(open_row, 2, "Folder Kurang", "kurang")

        # Studio Preview Stage Card (fills all remaining vertical space on right side)
        self._stage_card = self._card(parent)
        self._stage_card.grid(row=1, column=0, pady=(4, 4), sticky="nsew")
        self._stage_card.grid_columnconfigure(0, weight=1)
        self._stage_card.grid_rowconfigure(1, weight=1)

        self._build_gallery_view(self._stage_card)
        self._build_live_scan_view(self._stage_card)
        self._gallery_view.grid(row=0, column=0, rowspan=2, sticky="nsew", padx=8, pady=8)

    def _build_gallery_view(self, parent: ctk.CTkFrame) -> None:
        self._gallery_view = self._tk_frame(parent, BG_CARD)
        self._gallery_view.grid_columnconfigure(0, weight=1)
        self._gallery_view.grid_rowconfigure(1, weight=1)

        g_header = self._tk_frame(self._gallery_view, BG_CARD)
        g_header.grid(row=0, column=0, padx=8, pady=(4, 8), sticky="ew")
        g_header.grid_columnconfigure(0, weight=1)

        self._section_title(g_header, "Pratinjau Cepat").grid(row=0, column=0, sticky="w")

        self._gallery_cat_var = ctk.StringVar(value="Bagus")
        self._gallery_seg = ctk.CTkSegmentedButton(
            g_header,
            values=["Bagus", "Ragu", "Kurang"],
            variable=self._gallery_cat_var,
            height=30,
            corner_radius=7,
            fg_color=BG_CONTROL,
            bg_color=BG_CARD,
            unselected_color=BG_CONTROL,
            unselected_hover_color=BG_CONTROL_HOVER,
            selected_color=SEG_SELECTED,
            selected_hover_color=SEG_SELECTED_HOVER,
            text_color=TEXT_PRIMARY,
            command=self._on_gallery_cat_change,
        )
        self._gallery_seg.grid(row=0, column=1, padx=(8, 8))

        self._gallery_open_btn = ctk.CTkButton(
            g_header,
            text="Buka Preview",
            width=104,
            height=30,
            corner_radius=7,
            fg_color=BG_CONTROL,
            bg_color=BG_CARD,
            hover_color=BG_CONTROL_HOVER,
            text_color=TEXT_PRIMARY,
            border_width=1,
            border_color=BORDER_SUBTLE,
            font=ctk.CTkFont(family=UI_FONT, size=11, weight="bold"),
            cursor="hand2",
            command=lambda: self._open_preview(self._gallery_category),
        )
        self._gallery_open_btn.grid(row=0, column=2)

        self._gallery_grid = self._tk_frame(self._gallery_view, BG_CARD)
        self._gallery_grid.grid(row=1, column=0, padx=4, pady=(0, 4), sticky="nsew")

    def _build_live_scan_view(self, parent: ctk.CTkFrame) -> None:
        self._scan_preview_frame = self._tk_frame(parent, BG_CARD)
        self._scan_preview_frame.grid_columnconfigure(0, weight=1)
        self._scan_preview_frame.grid_rowconfigure(1, weight=1)

        s_header = self._tk_frame(self._scan_preview_frame, BG_CARD)
        s_header.grid(row=0, column=0, padx=8, pady=(4, 8), sticky="ew")
        self._section_title(s_header, "Pemindaian Langsung").pack(side="left")

        center = self._tk_frame(self._scan_preview_frame, BG_CARD)
        center.grid(row=1, column=0, padx=8, pady=(4, 8), sticky="nsew")
        center.grid_columnconfigure(0, weight=1)

        thumb_box = tk.Frame(
            center,
            width=THUMB_MAX_W + 16,
            height=THUMB_MAX_H + 14,
            bg=DARKROOM_CANVAS,
            highlightthickness=1,
            bd=0,
        )
        self._tk_theme(thumb_box, highlightbackground=BORDER_SUBTLE, highlightcolor=BORDER_SUBTLE)
        thumb_box.grid(row=0, column=0, pady=(10, 10))
        thumb_box.grid_propagate(False)

        self._scan_thumb_label = tk.Label(
            thumb_box,
            text="Memuat...",
            bg=DARKROOM_CANVAS,
            font=(UI_FONT, 9),
            bd=0,
        )
        self._tk_theme(self._scan_thumb_label, fg=TEXT_MUTED)
        self._scan_thumb_label.place(relx=0.5, rely=0.5, anchor="center")

        self._scan_status_label = self._tk_label(
            center,
            text="Sedang dipindai",
            font=(UI_FONT, 9),
            fg_pair=TEXT_SECONDARY,
            bg_pair=BG_CARD,
        )
        self._scan_status_label.grid(row=1, column=0)

        self._scan_name_label = self._tk_label(
            center,
            text="",
            font=(MONO_FONT, 10, "bold"),
            fg_pair=TEXT_PRIMARY,
            bg_pair=BG_CARD,
        )
        self._scan_name_label.grid(row=2, column=0, pady=(2, 6))

        self._scan_cat_badge = ctk.CTkLabel(
            center,
            text="",
            bg_color=BG_CARD,
            font=ctk.CTkFont(family=UI_FONT, size=11, weight="bold"),
            corner_radius=6,
            padx=10,
            pady=3,
        )

    def _make_counter_card(
        self,
        parent: ctk.CTkFrame,
        col: int,
        title: str,
        category: Category,
    ) -> tk.Label:
        th = CATEGORY_CARD_THEME[category]
        card = tk.Frame(
            parent,
            bd=0,
            highlightthickness=1,
            cursor="hand2",
            takefocus=1,
        )
        card.grid(
            row=2,
            column=col,
            padx=(16 if col == 0 else 5, 16 if col == 2 else 5),
            pady=(4, 2),
            sticky="ew",
        )

        lbl_title = tk.Label(card, text=title, font=(UI_FONT, 9, "bold"), bd=0, cursor="hand2")
        lbl_title.pack(pady=(10, 0))

        val = tk.Label(card, text="0", font=(UI_FONT, 20, "bold"), bd=0, cursor="hand2")
        val.pack(pady=(0, 1))

        hint = tk.Label(card, text="Belum ada hasil", font=(UI_FONT, 8), bd=0, cursor="hand2")
        hint.pack(pady=(0, 10))

        info = {
            "card": card,
            "title": lbl_title,
            "val": val,
            "hint": hint,
            "active": False,
            "theme": th,
        }
        self._result_cards[category] = info

        def _is_active() -> bool:
            return bool(info["active"])

        def _paint(bg_pair: tuple[str, str]) -> None:
            bg = self._mode_color(bg_pair)
            card.configure(bg=bg)
            lbl_title.configure(bg=bg)
            val.configure(bg=bg)
            hint.configure(bg=bg)

        def _on_enter(_e: object) -> None:
            if not self._is_running and _is_active():
                _paint(th["hover"])

        def _on_leave(_e: object) -> None:
            _paint(th["bg"] if _is_active() else BG_SUBTLE)

        def _on_focus_in(_e: object) -> None:
            ring = self._mode_color(FOCUS_RING)
            card.configure(highlightbackground=ring, highlightcolor=ring, highlightthickness=2)

        def _on_focus_out(_e: object) -> None:
            border = self._mode_color(th["border"] if _is_active() else BORDER_SUBTLE)
            card.configure(highlightbackground=border, highlightcolor=border, highlightthickness=1)

        card.bind("<FocusIn>", _on_focus_in)
        card.bind("<FocusOut>", _on_focus_out)
        card.bind("<Return>", lambda _e, c=category: self._open_preview(c))
        card.bind("<space>", lambda _e, c=category: self._open_preview(c))

        for w in (card, lbl_title, val, hint):
            w.bind("<Button-1>", lambda _e, c=category: self._open_preview(c))
            w.bind("<Enter>", _on_enter)
            w.bind("<Leave>", _on_leave)
        return val

    def _apply_result_card_colors(self) -> None:
        for cat, info in self._result_cards.items():
            th = info["theme"]  # type: ignore[assignment]
            card: tk.Frame = info["card"]  # type: ignore[assignment]
            lbl_title: tk.Label = info["title"]  # type: ignore[assignment]
            val: tk.Label = info["val"]  # type: ignore[assignment]
            hint: tk.Label = info["hint"]  # type: ignore[assignment]
            count = self._last_counts.get(cat, 0)
            active = bool(info["active"])
            if active:
                bg = self._mode_color(th["bg"])
                border = self._mode_color(th["border"])
                card.configure(bg=bg, highlightbackground=border, highlightcolor=border)
                lbl_title.configure(fg=self._mode_color(th["label"]), bg=bg)
                val.configure(fg=self._mode_color(TEXT_PRIMARY), bg=bg)
                hint.configure(
                    text="Buka preview" if count > 0 else "Kosong",
                    fg=self._mode_color(th["sub"]),
                    bg=bg,
                )
            else:
                bg = self._mode_color(BG_SUBTLE)
                border = self._mode_color(BORDER_SUBTLE)
                card.configure(bg=bg, highlightbackground=border, highlightcolor=border)
                lbl_title.configure(fg=self._mode_color(TEXT_SECONDARY), bg=bg)
                val.configure(fg=self._mode_color(TEXT_PRIMARY), bg=bg)
                hint.configure(text="Belum ada hasil", fg=self._mode_color(TEXT_MUTED), bg=bg)

    def _update_result_card_styles(self, counts: dict[str, int], has_output: bool) -> None:
        for info in self._result_cards.values():
            info["active"] = has_output
        self._apply_result_card_colors()

    def _redraw_distribution_bar(self) -> None:
        canvas = self._dist_canvas
        canvas.configure(bg=self._mode_color(BG_CARD))
        canvas.delete("all")
        w = max(1, canvas.winfo_width())
        h = max(4, canvas.winfo_height())
        track_color = self._mode_color(BG_CONTROL)
        canvas.create_rectangle(0, 0, w, h, fill=track_color, outline="")

        shares = compute_category_shares(self._last_counts)
        total = sum(max(0, self._last_counts.get(k, 0)) for k in ("bagus", "ragu", "kurang"))
        if total <= 0:
            self._dist_label.configure(text="")
            return

        x = 0.0
        gap = 2.0
        segments = (
            ("bagus", self._mode_color(CATEGORY_CARD_THEME["bagus"]["border"])),
            ("ragu", self._mode_color(CATEGORY_CARD_THEME["ragu"]["border"])),
            ("kurang", self._mode_color(CATEGORY_CARD_THEME["kurang"]["border"])),
        )
        nonzero = [(k, col) for k, col in segments if shares[k] > 0]  # type: ignore[index]
        usable_w = max(1.0, w - gap * max(0, len(nonzero) - 1))
        for idx, (cat, col) in enumerate(nonzero):
            seg_w = usable_w * shares[cat]  # type: ignore[index]
            x1 = w if idx == len(nonzero) - 1 else (x + seg_w)
            canvas.create_rectangle(int(round(x)), 0, int(round(x1)), h, fill=col, outline="")
            x = x1 + gap

        self._dist_label.configure(
            text=(
                f"Bagus {int(round(shares['bagus'] * 100))}%  ·  "
                f"Ragu {int(round(shares['ragu'] * 100))}%  ·  "
                f"Kurang {int(round(shares['kurang'] * 100))}%"
            )
        )

    def _make_explorer_btn(self, parent: tk.Frame, col: int, text: str, category: Category) -> ctk.CTkButton:
        btn = ctk.CTkButton(
            parent,
            text=text,
            height=30,
            corner_radius=7,
            fg_color=BG_CONTROL,
            bg_color=BG_CARD,
            hover_color=BG_CONTROL_HOVER,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(family=UI_FONT, size=11),
            cursor="hand2",
            state="disabled",
            command=lambda c=category: self._open_folder(c),
        )
        btn.grid(row=0, column=col, padx=4, pady=2, sticky="ew")
        return btn

    def _on_window_configure(self, event: object) -> None:
        if getattr(event, "widget", None) is not self or self._closed:
            return
        width = int(getattr(event, "width", self.winfo_width()))
        if width <= 0 or width == self._last_layout_width:
            return
        self._last_layout_width = width
        if self._resize_after_id is not None:
            try:
                self.after_cancel(self._resize_after_id)
            except Exception:
                pass
        self._resize_after_id = self.after(150, lambda w=width: self._apply_responsive_layout(w))

    def _apply_responsive_layout(self, width: int) -> None:
        self._resize_after_id = None
        if self._closed:
            return
        self._last_layout_width = width
        wide = is_wide_layout(width)
        if wide != self._is_wide:
            self._is_wide = wide
            if wide:
                self._body.grid_columnconfigure(0, weight=0, minsize=LEFT_RAIL_WIDTH, uniform="")
                self._body.grid_columnconfigure(1, weight=1, minsize=440, uniform="")
                self._body.grid_rowconfigure(0, weight=1)
                self._body.grid_rowconfigure(1, weight=0)
                self._left_col.grid(row=0, column=0, padx=(18, 9), pady=(10, 14), sticky="nsew")
                self._right_col.grid(row=0, column=1, padx=(9, 18), pady=(10, 14), sticky="nsew")
            else:
                self._body.grid_columnconfigure(0, weight=1, minsize=0, uniform="")
                self._body.grid_columnconfigure(1, weight=0, minsize=0, uniform="")
                self._body.grid_rowconfigure(0, weight=0)
                self._body.grid_rowconfigure(1, weight=0)
                self._left_col.grid(row=0, column=0, padx=14, pady=(8, 4), sticky="ew")
                self._right_col.grid(row=1, column=0, padx=14, pady=(4, 12), sticky="ew")

        left_w = (LEFT_RAIL_WIDTH - 40) if wide else max(280, width - 80)
        cols = criteria_column_count(left_w)
        if cols != self._criteria_cols:
            self._criteria_cols = cols
            for c in range(3):
                self._chk_container.grid_columnconfigure(c, weight=1 if c < cols else 0)
            for idx, widget in enumerate(self._criteria_widgets):
                r, c = divmod(idx, cols)
                widget.grid(row=r, column=c, padx=(0, 10), pady=4, sticky="w")

        stage_w = (width - LEFT_RAIL_WIDTH - 56) if wide else max(300, width - 56)
        new_cols, new_max = gallery_grid_dims(stage_w)
        if (new_cols, new_max) != (self._gallery_cols, self._gallery_max_items):
            self._gallery_cols = new_cols
            self._gallery_max_items = new_max
            if not self._is_running and not self._has_scan_preview and self._gallery_tile_frames:
                self._relayout_gallery_tiles()

        sens_wrap = max(220, left_w - 20)
        if abs(sens_wrap - self._last_sens_wrap) >= 24:
            self._last_sens_wrap = sens_wrap
            self.sens_desc.configure(wraplength=sens_wrap)
        phase_wrap = max(200, stage_w - 140)
        if abs(phase_wrap - self._last_phase_wrap) >= 24:
            self._last_phase_wrap = phase_wrap
            self.phase_label.configure(wraplength=phase_wrap)

    def _on_theme_change(self, val: str) -> None:
        if val not in ("Dark", "Light"):
            return
        self._appearance_mode = val
        ctk.set_appearance_mode(val)
        self._apply_tk_theme()
        self._persist_folder_state()

    def _on_sens_change(self, val: str) -> None:
        self.sens_desc.configure(text=_PRESET_DESC.get(val, ""))

    def _on_output_seg_change(self, val: str) -> None:
        self.output_mode_var.set("custom" if val == _OUTPUT_CUSTOM_LABEL else "same")
        self._toggle_output_mode()

    def _on_gallery_cat_change(self, val: str) -> None:
        cat = _LABEL_TO_CAT.get(val)
        if cat is None:
            return
        self._gallery_category = cat
        self._refresh_gallery()

    def _reset_gallery_grid_weights(self) -> None:
        for c in range(4):
            self._gallery_grid.grid_columnconfigure(c, weight=0, uniform="")
        for r in range(4):
            self._gallery_grid.grid_rowconfigure(r, weight=0, uniform="")

    def _relayout_gallery_tiles(self) -> None:
        """Reposition existing gallery tile widgets without rescanning disk or clearing images."""
        total_tiles = len(self._gallery_tile_frames)
        if total_tiles == 0:
            return
        cols = self._gallery_cols
        visible_count = min(total_tiles, self._gallery_max_items)
        rows = (visible_count + cols - 1) // cols

        self._reset_gallery_grid_weights()
        for c in range(cols):
            self._gallery_grid.grid_columnconfigure(c, weight=1, uniform="galcol")
        for r in range(rows):
            self._gallery_grid.grid_rowconfigure(r, weight=1, uniform="galrow")

        for idx, tile in enumerate(self._gallery_tile_frames):
            if idx < visible_count:
                r, c = divmod(idx, cols)
                tile.grid(row=r, column=c, padx=5, pady=5, sticky="nsew")
            else:
                tile.grid_forget()

        missing: list[tuple[int, Path]] = []
        for idx in range(visible_count):
            if idx in self._gallery_loaded_indices:
                continue
            path = self._gallery_units[idx].analysis_path
            cached = self._gallery_thumb_cache.get(path)
            if cached is not None:
                self._gallery_thumb_cache.move_to_end(path)
                lbl = self._gallery_tiles.get(idx)
                if lbl is not None and lbl.winfo_exists():
                    lbl.configure(image=cached, text="")
                    self._gallery_loaded_indices.add(idx)
            else:
                missing.append((idx, path))

        if missing:
            self._enqueue_gallery_loads(missing, self._gallery_session)

    def _enqueue_gallery_loads(self, jobs: list[tuple[int, Path]], session: int) -> None:
        def _batch_job() -> None:
            for idx, path in jobs:
                if self._closed or session != self._gallery_session:
                    return
                try:
                    loaded = load_preview(path, max_edge=260)
                    rgb = cv2.cvtColor(loaded.bgr, cv2.COLOR_BGR2RGB)
                    pil_img = Image.fromarray(rgb)
                except Exception:
                    pil_img = None
                if not self._closed and session == self._gallery_session:
                    self._queue.put(("gallery_thumb", (session, idx, path, pil_img)))

        self._thumb_pool.submit(_batch_job)

    def _refresh_gallery(self) -> None:
        self._gallery_session += 1
        for w in self._gallery_grid.winfo_children():
            w.destroy()
        self._gallery_tiles.clear()
        self._gallery_tile_frames.clear()
        self._gallery_tile_refs.clear()
        self._gallery_empty_refs.clear()
        self._gallery_units = []
        self._gallery_loaded_indices.clear()
        self._reset_gallery_grid_weights()

        def _show_empty_state(headline: str, detail: str) -> None:
            self._gallery_grid.grid_columnconfigure(0, weight=1)
            self._gallery_grid.grid_rowconfigure(0, weight=1)
            empty = tk.Frame(self._gallery_grid, bd=0, highlightthickness=1)
            empty.configure(
                bg=self._mode_color(BG_SUBTLE),
                highlightbackground=self._mode_color(BORDER_SUBTLE),
                highlightcolor=self._mode_color(BORDER_SUBTLE),
            )
            empty.grid(row=0, column=0, sticky="nsew", padx=2, pady=2)
            lbl1 = tk.Label(
                empty,
                text=headline,
                font=(UI_FONT, 10, "bold"),
                fg=self._mode_color(TEXT_PRIMARY),
                bg=self._mode_color(BG_SUBTLE),
            )
            lbl1.pack(expand=True, pady=(36, 2))
            lbl2 = tk.Label(
                empty,
                text=detail,
                font=(UI_FONT, 9),
                fg=self._mode_color(TEXT_SECONDARY),
                bg=self._mode_color(BG_SUBTLE),
            )
            lbl2.pack(expand=True, pady=(0, 36))
            self._gallery_empty_refs.extend([
                (empty, {"bg": BG_SUBTLE, "highlightbackground": BORDER_SUBTLE, "highlightcolor": BORDER_SUBTLE}),
                (lbl1, {"fg": TEXT_PRIMARY, "bg": BG_SUBTLE}),
                (lbl2, {"fg": TEXT_SECONDARY, "bg": BG_SUBTLE}),
            ])

        if self._active_output_dir is None:
            self._gallery_open_btn.configure(state="disabled")
            _show_empty_state(
                "Belum ada foto untuk ditampilkan.",
                "Pilih folder foto di sebelah kiri lalu klik Mulai Sortir.",
            )
            return

        units = list_category_units(self._active_output_dir, self._gallery_category)
        self._gallery_open_btn.configure(state="normal" if units else "disabled")
        if not units:
            _show_empty_state(
                f"Folder {_CAT_LABEL[self._gallery_category]} kosong.",
                "Pilih kategori lain di atas untuk melihat hasil sortir.",
            )
            return

        shown = units[:6]
        self._gallery_units = shown
        cat = self._gallery_category
        tile_bg = self._mode_color(BG_SUBTLE)
        tile_border = self._mode_color(BORDER_SUBTLE)
        tile_fg = self._mode_color(TEXT_SECONDARY)
        muted_fg = self._mode_color(TEXT_MUTED)

        for idx, unit in enumerate(shown):
            tile = tk.Frame(
                self._gallery_grid,
                bg=tile_bg,
                highlightbackground=tile_border,
                highlightcolor=tile_border,
                highlightthickness=1,
                bd=0,
                cursor="hand2",
                takefocus=1,
            )
            tile.grid_columnconfigure(0, weight=1)
            tile.grid_rowconfigure(0, weight=1)

            matte = tk.Frame(tile, bg=DARKROOM_CANVAS, bd=0, highlightthickness=0)
            matte.grid(row=0, column=0, padx=6, pady=(6, 4), sticky="nsew")
            matte.grid_propagate(False)

            img_lbl = tk.Label(
                matte,
                text="...",
                bg=DARKROOM_CANVAS,
                fg=muted_fg,
                font=(UI_FONT, 8),
                bd=0,
                cursor="hand2",
            )
            img_lbl.place(relx=0.5, rely=0.5, anchor="center")
            self._gallery_tiles[idx] = img_lbl
            self._gallery_tile_frames.append(tile)

            name_lbl = tk.Label(
                tile,
                text=truncate_filename(unit.primary_path.name, 20),
                font=(MONO_FONT, 8),
                fg=tile_fg,
                bg=tile_bg,
                bd=0,
                cursor="hand2",
            )
            name_lbl.grid(row=1, column=0, padx=6, pady=(0, 6), sticky="ew")
            self._gallery_tile_refs.append((tile, img_lbl, name_lbl))

            def _enter(_e: object, t: tk.Frame = tile) -> None:
                c_strong = self._mode_color(BORDER_STRONG)
                t.configure(highlightbackground=c_strong, highlightcolor=c_strong)

            def _leave(_e: object, t: tk.Frame = tile) -> None:
                c_sub = self._mode_color(BORDER_SUBTLE)
                t.configure(highlightbackground=c_sub, highlightcolor=c_sub)

            def _focus_in(_e: object, t: tk.Frame = tile) -> None:
                ring = self._mode_color(FOCUS_RING)
                t.configure(highlightbackground=ring, highlightcolor=ring, highlightthickness=2)

            def _focus_out(_e: object, t: tk.Frame = tile) -> None:
                c_sub = self._mode_color(BORDER_SUBTLE)
                t.configure(highlightbackground=c_sub, highlightcolor=c_sub, highlightthickness=1)

            tile.bind("<FocusIn>", _focus_in)
            tile.bind("<FocusOut>", _focus_out)
            tile.bind("<Return>", lambda _e, c_val=cat, i=idx: self._open_preview(c_val, initial_index=i))
            tile.bind("<space>", lambda _e, c_val=cat, i=idx: self._open_preview(c_val, initial_index=i))
            for w in (tile, matte, img_lbl, name_lbl):
                w.bind("<Button-1>", lambda _e, c_val=cat, i=idx: self._open_preview(c_val, initial_index=i))
                w.bind("<Enter>", _enter)
                w.bind("<Leave>", _leave)

        self._relayout_gallery_tiles()

    def _apply_gallery_thumb(self, session: int, idx: int, path: Path, pil_img: Image.Image | None) -> None:
        if self._closed or session != self._gallery_session:
            return
        lbl = self._gallery_tiles.get(idx)
        if lbl is None or not lbl.winfo_exists():
            return
        if pil_img is None:
            lbl.configure(image="", text="Gagal muat")
            return
        w, h = fit_thumbnail_size(pil_img.width, pil_img.height, GALLERY_THUMB_MAX_W, GALLERY_THUMB_MAX_H)
        resized = pil_img.resize((w, h), Image.Resampling.LANCZOS)
        photo = ImageTk.PhotoImage(resized)
        self._gallery_thumb_cache[path] = photo
        self._gallery_thumb_cache.move_to_end(path)
        while len(self._gallery_thumb_cache) > self._gallery_max_cache:
            self._gallery_thumb_cache.popitem(last=False)
        self._gallery_loaded_indices.add(idx)
        lbl.configure(image=photo, text="")

    def _toggle_log(self) -> None:
        self._log_visible = not self._log_visible
        if self._log_visible:
            self._log_wrap.grid(row=1, column=0, padx=12, pady=(2, 12), sticky="nsew")
            self.toggle_log_btn.configure(text="Sembunyikan")
        else:
            self._log_wrap.grid_forget()
            self.toggle_log_btn.configure(text="Tampilkan")

    def _clear_log(self) -> None:
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

    def _log(self, text: str) -> None:
        self.log_box.configure(state="normal")
        self.log_box.insert("end", text + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _bind_folder_watchers(self) -> None:
        self.source_var.trace_add("write", lambda *_a: self._schedule_folder_detect())
        self.output_var.trace_add("write", lambda *_a: self._schedule_folder_detect())

    def _schedule_folder_detect(self) -> None:
        if self._detect_after_id is not None:
            self.after_cancel(self._detect_after_id)
        self._detect_after_id = self.after(160, self._sync_existing_output_counts)

    def _restore_last_folder(self, state: dict[str, str] | None = None) -> None:
        data = state if state is not None else load_ui_state(self._ui_state_file)
        src = data.get("source_dir", "").strip()
        out = data.get("output_dir", "").strip()
        mode = data.get("output_mode", "same")
        if mode == "custom":
            self.output_mode_var.set("custom")
            self._output_seg_var.set(_OUTPUT_CUSTOM_LABEL)
        else:
            self.output_mode_var.set("same")
            self._output_seg_var.set(_OUTPUT_SAME_LABEL)
        if src and Path(src).is_dir():
            self.source_var.set(src)
        if out and Path(out).is_dir():
            self.output_var.set(out)
        self._toggle_output_mode()
        self._sync_existing_output_counts()

    def _persist_folder_state(self) -> None:
        save_ui_state(
            source_dir=self.source_var.get().strip(),
            output_dir=self.output_var.get().strip(),
            output_mode=self.output_mode_var.get(),
            state_file=self._ui_state_file,
            appearance_mode=self._appearance_mode,
        )

    def _toggle_output_mode(self) -> None:
        custom = self.output_mode_var.get() == "custom"
        state = "normal" if custom else "disabled"
        self.output_entry.configure(state=state)
        self.browse_out_btn.configure(state=state)
        self._persist_folder_state()
        self._sync_existing_output_counts()

    def _pick_source(self) -> None:
        initial = self.source_var.get().strip()
        chosen = filedialog.askdirectory(
            title="Pilih Folder Sumber Foto",
            initialdir=initial if initial and Path(initial).is_dir() else None,
        )
        if chosen:
            picked = Path(chosen)
            detected = detect_sorted_root(picked)
            if detected is not None and detected != picked:
                chosen = str(detected)
            self._hide_scan_preview()
            self.source_var.set(chosen)
            self._persist_folder_state()
            self._sync_existing_output_counts()

    def _pick_output(self) -> None:
        initial = self.output_var.get().strip()
        chosen = filedialog.askdirectory(
            title="Pilih Folder Tujuan Output",
            initialdir=initial if initial and Path(initial).is_dir() else None,
        )
        if chosen:
            picked = Path(chosen)
            detected = detect_sorted_root(picked)
            if detected is not None and detected != picked:
                chosen = str(detected)
            self._hide_scan_preview()
            self.output_var.set(chosen)
            self._persist_folder_state()
            self._sync_existing_output_counts()

    def _resolve_current_output_dir(self) -> Path | None:
        if self.output_mode_var.get() == "custom":
            txt = self.output_var.get().strip()
            return Path(txt) if txt else None
        txt = self.source_var.get().strip()
        return Path(txt) if txt else self._active_output_dir

    def _sync_existing_output_counts(self, update_status: bool = True) -> None:
        if self._is_running:
            return
        self._detect_after_id = None
        out = self._resolve_current_output_dir()
        detected = detect_sorted_root(out) if out is not None else None
        if detected is not None:
            self._active_output_dir = detected
            counts = count_category_units(detected)
            self._apply_counts(counts, has_output=True)
            self._refresh_open_buttons()
            total = sum(counts.values())
            if update_status:
                self.phase_label.configure(
                    text=f"Hasil sortir terdeteksi ({total:,} foto). Klik kartu untuk koreksi manual."
                )
                self.speed_label.configure(text="")
            if self._last_detected_dir != detected:
                self._last_detected_dir = detected
                self._log(
                    f"Folder hasil terdeteksi: {detected} "
                    f"(Bagus: {counts['bagus']}, Ragu: {counts['ragu']}, Kurang: {counts['kurang']})"
                )
                self._refresh_gallery()
            elif not self._gallery_units and total > 0:
                self._refresh_gallery()
            self._persist_folder_state()
        else:
            changed = self._active_output_dir is not None or self._last_detected_dir is not None
            self._active_output_dir = None
            self._last_detected_dir = None
            self._apply_counts({"bagus": 0, "ragu": 0, "kurang": 0}, has_output=False)
            self._refresh_open_buttons()
            if changed or not self._gallery_grid.winfo_children():
                self._refresh_gallery()
            if update_status:
                self.phase_label.configure(text="Siap menyortir foto.")
                self.speed_label.configure(text="")

    def _apply_counts(self, counts: dict[str, int], has_output: bool | None = None) -> None:
        self._last_counts = {
            "bagus": counts.get("bagus", 0),
            "ragu": counts.get("ragu", 0),
            "kurang": counts.get("kurang", 0),
        }
        self.bagus_label.configure(text=f"{self._last_counts['bagus']:,}")
        self.ragu_label.configure(text=f"{self._last_counts['ragu']:,}")
        self.kurang_label.configure(text=f"{self._last_counts['kurang']:,}")
        active = self._active_output_dir is not None if has_output is None else has_output
        self._update_result_card_styles(self._last_counts, has_output=active)
        self._redraw_distribution_bar()

    def _show_scan_preview(self) -> None:
        if not self._has_scan_preview:
            self._has_scan_preview = True
            self._gallery_session += 1
            self._gallery_view.grid_forget()
            self._scan_preview_frame.grid(row=0, column=0, rowspan=2, sticky="nsew", padx=8, pady=8)

    def _hide_scan_preview(self) -> None:
        self._has_scan_preview = False
        self._last_preview_source = None
        self._pending_thumb = None
        self._thumb_session += 1
        self._scan_ctk_image = None
        self._scan_thumb_label.configure(image="", text="Memuat...")
        self._scan_cat_badge.grid_forget()
        self._scan_preview_frame.grid_forget()
        self._gallery_view.grid(row=0, column=0, rowspan=2, sticky="nsew", padx=8, pady=8)

    def _update_scan_preview_meta(self, status_text: str, name: str | None, category: str | None = None) -> None:
        self._show_scan_preview()
        self._scan_status_label.configure(text=status_text)
        if name:
            self._scan_name_label.configure(text=truncate_filename(name, 38))
        if category and category in PREVIEW_CAT_BTN:
            style = PREVIEW_CAT_BTN[category]  # type: ignore[index]
            self._scan_cat_badge.configure(
                text=_CAT_LABEL[category],  # type: ignore[index]
                fg_color=style["badge_bg"],
                text_color=style["badge_text"],
            )
            self._scan_cat_badge.grid(row=3, column=0, pady=(2, 0))
        else:
            self._scan_cat_badge.grid_forget()

    def _set_scan_pil_image(self, pil_img: Image.Image, name: str | None) -> None:
        w, h = fit_thumbnail_size(pil_img.width, pil_img.height, THUMB_MAX_W, THUMB_MAX_H)
        resized = pil_img.resize((w, h), Image.Resampling.BILINEAR)
        self._scan_ctk_image = ImageTk.PhotoImage(resized)
        self._scan_thumb_label.configure(image=self._scan_ctk_image, text="")
        if name:
            self._scan_name_label.configure(text=truncate_filename(name, 38))

    def _apply_inline_thumb_jpeg(
        self,
        thumb_jpeg: bytes,
        path: Path | None,
        name: str | None,
        category: str | None,
        status_text: str,
        immediate: bool = False,
    ) -> None:
        self._update_scan_preview_meta(status_text, name, category)
        now = time.perf_counter()
        if not immediate and (now - self._last_thumb_dispatch) < _THUMB_MIN_INTERVAL_SEC:
            return
        try:
            with Image.open(BytesIO(thumb_jpeg)) as im:
                pil_img = im.convert("RGB")
        except Exception:
            return
        self._last_thumb_dispatch = now
        self._last_preview_source = path
        self._pending_thumb = None
        self._set_scan_pil_image(pil_img, name)

    def _request_scan_thumbnail(
        self,
        path: Path | None,
        name: str | None,
        category: str | None,
        status_text: str,
        immediate: bool = False,
    ) -> None:
        self._update_scan_preview_meta(status_text, name, category)
        if path is None:
            if self._scan_ctk_image is None:
                self._scan_thumb_label.configure(image="", text="Tanpa preview")
            return
        if path == self._last_preview_source and not immediate:
            return
        self._pending_thumb = (path, name or path.name)
        if self._thumb_in_flight:
            return
        now = time.perf_counter()
        wait_sec = 0.0 if immediate else (_THUMB_MIN_INTERVAL_SEC - (now - self._last_thumb_dispatch))
        if wait_sec <= 0:
            self._flush_pending_thumbnail()
        elif self._thumb_flush_after_id is None:
            self._thumb_flush_after_id = self.after(max(16, int(wait_sec * 1000)), self._flush_pending_thumbnail)

    def _flush_pending_thumbnail(self) -> None:
        self._thumb_flush_after_id = None
        if self._closed or self._thumb_in_flight or self._pending_thumb is None:
            return
        path, name = self._pending_thumb
        self._pending_thumb = None
        self._thumb_in_flight = True
        self._last_thumb_dispatch = time.perf_counter()
        self._last_preview_source = path
        session = self._thumb_session

        def _load_job() -> None:
            try:
                loaded = load_preview(path, max_edge=320)
                rgb = cv2.cvtColor(loaded.bgr, cv2.COLOR_BGR2RGB)
                pil_img = Image.fromarray(rgb)
                self._queue.put(("scan_thumb", (session, pil_img, name)))
            except Exception:
                self._queue.put(("scan_thumb", (session, None, name)))

        self._thumb_pool.submit(_load_job)

    def _apply_scan_thumb(self, session: int, pil_img: Image.Image | None, name: str) -> None:
        self._thumb_in_flight = False
        if not self._closed and session == self._thumb_session and self._has_scan_preview:
            if pil_img is not None:
                self._set_scan_pil_image(pil_img, name)
            elif self._scan_ctk_image is None:
                self._scan_thumb_label.configure(image="", text="Preview tidak tersedia")

        if not self._closed and self._pending_thumb is not None:
            wait_sec = _THUMB_MIN_INTERVAL_SEC - (time.perf_counter() - self._last_thumb_dispatch)
            if wait_sec <= 0:
                self._flush_pending_thumbnail()
            elif self._thumb_flush_after_id is None:
                self._thumb_flush_after_id = self.after(max(16, int(wait_sec * 1000)), self._flush_pending_thumbnail)

    def _open_preview(self, category: Category, initial_index: int = 0) -> None:
        if self._is_running:
            return
        out = self._resolve_current_output_dir()
        detected = detect_sorted_root(out) if out is not None else None
        if detected is None:
            if out is None or not out.is_dir():
                messagebox.showinfo("Folder Belum Dipilih", "Pilih folder foto terlebih dahulu atau jalankan sortir.")
            else:
                messagebox.showinfo("Belum Ada Hasil Sortir", f"Folder bagus / ragu / kurang belum ada di:\n{out}")
            return
        self._active_output_dir = detected
        if self._preview_win is not None and self._preview_win.winfo_exists():
            if self._preview_win.output_dir == detected:
                self._preview_win.switch_category(category, keep_index=initial_index)
                self._preview_win.lift()
                self._preview_win.focus_force()
                return
            self._preview_win._on_close()
        self._preview_win = PreviewWindow(
            self,
            output_dir=detected,
            initial_category=category,
            initial_index=initial_index,
            on_counts_changed=self._on_preview_counts_changed,
        )

    def _on_preview_counts_changed(self, counts: dict[str, int]) -> None:
        self._apply_counts(counts, has_output=True)
        if not self._is_running and not self._has_scan_preview:
            self._refresh_gallery()

    def _set_running(self, running: bool) -> None:
        self._is_running = running
        if running and self._preview_win is not None and self._preview_win.winfo_exists():
            self._preview_win._on_close()
        state_idle = "disabled" if running else "normal"
        for widget in (
            self.start_btn,
            self.source_entry,
            self.browse_src_btn,
            self.subfolder_chk,
            self.out_mode_seg,
            self.chk_dup,
            self.chk_face,
            self.chk_req_face,
            self.chk_eyes,
            self.chk_blur,
            self.chk_shaky,
            self.sens_seg,
        ):
            widget.configure(state=state_idle)
        if running:
            self.output_entry.configure(state="disabled")
            self.browse_out_btn.configure(state="disabled")
            self.open_bagus_btn.configure(state="disabled")
            self.open_ragu_btn.configure(state="disabled")
            self.open_kurang_btn.configure(state="disabled")
            self.undo_btn.configure(state="disabled")
        else:
            custom = self.output_mode_var.get() == "custom"
            st = "normal" if custom else "disabled"
            self.output_entry.configure(state=st)
            self.browse_out_btn.configure(state=st)
            self._sync_existing_output_counts(update_status=False)
            self._refresh_undo_button()
            self._refresh_open_buttons()
        self.start_btn.configure(fg_color=BG_CONTROL if running else ACCENT_PRIMARY)
        self.cancel_btn.configure(state="normal" if running else "disabled")

    def _refresh_undo_button(self) -> None:
        has_manifest = load_last_session() is not None
        self.undo_btn.configure(state="normal" if has_manifest else "disabled")

    def _refresh_open_buttons(self) -> None:
        out = self._active_output_dir
        for btn, name in (
            (self.open_bagus_btn, "bagus"),
            (self.open_ragu_btn, "ragu"),
            (self.open_kurang_btn, "kurang"),
        ):
            exists = out is not None and (out / name).is_dir()
            btn.configure(state="normal" if exists else "disabled")

    def _open_folder(self, name: str) -> None:
        if self._active_output_dir is None:
            return
        target = self._active_output_dir / name
        if target.is_dir():
            open_in_file_manager(target)
        else:
            messagebox.showinfo("Folder Kosong", f"Folder belum tersedia: {target}")

    def _start_sort(self) -> None:
        src_text = self.source_var.get().strip()
        if not src_text:
            messagebox.showwarning("Folder Sumber Kosong", "Pilih folder sumber foto terlebih dahulu.")
            return
        src_dir = Path(src_text)
        if not src_dir.is_dir():
            messagebox.showerror("Folder Tidak Ditemukan", f"Folder sumber tidak ditemukan:\n{src_dir}")
            return

        if self.output_mode_var.get() == "custom":
            out_text = self.output_var.get().strip()
            if not out_text:
                messagebox.showwarning("Folder Tujuan Kosong", "Pilih folder tujuan output terlebih dahulu.")
                return
            out_dir = Path(out_text)
            if not out_dir.exists() and not out_dir.parent.is_dir():
                messagebox.showerror(
                    "Folder Tujuan Tidak Valid",
                    f"Drive atau folder induk tujuan tidak ditemukan:\n{out_dir}",
                )
                return
        else:
            out_dir = src_dir

        sens_val: Sensitivity = self.sens_var.get()  # type: ignore[assignment]
        config = SortConfig(
            source_dir=src_dir,
            output_dir=out_dir,
            include_subfolders=self.subfolder_var.get(),
            check_duplicate=self.chk_dup_var.get(),
            check_face=self.chk_face_var.get(),
            require_face=self.chk_req_face_var.get(),
            check_closed_eyes=self.chk_eyes_var.get(),
            check_blur=self.chk_blur_var.get(),
            check_shaky=self.chk_shaky_var.get(),
            sensitivity=sens_val,
        )

        self._active_output_dir = out_dir
        self._cancel_event.clear()
        self._current_phase = ""
        self._phase_started_at = time.perf_counter()
        self._last_preview_source = None
        self._pending_thumb = None
        self._thumb_session += 1
        self._gallery_session += 1
        self._gallery_thumb_cache.clear()
        self.progress_bar.set(0.0)
        self._apply_counts({"bagus": 0, "ragu": 0, "kurang": 0}, has_output=False)
        self.speed_label.configure(text="")
        self._scan_ctk_image = None
        self._scan_thumb_label.configure(image="", text="Memindai...")
        self._update_scan_preview_meta("Menyiapkan pemindaian...", str(src_dir.name), None)
        self._set_running(True)
        self._log(f"=== Mulai sortir: {src_dir} -> {out_dir} (Sensitivitas: {sens_val}) ===")

        def _worker() -> None:
            try:
                summary = run_sort_pipeline(
                    config,
                    cancel_event=self._cancel_event,
                    on_progress=lambda upd: self._queue.put(("progress", upd)),
                )
                self._queue.put(("done", summary))
            except Exception as exc:
                self._queue.put(("error", str(exc)))

        self._worker_thread = threading.Thread(target=_worker, daemon=True)
        self._worker_thread.start()

    def _cancel_sort(self) -> None:
        self._cancel_event.set()
        self.cancel_btn.configure(state="disabled")
        self._log("Permintaan batal diterima: menunggu file saat ini selesai dengan aman...")

    def _start_undo(self) -> None:
        manifest = load_last_session()
        if manifest is None:
            messagebox.showinfo("Undo Tidak Tersedia", "Tidak ada sesi sortir terakhir yang bisa dibatalkan.")
            self._refresh_undo_button()
            return

        if not messagebox.askyesno(
            "Konfirmasi Undo",
            f"Kembalikan file dari sesi terakhir ke lokasi semula?\n\nManifest:\n{manifest}",
        ):
            return

        self._set_running(True)
        self.phase_label.configure(text="Mengembalikan file (Undo)...")
        self._log(f"=== Mulai Undo: {manifest} ===")

        def _worker() -> None:
            try:
                res = undo_last_session(manifest)
                self._queue.put(("undo_done", res))
            except Exception as exc:
                self._queue.put(("error", str(exc)))

        self._worker_thread = threading.Thread(target=_worker, daemon=True)
        self._worker_thread.start()

    def _poll_queue(self) -> None:
        if self._closed:
            return
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "progress":
                    self._handle_progress(payload)  # type: ignore[arg-type]
                elif kind == "scan_thumb":
                    session, pil_img, name = payload  # type: ignore[misc]
                    self._apply_scan_thumb(session, pil_img, name)
                elif kind == "gallery_thumb":
                    session, idx, path, pil_img = payload  # type: ignore[misc]
                    self._apply_gallery_thumb(session, idx, path, pil_img)
                elif kind == "done":
                    self._handle_done(payload)  # type: ignore[arg-type]
                elif kind == "undo_done":
                    self._handle_undo_done(payload)  # type: ignore[arg-type]
                elif kind == "update_checked":
                    manual, info, err = payload  # type: ignore[misc]
                    self._handle_update_checked(manual, info, err)
                elif kind == "update_progress":
                    done, total = payload  # type: ignore[misc]
                    self._handle_update_progress(done, total)
                elif kind == "update_downloaded":
                    info, path = payload  # type: ignore[misc]
                    self._handle_update_downloaded(info, path)
                elif kind == "update_download_error":
                    self._handle_update_download_error(str(payload))
                elif kind == "error":
                    self._log(f"ERROR: {payload}")
                    self.phase_label.configure(text="Terjadi kesalahan")
                    self._set_running(False)
                    messagebox.showerror("Error", str(payload))
        except queue.Empty:
            pass
        if not self._closed:
            self.after(100, self._poll_queue)

    def _handle_progress(self, upd: ProgressUpdate) -> None:
        if upd.phase != self._current_phase:
            self._current_phase = upd.phase
            self._phase_started_at = time.perf_counter()

        if upd.total > 0:
            frac = min(1.0, max(0.0, upd.processed / upd.total))
            self.progress_bar.set(frac)
            pct = int(round(frac * 100))
            self.phase_label.configure(text=f"{upd.phase}  {pct}% ({upd.processed:,} / {upd.total:,})")
            elapsed = max(0.001, time.perf_counter() - self._phase_started_at)
            rate = upd.processed / elapsed
            if 0 < upd.processed < upd.total and rate > 0:
                eta = (upd.total - upd.processed) / rate
                self.speed_label.configure(text=f"{rate:.1f}/dtk · ~{eta:.0f} dtk")
            else:
                self.speed_label.configure(text=f"{rate:.1f}/dtk")
        else:
            self.phase_label.configure(text=upd.phase)

        has_out = upd.phase in ("Memindahkan file...", "Selesai") and sum(upd.counts.values()) > 0
        self._apply_counts(upd.counts, has_output=has_out)

        if upd.current_name or upd.current_path is not None or upd.current_thumb_jpeg:
            status_txt = (
                "Sedang dipindahkan" if upd.phase == "Memindahkan file..." else "Sedang dipindai"
            )
            immediate = upd.total > 0 and upd.processed >= upd.total
            if upd.current_thumb_jpeg:
                self._apply_inline_thumb_jpeg(
                    upd.current_thumb_jpeg,
                    upd.current_path,
                    upd.current_name,
                    upd.current_category,
                    status_txt,
                    immediate=immediate,
                )
            else:
                self._request_scan_thumbnail(
                    upd.current_path,
                    upd.current_name,
                    upd.current_category,
                    status_txt,
                    immediate=immediate,
                )

        if upd.message:
            self._log(upd.message)

    def _handle_done(self, summary: SessionSummary) -> None:
        if self._pending_thumb is not None:
            self._flush_pending_thumbnail()
        if summary.moved_units > 0:
            self._hide_scan_preview()
        elif self._has_scan_preview:
            self._scan_status_label.configure(
                text="Dibatalkan" if summary.cancelled else "Terakhir diproses"
            )
        self._set_running(False)
        self._refresh_open_buttons()
        if summary.moved_units > 0:
            self._refresh_gallery()
        if summary.csv_path:
            self._log(f"Log CSV disimpan: {summary.csv_path}")
        if summary.manifest_path:
            self._log("Undo siap digunakan jika ingin membatalkan pemindahan.")

    def _handle_undo_done(self, summary: UndoSummary) -> None:
        self._hide_scan_preview()
        self._gallery_thumb_cache.clear()
        self._set_running(False)
        self._refresh_gallery()
        self.phase_label.configure(text="Undo selesai.")
        msg = (
            f"Undo selesai: Dikembalikan: {summary.restored}, "
            f"Lewati (sudah dihapus/hilang): {summary.skipped_missing}, "
            f"Lewati (file asal sudah ada): {summary.skipped_conflict}"
        )
        self._log(msg)
        for err in summary.errors:
            self._log(f"Peringatan Undo: {err}")
        messagebox.showinfo("Undo Selesai", msg)

    def _start_update_check(self, manual: bool = True) -> None:
        if self._closed or self._update_busy:
            return
        self._update_busy = True
        if manual:
            self.update_btn.configure(text="Mengecek...", state="disabled")

        def _worker() -> None:
            try:
                info = check_for_update(__version__)
                self._queue.put(("update_checked", (manual, info, None)))
            except Exception as exc:
                self._queue.put(("update_checked", (manual, None, str(exc))))

        threading.Thread(target=_worker, daemon=True).start()

    def _restore_update_button(self) -> None:
        if self._available_update is not None and self._available_update.is_newer:
            self.update_btn.configure(
                text=f"Update v{self._available_update.latest_version}",
                fg_color=SEG_SELECTED,
                state="normal",
            )
        else:
            self.update_btn.configure(text="Cek Update", fg_color=BG_CARD, state="normal")

    def _handle_update_checked(self, manual: bool, info: UpdateInfo | None, err: str | None) -> None:
        self._update_busy = False
        if err is not None or info is None:
            self._restore_update_button()
            if manual:
                msg = f"Gagal mengecek pembaruan dari GitHub:\n{err or 'Respon tidak valid.'}"
                self._log(f"Update: {err or 'Respon tidak valid.'}")
                messagebox.showwarning("Cek Pembaruan", msg)
            return

        if not info.is_newer:
            self._available_update = None
            self._restore_update_button()
            if manual:
                messagebox.showinfo("Sudah Terbaru", f"Kuratir v{info.current_version} sudah versi terbaru.")
            return

        self._available_update = info
        self._restore_update_button()
        self._log(f"Pembaruan tersedia: Kuratir v{info.latest_version} (saat ini v{info.current_version}).")

        if info.asset_url and info.asset_name:
            size_note = f" ({info.asset_size / (1024 * 1024):.1f} MB)" if info.asset_size > 0 else ""
            prompt = (
                f"Kuratir v{info.latest_version} tersedia (saat ini v{info.current_version}).\n\n"
                f"Unduh {info.asset_name}{size_note} dan pasang sekarang?"
            )
            if messagebox.askyesno("Pembaruan Tersedia", prompt):
                self._start_update_download(info)
        else:
            prompt = (
                f"Kuratir v{info.latest_version} tersedia (saat ini v{info.current_version}).\n\n"
                "Installer otomatis untuk sistem operasi ini tidak ditemukan. Buka halaman GitHub Releases?"
            )
            if messagebox.askyesno("Pembaruan Tersedia", prompt):
                webbrowser.open(info.html_url)

    def _start_update_download(self, info: UpdateInfo) -> None:
        if self._closed or self._update_busy or not info.asset_url or not info.asset_name:
            return
        if self._is_running:
            messagebox.showwarning(
                "Sedang Memproses",
                "Selesaikan atau batalkan proses sortir terlebih dahulu sebelum memasang pembaruan.",
            )
            return

        self._update_busy = True
        self.update_btn.configure(text="Mengunduh...", state="disabled")
        self.progress_bar.set(0)
        self.phase_label.configure(text=f"Mengunduh Kuratir v{info.latest_version}...")
        self._log(f"Mengunduh pembaruan: {info.asset_name}")

        url = info.asset_url
        name = info.asset_name
        last_emit = [0.0]

        def _on_progress(done: int, total: int) -> None:
            now = time.perf_counter()
            if (total > 0 and done >= total) or (now - last_emit[0] >= 0.1):
                last_emit[0] = now
                self._queue.put(("update_progress", (done, total)))

        def _worker() -> None:
            try:
                path = download_update_asset(url, name, on_progress=_on_progress)
                self._queue.put(("update_downloaded", (info, path)))
            except Exception as exc:
                self._queue.put(("update_download_error", str(exc)))

        threading.Thread(target=_worker, daemon=True).start()

    def _handle_update_progress(self, done: int, total: int) -> None:
        done_mb = done / (1024 * 1024)
        if total > 0:
            frac = min(1.0, max(0.0, done / total))
            self.progress_bar.set(frac)
            pct = int(round(frac * 100))
            total_mb = total / (1024 * 1024)
            self.phase_label.configure(text=f"Mengunduh pembaruan... {pct}% ({done_mb:.1f} / {total_mb:.1f} MB)")
        else:
            self.phase_label.configure(text=f"Mengunduh pembaruan... ({done_mb:.1f} MB)")

    def _handle_update_downloaded(self, info: UpdateInfo, path: Path) -> None:
        self._update_busy = False
        self._restore_update_button()
        self.progress_bar.set(1.0)
        self.phase_label.configure(text=f"Unduhan v{info.latest_version} selesai.")
        self._log(f"Installer diunduh ke: {path}")
        try:
            should_exit = launch_installer(path)
        except Exception as exc:
            messagebox.showerror(
                "Gagal Membuka Installer",
                f"Installer berhasil diunduh ke:\n{path}\n\nNamun gagal dibuka otomatis: {exc}",
            )
            return
        if should_exit:
            self._on_close()
        else:
            messagebox.showinfo(
                "Unduhan Selesai",
                f"Installer Kuratir v{info.latest_version} tersimpan di:\n{path}\n\nSilakan lanjutkan pemasangan.",
            )

    def _handle_update_download_error(self, err: str) -> None:
        self._update_busy = False
        self._restore_update_button()
        self.phase_label.configure(text="Gagal mengunduh pembaruan.")
        self._log(f"Gagal mengunduh pembaruan: {err}")
        messagebox.showerror("Gagal Mengunduh", f"Tidak bisa mengunduh pembaruan:\n{err}")

    def _on_close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._thumb_session += 1
        self._gallery_session += 1
        for after_id in (self._detect_after_id, self._resize_after_id, self._thumb_flush_after_id, self._update_after_id):
            if after_id is not None:
                try:
                    self.after_cancel(after_id)
                except Exception:
                    pass
        if self._preview_win is not None and self._preview_win.winfo_exists():
            try:
                self._preview_win._on_close()
            except Exception:
                pass
        self._thumb_pool.shutdown(wait=False, cancel_futures=True)
        self.destroy()


def main() -> None:
    app = SortirFotoApp()
    app.mainloop()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
