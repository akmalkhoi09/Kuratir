from __future__ import annotations

import multiprocessing
import os
import queue
import sys
import threading
import time
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

from sortir_foto.config import Category, Sensitivity, SessionSummary, SortConfig, UndoSummary
from sortir_foto.mover import load_last_session, undo_last_session
from sortir_foto.pipeline import ProgressUpdate, run_sort_pipeline
from sortir_foto.preview import PreviewWindow
from sortir_foto.reviewer import (
    count_category_units,
    detect_sorted_root,
    load_ui_state,
    save_ui_state,
)

_PRESET_DESC: dict[str, str] = {
    "Longgar": "Toleran — cocok untuk candid cepat & pencahayaan panggung redup.",
    "Normal": "Seimbang — rekomendasi utama untuk event & konser.",
    "Ketat": "Selektif — hanya foto paling tajam & menghadap kamera masuk Bagus.",
}

_CARD_THEME: dict[Category, dict[str, tuple[str, str]]] = {
    "bagus": {
        "bg": ("#ECFDF5", "#11241B"),
        "hover": ("#D1FAE5", "#173326"),
        "border": ("#16A34A", "#22C55E"),
        "accent": ("#15803D", "#4ADE80"),
        "sub": ("#166534", "#86EFAC"),
    },
    "ragu": {
        "bg": ("#FFFBEB", "#271F11"),
        "hover": ("#FEF3C7", "#352915"),
        "border": ("#D97706", "#F59E0B"),
        "accent": ("#B45309", "#FBBF24"),
        "sub": ("#92400E", "#FDE68A"),
    },
    "kurang": {
        "bg": ("#FEF2F2", "#281417"),
        "hover": ("#FEE2E2", "#381B20"),
        "border": ("#DC2626", "#EF4444"),
        "accent": ("#B91C1C", "#F87171"),
        "sub": ("#991B1B", "#FCA5A5"),
    },
}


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
    def __init__(self, ui_state_file: Path | None = None) -> None:
        _ensure_tk_env()
        super().__init__()
        ctk.set_appearance_mode("Dark")
        ctk.set_default_color_theme("blue")

        self.title("Sortir Foto Event — RAW & JPG")
        self.geometry("840x740")
        self.minsize(760, 660)
        self.configure(fg_color=("#F3F4F6", "#0F1115"))

        self._queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self._cancel_event = threading.Event()
        self._worker_thread: threading.Thread | None = None
        self._phase_started_at: float = 0.0
        self._current_phase: str = ""
        self._active_output_dir: Path | None = None
        self._last_detected_dir: Path | None = None
        self._detect_after_id: str | None = None
        self._is_running: bool = False
        self._preview_win: PreviewWindow | None = None
        self._ui_state_file: Path | None = ui_state_file

        self._build_ui()
        self._bind_folder_watchers()
        self._restore_last_folder()
        self._refresh_undo_button()
        self.after(100, self._poll_queue)

    def _card(self, parent: ctk.CTkBaseClass) -> ctk.CTkFrame:
        return ctk.CTkFrame(
            parent,
            fg_color=("#FFFFFF", "#171A21"),
            border_width=1,
            border_color=("#E2E8F0", "#252A36"),
            corner_radius=12,
        )

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(5, weight=1)

        # Header bar
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, padx=22, pady=(16, 8), sticky="ew")
        header.grid_columnconfigure(0, weight=1)

        title_col = ctk.CTkFrame(header, fg_color="transparent")
        title_col.grid(row=0, column=0, sticky="w")

        title_row = ctk.CTkFrame(title_col, fg_color="transparent")
        title_row.pack(anchor="w")
        ctk.CTkLabel(
            title_row,
            text="Sortir Foto Event",
            font=ctk.CTkFont(family="Segoe UI", size=22, weight="bold"),
            text_color=("#0F172A", "#F8FAFC"),
        ).pack(side="left")

        ctk.CTkLabel(
            title_row,
            text="RAW + JPG",
            font=ctk.CTkFont(size=10, weight="bold"),
            text_color=("#1D4ED8", "#93C5FD"),
            fg_color=("#DBEAFE", "#1E2D4A"),
            corner_radius=6,
            padx=8,
            pady=2,
        ).pack(side="left", padx=(10, 0), pady=(2, 0))

        ctk.CTkLabel(
            title_col,
            text="Sortir otomatis ke Bagus, Ragu, dan Kurang — aman tanpa hapus file asli.",
            font=ctk.CTkFont(size=12),
            text_color=("#64748B", "#94A3B8"),
        ).pack(anchor="w", pady=(2, 0))

        self.theme_var = ctk.StringVar(value="Dark")
        self.theme_seg = ctk.CTkSegmentedButton(
            header,
            values=["Dark", "Light"],
            variable=self.theme_var,
            width=116,
            height=30,
            corner_radius=8,
            command=lambda v: ctk.set_appearance_mode(v),
        )
        self.theme_seg.grid(row=0, column=1, sticky="e")

        # Card 1: Source & Output
        folder_frame = self._card(self)
        folder_frame.grid(row=1, column=0, padx=22, pady=6, sticky="ew")
        folder_frame.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            folder_frame,
            text="SUMBER & TUJUAN",
            font=ctk.CTkFont(size=10, weight="bold"),
            text_color=("#64748B", "#7C8598"),
        ).grid(row=0, column=0, columnspan=3, padx=16, pady=(12, 6), sticky="w")

        ctk.CTkLabel(folder_frame, text="Folder Foto", font=ctk.CTkFont(size=12, weight="bold")).grid(
            row=1, column=0, padx=(16, 10), pady=4, sticky="w"
        )
        self.source_var = ctk.StringVar()
        self.source_entry = ctk.CTkEntry(
            folder_frame,
            textvariable=self.source_var,
            height=34,
            corner_radius=8,
            fg_color=("#F8FAFC", "#1F242E"),
            border_color=("#CBD5E1", "#303746"),
            placeholder_text="Pilih folder lokal atau drive eksternal (SD Card / HDD)...",
        )
        self.source_entry.grid(row=1, column=1, padx=4, pady=4, sticky="ew")
        self.browse_src_btn = ctk.CTkButton(
            folder_frame,
            text="Pilih Folder...",
            width=118,
            height=34,
            corner_radius=8,
            fg_color=("#E2E8F0", "#262D3B"),
            hover_color=("#CBD5E1", "#333C4F"),
            text_color=("#0F172A", "#F1F5F9"),
            command=self._pick_source,
        )
        self.browse_src_btn.grid(row=1, column=2, padx=(6, 16), pady=4)

        self.subfolder_var = ctk.BooleanVar(value=True)
        self.subfolder_chk = ctk.CTkSwitch(
            folder_frame,
            text="Sertakan subfolder di dalamnya",
            variable=self.subfolder_var,
            font=ctk.CTkFont(size=12),
        )
        self.subfolder_chk.grid(row=2, column=1, padx=4, pady=(4, 8), sticky="w")

        ctk.CTkLabel(folder_frame, text="Output", font=ctk.CTkFont(size=12, weight="bold")).grid(
            row=3, column=0, padx=(16, 10), pady=(4, 6), sticky="w"
        )
        self.output_mode_var = ctk.StringVar(value="same")
        self._output_seg_var = ctk.StringVar(value="Di Folder Sumber (Instan)")
        self.out_mode_seg = ctk.CTkSegmentedButton(
            folder_frame,
            values=["Di Folder Sumber (Instan)", "Folder Tujuan Lain"],
            variable=self._output_seg_var,
            height=32,
            corner_radius=8,
            command=self._on_output_seg_change,
        )
        self.out_mode_seg.grid(row=3, column=1, columnspan=2, padx=(4, 16), pady=(4, 6), sticky="w")

        self.output_var = ctk.StringVar()
        self.output_entry = ctk.CTkEntry(
            folder_frame,
            textvariable=self.output_var,
            height=34,
            corner_radius=8,
            fg_color=("#F8FAFC", "#1F242E"),
            border_color=("#CBD5E1", "#303746"),
            placeholder_text="Folder tujuan khusus...",
            state="disabled",
        )
        self.output_entry.grid(row=4, column=1, padx=4, pady=(0, 14), sticky="ew")
        self.browse_out_btn = ctk.CTkButton(
            folder_frame,
            text="Pilih...",
            width=118,
            height=34,
            corner_radius=8,
            fg_color=("#E2E8F0", "#262D3B"),
            hover_color=("#CBD5E1", "#333C4F"),
            text_color=("#0F172A", "#F1F5F9"),
            command=self._pick_output,
            state="disabled",
        )
        self.browse_out_btn.grid(row=4, column=2, padx=(6, 16), pady=(0, 14))

        # Card 2: Criteria & Sensitivity
        opt_frame = self._card(self)
        opt_frame.grid(row=2, column=0, padx=22, pady=6, sticky="ew")
        opt_frame.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            opt_frame,
            text="KRITERIA ANALISIS",
            font=ctk.CTkFont(size=10, weight="bold"),
            text_color=("#64748B", "#7C8598"),
        ).grid(row=0, column=0, columnspan=2, padx=16, pady=(12, 6), sticky="w")

        ctk.CTkLabel(opt_frame, text="Deteksi", font=ctk.CTkFont(size=12, weight="bold")).grid(
            row=1, column=0, padx=(16, 10), pady=4, sticky="nw"
        )
        chk_row = ctk.CTkFrame(opt_frame, fg_color="transparent")
        chk_row.grid(row=1, column=1, padx=4, pady=4, sticky="ew")
        chk_row.grid_columnconfigure((0, 1, 2), weight=1)

        self.chk_dup_var = ctk.BooleanVar(value=True)
        self.chk_face_var = ctk.BooleanVar(value=True)
        self.chk_req_face_var = ctk.BooleanVar(value=True)
        self.chk_eyes_var = ctk.BooleanVar(value=True)
        self.chk_blur_var = ctk.BooleanVar(value=True)
        self.chk_shaky_var = ctk.BooleanVar(value=True)

        self.chk_dup = ctk.CTkCheckBox(chk_row, text="Duplikat / Burst", variable=self.chk_dup_var)
        self.chk_dup.grid(row=0, column=0, padx=(0, 12), pady=(0, 6), sticky="w")
        self.chk_face = ctk.CTkCheckBox(chk_row, text="Wajah jelas & menghadap", variable=self.chk_face_var)
        self.chk_face.grid(row=0, column=1, padx=(0, 12), pady=(0, 6), sticky="w")
        self.chk_req_face = ctk.CTkCheckBox(chk_row, text="Wajib ada wajah", variable=self.chk_req_face_var)
        self.chk_req_face.grid(row=0, column=2, padx=(0, 8), pady=(0, 6), sticky="w")
        self.chk_eyes = ctk.CTkCheckBox(chk_row, text="Mata merem", variable=self.chk_eyes_var)
        self.chk_eyes.grid(row=1, column=0, padx=(0, 12), pady=(2, 4), sticky="w")
        self.chk_blur = ctk.CTkCheckBox(chk_row, text="Blur", variable=self.chk_blur_var)
        self.chk_blur.grid(row=1, column=1, padx=(0, 12), pady=(2, 4), sticky="w")
        self.chk_shaky = ctk.CTkCheckBox(chk_row, text="Shaky / Goyang", variable=self.chk_shaky_var)
        self.chk_shaky.grid(row=1, column=2, padx=(0, 8), pady=(2, 4), sticky="w")

        ctk.CTkLabel(opt_frame, text="Sensitivitas", font=ctk.CTkFont(size=12, weight="bold")).grid(
            row=2, column=0, padx=(16, 10), pady=(8, 14), sticky="w"
        )
        sens_row = ctk.CTkFrame(opt_frame, fg_color="transparent")
        sens_row.grid(row=2, column=1, padx=4, pady=(8, 14), sticky="ew")
        self.sens_var = ctk.StringVar(value="Normal")
        self.sens_seg = ctk.CTkSegmentedButton(
            sens_row,
            values=["Longgar", "Normal", "Ketat"],
            variable=self.sens_var,
            height=32,
            corner_radius=8,
            command=self._on_sens_change,
        )
        self.sens_seg.pack(side="left")
        self.sens_desc = ctk.CTkLabel(
            sens_row,
            text=_PRESET_DESC["Normal"],
            font=ctk.CTkFont(size=11),
            text_color=("#64748B", "#8B94A6"),
        )
        self.sens_desc.pack(side="left", padx=(12, 0))

        # Action Bar
        action_frame = ctk.CTkFrame(self, fg_color="transparent")
        action_frame.grid(row=3, column=0, padx=22, pady=8, sticky="ew")

        self.start_btn = ctk.CTkButton(
            action_frame,
            text="▶  Mulai Sortir",
            width=170,
            height=40,
            corner_radius=10,
            fg_color="#2563EB",
            hover_color="#1D4ED8",
            font=ctk.CTkFont(size=14, weight="bold"),
            command=self._start_sort,
        )
        self.start_btn.pack(side="left", padx=(0, 10))

        self.cancel_btn = ctk.CTkButton(
            action_frame,
            text="■  Batal",
            width=105,
            height=40,
            corner_radius=10,
            fg_color=("#E2E8F0", "#262D3B"),
            hover_color=("#CBD5E1", "#3A2226"),
            text_color=("#0F172A", "#E2E8F0"),
            state="disabled",
            command=self._cancel_sort,
        )
        self.cancel_btn.pack(side="left", padx=(0, 10))

        self.undo_btn = ctk.CTkButton(
            action_frame,
            text="↶  Undo Terakhir",
            width=145,
            height=40,
            corner_radius=10,
            fg_color=("#FEF3C7", "#3A2912"),
            hover_color=("#FDE68A", "#4F3717"),
            border_width=1,
            border_color=("#D97706", "#B45309"),
            text_color=("#92400E", "#FCD34D"),
            font=ctk.CTkFont(size=12, weight="bold"),
            state="disabled",
            command=self._start_undo,
        )
        self.undo_btn.pack(side="right")

        # Card 3: Progress & Clickable Result Cards
        prog_frame = self._card(self)
        prog_frame.grid(row=4, column=0, padx=22, pady=6, sticky="ew")
        prog_frame.grid_columnconfigure((0, 1, 2), weight=1)

        top_prog = ctk.CTkFrame(prog_frame, fg_color="transparent")
        top_prog.grid(row=0, column=0, columnspan=3, padx=16, pady=(12, 4), sticky="ew")
        self.phase_label = ctk.CTkLabel(
            top_prog,
            text="Siap menyortir foto.",
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self.phase_label.pack(side="left")
        self.speed_label = ctk.CTkLabel(
            top_prog,
            text="",
            font=ctk.CTkFont(size=11),
            text_color=("#64748B", "#94A3B8"),
        )
        self.speed_label.pack(side="right")

        self.progress_bar = ctk.CTkProgressBar(
            prog_frame,
            height=8,
            corner_radius=4,
            fg_color=("#E2E8F0", "#252B38"),
            progress_color="#3B82F6",
        )
        self.progress_bar.grid(row=1, column=0, columnspan=3, padx=16, pady=(4, 12), sticky="ew")
        self.progress_bar.set(0.0)

        self.bagus_label = self._make_counter_card(prog_frame, 0, "Bagus", "bagus")
        self.ragu_label = self._make_counter_card(prog_frame, 1, "Ragu", "ragu")
        self.kurang_label = self._make_counter_card(prog_frame, 2, "Kurang", "kurang")

        open_row = ctk.CTkFrame(prog_frame, fg_color="transparent")
        open_row.grid(row=3, column=0, columnspan=3, padx=12, pady=(4, 12), sticky="ew")
        open_row.grid_columnconfigure((0, 1, 2), weight=1)

        self.open_bagus_btn = self._make_explorer_btn(open_row, 0, "Buka Folder Bagus ↗", "bagus")
        self.open_ragu_btn = self._make_explorer_btn(open_row, 1, "Buka Folder Ragu ↗", "ragu")
        self.open_kurang_btn = self._make_explorer_btn(open_row, 2, "Buka Folder Kurang ↗", "kurang")

        # Card 4: Activity Log Console
        log_frame = self._card(self)
        log_frame.grid(row=5, column=0, padx=22, pady=(6, 16), sticky="nsew")
        log_frame.grid_rowconfigure(1, weight=1)
        log_frame.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            log_frame,
            text="LOG AKTIVITAS",
            font=ctk.CTkFont(size=10, weight="bold"),
            text_color=("#64748B", "#7C8598"),
        ).grid(row=0, column=0, padx=14, pady=(8, 2), sticky="w")

        self.log_box = ctk.CTkTextbox(
            log_frame,
            height=96,
            corner_radius=8,
            fg_color=("#F8FAFC", "#111319"),
            text_color=("#334155", "#CBD5E1"),
            font=ctk.CTkFont(family="Consolas", size=11),
            state="disabled",
        )
        self.log_box.grid(row=1, column=0, padx=12, pady=(2, 10), sticky="nsew")

    def _make_counter_card(
        self,
        parent: ctk.CTkFrame,
        col: int,
        title: str,
        category: Category,
    ) -> ctk.CTkLabel:
        th = _CARD_THEME[category]
        card = ctk.CTkFrame(
            parent,
            fg_color=th["bg"],
            border_width=1.5,
            border_color=th["border"],
            corner_radius=12,
            cursor="hand2",
        )
        card.grid(row=2, column=col, padx=(16 if col == 0 else 6, 16 if col == 2 else 6), pady=4, sticky="ew")

        lbl_title = ctk.CTkLabel(
            card,
            text=title.upper(),
            text_color=th["accent"],
            font=ctk.CTkFont(size=11, weight="bold"),
            cursor="hand2",
        )
        lbl_title.pack(pady=(10, 0))

        val = ctk.CTkLabel(
            card,
            text="0",
            text_color=("#0F172A", "#FFFFFF"),
            font=ctk.CTkFont(size=28, weight="bold"),
            cursor="hand2",
        )
        val.pack(pady=(0, 2))

        hint = ctk.CTkLabel(
            card,
            text="Preview & Koreksi ↗",
            text_color=th["sub"],
            font=ctk.CTkFont(size=10),
            cursor="hand2",
        )
        hint.pack(pady=(0, 10))

        def _on_enter(_e: object) -> None:
            if not self._is_running:
                card.configure(fg_color=th["hover"])

        def _on_leave(_e: object) -> None:
            card.configure(fg_color=th["bg"])

        for w in (card, lbl_title, val, hint):
            w.bind("<Button-1>", lambda _e, c=category: self._open_preview(c))
            w.bind("<Enter>", _on_enter)
            w.bind("<Leave>", _on_leave)
        return val

    def _make_explorer_btn(self, parent: ctk.CTkFrame, col: int, text: str, category: Category) -> ctk.CTkButton:
        btn = ctk.CTkButton(
            parent,
            text=text,
            height=28,
            corner_radius=7,
            fg_color=("#F1F5F9", "#1F242F"),
            hover_color=("#E2E8F0", "#2C3344"),
            text_color=("#334155", "#CBD5E1"),
            font=ctk.CTkFont(size=11),
            state="disabled",
            command=lambda c=category: self._open_folder(c),
        )
        btn.grid(row=0, column=col, padx=6, pady=2, sticky="ew")
        return btn

    def _on_sens_change(self, val: str) -> None:
        self.sens_desc.configure(text=_PRESET_DESC.get(val, ""))

    def _on_output_seg_change(self, val: str) -> None:
        self.output_mode_var.set("custom" if val == "Folder Tujuan Lain" else "same")
        self._toggle_output_mode()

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

    def _restore_last_folder(self) -> None:
        state = load_ui_state(self._ui_state_file)
        src = state.get("source_dir", "").strip()
        out = state.get("output_dir", "").strip()
        mode = state.get("output_mode", "same")
        if mode == "custom":
            self.output_mode_var.set("custom")
            self._output_seg_var.set("Folder Tujuan Lain")
        else:
            self.output_mode_var.set("same")
            self._output_seg_var.set("Di Folder Sumber (Instan)")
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
            # If user clicked directly into bagus/ragu/kurang, normalize to its sorted parent folder
            detected = detect_sorted_root(picked)
            if detected is not None and detected != picked:
                chosen = str(detected)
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
            self._apply_counts(counts)
            self._refresh_open_buttons()
            total = sum(counts.values())
            if update_status:
                self.phase_label.configure(
                    text=f"Hasil sortir terdeteksi ({total:,} foto) — klik kartu untuk sortir manual."
                )
                self.speed_label.configure(text="")
            if self._last_detected_dir != detected:
                self._last_detected_dir = detected
                self._log(
                    f"Folder sudah disortir terdeteksi: {detected} "
                    f"(Bagus: {counts['bagus']}, Ragu: {counts['ragu']}, Kurang: {counts['kurang']})"
                )
            self._persist_folder_state()
        else:
            self._active_output_dir = None
            self._last_detected_dir = None
            self._apply_counts({"bagus": 0, "ragu": 0, "kurang": 0})
            self._refresh_open_buttons()
            if update_status:
                self.phase_label.configure(text="Siap menyortir foto.")
                self.speed_label.configure(text="")

    def _apply_counts(self, counts: dict[str, int]) -> None:
        self.bagus_label.configure(text=f"{counts.get('bagus', 0):,}")
        self.ragu_label.configure(text=f"{counts.get('ragu', 0):,}")
        self.kurang_label.configure(text=f"{counts.get('kurang', 0):,}")

    def _open_preview(self, category: Category) -> None:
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
                self._preview_win.switch_category(category)
                self._preview_win.lift()
                self._preview_win.focus_force()
                return
            self._preview_win._on_close()
        self._preview_win = PreviewWindow(
            self,
            output_dir=detected,
            initial_category=category,
            on_counts_changed=self._apply_counts,
        )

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
            os.startfile(str(target))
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
                messagebox.showerror("Folder Tujuan Tidak Valid", f"Drive atau folder induk tujuan tidak ditemukan:\n{out_dir}")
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
        self.progress_bar.set(0.0)
        self._apply_counts({"bagus": 0, "ragu": 0, "kurang": 0})
        self.speed_label.configure(text="")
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
        self._log("Permintaan batal diterima — menunggu file saat ini selesai dengan aman...")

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
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "progress":
                    self._handle_progress(payload)  # type: ignore[arg-type]
                elif kind == "done":
                    self._handle_done(payload)  # type: ignore[arg-type]
                elif kind == "undo_done":
                    self._handle_undo_done(payload)  # type: ignore[arg-type]
                elif kind == "error":
                    self._log(f"ERROR: {payload}")
                    self.phase_label.configure(text="Terjadi kesalahan")
                    self._set_running(False)
                    messagebox.showerror("Error", str(payload))
        except queue.Empty:
            pass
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
            if upd.processed > 0 and upd.processed < upd.total and rate > 0:
                eta = (upd.total - upd.processed) / rate
                self.speed_label.configure(text=f"{rate:.1f} foto/dtk · sisa ~{eta:.0f} dtk")
            else:
                self.speed_label.configure(text=f"{rate:.1f} foto/dtk")
        else:
            self.phase_label.configure(text=upd.phase)

        self._apply_counts(upd.counts)

        if upd.message:
            self._log(upd.message)

    def _handle_done(self, summary: SessionSummary) -> None:
        self._set_running(False)
        self._refresh_open_buttons()
        if summary.csv_path:
            self._log(f"Log CSV disimpan: {summary.csv_path}")
        if summary.manifest_path:
            self._log("Undo siap digunakan jika ingin membatalkan pemindahan.")

    def _handle_undo_done(self, summary: UndoSummary) -> None:
        self._set_running(False)
        self.phase_label.configure(text="Undo selesai.")
        msg = (
            f"Undo selesai — Dikembalikan: {summary.restored}, "
            f"Lewati (sudah dihapus/hilang): {summary.skipped_missing}, "
            f"Lewati (file asal sudah ada): {summary.skipped_conflict}"
        )
        self._log(msg)
        for err in summary.errors:
            self._log(f"Peringatan Undo: {err}")
        messagebox.showinfo("Undo Selesai", msg)


def main() -> None:
    app = SortirFotoApp()
    app.mainloop()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
