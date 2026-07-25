"""
RAN KPI Mailer — simple smart GUI

Flow: paste sites → Analyze → review findings/comments → Confirm → Send
"""

from __future__ import annotations

import logging
import os
import threading
import traceback
import tkinter as tk
from datetime import date, timedelta
from tkinter import messagebox, scrolledtext, ttk
from typing import Callable, List, Optional, Sequence

import config
from analysis import (
    analyze_kpi_dips,
    build_auto_observations,
    findings_confirm_block,
    findings_summary,
)
from email_builder import (
    build_email_html,
    build_email_text,
    format_greeting,
    prepare_report_package,
    send_kpi_email,
)
from kpi_query import aggregate_for_charts, fetch_kpis, parse_sites, site_lines_for_email
from recipients import (
    get_group_member_counts,
    list_available_groups,
    preview_groups_breakdown,
    preview_recipients,
    resolve_recipients,
)
from sanitize import (
    friendly_error,
    sanitize_comment,
    sanitize_date_range,
    sanitize_subject,
)
from scorecard import scorecard_to_html, scorecard_to_text

LOGGER = logging.getLogger("ran_kpi.gui")

BG = "#eef2f6"
CARD = "#ffffff"
HEADER = "#0b3a53"
ACCENT = "#0c6b58"
MUTED = "#5a6a7a"
OK = "#0c6b58"
WARN = "#a15c00"
ERR = "#b42318"


def setup_logging() -> None:
    os.makedirs(config.LOGS_DIR, exist_ok=True)
    log_file = os.path.join(config.LOGS_DIR, f"ran_kpi_{date.today().strftime('%Y%m%d')}.log")
    if logging.getLogger().handlers:
        return
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[
            logging.FileHandler(log_file, encoding="utf-8"),
            logging.StreamHandler(),
        ],
    )


class CommentEditorWindow(tk.Toplevel):
    """Popup to edit mail Observations before send."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        initial: str,
        auto_text: str,
        on_save: Callable[[str], None],
    ) -> None:
        super().__init__(parent)
        self.title("Edit Observations")
        self.geometry("620x420")
        self.minsize(520, 360)
        self.configure(bg=CARD)
        self.transient(parent)
        self.grab_set()

        self._auto_text = auto_text or config.DEFAULT_OBSERVATIONS
        self._on_save = on_save

        frm = ttk.Frame(self, style="Card.TFrame", padding=12)
        frm.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            frm,
            text="Observations (bullets under Observations: in the mail)",
            style="Body.TLabel",
        ).pack(anchor="w")
        ttk.Label(
            frm,
            text="Only high-critical issues are auto-filled. Edit freely before send.",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(2, 8))

        self.editor = scrolledtext.ScrolledText(frm, height=14, wrap=tk.WORD, font=("Segoe UI", 10))
        self.editor.pack(fill=tk.BOTH, expand=True)
        self.editor.insert("1.0", initial or config.DEFAULT_OBSERVATIONS)

        btns = ttk.Frame(frm, style="Card.TFrame")
        btns.pack(fill=tk.X, pady=(10, 0))
        ttk.Button(btns, text="Save", style="Primary.TButton", command=self._save).pack(side=tk.RIGHT)
        ttk.Button(btns, text="Cancel", style="Ghost.TButton", command=self.destroy).pack(side=tk.RIGHT, padx=(0, 8))
        ttk.Button(btns, text="Reset to auto", style="Ghost.TButton", command=self._reset_auto).pack(side=tk.LEFT)
        ttk.Button(btns, text="Use normal OK text", style="Ghost.TButton", command=self._use_normal).pack(
            side=tk.LEFT, padx=(8, 0)
        )

        self.editor.focus_set()
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def _reset_auto(self) -> None:
        self.editor.delete("1.0", tk.END)
        self.editor.insert("1.0", self._auto_text)

    def _use_normal(self) -> None:
        self.editor.delete("1.0", tk.END)
        self.editor.insert("1.0", config.DEFAULT_OBSERVATIONS)

    def _save(self) -> None:
        text = self.editor.get("1.0", tk.END).strip()
        self._on_save(text or config.DEFAULT_OBSERVATIONS)
        self.destroy()


class RecipientGroupPickerWindow(tk.Toplevel):
    """Pick any DB group(s) for production mail."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        initial_selected: Sequence[str],
        on_save: Callable[[List[str]], None],
    ) -> None:
        super().__init__(parent)
        self.title("Select recipient groups (from DB)")
        self.geometry("720x520")
        self.minsize(600, 440)
        self.configure(bg=CARD)
        self.transient(parent)
        self.grab_set()

        self._on_save = on_save
        self._group_vars: dict[str, tk.BooleanVar] = {}
        self._all_groups: List[str] = []
        self._counts: dict[str, int] = {}

        frm = ttk.Frame(self, style="Card.TFrame", padding=12)
        frm.pack(fill=tk.BOTH, expand=True)

        ttk.Label(frm, text="Choose one or more groups from CONFIG_DATA", style="Body.TLabel").pack(anchor="w")
        ttk.Label(
            frm,
            text="Production mail goes to all active emails in the selected group(s).",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(2, 8))

        body = ttk.Frame(frm, style="Card.TFrame")
        body.pack(fill=tk.BOTH, expand=True)
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        left = ttk.LabelFrame(body, text="Groups", style="Card.TLabelframe", padding=8)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        self.status_var = tk.StringVar(value="Loading groups from database…")
        ttk.Label(left, textvariable=self.status_var, style="Muted.TLabel").pack(anchor="w", pady=(0, 6))

        list_wrap = ttk.Frame(left, style="Card.TFrame")
        list_wrap.pack(fill=tk.BOTH, expand=True)
        self.group_canvas = tk.Canvas(list_wrap, bg="#f8fafc", highlightthickness=0)
        group_scroll = ttk.Scrollbar(list_wrap, orient=tk.VERTICAL, command=self.group_canvas.yview)
        self.group_inner = ttk.Frame(self.group_canvas, style="Card.TFrame")
        self.group_inner.bind(
            "<Configure>",
            lambda e: self.group_canvas.configure(scrollregion=self.group_canvas.bbox("all")),
        )
        self.group_canvas.create_window((0, 0), window=self.group_inner, anchor="nw")
        self.group_canvas.configure(yscrollcommand=group_scroll.set)
        self.group_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        group_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        right = ttk.LabelFrame(body, text="Preview", style="Card.TLabelframe", padding=8)
        right.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        self.preview_box = scrolledtext.ScrolledText(
            right, height=16, wrap=tk.WORD, font=("Consolas", 9), state=tk.DISABLED
        )
        self.preview_box.pack(fill=tk.BOTH, expand=True)

        tools = ttk.Frame(left, style="Card.TFrame")
        tools.pack(fill=tk.X, pady=(8, 0))
        ttk.Button(tools, text="Refresh DB", style="Ghost.TButton", command=self._load_groups).pack(side=tk.LEFT)
        ttk.Button(tools, text="Select all", style="Ghost.TButton", command=self._select_all).pack(
            side=tk.LEFT, padx=(6, 0)
        )
        ttk.Button(tools, text="Clear", style="Ghost.TButton", command=self._clear_all).pack(
            side=tk.LEFT, padx=(6, 0)
        )

        btns = ttk.Frame(frm, style="Card.TFrame")
        btns.pack(fill=tk.X, pady=(10, 0))
        ttk.Button(btns, text="Use selected groups", style="Primary.TButton", command=self._save).pack(side=tk.RIGHT)
        ttk.Button(btns, text="Cancel", style="Ghost.TButton", command=self.destroy).pack(side=tk.RIGHT, padx=(0, 8))

        self._initial_selected = set(initial_selected or [])
        self._load_groups()
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def _load_groups(self) -> None:
        self.status_var.set("Loading groups from database…")
        self.preview_box.configure(state=tk.NORMAL)
        self.preview_box.delete("1.0", tk.END)
        self.preview_box.insert("1.0", "Loading…")
        self.preview_box.configure(state=tk.DISABLED)

        def job() -> None:
            try:
                groups = list_available_groups()
                counts = get_group_member_counts(groups)
                self.after(0, lambda: self._render_groups(groups, counts))
            except Exception as exc:
                self.after(0, lambda: self.status_var.set(f"DB error: {exc}"))

        threading.Thread(target=job, daemon=True).start()

    def _render_groups(self, groups: List[str], counts: dict[str, int]) -> None:
        for child in self.group_inner.winfo_children():
            child.destroy()
        self._group_vars.clear()
        self._all_groups = groups
        self._counts = counts

        for name in groups:
            n = counts.get(name, 0)
            var = tk.BooleanVar(value=name in self._initial_selected)
            self._group_vars[name] = var
            cb = ttk.Checkbutton(
                self.group_inner,
                text=f"{name}  ({n})",
                variable=var,
                command=self._refresh_preview,
            )
            cb.pack(anchor="w", pady=2)

        self.status_var.set(f"{len(groups)} group(s) loaded from database")
        self._refresh_preview()

    def _selected(self) -> List[str]:
        return [n for n, v in self._group_vars.items() if v.get()]

    def _select_all(self) -> None:
        for var in self._group_vars.values():
            var.set(True)
        self._refresh_preview()

    def _clear_all(self) -> None:
        for var in self._group_vars.values():
            var.set(False)
        self._refresh_preview()

    def _refresh_preview(self) -> None:
        selected = self._selected()
        extra_to = ""
        extra_cc = ""
        try:
            to_list, cc_list, summary = preview_recipients(
                selected_groups=selected,
                extra_to=extra_to,
                extra_cc=extra_cc,
                test_mode=False,
            )
            lines = [summary, "", f"TO ({len(to_list)}):"]
            lines.extend(f"  {e}" for e in to_list[:50])
            if len(to_list) > 50:
                lines.append(f"  … +{len(to_list) - 50} more")
            if cc_list:
                lines.extend(["", f"CC ({len(cc_list)}):"])
                lines.extend(f"  {e}" for e in cc_list[:30])
            text = "\n".join(lines)
        except Exception as exc:
            text = f"Could not preview recipients:\n{exc}"

        self.preview_box.configure(state=tk.NORMAL)
        self.preview_box.delete("1.0", tk.END)
        self.preview_box.insert("1.0", text)
        self.preview_box.configure(state=tk.DISABLED)

    def _save(self) -> None:
        selected = self._selected()
        if not selected:
            messagebox.showwarning("No groups", "Select at least one group for production.")
            return
        self._on_save(selected)
        self.destroy()


