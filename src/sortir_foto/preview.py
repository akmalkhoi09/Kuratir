from __future__ import annotations

import os
import queue
import tkinter as tk
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import messagebox
from typing import Callable

import customtkinter as ctk
import cv2
from PIL import Image, ImageTk

from sortir_foto.config import Category, PhotoUnit
from sortir_foto.loader import LoadError, load_preview
from sortir_foto.reviewer import (
    ReassignRecord,
    count_category_units,
    list_category_units,
    load_latest_csv_reasons,
    reassign_unit,
    undo_reassign,
)

MIN_ZOOM: float = 1.0
MAX_ZOOM: float = 6.0
ZOOM_STEP: float = 1.25

_CAT_LABEL: dict[Category, str] = {
    "bagus": "Bagus",
    "ragu": "Ragu",
    "kurang": "Kurang",
}

_CAT_ACCENT: dict[Category, str] = {
    "bagus": "#16A34A",
    "ragu": "#D97706",
    "kurang": "#DC2626",
}

_CAT_HOVER: dict[Category, str] = {
    "bagus": "#15803D",
    "ragu": "#B45309",
    "kurang": "#B91C1C",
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
    ) -> None:
        super().__init__(master)
        self.output_dir = Path(output_dir)
        self.current_category: Category = initial_category
        self._on_counts_changed = on_counts_changed

        self.title("Preview & Koreksi Manual — Sortir Foto")
        self.geometry("1200x780")
        self.minsize(920, 620)
        self.configure(fg_color="#0D0F14")

        self._units: list[PhotoUnit] = []
        self._index: int = 0
        self._undo_stack: list[ReassignRecord] = []
        self._reasons: dict[str, str] = load_latest_csv_reasons(self.output_dir)

        self._img_cache: OrderedDict[Path, Image.Image] = OrderedDict()
        self._max_cache = 8
        self._current_pil: Image.Image | None = None
        self._tk_image: ImageTk.PhotoImage | None = None
        self._render_token: int = 0
        self._resize_after_id: str | None = None
        self._hq_after_id: str | None = None
        self._img_queue: queue.Queue[tuple[int, Image.Image | None, str | None]] = queue.Queue()
        self._loader_pool = ThreadPoolExecutor(max_workers=1)
        self._closed = False

        # Zoom & pan state
        self._zoom: float = 1.0
        self._pan_x: float = 0.0
        self._pan_y: float = 0.0
        self._drag_start: tuple[int, int, float, float] | None = None

        self._build_ui()
        self._bind_shortcuts()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self.switch_category(initial_category)
        self.after(25, self._poll_img_queue)
        self.after(60, self._focus_window)

    def _focus_window(self) -> None:
        if not self._closed:
            self.lift()
            self.focus_force()

    def _build_ui(self) -> None:
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # Top studio bar
        top = ctk.CTkFrame(self, fg_color="#151821", border_width=1, border_color="#252A36", corner_radius=12)
        top.grid(row=0, column=0, columnspan=2, padx=14, pady=(12, 8), sticky="ew")
        top.grid_columnconfigure(3, weight=1)

        self._tab_btns: dict[Category, ctk.CTkButton] = {}
        for col, cat in enumerate(("bagus", "ragu", "kurang")):
            btn = ctk.CTkButton(
                top,
                text=_CAT_LABEL[cat],
                width=118,
                height=34,
                corner_radius=8,
                command=lambda c=cat: self.switch_category(c),
            )
            btn.grid(row=0, column=col, padx=(10 if col == 0 else 4, 4), pady=10)
            self._tab_btns[cat] = btn

        self.info_label = ctk.CTkLabel(
            top,
            text="",
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            text_color="#F3F5F8",
            anchor="w",
        )
        self.info_label.grid(row=0, column=3, padx=(14, 8), pady=10, sticky="ew")

        # Zoom toolbar right inside top bar
        zoom_bar = ctk.CTkFrame(top, fg_color="#1E232E", corner_radius=8, border_width=1, border_color="#2E3545")
        zoom_bar.grid(row=0, column=4, padx=6, pady=8)

        ctk.CTkButton(
            zoom_bar,
            text="−",
            width=30,
            height=28,
            corner_radius=6,
            fg_color="transparent",
            hover_color="#2B3242",
            font=ctk.CTkFont(size=15, weight="bold"),
            command=self.zoom_out,
        ).pack(side="left", padx=(3, 1), pady=2)

        self.zoom_label_btn = ctk.CTkButton(
            zoom_bar,
            text="Fit",
            width=58,
            height=28,
            corner_radius=6,
            fg_color="transparent",
            hover_color="#2B3242",
            text_color="#D8DEE9",
            font=ctk.CTkFont(size=12, weight="bold"),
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
            hover_color="#2B3242",
            font=ctk.CTkFont(size=15, weight="bold"),
            command=self.zoom_in,
        ).pack(side="left", padx=(1, 2), pady=2)

        ctk.CTkButton(
            zoom_bar,
            text="200%",
            width=46,
            height=28,
            corner_radius=6,
            fg_color="#283042",
            hover_color="#354059",
            text_color="#93C5FD",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self.toggle_focus_zoom,
        ).pack(side="left", padx=(2, 4), pady=2)

        self.explorer_btn = ctk.CTkButton(
            top,
            text="Explorer ↗",
            width=96,
            height=34,
            corner_radius=8,
            fg_color="#232836",
            hover_color="#2F3647",
            text_color="#E5E9F0",
            command=self._open_current_folder,
        )
        self.explorer_btn.grid(row=0, column=5, padx=(4, 10), pady=10)

        # Left sidebar file list
        list_frame = ctk.CTkFrame(
            self,
            width=250,
            fg_color="#141720",
            border_width=1,
            border_color="#242936",
            corner_radius=12,
        )
        list_frame.grid(row=1, column=0, padx=(14, 8), pady=4, sticky="nsew")
        list_frame.grid_rowconfigure(1, weight=1)
        list_frame.grid_columnconfigure(0, weight=1)
        list_frame.grid_propagate(False)

        ctk.CTkLabel(
            list_frame,
            text="DAFTAR FOTO",
            font=ctk.CTkFont(size=10, weight="bold"),
            text_color="#7C8598",
            anchor="w",
        ).grid(row=0, column=0, columnspan=2, padx=12, pady=(10, 4), sticky="ew")

        self.listbox = tk.Listbox(
            list_frame,
            bg="#141720",
            fg="#E2E6EE",
            selectbackground="#2563EB",
            selectforeground="#FFFFFF",
            borderwidth=0,
            highlightthickness=0,
            activestyle="none",
            font=("Segoe UI", 10),
            exportselection=False,
        )
        self.listbox.grid(row=1, column=0, sticky="nsew", padx=(8, 0), pady=(2, 10))
        sb = tk.Scrollbar(list_frame, orient="vertical", command=self.listbox.yview)
        sb.grid(row=1, column=1, sticky="ns", pady=(2, 10), padx=(2, 6))
        self.listbox.configure(yscrollcommand=sb.set)
        self.listbox.bind("<<ListboxSelect>>", self._on_listbox_select)

        # Right studio photo canvas
        viewer_frame = ctk.CTkFrame(
            self,
            fg_color="#0A0C10",
            border_width=1,
            border_color="#232836",
            corner_radius=12,
        )
        viewer_frame.grid(row=1, column=1, padx=(0, 14), pady=4, sticky="nsew")
        viewer_frame.grid_rowconfigure(0, weight=1)
        viewer_frame.grid_columnconfigure(0, weight=1)

        self.canvas = tk.Canvas(
            viewer_frame,
            bg="#0A0C10",
            highlightthickness=0,
            borderwidth=0,
        )
        self.canvas.grid(row=0, column=0, sticky="nsew", padx=8, pady=(8, 4))
        self.canvas.bind("<Configure>", self._on_canvas_resize)
        self.canvas.bind("<MouseWheel>", self._on_mouse_wheel)
        self.canvas.bind("<ButtonPress-1>", self._on_drag_start)
        self.canvas.bind("<B1-Motion>", self._on_drag_move)
        self.canvas.bind("<ButtonRelease-1>", self._on_drag_end)
        self.canvas.bind("<Double-Button-1>", self._on_double_click)

        meta_bar = ctk.CTkFrame(viewer_frame, fg_color="#12151D", corner_radius=8)
        meta_bar.grid(row=1, column=0, padx=10, pady=(2, 10), sticky="ew")
        self.reason_bar = ctk.CTkLabel(
            meta_bar,
            text="",
            text_color="#CBD5E1",
            font=ctk.CTkFont(size=12),
            anchor="w",
        )
        self.reason_bar.pack(side="left", padx=12, pady=6)

        self.zoom_hint = ctk.CTkLabel(
            meta_bar,
            text="Scroll: Zoom · Drag: Geser · 2× Klik: 200%",
            text_color="#64748B",
            font=ctk.CTkFont(size=11),
            anchor="e",
        )
        self.zoom_hint.pack(side="right", padx=12, pady=6)

        # Bottom triage dock
        bottom = ctk.CTkFrame(
            self,
            fg_color="#151821",
            border_width=1,
            border_color="#252A36",
            corner_radius=12,
        )
        bottom.grid(row=2, column=0, columnspan=2, padx=14, pady=(8, 12), sticky="ew")

        left_btns = ctk.CTkFrame(bottom, fg_color="transparent")
        left_btns.pack(side="left", padx=10, pady=10)
        ctk.CTkButton(
            left_btns,
            text="← Prev",
            width=84,
            height=36,
            corner_radius=8,
            fg_color="#232836",
            hover_color="#2F3647",
            command=self.prev_photo,
        ).pack(side="left", padx=(0, 6))
        ctk.CTkButton(
            left_btns,
            text="Next →",
            width=84,
            height=36,
            corner_radius=8,
            fg_color="#232836",
            hover_color="#2F3647",
            command=self.next_photo,
        ).pack(side="left")

        mid_btns = ctk.CTkFrame(bottom, fg_color="transparent")
        mid_btns.pack(side="left", padx=18, pady=10)
        for key, cat in (("1", "bagus"), ("2", "ragu"), ("3", "kurang")):
            ctk.CTkButton(
                mid_btns,
                text=f"[{key}]  {_CAT_LABEL[cat]}",
                width=120,
                height=38,
                corner_radius=9,
                fg_color=_CAT_ACCENT[cat],
                hover_color=_CAT_HOVER[cat],
                font=ctk.CTkFont(size=13, weight="bold"),
                command=lambda c=cat: self.assign_current(c),
            ).pack(side="left", padx=5)

        self.undo_btn = ctk.CTkButton(
            bottom,
            text="↶ Undo (Z)",
            width=102,
            height=36,
            corner_radius=8,
            fg_color="#232836",
            hover_color="#30384B",
            state="disabled",
            command=self.undo_last_action,
        )
        self.undo_btn.pack(side="right", padx=10, pady=10)

        self.status_label = ctk.CTkLabel(
            bottom,
            text="1=Bagus · 2=Ragu · 3=Kurang · +/-/0=Zoom · ←/→=Geser · Z=Undo · Esc=Tutup",
            text_color="#8B94A6",
            font=ctk.CTkFont(size=11),
        )
        self.status_label.pack(side="right", padx=8, pady=10)

    def _bind_shortcuts(self) -> None:
        self.bind("1", lambda _e: self.assign_current("bagus"))
        self.bind("<KP_1>", lambda _e: self.assign_current("bagus"))
        self.bind("2", lambda _e: self.assign_current("ragu"))
        self.bind("<KP_2>", lambda _e: self.assign_current("ragu"))
        self.bind("3", lambda _e: self.assign_current("kurang"))
        self.bind("<KP_3>", lambda _e: self.assign_current("kurang"))
        self.bind("<Left>", lambda _e: self.prev_photo())
        self.bind("a", lambda _e: self.prev_photo())
        self.bind("A", lambda _e: self.prev_photo())
        self.bind("<Right>", lambda _e: self.next_photo())
        self.bind("d", lambda _e: self.next_photo())
        self.bind("D", lambda _e: self.next_photo())
        self.bind("<space>", lambda _e: self.next_photo())
        self.bind("+", lambda _e: self.zoom_in())
        self.bind("=", lambda _e: self.zoom_in())
        self.bind("<KP_Add>", lambda _e: self.zoom_in())
        self.bind("-", lambda _e: self.zoom_out())
        self.bind("<KP_Subtract>", lambda _e: self.zoom_out())
        self.bind("0", lambda _e: self.reset_zoom())
        self.bind("<KP_0>", lambda _e: self.reset_zoom())
        self.bind("f", lambda _e: self.reset_zoom())
        self.bind("F", lambda _e: self.reset_zoom())
        self.bind("z", lambda _e: self.undo_last_action())
        self.bind("Z", lambda _e: self.undo_last_action())
        self.bind("<Control-z>", lambda _e: self.undo_last_action())
        self.bind("<Control-Z>", lambda _e: self.undo_last_action())
        self.bind("<Escape>", lambda _e: self._on_close())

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
            self._set_zoom(2.5, anchor_x=anchor_x, anchor_y=anchor_y, fast=False)

    def _on_mouse_wheel(self, event: tk.Event) -> None:
        factor = ZOOM_STEP if event.delta > 0 else (1.0 / ZOOM_STEP)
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
            fg = _CAT_ACCENT[cat] if active else "#232836"
            hover = _CAT_HOVER[cat] if active else "#2E3547"
            self._tab_btns[cat].configure(
                text=f"{_CAT_LABEL[cat]}  ({counts[cat]:,})",
                fg_color=fg,
                hover_color=hover,
                text_color="#FFFFFF" if active else "#CBD5E1",
                font=ctk.CTkFont(size=12, weight="bold" if active else "normal"),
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
            suffix = "  [+]" if len(u.all_paths) > 1 else ""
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
        cw = max(200, self.canvas.winfo_width())
        ch = max(200, self.canvas.winfo_height())
        self.canvas.create_text(
            cw // 2,
            ch // 2,
            text=f"Folder {_CAT_LABEL[self.current_category]} kosong.",
            fill="#8B94A6",
            font=("Segoe UI", 14),
        )
        self.info_label.configure(text=f"{_CAT_LABEL[self.current_category]} — 0 foto")
        self.reason_bar.configure(text="")

    def _load_pil(self, path: Path) -> Image.Image:
        cached = self._img_cache.get(path)
        if cached is not None:
            self._img_cache.move_to_end(path)
            return cached
        # 2048px keeps focus/eye inspection crisp even at 250%-400% zoom
        loaded = load_preview(path, max_edge=2048)
        rgb = cv2.cvtColor(loaded.bgr, cv2.COLOR_BGR2RGB)
        pil_img = Image.fromarray(rgb)
        self._img_cache[path] = pil_img
        while len(self._img_cache) > self._max_cache:
            self._img_cache.popitem(last=False)
        return pil_img

    def _load_and_display(self, unit: PhotoUnit) -> None:
        self._render_token += 1
        token = self._render_token
        files_text = ", ".join(p.name for p in unit.all_paths)
        self.info_label.configure(
            text=f"{unit.primary_path.name}   ·   {self._index + 1:,} / {len(self._units):,}"
        )
        reason = (
            self._reasons.get(unit.primary_path.name.lower())
            or self._reasons.get(unit.analysis_path.name.lower())
            or ""
        )
        reason_txt = f"Alasan: {reason}   ·   Unit: {files_text}" if reason else f"Unit: {files_text}"
        self.reason_bar.configure(text=reason_txt)

        cached = self._img_cache.get(unit.analysis_path)
        if cached is not None:
            self._img_cache.move_to_end(unit.analysis_path)
            self._current_pil = cached
            self._draw_current_image(fast=False)
            self._prefetch_neighbors()
            return

        self.canvas.delete("all")
        cw = max(200, self.canvas.winfo_width())
        ch = max(200, self.canvas.winfo_height())
        self.canvas.create_text(cw // 2, ch // 2, text="Memuat preview...", fill="#9AA3B2", font=("Segoe UI", 13))

        def _job() -> None:
            try:
                pil_img = self._load_pil(unit.analysis_path)
                err = None
            except LoadError as exc:
                pil_img = None
                err = str(exc)
            except Exception as exc:
                pil_img = None
                err = str(exc)
            if not self._closed:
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
            cw = max(200, self.canvas.winfo_width())
            ch = max(200, self.canvas.winfo_height())
            self.canvas.create_text(
                cw // 2,
                ch // 2,
                text=f"Gagal memuat preview:\n{err or 'File rusak'}",
                fill="#F87171",
                font=("Segoe UI", 12),
                justify="center",
            )
            return
        self._current_pil = pil_img
        self._draw_current_image(fast=False)
        self._prefetch_neighbors()

    def _prefetch_neighbors(self) -> None:
        if self._closed or not self._units:
            return
        for offset in (1, 2):
            nxt = self._index + offset
            if 0 <= nxt < len(self._units):
                path = self._units[nxt].analysis_path
                if path not in self._img_cache:
                    self._loader_pool.submit(self._safe_prefetch, path)

    def _safe_prefetch(self, path: Path) -> None:
        if self._closed or path in self._img_cache:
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
            cw, ch = 880, 580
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
            messagebox.showerror("Gagal Memindahkan", f"Tidak bisa memindahkan {unit.primary_path.name}:\n{exc}", parent=self)
            return

        if rec is None:
            return

        self._img_cache.pop(unit.analysis_path, None)
        self._undo_stack.append(rec)
        self.undo_btn.configure(state="normal")
        self.status_label.configure(text=f"Dipindah: {rec.unit_name}  →  {_CAT_LABEL[target]}")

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
            os.startfile(str(target))

    def _on_close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._loader_pool.shutdown(wait=False, cancel_futures=True)
        self.destroy()
