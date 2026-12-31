import ast
import ctypes
from ctypes import wintypes
import os
import sys
import numpy as np
from PySide6.QtCore import Qt, QTimer, QPointF, QSize, Signal
from PySide6.QtGui import (
    QPainter, QPen, QColor, QPolygonF, QIcon, QFont,
    QKeySequence, QAction, QTextCursor, QTextFormat,
)
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QGroupBox, QLabel, QSlider,
    QPushButton, QCheckBox, QComboBox, QLineEdit, QInputDialog,
    QSystemTrayIcon, QMenu, QStyle, QSizePolicy, QPlainTextEdit, QTextEdit,
)
from config_manager import (
    APP_DIR, save_profile, delete_profile, save_thresholds,
    save_display_option, save_general_settings,
)

WDA_EXCLUDEFROMCAPTURE = 0x00000011
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010

if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    _user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
    _user32.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.UINT,
    ]
    _user32.SetWindowPos.restype = wintypes.BOOL
else:
    _user32 = None


def _resource_path(filename):
    base = getattr(sys, "_MEIPASS", APP_DIR)
    p = os.path.join(base, filename)
    return p if os.path.exists(p) else os.path.join(APP_DIR, filename)


def _format_num(val, min_dec=1, max_dec=3):
    s = f"{float(val):.{max_dec}f}"
    whole, frac = s.split(".")
    frac = frac.rstrip("0")
    if len(frac) < min_dec:
        frac = frac.ljust(min_dec, "0")
    return f"{whole}.{frac}"


def _format_thresholds(thresholds):
    ordered = sorted(thresholds, key=lambda t: t[0], reverse=True)
    lines = ["DEFAULT_LUMA_THRESHOLDS = ["]
    for thresh, g, b, c in ordered:
        lines.append(
            f"    ({_format_num(thresh, 1, 3)}, {_format_num(g)}, {_format_num(b)}, {_format_num(c)}),"
        )
    lines.append("]")
    return "\n".join(lines)


def _parse_thresholds_text(raw_text):
    """Parse Python DEFAULT_LUMA_THRESHOLDS = [...] or plain tuple/CSV rows."""
    text = raw_text.strip()
    if not text:
        raise ValueError("Text is empty.")

    candidate = text
    first_line = candidate.splitlines()[0]
    if "=" in first_line and "[" in candidate:
        candidate = candidate.split("=", 1)[1].strip()

    rows = None
    try:
        parsed = ast.literal_eval(candidate)
        if isinstance(parsed, (list, tuple)) and parsed:
            if all(isinstance(r, (list, tuple)) and len(r) == 4 for r in parsed):
                rows = parsed
    except (ValueError, SyntaxError):
        rows = None

    if rows is None:
        rows = []
        for lineno, line in enumerate(text.splitlines(), start=1):
            clean = line.split("#", 1)[0].strip()
            if not clean or clean in ("[", "]", "],") or clean.endswith("= ["):
                continue
            clean = clean.strip("()[] ,")
            if not clean:
                continue
            parts = [p.strip() for p in clean.split(",") if p.strip() != ""]
            if len(parts) != 4:
                raise ValueError(f"Line {lineno}: expected 4 numbers (luma, g, b, c).")
            try:
                rows.append(tuple(float(p) for p in parts))
            except ValueError:
                raise ValueError(f"Line {lineno}: invalid number.")

    if not rows:
        raise ValueError("No valid tiers found.")

    cleaned = []
    for idx, r in enumerate(rows, start=1):
        try:
            luma, g, b, c = float(r[0]), float(r[1]), float(r[2]), float(r[3])
        except (TypeError, ValueError):
            raise ValueError(f"Tier {idx}: invalid number.")
        if not (0.0 <= luma <= 1.0):
            raise ValueError(f"Tier {idx}: luma {luma} must be 0.0 to 1.0.")
        if g < 0.05:
            raise ValueError(f"Tier {idx}: gamma {g} must be >= 0.05.")
        cleaned.append((luma, g, b, c))

    cleaned.sort(key=lambda t: t[0], reverse=True)
    return cleaned


