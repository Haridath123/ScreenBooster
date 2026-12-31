import os
import sys
import numpy as np
from PySide6.QtCore import Qt, QTimer, QPointF
from PySide6.QtGui import QPainter, QPen, QColor, QPolygonF, QIcon, QFont, QKeySequence, QAction
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGroupBox, QLabel, QSlider,
    QPushButton, QComboBox, QLineEdit, QInputDialog, QSystemTrayIcon,
    QMenu, QStyle, QSizePolicy,
)
from config_manager import APP_DIR, save_profile, delete_profile


def _resource_path(filename):
    base = getattr(sys, "_MEIPASS", APP_DIR)
    p = os.path.join(base, filename)
    return p if os.path.exists(p) else os.path.join(APP_DIR, filename)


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
    """Live screen luminance histogram (click to toggle log scale)."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(68)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setToolTip("Live Screen Luminance Histogram (click to toggle Log scale)")
        self.hist = np.zeros(256, dtype=np.float32)
        self.log_scale = False
        self.luma_text = "Manual"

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

        # 5 tonal zone dividers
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


class MainWindow(QWidget):
    def __init__(self, engine, hotkeys, settings, profiles):
        super().__init__()
        self.engine = engine
        self.hotkeys = hotkeys
        self.settings = settings
        self.profiles = profiles
        self._updating_sliders = False
        self._last_ramp_ver = -1

        self.setWindowTitle("ScreenBooster")
        self.setFixedWidth(440)

        icon_file = _resource_path("icon.ico")
        if os.path.exists(icon_file):
            self.app_icon = QIcon(icon_file)
        else:
            self.app_icon = self.style().standardIcon(QStyle.SP_DesktopIcon)
        self.setWindowIcon(self.app_icon)

        self._build_ui()
        self._setup_tray()
        self._sync_mode_ui()

        # 30 FPS UI poll timer (pauses completely when hidden)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll_engine)
        self.timer.start(33)

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        # --- Color adjustment group box (Gamma Panel layout) ---
        group = QGroupBox("Color adjustment:")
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
            lambda v: f"{int(round((v - 1.0) * 100))}%"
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

        self.lut_widget = LUTWidget(show_grid=self.settings["lut_show_grid"])
        top_row.addLayout(sliders_col, 1)
        top_row.addWidget(self.lut_widget, 0, Qt.AlignTop)
        g_layout.addLayout(top_row)

        # Middle row: Reset + Auto/Manual toggle
        mid_row = QHBoxLayout()
        self.btn_reset = QPushButton("Reset")
        self.btn_reset.clicked.connect(self._on_reset)
        self.btn_mode = QPushButton("Mode: Auto")
        self.btn_mode.setCheckable(True)
        self.btn_mode.clicked.connect(self._on_toggle_mode)
        mid_row.addWidget(self.btn_reset)
        mid_row.addWidget(self.btn_mode)
        mid_row.addStretch(1)
        g_layout.addLayout(mid_row)

        # Profiles & Hotkey row
        prof_labels = QHBoxLayout()
        prof_labels.addWidget(QLabel("Color profiles:"), 2)
        prof_labels.addWidget(QLabel("Hot-key:"), 1)
        prof_labels.addStretch(1)
        g_layout.addLayout(prof_labels)

        prof_row = QHBoxLayout()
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

        prof_row.addWidget(self.combo_profiles, 2)
        prof_row.addWidget(self.edit_hotkey, 1)
        prof_row.addWidget(self.btn_save)
        prof_row.addWidget(self.btn_delete)
        g_layout.addLayout(prof_row)

        root.addWidget(group)

        # --- Live Luminance Histogram strip ---
        self.hist_widget = HistogramWidget()
        root.addWidget(self.hist_widget)

        # --- Footer bar ---
        footer = QHBoxLayout()
        self.btn_exit = QPushButton("Exit")
        self.btn_exit.clicked.connect(self._on_exit)

        ver_label = QLabel("ScreenBooster v3.0.0\nAuto / Manual Luma Utility")
        ver_label.setAlignment(Qt.AlignCenter)
        ver_label.setStyleSheet("color: #666; font-size: 11px;")

        self.btn_hide = QPushButton("Hide")
        self.btn_hide.clicked.connect(self._on_hide)

        footer.addWidget(self.btn_exit)
        footer.addStretch(1)
        footer.addWidget(ver_label)
        footer.addStretch(1)
        footer.addWidget(self.btn_hide)
        root.addLayout(footer)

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

    def _on_slider_changed(self):
        if self._updating_sliders:
            return
        g = self.gamma_slider.value() / 100.0
        b = self.bright_slider.value() / 100.0
        c = self.contrast_slider.value() / 100.0
        self.gamma_slider._val_lbl.setText(self.gamma_slider._fmt(g))
        self.bright_slider._val_lbl.setText(self.bright_slider._fmt(b))
        self.contrast_slider._val_lbl.setText(self.contrast_slider._fmt(c))

        if self.engine.mode != "manual":
            self.engine.set_mode("manual")
            self._sync_mode_ui()
        self.engine.set_manual_values(g, b, c)

    def _on_reset(self):
        self.engine.set_mode("manual")
        self._sync_mode_ui()
        self._set_sliders(1.0, 1.0, 1.0)
        self.engine.set_manual_values(1.0, 1.0, 1.0)

    def _on_toggle_mode(self):
        new_mode = "manual" if self.engine.mode == "auto" else "auto"
        self.engine.set_mode(new_mode)
        self._sync_mode_ui()

    def _sync_mode_ui(self):
        is_manual = self.engine.mode == "manual"
        self.btn_mode.setChecked(is_manual)
        self.btn_mode.setText("Mode: Manual (1-0 Active)" if is_manual else "Mode: Auto")
        self._refresh_profile_hotkeys()

    def _refresh_profile_hotkeys(self):
        is_manual = self.engine.mode == "manual"
        self.hotkeys.set_profile_hotkeys(self.profiles, is_manual, self._on_profile_hotkey)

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
        if self.engine.mode != "manual":
            self.engine.set_mode("manual")
            self._sync_mode_ui()
        self._set_sliders(prof["gamma"], prof["brightness"], prof["contrast"])
        self.engine.set_manual_values(prof["gamma"], prof["brightness"], prof["contrast"])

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
        g, b, c, ramp, ver, luma_255, hist, mode = self.engine.get_snapshot()
        if ver != self._last_ramp_ver:
            self._last_ramp_ver = ver
            self.lut_widget.update_lut(ramp, g, b, c)
            if mode == "auto":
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
        # Closing the X button behaves like Hide (keeps running in tray)
        event.ignore()
        self._on_hide()

    def _on_exit(self):
        self.timer.stop()
        self.hotkeys.unregister_all()
        self.engine.stop()
        self.tray.hide()
        sys.exit(0)