class RecipientGroupPickerWindowSimple(tk.Toplevel):
    """Clean DB group picker: checkboxes + search + live recipients preview."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        initial_selected: Sequence[str],
        on_save: Callable[[List[str]], None],
        test_mode: bool,
    ) -> None:
        super().__init__(parent)
        self.title("Select recipient groups (from DB)")
        self.geometry("920x580")
        self.minsize(780, 460)
        self.configure(bg=CARD)
        self.transient(parent)
        self.grab_set()

        self._on_save = on_save
        self._main_test_mode = bool(test_mode)

        self._all_groups: List[str] = []
        self._counts: dict[str, int] = {}
        self._group_vars: dict[str, tk.BooleanVar] = {}
        self._initial_selected = set(initial_selected or [])
        self._preview_job_id: Optional[str] = None

        frm = ttk.Frame(self, style="Card.TFrame", padding=12)
        frm.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            frm,
            text="Pick one or more DB groups for Production mail.",
            style="Body.TLabel",
        ).pack(anchor="w")
        ttk.Label(
            frm,
            text="Tick the groups you want — recipients update on the right as you select.",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(2, 4))

        if self._main_test_mode:
            ttk.Label(
                frm,
                text="Note: TEST mode is ON in main window — mail goes to TEST until you turn TEST off.",
                style="Muted.TLabel",
            ).pack(anchor="w", pady=(0, 6))

        body = ttk.Frame(frm, style="Card.TFrame")
        body.pack(fill=tk.BOTH, expand=True, pady=(6, 0))
        body.columnconfigure(0, weight=2)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        left = ttk.LabelFrame(body, text="Groups (tick to select)", style="Card.TLabelframe", padding=8)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))

        top_search = ttk.Frame(left, style="Card.TFrame")
        top_search.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(top_search, text="Search:", style="Muted.TLabel").pack(side=tk.LEFT)
        self._search_var = tk.StringVar(value="")
        self.search_entry = ttk.Entry(top_search, textvariable=self._search_var)
        self.search_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(8, 0))
        self.search_entry.bind("<KeyRelease>", lambda _e: self._apply_filter())

        self.status_var = tk.StringVar(value="Loading groups from database...")
        ttk.Label(left, textvariable=self.status_var, style="Muted.TLabel").pack(anchor="w", pady=(0, 4))

        list_wrap = ttk.Frame(left, style="Card.TFrame")
        list_wrap.pack(fill=tk.BOTH, expand=True)
        self.group_canvas = tk.Canvas(list_wrap, bg="#f8fafc", highlightthickness=0)
        group_scroll = ttk.Scrollbar(list_wrap, orient=tk.VERTICAL, command=self.group_canvas.yview)
        self.group_inner = ttk.Frame(self.group_canvas, style="Card.TFrame")
        self.group_inner.bind(
            "<Configure>",
            lambda e: self.group_canvas.configure(scrollregion=self.group_canvas.bbox("all")),
        )
        self.group_canvas.create_window((0, 0), window=self.group_inner, anchor="nw")
        self.group_canvas.configure(yscrollcommand=group_scroll.set)
        self.group_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        group_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        tools = ttk.Frame(left, style="Card.TFrame")
        tools.pack(fill=tk.X, pady=(8, 0))
        ttk.Button(tools, text="Defaults", style="Ghost.TButton", command=self._select_defaults).pack(
            side=tk.LEFT
        )
        ttk.Button(tools, text="Select all", style="Ghost.TButton", command=self._select_all).pack(
            side=tk.LEFT, padx=(8, 0)
        )
        ttk.Button(tools, text="Clear", style="Ghost.TButton", command=self._clear_all).pack(
            side=tk.LEFT, padx=(8, 0)
        )

        right = ttk.LabelFrame(body, text="Recipients preview", style="Card.TLabelframe", padding=8)
        right.grid(row=0, column=1, sticky="nsew")
        self.preview_box = scrolledtext.ScrolledText(
            right, height=22, wrap=tk.WORD, font=("Consolas", 9), state=tk.DISABLED
        )
        self.preview_box.pack(fill=tk.BOTH, expand=True)

        btns = ttk.Frame(frm, style="Card.TFrame")
        btns.pack(fill=tk.X, pady=(10, 0))
        ttk.Button(btns, text="Cancel", style="Ghost.TButton", command=self.destroy).pack(
            side=tk.RIGHT, padx=(0, 8)
        )
        ttk.Button(btns, text="Use selected groups", style="Primary.TButton", command=self._save).pack(
            side=tk.RIGHT
        )

        self._load_groups()
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def _load_groups(self) -> None:
        self.status_var.set("Loading groups from database...")
        self._set_preview_text("Loading groups and recipients...")

        def job() -> None:
            try:
                groups = list_available_groups()
                counts = get_group_member_counts(groups)
                self.after(0, lambda: self._render_groups(groups, counts))
            except Exception as exc:
                self.after(0, lambda: self.status_var.set(f"DB error: {exc}"))

        threading.Thread(target=job, daemon=True).start()

    def _render_groups(self, groups: List[str], counts: dict[str, int]) -> None:
        self._all_groups = groups
        self._counts = counts
        self._group_vars.clear()
        for child in self.group_inner.winfo_children():
            child.destroy()

        for name in groups:
            n = counts.get(name, 0)
            var = tk.BooleanVar(value=name in self._initial_selected)
            self._group_vars[name] = var
            row = ttk.Frame(self.group_inner, style="Card.TFrame")
            row.pack(anchor="w", fill=tk.X, pady=2)
            cb = ttk.Checkbutton(
                row,
                text=f"{name}   ({n} member{'s' if n != 1 else ''})",
                variable=var,
                command=self._schedule_preview_refresh,
            )
            cb.pack(anchor="w")

        self._apply_filter()
        self._schedule_preview_refresh()

    def _apply_filter(self) -> None:
        q = (self._search_var.get() or "").strip().upper()
        visible = 0
        for child in self.group_inner.winfo_children():
            if not isinstance(child, ttk.Frame):
                continue
            cb = None
            for w in child.winfo_children():
                if isinstance(w, ttk.Checkbutton):
                    cb = w
                    break
            if cb is None:
                continue
            text = str(cb.cget("text"))
            name = text.split("   (", 1)[0]
            show = (not q) or (q in name.upper())
            if show:
                child.pack(anchor="w", fill=tk.X, pady=2)
                visible += 1
            else:
                child.pack_forget()

        selected = self._selected()
        self.status_var.set(
            f"{len(self._all_groups)} group(s) in DB | {visible} shown | {len(selected)} selected"
        )

    def _selected(self) -> List[str]:
        return sorted([n for n, v in self._group_vars.items() if v.get()])

    def _select_all(self) -> None:
        for var in self._group_vars.values():
            var.set(True)
        self._schedule_preview_refresh()

    def _clear_all(self) -> None:
        for var in self._group_vars.values():
            var.set(False)
        self._schedule_preview_refresh()

    def _select_defaults(self) -> None:
        defaults = set(getattr(config, "DEFAULT_PRODUCTION_GROUPS", []))
        for name, var in self._group_vars.items():
            var.set(name in defaults)
        self._schedule_preview_refresh()

    def _schedule_preview_refresh(self) -> None:
        selected = self._selected()
        visible = sum(
            1
            for child in self.group_inner.winfo_children()
            if child.winfo_manager()
        )
        self.status_var.set(
            f"{len(self._all_groups)} group(s) in DB | {visible} shown | {len(selected)} selected"
        )
        if self._preview_job_id is not None:
            try:
                self.after_cancel(self._preview_job_id)
            except Exception:
                pass
        self._preview_job_id = self.after(200, self._refresh_preview_async)

    def _refresh_preview_async(self) -> None:
        selected = self._selected()
        if not selected:
            self._set_preview_text(
                "No groups selected.\n\n"
                "Tick one or more groups on the left to see who will receive the mail."
            )
            return

        self._set_preview_text(
            "Loading recipients...\n\n"
            f"Selected: {', '.join(selected)}"
        )

        def job() -> None:
            try:
                to_list, cc_list, per_group = preview_groups_breakdown(selected)
                lines = [
                    f"Selected groups ({len(selected)}): {', '.join(selected)}",
                    f"Total unique recipients: {len(to_list)} TO, {len(cc_list)} CC",
                    "",
                ]
                for g in selected:
                    emails = per_group.get(g, [])
                    lines.append(f"{g} ({len(emails)}):")
                    if emails:
                        lines.extend(f"  {e}" for e in emails[:15])
                        if len(emails) > 15:
                            lines.append(f"  ... +{len(emails) - 15} more")
                    else:
                        lines.append("  (no active emails in this group)")
                    lines.append("")

                lines.append(f"Combined TO ({len(to_list)}):")
                lines.extend(f"  {e}" for e in to_list[:25])
                if len(to_list) > 25:
                    lines.append(f"  ... +{len(to_list) - 25} more")
                if cc_list:
                    lines.append("")
                    lines.append(f"CC ({len(cc_list)}):")
                    lines.extend(f"  {e}" for e in cc_list[:15])
                text = "\n".join(lines)
            except Exception as exc:
                text = f"Could not load recipients:\n{exc}"
            self.after(0, lambda: self._set_preview_text(text))

        threading.Thread(target=job, daemon=True).start()

    def _set_preview_text(self, text: str) -> None:
        self.preview_box.configure(state=tk.NORMAL)
        self.preview_box.delete("1.0", tk.END)
        self.preview_box.insert("1.0", text)
        self.preview_box.configure(state=tk.DISABLED)

    def _save(self) -> None:
        selected = self._selected()
        if not selected:
            messagebox.showwarning("No groups", "Select at least one group for production.")
            return
        self._on_save(selected)
        self.destroy()


class RanKpiApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("RAN KPI Mailer")
        self.geometry("1040x780")
        self.minsize(920, 700)
        self.configure(bg=BG)

        self._busy = False
        self._group_vars: dict[str, tk.BooleanVar] = {}
        self._selected_groups: List[str] = list(getattr(config, "DEFAULT_PRODUCTION_GROUPS", ["NPM GURU"]))
        self._ready_package: Optional[dict] = None  # built after Analyze
        self._last_auto_comment: str = config.DEFAULT_OBSERVATIONS

        self._setup_style()
        self._build_ui()
        self._set_days_back(7)
        self._load_default_sites()
        self._set_status("ready", "Paste sites → Analyze → review → Confirm & Send")

    def _setup_style(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("App.TFrame", background=BG)
        style.configure("Card.TFrame", background=CARD)
        style.configure("Card.TLabelframe", background=CARD, foreground="#123")
        style.configure("Card.TLabelframe.Label", background=CARD, foreground="#123", font=("Segoe UI", 10, "bold"))
        style.configure("Muted.TLabel", background=CARD, foreground=MUTED, font=("Segoe UI", 9))
        style.configure("Body.TLabel", background=CARD, foreground="#123", font=("Segoe UI", 9))
        style.configure("Status.TLabel", background=BG, foreground=MUTED, font=("Segoe UI", 9))
        style.configure("OK.TLabel", background=BG, foreground=OK, font=("Segoe UI", 9, "bold"))
        style.configure("WARN.TLabel", background=BG, foreground=WARN, font=("Segoe UI", 9, "bold"))
        style.configure("ERR.TLabel", background=BG, foreground=ERR, font=("Segoe UI", 9, "bold"))
        style.configure("Primary.TButton", font=("Segoe UI", 10, "bold"), padding=(16, 9))
        style.configure("Ghost.TButton", font=("Segoe UI", 9), padding=(10, 7))
        style.configure("TCheckbutton", background=CARD, font=("Segoe UI", 9))
        style.configure("Horizontal.TProgressbar", troughcolor="#dde3ea", background=ACCENT)

    def _build_ui(self) -> None:
        header = tk.Frame(self, bg=HEADER, height=64)
        header.pack(fill=tk.X)
        header.pack_propagate(False)
        tk.Label(header, text="RAN KPI Mailer", bg=HEADER, fg="#fff", font=("Segoe UI", 15, "bold")).pack(
            side=tk.LEFT, padx=16, pady=(12, 0)
        )
        tk.Label(
            header,
            text="Analyze degradation  ·  Confirm  ·  Send",
            bg=HEADER,
            fg="#b7c9d6",
            font=("Segoe UI", 9),
        ).pack(side=tk.LEFT, padx=(10, 0), pady=(18, 0))

        root = ttk.Frame(self, style="App.TFrame", padding=12)
        root.pack(fill=tk.BOTH, expand=True)

        status = ttk.Frame(root, style="App.TFrame")
        status.pack(fill=tk.X, pady=(0, 8))
        self.status_var = tk.StringVar(value="Ready")
        self.status_label = ttk.Label(status, textvariable=self.status_var, style="Status.TLabel")
        self.status_label.pack(side=tk.LEFT)
        self.progress = ttk.Progressbar(status, mode="indeterminate", length=160)
        self.progress.pack(side=tk.RIGHT)

        mid = ttk.Frame(root, style="App.TFrame")
        mid.pack(fill=tk.BOTH, expand=True)
        mid.columnconfigure(0, weight=1)
        mid.columnconfigure(1, weight=1)
        mid.rowconfigure(0, weight=1)

        left = ttk.Frame(mid, style="App.TFrame")
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        right = ttk.Frame(mid, style="App.TFrame")
        right.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

        self._build_input_card(left)
        self._build_mail_card(right)

        actions = ttk.Frame(root, style="App.TFrame")
        actions.pack(fill=tk.X, pady=(8, 0))

        self.btn_analyze = ttk.Button(
            actions, text="1. Analyze KPIs", style="Primary.TButton", command=self.on_analyze
        )
        self.btn_analyze.pack(side=tk.LEFT)

        self.btn_send = ttk.Button(
            actions, text="2. Confirm & Send", style="Primary.TButton", command=self.on_confirm_send
        )
        self.btn_send.pack(side=tk.LEFT, padx=(8, 0))
        self.btn_send.configure(state=tk.DISABLED)

        self.btn_preview = ttk.Button(
            actions, text="Save preview only", style="Ghost.TButton", command=self.on_preview
        )
        self.btn_preview.pack(side=tk.LEFT, padx=(8, 0))
        self.btn_preview.configure(state=tk.DISABLED)

        ttk.Button(actions, text="Check recipients", style="Ghost.TButton", command=self.on_check_recipients).pack(
            side=tk.LEFT, padx=(8, 0)
        )
        ttk.Button(
            actions, text="Edit comment…", style="Ghost.TButton", command=self._open_comment_editor
        ).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(
            actions, text="Open sample report", style="Ghost.TButton", command=self.on_open_sample_report
        ).pack(side=tk.LEFT, padx=(8, 0))

        self._build_review_card(root)

        log = ttk.LabelFrame(root, text="Activity", style="Card.TLabelframe", padding=6)
        log.pack(fill=tk.BOTH, expand=False, pady=(8, 0))
        self.log_box = scrolledtext.ScrolledText(
            log, height=7, wrap=tk.WORD, state=tk.DISABLED, font=("Consolas", 9),
            bg="#101820", fg="#d7e2ec", relief=tk.FLAT,
        )
        self.log_box.pack(fill=tk.BOTH, expand=True)
        self.log_box.tag_configure("ok", foreground="#7ddea5")
        self.log_box.tag_configure("err", foreground="#ff8e8e")
        self.log_box.tag_configure("warn", foreground="#ffd27a")
        self.log_box.tag_configure("info", foreground="#d7e2ec")

    def _card(self, parent, title: str, *, expand: bool = True) -> ttk.LabelFrame:
        frm = ttk.LabelFrame(parent, text=title, style="Card.TLabelframe", padding=10)
        if expand:
            frm.pack(fill=tk.BOTH, expand=True, pady=(0, 8))
        else:
            frm.pack(fill=tk.X, expand=False, pady=(0, 8))
        return frm

    def _build_input_card(self, parent) -> None:
        card = self._card(parent, "Sites & period")
        ttk.Label(card, text="Paste site IDs (one per line)", style="Muted.TLabel").pack(anchor="w")
        self.sites_text = scrolledtext.ScrolledText(card, height=10, wrap=tk.WORD, font=("Consolas", 10))
        self.sites_text.pack(fill=tk.BOTH, expand=True, pady=(4, 4))
        self.sites_count = ttk.Label(card, text="0 sites", style="Muted.TLabel")
        self.sites_count.pack(anchor="w")
        self.sites_text.bind("<<Modified>>", self._on_sites_modified)

        row = ttk.Frame(card, style="Card.TFrame")
        row.pack(fill=tk.X, pady=(8, 0))
        ttk.Button(row, text="Sample sites", style="Ghost.TButton", command=self._load_default_sites).pack(side=tk.LEFT)
        ttk.Button(row, text="Clear", style="Ghost.TButton", command=self._clear_sites).pack(side=tk.LEFT, padx=(6, 0))

        dates = ttk.Frame(card, style="Card.TFrame")
        dates.pack(fill=tk.X, pady=(10, 0))
        ttk.Label(dates, text="From", style="Body.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(dates, text="To", style="Body.TLabel").grid(row=0, column=1, sticky="w", padx=(12, 0))
        self.date_from = ttk.Entry(dates, width=14)
        self.date_from.grid(row=1, column=0, sticky="w", pady=(2, 0))
        self.date_to = ttk.Entry(dates, width=14)
        self.date_to.grid(row=1, column=1, sticky="w", padx=(12, 0), pady=(2, 0))

        quick = ttk.Frame(card, style="Card.TFrame")
        quick.pack(fill=tk.X, pady=(8, 0))
        for label, days in (("3 days", 3), ("7 days", 7), ("14 days", 14)):
            ttk.Button(quick, text=label, style="Ghost.TButton", command=lambda d=days: self._set_days_back(d)).pack(
                side=tk.LEFT, padx=(0, 6)
            )

        # Comments only check hours AFTER this activity (pre-activity ignored)
        act = ttk.LabelFrame(card, text="Activity (comments after this only)", style="Card.TLabelframe", padding=8)
        act.pack(fill=tk.X, pady=(10, 0))
        ttk.Label(
            act,
            text="Pre-activity / older days are for charts only — not commented as impact",
            style="Muted.TLabel",
        ).pack(anchor="w")
        act_row = ttk.Frame(act, style="Card.TFrame")
        act_row.pack(fill=tk.X, pady=(6, 0))
        ttk.Label(act_row, text="Activity date", style="Body.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(act_row, text="Hour (0–23)", style="Body.TLabel").grid(row=0, column=1, sticky="w", padx=(12, 0))
        self.activity_date = ttk.Entry(act_row, width=14)
        self.activity_date.grid(row=1, column=0, sticky="w", pady=(2, 0))
        self.activity_hour = ttk.Entry(act_row, width=6)
        self.activity_hour.grid(row=1, column=1, sticky="w", padx=(12, 0), pady=(2, 0))
        self.activity_hour.insert(0, "5")
        ttk.Label(
            act,
            text="Default 5 = maintenance 00-05, check from 05:00 onward",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(4, 0))

    def _build_mail_card(self, parent) -> None:
        card = self._card(parent, "Recipients & subject")
        self.test_mode = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            card,
            text="TEST mode (sends only to DB group TEST)",
            variable=self.test_mode,
            command=self._on_test_toggle,
        ).pack(anchor="w")

        prod_row = ttk.Frame(card, style="Card.TFrame")
        prod_row.pack(fill=tk.X, pady=(10, 0))
        ttk.Label(prod_row, text="Production groups (from DB)", style="Body.TLabel").pack(anchor="w")
        self.groups_summary = ttk.Label(
            prod_row,
            text=self._groups_summary_text(),
            style="Muted.TLabel",
            wraplength=420,
        )
        self.groups_summary.pack(anchor="w", pady=(4, 0))
        ttk.Button(
            prod_row,
            text="Select groups from DB…",
            style="Primary.TButton",
            command=self._open_group_picker,
        ).pack(anchor="w", pady=(6, 0))

        self.advanced_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            card,
            text="Advanced: add extra TO/CC (optional)",
            variable=self.advanced_var,
            command=self._toggle_advanced_recipients,
        ).pack(anchor="w", pady=(8, 0))

        self.advanced_frame = ttk.LabelFrame(
            card, text="Advanced (optional)", style="Card.TLabelframe", padding=8
        )
        self.advanced_frame.pack_forget()

        ttk.Label(self.advanced_frame, text="Extra TO (optional)", style="Muted.TLabel").pack(
            anchor="w", pady=(0, 2)
        )
        self.extra_to = scrolledtext.ScrolledText(self.advanced_frame, height=2, wrap=tk.WORD, font=("Segoe UI", 9))
        self.extra_to.pack(fill=tk.X)

        ttk.Label(self.advanced_frame, text="Extra CC (optional)", style="Muted.TLabel").pack(
            anchor="w", pady=(6, 2)
        )
        self.extra_cc = scrolledtext.ScrolledText(self.advanced_frame, height=2, wrap=tk.WORD, font=("Segoe UI", 9))
        self.extra_cc.pack(fill=tk.X)

        ttk.Label(card, text="Subject", style="Muted.TLabel").pack(anchor="w", pady=(8, 2))
        self.subject = ttk.Entry(card)
        self.subject.pack(fill=tk.X)
        self.subject.insert(0, config.DEFAULT_SUBJECT)

        # Who to @-tag in the mail body (changes per migration owner)
        tag_box = ttk.LabelFrame(card, text="Tag person in mail (@)", style="Card.TLabelframe", padding=8)
        tag_box.pack(fill=tk.X, pady=(10, 0))
        ttk.Label(
            tag_box,
            text="Name to mention (not always Brenda — change when needed)",
            style="Muted.TLabel",
        ).pack(anchor="w")
        self.tag_name = ttk.Entry(tag_box)
        self.tag_name.pack(fill=tk.X, pady=(4, 0))
        self.tag_name.insert(0, config.DEFAULT_GREETING_NAME)
        self.tag_name.bind("<KeyRelease>", self._on_tag_changed)
        self.tag_preview = ttk.Label(tag_box, text="", style="Body.TLabel")
        self.tag_preview.pack(anchor="w", pady=(6, 0))
        self._on_tag_changed()

        self.recipient_hint = ttk.Label(card, text="", style="Muted.TLabel")
        self.recipient_hint.pack(anchor="w", pady=(6, 0))
        self._on_test_toggle()

    def _groups_summary_text(self) -> str:
        if not getattr(self, "_selected_groups", None):
            return "No production groups selected"
        groups = list(self._selected_groups)
        if not groups:
            return "No production groups selected"
        return "Selected: " + ", ".join(groups)

    def _refresh_recipient_hint(self) -> None:
        if self.test_mode.get():
            self.recipient_hint.configure(text="TEST ON — mail goes only to DB group TEST")
        else:
            self.recipient_hint.configure(text="PRODUCTION — " + self._groups_summary_text())

    def _open_group_picker(self) -> None:
        """Open DB group picker (any active CONFIG_DATA groups)."""

        def on_save(groups: List[str]) -> None:
            self._selected_groups = list(groups)
            if hasattr(self, "groups_summary"):
                self.groups_summary.configure(text=self._groups_summary_text())
            self._refresh_recipient_hint()
            self._invalidate_package()
            self.log(f"Production groups selected: {', '.join(groups)}", tag="ok")

        RecipientGroupPickerWindowSimple(
            self,
            initial_selected=getattr(self, "_selected_groups", []),
            on_save=on_save,
            test_mode=self.test_mode.get(),
        )

    def _build_review_card(self, parent) -> None:
        card = self._card(parent, "Observations (mail comments)", expand=False)
        self.findings_var = tk.StringVar(value="Run Analyze — comments appear only when there is a real issue.")
        ttk.Label(card, textvariable=self.findings_var, style="Muted.TLabel").pack(anchor="w")

        preview_row = ttk.Frame(card, style="Card.TFrame")
        preview_row.pack(fill=tk.X, pady=(8, 0))
        self.comment_preview = tk.Text(
            preview_row, height=3, wrap=tk.WORD, font=("Segoe UI", 9),
            bg="#f8fafc", relief=tk.FLAT, padx=8, pady=6,
        )
        self.comment_preview.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.comment_preview.insert("1.0", config.DEFAULT_OBSERVATIONS)
        self.comment_preview.configure(state=tk.DISABLED)

        ttk.Button(
            preview_row, text="Edit comment…", style="Primary.TButton", command=self._open_comment_editor
        ).pack(side=tk.RIGHT, padx=(8, 0))

        # Hidden store — synced with editor window
        self.comment = scrolledtext.ScrolledText(card, height=1)
        self.comment.pack_forget()
        self.comment.insert("1.0", config.DEFAULT_OBSERVATIONS)

    def _open_comment_editor(self) -> None:
        current = self.comment.get("1.0", tk.END).strip()
        auto = self._last_auto_comment or config.DEFAULT_OBSERVATIONS

        def on_save(text: str) -> None:
            self._set_comment(text)
            self.log("Observations updated", tag="ok")

        CommentEditorWindow(self, initial=current, auto_text=auto, on_save=on_save)

    def _refresh_comment_preview(self) -> None:
        text = self.comment.get("1.0", tk.END).strip() or config.DEFAULT_OBSERVATIONS
        self.comment_preview.configure(state=tk.NORMAL)
        self.comment_preview.delete("1.0", tk.END)
        self.comment_preview.insert("1.0", text)
        self.comment_preview.configure(state=tk.DISABLED)

    # helpers
    def _set_days_back(self, days: int) -> None:
        today = date.today()
        start = today - timedelta(days=days)
        self.date_from.delete(0, tk.END)
        self.date_from.insert(0, start.isoformat())
        self.date_to.delete(0, tk.END)
        self.date_to.insert(0, today.isoformat())
        # Default: activity = last day of window at 00:00
        self.activity_date.delete(0, tk.END)
        self.activity_date.insert(0, today.isoformat())
        self.activity_hour.delete(0, tk.END)
        self.activity_hour.insert(0, "5")
        self._invalidate_package()

    def _load_default_sites(self) -> None:
        self.sites_text.delete("1.0", tk.END)
        self.sites_text.insert("1.0", "\n".join(config.DEFAULT_SITE_IDS))
        self._refresh_site_count()
        self._invalidate_package()

    def _clear_sites(self) -> None:
        self.sites_text.delete("1.0", tk.END)
        self._refresh_site_count()
        self._invalidate_package()

    def _on_sites_modified(self, _e=None) -> None:
        try:
            self.sites_text.edit_modified(False)
        except Exception:
            pass
        self._refresh_site_count()
        self._invalidate_package()

    def _refresh_site_count(self) -> None:
        n = len(parse_sites(self.sites_text.get("1.0", tk.END)))
        self.sites_count.configure(text=f"{n} site ID(s)")

    def _on_tag_changed(self, _e=None) -> None:
        greeting = format_greeting(self.tag_name.get())
        self.tag_preview.configure(text=f"Mail will start:  {greeting}")

    def _current_greeting(self) -> str:
        return format_greeting(self.tag_name.get())

    def _on_test_toggle(self) -> None:
        self._refresh_recipient_hint()
        self._invalidate_package()

    def _toggle_advanced_recipients(self) -> None:
        # Keep the main screen simple; extra recipients are hidden by default.
        if self.advanced_var.get():
            self.advanced_frame.pack(fill=tk.X, pady=(8, 0))
        else:
            self.advanced_frame.pack_forget()

    def _invalidate_package(self) -> None:
        self._ready_package = None
        if hasattr(self, "btn_send"):
            self.btn_send.configure(state=tk.DISABLED)
        if hasattr(self, "btn_preview"):
            self.btn_preview.configure(state=tk.DISABLED)

    def _set_status(self, kind: str, msg: str) -> None:
        self.status_var.set(msg)
        style = {"ready": "Status.TLabel", "run": "WARN.TLabel", "ok": "OK.TLabel", "err": "ERR.TLabel"}.get(
            kind, "Status.TLabel"
        )
        self.status_label.configure(style=style)

    def log(self, msg: str, *, tag: str = "info") -> None:
        LOGGER.info(msg)
        self.log_box.configure(state=tk.NORMAL)
        self.log_box.insert(tk.END, msg + "\n", tag)
        self.log_box.see(tk.END)
        self.log_box.configure(state=tk.DISABLED)

    def _selected_groups(self) -> List[str]:
        return [n for n, v in self._group_vars.items() if v.get()]

    def _read_activity_hour(self) -> int:
        try:
            h = int(str(self.activity_hour.get()).strip())
        except Exception:
            h = 0
        return max(0, min(23, h))

    def _read_form(self) -> dict:
        site_ids = parse_sites(self.sites_text.get("1.0", tk.END))
        if not site_ids:
            raise ValueError("Paste at least one site ID (e.g. DAR125).")
        d_from, d_to = sanitize_date_range(self.date_from.get(), self.date_to.get())
        act_raw = (self.activity_date.get() or "").strip() or d_to
        # Activity date must fall inside the fetched chart window
        try:
            act_day, _ = sanitize_date_range(act_raw, act_raw)
        except Exception:
            act_day = d_to
        return {
            "site_ids": site_ids,
            "sites": site_lines_for_email(site_ids),
            "date_from": d_from,
            "date_to": d_to,
            "activity_date": act_day,
            "activity_hour": self._read_activity_hour(),
            "comment": sanitize_comment(self.comment.get("1.0", tk.END), config.DEFAULT_OBSERVATIONS),
            "subject": sanitize_subject(self.subject.get(), config.DEFAULT_SUBJECT),
            "greeting": self._current_greeting(),
            "tag_name": (self.tag_name.get() or "").strip() or config.DEFAULT_GREETING_NAME,
            "extra_to": self.extra_to.get("1.0", tk.END),
            "extra_cc": self.extra_cc.get("1.0", tk.END),
            "test_mode": bool(self.test_mode.get()),
            "groups": list(getattr(self, "_selected_groups", [])),
        }

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        state = tk.DISABLED if busy else tk.NORMAL
        self.btn_analyze.configure(state=state)
        if not busy and self._ready_package:
            self.btn_send.configure(state=tk.NORMAL)
            self.btn_preview.configure(state=tk.NORMAL)
        elif busy:
            self.btn_send.configure(state=tk.DISABLED)
            self.btn_preview.configure(state=tk.DISABLED)
        if busy:
            self.progress.start(10)
        else:
            self.progress.stop()

    def _run_async(self, fn: Callable[[], None], *, busy_msg: str) -> None:
        if self._busy:
            messagebox.showinfo("Busy", "Please wait for the current job to finish.")
            return

        def worker() -> None:
            self.after(0, lambda: self._set_busy(True))
            self.after(0, lambda: self._set_status("run", busy_msg))
            try:
                fn()
            except Exception as exc:
                LOGGER.exception("Job failed")
                nice = friendly_error(exc)
                self.after(0, lambda: self.log(f"ERROR: {nice}", tag="err"))
                self.after(0, lambda: self.log(traceback.format_exc(), tag="err"))
                self.after(0, lambda: self._set_status("err", "Failed — see activity log"))
                self.after(0, lambda: messagebox.showerror("Error", nice))
            finally:
                self.after(0, lambda: self._set_busy(False))

        threading.Thread(target=worker, daemon=True).start()

    def _build_package(self) -> dict:
        form = self._read_form()
        site_ids = form["site_ids"]
        d_from, d_to = form["date_from"], form["date_to"]

        self.after(0, lambda: self.log(f"Sites ({len(site_ids)}): {', '.join(site_ids)}"))
        self.after(0, lambda: self.log(f"Period: {d_from} -> {d_to}"))
        self.after(
            0,
            lambda: self.log(
                f"Activity start (comments after): {form['activity_date']} "
                f"{form['activity_hour']:02d}:00 — earlier hours/days ignored for comments"
            ),
        )
        self.after(0, lambda: self._set_status("run", "Fetching KPIs from Ericsson…"))

        raw = fetch_kpis(site_ids, d_from, d_to)
        if raw is None or raw.empty:
            raise RuntimeError("No KPI rows returned for those site IDs / dates.")

        found = sorted(raw["RBS"].dropna().astype(str).str.upper().unique()) if "RBS" in raw.columns else []
        missing = [s for s in site_ids if s not in found]
        self.after(
            0,
            lambda: self.log(
                f"Data sites: {', '.join(found)}"
                + (f" | Missing: {', '.join(missing)}" if missing else " | All found"),
                tag="ok" if not missing else "warn",
            ),
        )

        self.after(0, lambda: self._set_status("run", "Building charts & scorecard…"))
        agg = aggregate_for_charts(raw)
        charts, xlsx, scorecard = prepare_report_package(raw, agg, required_sites=site_ids)
        chart_count = sum(len(v) for v in charts.values())

        self.after(0, lambda: self._set_status("run", "Analyzing post-activity KPIs only…"))
        findings = analyze_kpi_dips(
            raw,
            activity_date=form["activity_date"],
            activity_hour=form["activity_hour"],
        )
        comment = build_auto_observations(
            raw,
            user_comment="",
            activity_date=form["activity_date"],
            activity_hour=form["activity_hour"],
        )
        self.after(0, lambda c=comment: self._set_comment(c, auto=True))
        self.after(
            0,
            lambda: self.findings_var.set(findings_summary(findings)),
        )
        self.after(
            0,
            lambda: self.log(findings_summary(findings), tag="warn" if findings else "ok"),
        )

        to_list, cc_list = resolve_recipients(
            selected_groups=form["groups"],
            extra_to=form["extra_to"],
            extra_cc=form["extra_cc"],
            test_mode=form["test_mode"],
        )
        if not to_list:
            raise RuntimeError("No recipients. Keep TEST mode on or select groups.")

        if getattr(config, "INCLUDE_SCORECARD_IN_EMAIL", False) and scorecard is not None:
            score_html = scorecard_to_html(scorecard)
            score_text = scorecard_to_text(scorecard)
        else:
            score_html = ""
            score_text = scorecard_to_text(scorecard) if scorecard is not None else ""

        package = {
            "form": form,
            "raw": raw,
            "charts": charts,
            "xlsx": xlsx,
            "findings": findings,
            "comment": comment,
            "to_list": to_list,
            "cc_list": cc_list,
            "score_html": score_html,
            "score_text": score_text,
            "chart_count": chart_count,
            "found": found,
            "missing": missing,
        }
        return package

    def _set_comment(self, text: str, *, auto: bool = False) -> None:
        self.comment.delete("1.0", tk.END)
        self.comment.insert("1.0", text or "")
        if auto:
            self._last_auto_comment = text or config.DEFAULT_OBSERVATIONS
        self._refresh_comment_preview()

    def _send_package(self, package: dict, *, dry_run: bool) -> None:
        # Re-read editable comment/subject right before send
        comment = sanitize_comment(self.comment.get("1.0", tk.END), package["comment"])
        subject = sanitize_subject(self.subject.get(), package["form"]["subject"])
        greeting = self._current_greeting()
        form = package["form"]

        html = build_email_html(
            sites=form["sites"],
            date_from=form["date_from"],
            date_to=form["date_to"],
            comment=comment,
            charts_by_tech=package["charts"],
            scorecard_html=package["score_html"],
            greeting=greeting,
        )
        text = build_email_text(
            sites=form["sites"],
            date_from=form["date_from"],
            date_to=form["date_to"],
            comment=comment,
            scorecard_text=package["score_text"],
            greeting=greeting,
        )
        send_kpi_email(
            subject=subject,
            to_emails=package["to_list"],
            cc_emails=package["cc_list"],
            html_body=html,
            text_body=text,
            charts_by_tech=package["charts"],
            attachment_path=package["xlsx"],
            dry_run=dry_run,
        )

    # actions
    def on_analyze(self) -> None:
        def job() -> None:
            package = self._build_package()
            self._ready_package = package
            findings = package["findings"]
            msg = (
                f"Ready to send — {package['chart_count']} charts, "
                f"{len(package['to_list'])} TO, "
                f"{len(findings)} degradation(s)"
            )
            self.after(0, lambda: self._set_status("ok", msg))
            self.after(0, lambda: self.log(
                f"Analyze complete | charts={package['chart_count']} | "
                f"TO={len(package['to_list'])} | findings={len(findings)}",
                tag="ok",
            ))
            self.after(0, lambda: self.btn_send.configure(state=tk.NORMAL))
            self.after(0, lambda: self.btn_preview.configure(state=tk.NORMAL))
            summary = findings_confirm_block(findings)
            self.after(
                0,
                lambda: messagebox.showinfo(
                    "Analyze complete — review before send",
                    f"Sites: {len(package['form']['site_ids'])}\n"
                    f"Charts: {package['chart_count']}\n"
                    f"Recipients TO: {len(package['to_list'])}\n\n"
                    f"{summary}\n\n"
                    "Edit comments if needed, then click Confirm & Send.",
                ),
            )

        self._run_async(job, busy_msg="Analyzing KPIs…")

    def on_confirm_send(self) -> None:
        package = self._ready_package
        if not package:
            messagebox.showinfo("Analyze first", "Click Analyze KPIs before sending.")
            return

        findings = package["findings"]
        to_preview = "\n".join(package["to_list"][:12])
        if len(package["to_list"]) > 12:
            to_preview += f"\n... +{len(package['to_list']) - 12} more"

        mode = "TEST group" if package["form"]["test_mode"] else "PRODUCTION"
        groups_line = ", ".join(package["form"]["groups"]) if package["form"]["groups"] else "(none)"
        confirm_text = (
            "CONFIRM before sending email\n"
            "============================\n\n"
            f"Mode: {mode}\n"
            f"Groups: {groups_line}\n"
            f"Sites: {len(package['form']['site_ids'])}\n"
            f"Period: {package['form']['date_from']} -> {package['form']['date_to']}\n"
            f"Activity (comments after): {package['form']['activity_date']} "
            f"{package['form']['activity_hour']:02d}:00\n"
            f"Charts: {package['chart_count']}\n"
            f"TO ({len(package['to_list'])}):\n{to_preview}\n\n"
            f"{findings_confirm_block(findings)}\n\n"
            "Send this performance update now?"
        )
        if not messagebox.askyesno("Confirm & Send", confirm_text):
            self.log("Send cancelled by user", tag="warn")
            return

        def job() -> None:
            self.after(0, lambda: self._set_status("run", "Sending email…"))
            self._send_package(package, dry_run=False)
            self.after(
                0,
                lambda: self.log(
                    f"EMAIL SENT | TO={len(package['to_list'])} CC={len(package['cc_list'])}",
                    tag="ok",
                ),
            )
            self.after(0, lambda: self._set_status("ok", f"Email sent to {len(package['to_list'])} recipient(s)"))
            self.after(
                0,
                lambda: messagebox.showinfo(
                    "Sent",
                    f"Email sent successfully.\n\n"
                    f"TO: {len(package['to_list'])}\n"
                    f"CC: {len(package['cc_list'])}\n"
                    f"Charts: {package['chart_count']}\n"
                    f"Reports: {config.REPORTS_DIR}",
                ),
            )

        self._run_async(job, busy_msg="Sending email…")

    def on_preview(self) -> None:
        package = self._ready_package
        if not package:
            messagebox.showinfo("Analyze first", "Click Analyze KPIs first.")
            return

        def job() -> None:
            self._send_package(package, dry_run=True)
            self.after(0, lambda: self.log("Preview saved (no email sent)", tag="ok"))
            self.after(0, lambda: self._set_status("ok", "Preview saved under Reports/"))
            self.after(0, lambda: messagebox.showinfo("Preview", f"Saved under:\n{config.REPORTS_DIR}"))

        self._run_async(job, busy_msg="Saving preview…")

    def on_check_recipients(self) -> None:
        def job() -> None:
            form = self._read_form()
            to_list, cc_list, summary = preview_recipients(
                selected_groups=form["groups"],
                extra_to=form["extra_to"],
                extra_cc=form["extra_cc"],
                test_mode=form["test_mode"],
            )
            self.after(0, lambda: self.log(f"{summary}", tag="ok"))
            self.after(0, lambda: self.log(f"TO ({len(to_list)}): {', '.join(to_list)}", tag="ok"))
            self.after(
                0,
                lambda: messagebox.showinfo(
                    "Recipients",
                    f"{summary}\n\n"
                    f"TO ({len(to_list)}):\n" + "\n".join(to_list[:40])
                    + (f"\n… +{len(to_list) - 40} more" if len(to_list) > 40 else "")
                    + (f"\n\nCC ({len(cc_list)}):\n" + "\n".join(cc_list[:20]) if cc_list else ""),
                ),
            )
            self.after(0, lambda: self._set_status("ok", f"{len(to_list)} recipient(s)"))

        self._run_async(job, busy_msg="Loading recipients…")

    def on_open_sample_report(self) -> None:
        """Build and open a browser sample of how the mail/report looks."""

        def job() -> None:
            from generate_sample_report import build_sample_report

            tag = (self.tag_name.get() or "").strip() or config.DEFAULT_GREETING_NAME
            comment = self.comment.get("1.0", tk.END).strip()
            package = getattr(self, "_ready_package", None)
            path = build_sample_report(tag_name=tag, comment=comment, package=package)
            import webbrowser

            webbrowser.open(path)
            used_real = bool(package and package.get("charts"))
            self.after(0, lambda: self.log(f"Sample report: {path}", tag="ok"))
            self.after(
                0,
                lambda: self._set_status(
                    "ok",
                    "Sample report (real data)" if used_real else "Sample report (dummy data)",
                ),
            )
            self.after(
                0,
                lambda: messagebox.showinfo(
                    "Sample report",
                    (
                        "Opened preview using your last Analyze run (real charts).\n\n"
                        if used_real
                        else "Opened layout preview (dummy data).\n"
                        "Run Analyze KPIs first for a real preview.\n\n"
                    )
                    + path,
                ),
            )

        self._run_async(job, busy_msg="Building sample report…")


def main() -> None:
    setup_logging()
    for path in (config.REPORTS_DIR, config.CHARTS_DIR, config.LOGS_DIR):
        os.makedirs(path, exist_ok=True)
    RanKpiApp().mainloop()


if __name__ == "__main__":
    main()