class LUTWidget(QWidget):
    """Gamma Panel-style square black LUT curve box (event-driven repaint)."""

    def __init__(self, show_grid=False):
        super().__init__()
        self.setFixedSize(165, 165)
        self.show_grid = show_grid
        self.ramp = np.linspace(0, 65535, 256, dtype=np.uint16)
        self.header_text = "G:1.00 B:1.00 C:1.00"

    def update_lut(self, ramp_1d, gamma, brightness, contrast):
        self.ramp = ramp_1d
        self.header_text = f"G:{gamma:.2f} B:{brightness:.2f} C:{contrast:.2f}"
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, QColor(0, 0, 0))

        if self.show_grid:
            p.setPen(QPen(QColor(35, 35, 35), 1))
            for f in (0.25, 0.5, 0.75):
                p.drawLine(int(w * f), 0, int(w * f), h)
                p.drawLine(0, int(h * f), w, int(h * f))
            p.setPen(QPen(QColor(60, 60, 60), 1))
            p.drawLine(0, h - 1, w - 1, 0)

        norm = self.ramp.astype(np.float32) / 65535.0
        xs = np.linspace(0, w - 1, 256)
        ys = (1.0 - norm) * (h - 1)
        poly = QPolygonF([QPointF(float(x), float(y)) for x, y in zip(xs, ys)])

        p.setPen(QPen(QColor(255, 255, 255), 1.3))
        p.drawPolyline(poly)

        p.setFont(QFont("Segoe UI", 8))
        p.setPen(QColor(230, 230, 230))
        p.drawText(6, 15, self.header_text)


class HistogramWidget(QWidget):
    """Live screen luminance histogram (scales vertically & horizontally; click toggles log scale)."""

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(68)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setToolTip("Live Screen Luminance Histogram (click to toggle Log scale)")
        self.hist = np.zeros(256, dtype=np.float32)
        self.log_scale = False
        self.luma_text = "Manual"

    def sizeHint(self):
        return QSize(420, 68)

    def minimumSizeHint(self):
        return QSize(200, 68)

    def mousePressEvent(self, event):
        self.log_scale = not self.log_scale
        self.update()

    def update_hist(self, hist, luma_255):
        self.hist = hist
        mode_tag = "Log" if self.log_scale else "Lin"
        if luma_255 is not None:
            self.luma_text = f"Luma: {luma_255:.0f} ({mode_tag})"
        else:
            self.luma_text = f"Manual ({mode_tag})"
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, QColor(12, 12, 14))

        p.setPen(QPen(QColor(42, 42, 46), 1))
        for f in (0.2, 0.4, 0.6, 0.8):
            x = int(w * f)
            p.drawLine(x, 0, x, h)

        data = np.log1p(self.hist) if self.log_scale else self.hist
        peak = float(data.max())
        if peak > 0:
            scaled = (data / peak) * (h - 6)
            xs = np.linspace(0, w - 1, 256)
            ys = (h - 1) - scaled

            pts = [QPointF(float(x), float(y)) for x, y in zip(xs, ys)]
            fill_poly = QPolygonF([QPointF(0, h - 1)] + pts + [QPointF(w - 1, h - 1)])

            p.setPen(Qt.NoPen)
            p.setBrush(QColor(110, 125, 130, 180))
            p.drawPolygon(fill_poly)

            p.setPen(QPen(QColor(255, 255, 255), 1.2))
            p.drawPolyline(QPolygonF(pts))

        p.setFont(QFont("Segoe UI", 8))
        p.setPen(QColor(185, 185, 185))
        p.drawText(6, 14, self.luma_text)


class HotkeyEdit(QLineEdit):
    """Click and press a key combo to capture a profile hotkey (Esc/Backspace clears)."""

    def __init__(self, text="None"):
        super().__init__(text)
        self.setReadOnly(True)
        self.setPlaceholderText("None")

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key_Escape, Qt.Key_Backspace, Qt.Key_Delete):
            self.setText("None")
            return
        if key in (Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt, Qt.Key_Meta):
            return
        mods = event.modifiers()
        seq = QKeySequence(int(mods.value) | int(key)).toString(QKeySequence.PortableText)
        if seq:
            self.setText(seq)


class ThresholdsTextEdit(QPlainTextEdit):
    """Monospace editor for DEFAULT_LUMA_THRESHOLDS with Ctrl+Enter apply and active-tier highlight."""

    apply_requested = Signal()
    focus_changed = Signal(bool)

    def __init__(self):
        super().__init__()
        self.setFont(QFont("Consolas", 9))
        self.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.setFixedHeight(162)
        self._highlighted_tier = -1

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and (event.modifiers() & Qt.ControlModifier):
            self.apply_requested.emit()
            return
        super().keyPressEvent(event)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.focus_changed.emit(True)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.focus_changed.emit(False)

    def clear_highlight(self):
        if self._highlighted_tier != -1:
            self._highlighted_tier = -1
            self.setExtraSelections([])

    def highlight_tier(self, tier_idx):
        if tier_idx == self._highlighted_tier:
            return
        self._highlighted_tier = tier_idx
        block = self.document().findBlockByLineNumber(1 + tier_idx)
        if not block.isValid():
            self.setExtraSelections([])
            return
        sel = QTextEdit.ExtraSelection()
        sel.format.setBackground(QColor(210, 110, 30, 48))
        sel.format.setProperty(QTextFormat.FullWidthSelection, True)
        sel.cursor = QTextCursor(block)
        self.setExtraSelections([sel])


class MainWindow(QWidget):
    def __init__(self, engine, hotkeys, settings, profiles):
        super().__init__()
        self.engine = engine
        self.hotkeys = hotkeys
        self.settings = settings
        self.profiles = profiles
        self._updating_sliders = False
        self._updating_text = False
        self._editing_thresholds_text = False
        self._text_matches_engine = True
        self._last_ramp_ver = -1
        self._active_tier_idx = 0
        self._affinity_hwnd = None
        self._always_on_top = bool(self.settings.get("always_on_top", False))

        self._luma_knots = []
        self._build_luma_knots()

        self.setWindowTitle("ScreenBooster")
        self.setMinimumWidth(440)

        icon_file = _resource_path("icon.ico")
        if os.path.exists(icon_file):
            self.app_icon = QIcon(icon_file)
        else:
            self.app_icon = self.style().standardIcon(QStyle.SP_DesktopIcon)
        self.setWindowIcon(self.app_icon)

        # Debounced auto-save for slider/profile edits to [AutoThresholds]
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(300)
        self._save_timer.timeout.connect(self._flush_thresholds)

        # Debounced auto-save for Refresh Rate & Smoothing in [General]
        self._general_save_timer = QTimer(self)
        self._general_save_timer.setSingleShot(True)
        self._general_save_timer.setInterval(300)
        self._general_save_timer.timeout.connect(self._flush_general_settings)

        self._build_ui()
        self._sync_thresholds_text(force=True)
        self._setup_tray()
        self._sync_mode_ui(preserve_size=False)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll_engine)
        self.timer.start(33)

    def _apply_capture_exclusion(self):
        """Exclude this window from OS screen capture so DXCAM samples behind it."""
        if _user32 is None:
            return
        hwnd = int(self.winId())
        if not hwnd or hwnd == self._affinity_hwnd:
            return
        ok = _user32.SetWindowDisplayAffinity(wintypes.HWND(hwnd), WDA_EXCLUDEFROMCAPTURE)
        if ok:
            self._affinity_hwnd = hwnd
        else:
            err = ctypes.get_last_error()
            print(f"Warning: SetWindowDisplayAffinity failed (WinError {err}).")

    def _apply_always_on_top(self, enabled):
        """Toggle topmost Z-order via SetWindowPos so HWND and capture exclusion stay intact."""
        self._always_on_top = bool(enabled)
        if _user32 is not None:
            hwnd = int(self.winId())
            if hwnd:
                insert_after = wintypes.HWND(HWND_TOPMOST if self._always_on_top else HWND_NOTOPMOST)
                ok = _user32.SetWindowPos(
                    wintypes.HWND(hwnd),
                    insert_after,
                    0, 0, 0, 0,
                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
                )
                if not ok:
                    err = ctypes.get_last_error()
                    print(f"Warning: SetWindowPos failed (WinError {err}).")
        else:
            was_visible = self.isVisible()
            self.setWindowFlag(Qt.WindowStaysOnTopHint, self._always_on_top)
            if was_visible:
                self.show()

    def _on_toggle_on_top(self, checked):
        self._apply_always_on_top(checked)
        self.settings["always_on_top"] = bool(checked)
        save_display_option("always_on_top", "true" if checked else "false")

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_capture_exclusion()
        if self._always_on_top:
            self._apply_always_on_top(True)

    def _build_luma_knots(self):
        thresh_vals = sorted(t[0] for t in self.engine.get_thresholds())
        self._luma_knots = thresh_vals + [1.0]

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        group = QGroupBox("Color adjustment:")
        group.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        g_layout = QVBoxLayout(group)
        g_layout.setSpacing(8)

        top_row = QHBoxLayout()
        sliders_col = QVBoxLayout()
        sliders_col.setSpacing(6)

        self.gamma_slider, self.gamma_lbl = self._make_slider(
            "Gamma:", self.settings["min_gamma"], self.settings["max_gamma"], 1.0,
            lambda v: f"{v:.2f}"
        )
        self.bright_slider, self.bright_lbl = self._make_slider(
            "Brightness:", self.settings["min_brightness"], self.settings["max_brightness"], 1.0,
            lambda v: f"{v:.2f}"
        )
        self.contrast_slider, self.contrast_lbl = self._make_slider(
            "Contrast:", self.settings["min_contrast"], self.settings["max_contrast"], 1.0,
            lambda v: f"{v:.2f}"
        )

        for lbl_row, sld in (
            (self.gamma_lbl, self.gamma_slider),
            (self.bright_lbl, self.bright_slider),
            (self.contrast_lbl, self.contrast_slider),
        ):
            sliders_col.addLayout(lbl_row)
            sliders_col.addWidget(sld)

        # 4th slider: Read-only live Luma indicator (Auto Mode only)
        self.luma_container = QWidget()
        luma_lay = QVBoxLayout(self.luma_container)
        luma_lay.setContentsMargins(0, 2, 0, 0)
        luma_lay.setSpacing(4)

        luma_hdr = QHBoxLayout()
        luma_hdr.addWidget(QLabel("<b>Luma:</b>"))
        self.luma_val_lbl = QLabel("0.000")
        self.luma_val_lbl.setAlignment(Qt.AlignRight)
        luma_hdr.addWidget(self.luma_val_lbl)
        luma_lay.addLayout(luma_hdr)

        self.luma_slider = QSlider(Qt.Horizontal)
        self.luma_slider.setRange(0, max(100, (len(self._luma_knots) - 1) * 100))
        self.luma_slider.setTickPosition(QSlider.TicksBelow)
        self.luma_slider.setTickInterval(100)
        self.luma_slider.setEnabled(False)
        luma_lay.addWidget(self.luma_slider)
        sliders_col.addWidget(self.luma_container)

        self.lut_widget = LUTWidget(show_grid=self.settings["lut_show_grid"])
        top_row.addLayout(sliders_col, 1)
        top_row.addWidget(self.lut_widget, 0, Qt.AlignTop)
        g_layout.addLayout(top_row)

        # Middle row: Reset + Mode toggle + Pause (Auto Mode only) + Stay on top
        mid_row = QHBoxLayout()
        self.btn_reset = QPushButton("Reset")
        self.btn_reset.clicked.connect(self._on_reset)
        self.btn_mode = QPushButton("Mode: Auto")
        self.btn_mode.setCheckable(True)
        self.btn_mode.clicked.connect(self._on_toggle_mode)
        self.btn_pause = QPushButton("Pause")
        self.btn_pause.setCheckable(True)
        self.btn_pause.clicked.connect(self._on_toggle_pause)

        self.chk_on_top = QCheckBox("Stay on top")
        self.chk_on_top.setChecked(self._always_on_top)
        self.chk_on_top.toggled.connect(self._on_toggle_on_top)

        mid_row.addWidget(self.btn_reset)
        mid_row.addWidget(self.btn_mode)
        mid_row.addWidget(self.btn_pause)
        mid_row.addStretch(1)
        mid_row.addWidget(self.chk_on_top)
        g_layout.addLayout(mid_row)

        # Profiles & Hotkey grid (keeps labels aligned as window widens)
        prof_grid = QGridLayout()
        prof_grid.setHorizontalSpacing(6)
        prof_grid.setVerticalSpacing(2)
        prof_grid.addWidget(QLabel("Color profiles:"), 0, 0)
        prof_grid.addWidget(QLabel("Hot-key:"), 0, 1)

        self.combo_profiles = QComboBox()
        self.combo_profiles.addItems(list(self.profiles.keys()))
        first_name = self.combo_profiles.currentText()
        first_hk = self.profiles.get(first_name, {}).get("hotkey", "None")
        self.edit_hotkey = HotkeyEdit(first_hk)
        self.combo_profiles.currentTextChanged.connect(self._on_profile_selected)

        self.btn_save = QPushButton("Save as...")
        self.btn_save.clicked.connect(self._on_save_profile)
        self.btn_delete = QPushButton("Delete")
        self.btn_delete.clicked.connect(self._on_delete_profile)

        prof_grid.addWidget(self.combo_profiles, 1, 0)
        prof_grid.addWidget(self.edit_hotkey, 1, 1)
        prof_grid.addWidget(self.btn_save, 1, 2)
        prof_grid.addWidget(self.btn_delete, 1, 3)
        prof_grid.setColumnStretch(0, 2)
        prof_grid.setColumnStretch(1, 1)
        prof_grid.setColumnStretch(2, 0)
        prof_grid.setColumnStretch(3, 0)
        g_layout.addLayout(prof_grid)

        root.addWidget(group, 0)

        # --- Auto Mode tuning + Editable Thresholds panel (Auto Mode only) ---
        self.thresholds_group = QGroupBox("Auto luma thresholds  (luma, gamma, brightness, contrast):")
        self.thresholds_group.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        t_layout = QVBoxLayout(self.thresholds_group)
        t_layout.setSpacing(6)

        # Refresh rate (Hz) & Smoothing sliders
        tuning_row = QHBoxLayout()
        tuning_row.setSpacing(12)

        init_hz = max(5, min(60, int(round(1.0 / max(1e-3, self.settings["refresh_rate"])))))
        hz_col = QVBoxLayout()
        hz_col.setSpacing(2)
        hz_hdr = QHBoxLayout()
        hz_hdr.addWidget(QLabel("<b>Refresh rate:</b>"))
        self.hz_val_lbl = QLabel(f"{init_hz} Hz")
        self.hz_val_lbl.setAlignment(Qt.AlignRight)
        hz_hdr.addWidget(self.hz_val_lbl)
        self.hz_slider = QSlider(Qt.Horizontal)
        self.hz_slider.setRange(5, 60)
        self.hz_slider.setValue(init_hz)
        self.hz_slider.setTickPosition(QSlider.TicksBelow)
        self.hz_slider.setTickInterval(10)
        self.hz_slider.valueChanged.connect(self._on_auto_tuning_changed)
        hz_col.addLayout(hz_hdr)
        hz_col.addWidget(self.hz_slider)

        init_smooth = max(5, min(90, int(round(self.settings["smoothing"] * 100))))
        sm_col = QVBoxLayout()
        sm_col.setSpacing(2)
        sm_hdr = QHBoxLayout()
        sm_hdr.addWidget(QLabel("<b>Smoothing:</b>"))
        self.smooth_val_lbl = QLabel(f"{init_smooth / 100.0:.2f}")
        self.smooth_val_lbl.setAlignment(Qt.AlignRight)
        sm_hdr.addWidget(self.smooth_val_lbl)
        self.smooth_slider = QSlider(Qt.Horizontal)
        self.smooth_slider.setRange(5, 90)
        self.smooth_slider.setValue(init_smooth)
        self.smooth_slider.setTickPosition(QSlider.TicksBelow)
        self.smooth_slider.setTickInterval(15)
        self.smooth_slider.valueChanged.connect(self._on_auto_tuning_changed)
        sm_col.addLayout(sm_hdr)
        sm_col.addWidget(self.smooth_slider)

        tuning_row.addLayout(hz_col, 1)
        tuning_row.addLayout(sm_col, 1)
        t_layout.addLayout(tuning_row)

        self.thresholds_edit = ThresholdsTextEdit()
        self.thresholds_edit.apply_requested.connect(self._apply_thresholds_text)
        self.thresholds_edit.focus_changed.connect(self._on_thresholds_focus_changed)
        self.thresholds_edit.textChanged.connect(self._on_thresholds_text_changed)
        t_layout.addWidget(self.thresholds_edit)

        t_btn_row = QHBoxLayout()
        self.thresholds_status = QLabel("Edit directly and click Apply (or Ctrl+Enter)")
        self.thresholds_status.setStyleSheet("color: #666; font-size: 11px;")
        self.btn_apply_thresholds = QPushButton("Apply")
        self.btn_apply_thresholds.clicked.connect(self._apply_thresholds_text)
        t_btn_row.addWidget(self.thresholds_status, 1)
        t_btn_row.addWidget(self.btn_apply_thresholds)
        t_layout.addLayout(t_btn_row)

        root.addWidget(self.thresholds_group, 0)

        # --- Bottom live luminance histogram (sole vertical stretch target) ---
        self.hist_widget = HistogramWidget()
        root.addWidget(self.hist_widget, 1)

        footer = QHBoxLayout()
        self.btn_exit = QPushButton("Exit")
        self.btn_exit.clicked.connect(self._on_exit)

        ver_label = QLabel("ScreenBooster v3.0.0\nAuto / Manual Luma Utility")
        ver_label.setAlignment(Qt.AlignCenter)
        ver_label.setStyleSheet("color: #666; font-size: 11px;")
        ver_label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

        self.btn_hide = QPushButton("Hide")
        self.btn_hide.clicked.connect(self._on_hide)

        footer.addWidget(self.btn_exit)
        footer.addStretch(1)
        footer.addWidget(ver_label)
        footer.addStretch(1)
        footer.addWidget(self.btn_hide)
        root.addLayout(footer, 0)

    def _make_slider(self, title, vmin, vmax, vinit, fmt):
        row = QHBoxLayout()
        name_lbl = QLabel(f"<b>{title}</b>")
        val_lbl = QLabel(fmt(vinit))
        val_lbl.setAlignment(Qt.AlignRight)
        row.addWidget(name_lbl)
        row.addWidget(val_lbl)

        sld = QSlider(Qt.Horizontal)
        sld.setRange(int(round(vmin * 100)), int(round(vmax * 100)))
        sld.setValue(int(round(vinit * 100)))
        sld.setTickPosition(QSlider.TicksBelow)
        sld.setTickInterval(25)
        sld._val_lbl = val_lbl
        sld._fmt = fmt
        sld.valueChanged.connect(self._on_slider_changed)
        return sld, row

    def _on_auto_tuning_changed(self):
        hz = self.hz_slider.value()
        refresh_rate = 1.0 / hz
        smoothing = self.smooth_slider.value() / 100.0

        self.hz_val_lbl.setText(f"{hz} Hz")
        self.smooth_val_lbl.setText(f"{smoothing:.2f}")

        self.settings["refresh_rate"] = refresh_rate
        self.settings["smoothing"] = smoothing
        self.engine.set_auto_tuning(refresh_rate, smoothing)
        self._general_save_timer.start()

    def _flush_general_settings(self):
        save_general_settings(self.settings["refresh_rate"], self.settings["smoothing"])

    def _luma_to_slider_pos(self, luma_0_1):
        """Piecewise linear map across threshold knots so dark tiers have finer gradation."""
        val = max(0.0, min(1.0, float(luma_0_1)))
        knots = self._luma_knots
        for i in range(len(knots) - 1):
            lo, hi = knots[i], knots[i + 1]
            if val <= hi or i == len(knots) - 2:
                span = max(1e-6, hi - lo)
                frac = max(0.0, min(1.0, (val - lo) / span))
                return int(round((i + frac) * 100))
        return max(0, (len(knots) - 1) * 100)

    def _sync_thresholds_text(self, force=False):
        if self._editing_thresholds_text and not force:
            return
        formatted = _format_thresholds(self.engine.get_thresholds())
        self._updating_text = True
        self.thresholds_edit.setPlainText(formatted)
        self._updating_text = False
        self._text_matches_engine = True
        self.thresholds_edit.highlight_tier(self._active_tier_idx)

    def _on_thresholds_focus_changed(self, has_focus):
        self._editing_thresholds_text = has_focus
        self._refresh_profile_hotkeys()

    def _on_thresholds_text_changed(self):
        if self._updating_text:
            return
        self._text_matches_engine = False
        self.thresholds_edit.clear_highlight()
        self.thresholds_status.setStyleSheet("color: #b35a00; font-size: 11px;")
        self.thresholds_status.setText("Unsaved edits — click Apply (or Ctrl+Enter)")

    def _apply_thresholds_text(self):
        raw = self.thresholds_edit.toPlainText()
        try:
            new_thresholds = _parse_thresholds_text(raw)
        except ValueError as err:
            self.thresholds_status.setStyleSheet("color: #c02020; font-size: 11px;")
            self.thresholds_status.setText(str(err))
            return

        if self._save_timer.isActive():
            self._save_timer.stop()

        res = self.engine.set_thresholds(new_thresholds)
        if res is None:
            return
        tier_idx, g, b, c = res
        self._active_tier_idx = tier_idx

        self._build_luma_knots()
        self.luma_slider.setRange(0, max(100, (len(self._luma_knots) - 1) * 100))

        save_thresholds(new_thresholds)
        self._sync_thresholds_text(force=True)

        if self.engine.mode == "auto" and self.engine.auto_paused:
            self._set_sliders(g, b, c)

        self.thresholds_status.setStyleSheet("color: #1f7a3d; font-size: 11px;")
        self.thresholds_status.setText(f"Saved {len(new_thresholds)} tiers to config.ini")

    def _setup_tray(self):
        self.tray = QSystemTrayIcon(self.app_icon, self)
        self.tray.setToolTip("ScreenBooster")
        menu = QMenu()
        act_show = QAction("Show", self)
        act_show.triggered.connect(self._on_restore)
        act_exit = QAction("Exit", self)
        act_exit.triggered.connect(self._on_exit)
        menu.addAction(act_show)
        menu.addAction(act_exit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _set_sliders(self, g, b, c):
        self._updating_sliders = True
        for sld, val in ((self.gamma_slider, g), (self.bright_slider, b), (self.contrast_slider, c)):
            sld.setValue(int(round(val * 100)))
            sld._val_lbl.setText(sld._fmt(val))
        self._updating_sliders = False

    def _schedule_threshold_save(self):
        self._save_timer.start()

    def _flush_thresholds(self):
        save_thresholds(self.engine.get_thresholds())

    def _on_slider_changed(self):
        if self._updating_sliders:
            return
        g = self.gamma_slider.value() / 100.0
        b = self.bright_slider.value() / 100.0
        c = self.contrast_slider.value() / 100.0
        self.gamma_slider._val_lbl.setText(self.gamma_slider._fmt(g))
        self.bright_slider._val_lbl.setText(self.bright_slider._fmt(b))
        self.contrast_slider._val_lbl.setText(self.contrast_slider._fmt(c))

        if self.engine.mode == "auto" and self.engine.auto_paused:
            self.engine.update_tier(self._active_tier_idx, g, b, c)
            self._sync_thresholds_text()
            self._schedule_threshold_save()
        else:
            self.engine.set_manual_values(g, b, c)

    def _on_reset(self):
        if self.engine.mode == "auto" and self.engine.auto_paused:
            self._set_sliders(1.0, 1.0, 1.0)
            self.engine.update_tier(self._active_tier_idx, 1.0, 1.0, 1.0)
            self._sync_thresholds_text()
            self._schedule_threshold_save()
        else:
            self.engine.set_mode("manual")
            self._sync_mode_ui()
            self._set_sliders(1.0, 1.0, 1.0)
            self.engine.set_manual_values(1.0, 1.0, 1.0)

    def _on_toggle_mode(self):
        new_mode = "manual" if self.engine.mode == "auto" else "auto"
        self.engine.set_mode(new_mode)
        self._sync_mode_ui()

    def _on_toggle_pause(self):
        paused = self.btn_pause.isChecked()
        tier_idx, g, b, c = self.engine.set_auto_paused(paused)
        self._active_tier_idx = tier_idx
        if paused:
            self._set_sliders(g, b, c)
        self._sync_mode_ui()

    def _sync_mode_ui(self, preserve_size=True):
        prev_w = self.width()
        prev_hist_h = max(self.hist_widget.minimumHeight(), self.hist_widget.height())

        is_manual = self.engine.mode == "manual"
        is_paused = (not is_manual) and self.engine.auto_paused

        self.btn_mode.setChecked(is_manual)
        self.btn_mode.setText("Mode: Manual (1-0 Active)" if is_manual else "Mode: Auto")

        self.luma_container.setVisible(not is_manual)
        self.btn_pause.setVisible(not is_manual)
        self.btn_pause.setChecked(is_paused)
        self.btn_pause.setText("Resume" if is_paused else "Pause")
        self.thresholds_group.setVisible(not is_manual)

        if not is_manual and self._text_matches_engine:
            self.thresholds_edit.highlight_tier(self._active_tier_idx)

        sliders_editable = is_manual or is_paused
        for sld in (self.gamma_slider, self.bright_slider, self.contrast_slider):
            sld.setEnabled(sliders_editable)
        self.btn_reset.setEnabled(sliders_editable)

        self._refresh_profile_hotkeys()

        layout = self.layout()
        if layout is not None and not self.isMaximized():
            layout.invalidate()
            layout.activate()
            base_h = layout.sizeHint().height()
            if preserve_size:
                extra_hist_h = max(0, prev_hist_h - self.hist_widget.sizeHint().height())
                self.resize(max(self.minimumWidth(), prev_w), base_h + extra_hist_h)
            else:
                self.resize(max(440, self.minimumWidth()), base_h)

    def _refresh_profile_hotkeys(self):
        allow_bare_digits = (
            ((self.engine.mode == "manual") or self.engine.auto_paused)
            and not self._editing_thresholds_text
        )
        self.hotkeys.set_profile_hotkeys(self.profiles, allow_bare_digits, self._on_profile_hotkey)

    def _on_profile_hotkey(self, name):
        self.combo_profiles.blockSignals(True)
        self.combo_profiles.setCurrentText(name)
        self.combo_profiles.blockSignals(False)
        self._on_profile_selected(name)

    def _on_profile_selected(self, name):
        prof = self.profiles.get(name)
        if not prof:
            return
        self.edit_hotkey.setText(prof.get("hotkey", "None"))
        g, b, c = prof["gamma"], prof["brightness"], prof["contrast"]

        if self.engine.mode == "auto" and self.engine.auto_paused:
            self._set_sliders(g, b, c)
            self.engine.update_tier(self._active_tier_idx, g, b, c)
            self._sync_thresholds_text()
            self._schedule_threshold_save()
            return

        if self.engine.mode != "manual":
            self.engine.set_mode("manual")
            self._sync_mode_ui()
        self._set_sliders(g, b, c)
        self.engine.set_manual_values(g, b, c)

    def _on_save_profile(self):
        cur = self.combo_profiles.currentText()
        name, ok = QInputDialog.getText(self, "Save Profile", "Profile name:", text=cur)
        if not ok or not name.strip():
            return
        name = name.strip()
        g = self.gamma_slider.value() / 100.0
        b = self.bright_slider.value() / 100.0
        c = self.contrast_slider.value() / 100.0
        hk = self.edit_hotkey.text().strip() or "None"

        save_profile(name, g, b, c, hk)
        self.profiles[name] = {"gamma": g, "brightness": b, "contrast": c, "hotkey": hk}
        if self.combo_profiles.findText(name) == -1:
            self.combo_profiles.addItem(name)
        self.combo_profiles.setCurrentText(name)
        self._refresh_profile_hotkeys()

    def _on_delete_profile(self):
        name = self.combo_profiles.currentText()
        if not name or self.combo_profiles.count() <= 1:
            return
        delete_profile(name)
        self.profiles.pop(name, None)
        idx = self.combo_profiles.findText(name)
        if idx >= 0:
            self.combo_profiles.removeItem(idx)
        self._refresh_profile_hotkeys()

    def _poll_engine(self):
        g, b, c, ramp, ver, luma_255, hist, mode, paused, tier_idx = self.engine.get_snapshot()

        if mode == "auto" and luma_255 is not None:
            luma_dec = luma_255 / 255.0
            self.luma_val_lbl.setText(f"{luma_dec:.3f}")
            self.luma_slider.setValue(self._luma_to_slider_pos(luma_dec))
            if not paused:
                self._active_tier_idx = tier_idx
            if self._text_matches_engine and not self._editing_thresholds_text:
                self.thresholds_edit.highlight_tier(self._active_tier_idx)

        if ver != self._last_ramp_ver:
            self._last_ramp_ver = ver
            self.lut_widget.update_lut(ramp, g, b, c)
            if mode == "auto" and not paused:
                self._set_sliders(g, b, c)

        self.hist_widget.update_hist(hist, luma_255)

    def _on_hide(self):
        self.timer.stop()
        self.engine.set_ui_visible(False)
        self.hide()

    def _on_restore(self):
        self.engine.set_ui_visible(True)
        self.timer.start(33)
        self.showNormal()
        self.activateWindow()

    def _on_tray_activated(self, reason):
        if reason in (QSystemTrayIcon.DoubleClick, QSystemTrayIcon.Trigger):
            self._on_restore()

    def closeEvent(self, event):
        event.ignore()
        self._on_hide()

    def _on_exit(self):
        if self._save_timer.isActive():
            self._save_timer.stop()
            self._flush_thresholds()
        if self._general_save_timer.isActive():
            self._general_save_timer.stop()
            self._flush_general_settings()
        self.timer.stop()
        self.hotkeys.unregister_all()
        self.engine.stop()
        self.tray.hide()
        sys.exit(0)