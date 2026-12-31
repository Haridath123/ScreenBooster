import ctypes
from ctypes import wintypes
import threading
import time
import numpy as np
import dxcam

gdi32 = ctypes.WinDLL("gdi32")
user32 = ctypes.windll.user32

user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.ReleaseDC.restype = ctypes.c_int

gdi32.CreateDCW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p]
gdi32.CreateDCW.restype = wintypes.HDC
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.DeleteDC.restype = wintypes.BOOL
gdi32.SetDeviceGammaRamp.argtypes = [wintypes.HDC, ctypes.c_void_p]
gdi32.SetDeviceGammaRamp.restype = wintypes.BOOL

_X_NORM = np.linspace(0.0, 1.0, 256, dtype=np.float32)


def compute_ramp_1d(gamma, contrast, brightness):
    """Vectorized 256-entry 16-bit LUT matching Gamma Panel (Gamma -> Contrast -> Vertical Brightness)."""
    g = np.power(_X_NORM, 1.0 / max(0.05, float(gamma)))

    if contrast != 1.0:
        g = (g - 0.5) * float(contrast) + 0.5

    offset = float(brightness) - 1.0
    if offset != 0.0:
        g = g + offset

    g = np.clip(g, 0.0, 1.0)
    return (g * 65535.0).astype(np.uint16)


def enumerate_monitors():
    devices = []

    def callback(hmonitor, hdc, rect, data):
        buf = ctypes.create_string_buffer(104)
        ctypes.memset(buf, 0, 104)
        ctypes.cast(buf, ctypes.POINTER(ctypes.c_int))[0] = 104
        if user32.GetMonitorInfoW(hmonitor, buf):
            devices.append(ctypes.wstring_at(ctypes.addressof(buf) + 40))
        return 1

    cb_type = ctypes.WINFUNCTYPE(
        ctypes.c_int, wintypes.HMONITOR, wintypes.HDC,
        ctypes.POINTER(wintypes.RECT), wintypes.LPARAM
    )
    user32.EnumDisplayMonitors(None, None, cb_type(callback), 0)
    return devices


class GammaEngine:
    """Single-capture display engine: owns DXCAM, auto-boost, and hardware gamma ramps."""

    def __init__(self, settings, thresholds):
        self.refresh_rate = settings["refresh_rate"]
        self.smoothing = settings["smoothing"]
        self.thresholds = list(thresholds)

        self._lock = threading.Lock()
        self._monitors = enumerate_monitors()

        self.mode = settings["default_mode"] if settings["default_mode"] in ("auto", "manual") else "auto"
        self.auto_paused = False
        self.current_tier_idx = 0
        self.ui_visible = True
        self.running = False

        self.gamma = 1.0
        self.brightness = 1.0
        self.contrast = 1.0
        self._last_applied = (None, None, None)

        self.ramp_1d = compute_ramp_1d(1.0, 1.0, 1.0)
        self.ramp_version = 1
        self.luma_255 = None
        self.histogram = np.zeros(256, dtype=np.float32)

        self._camera = None
        self._thread = None

    def start(self):
        self.running = True
        self._apply_hardware(1.0, 1.0, 1.0, force=True)
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self.running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self.restore_default()

    def set_mode(self, mode):
        with self._lock:
            self.mode = mode
            self.auto_paused = False
            if mode == "manual":
                self.luma_255 = None

    def set_auto_tuning(self, refresh_rate, smoothing):
        """Update auto-mode polling interval (seconds) and smoothing factor live."""
        with self._lock:
            self.refresh_rate = max(0.01, float(refresh_rate))
            self.smoothing = max(0.05, min(0.95, float(smoothing)))

    def set_auto_paused(self, paused):
        with self._lock:
            self.auto_paused = bool(paused)
            tier_idx = min(self.current_tier_idx, len(self.thresholds) - 1)
            _, g, b, c = self.thresholds[tier_idx]
            if self.auto_paused:
                self.gamma = g
                self.brightness = b
                self.contrast = c
        if paused:
            self._apply_hardware(g, c, b, force=True)
        return tier_idx, g, b, c

    def update_tier(self, tier_idx, gamma, brightness, contrast):
        with self._lock:
            if 0 <= tier_idx < len(self.thresholds):
                thresh = self.thresholds[tier_idx][0]
                self.thresholds[tier_idx] = (thresh, float(gamma), float(brightness), float(contrast))
            self.gamma = float(gamma)
            self.brightness = float(brightness)
            self.contrast = float(contrast)
        self._apply_hardware(gamma, contrast, brightness)

    def set_thresholds(self, thresholds):
        """Replace all auto luma tiers safely (sorted highest to lowest)."""
        ordered = sorted(
            [(float(t), float(g), float(b), float(c)) for t, g, b, c in thresholds],
            key=lambda row: row[0],
            reverse=True,
        )
        if not ordered:
            return None
        with self._lock:
            self.thresholds = ordered
            luma_0_1 = (self.luma_255 / 255.0) if self.luma_255 is not None else 1.0
            tier_idx = self._get_tier_index(luma_0_1)
            self.current_tier_idx = tier_idx
            paused = self.auto_paused
            mode = self.mode
            _, g, b, c = self.thresholds[tier_idx]
            if mode == "auto" and paused:
                self.gamma = g
                self.brightness = b
                self.contrast = c
        if mode == "auto" and paused:
            self._apply_hardware(g, c, b, force=True)
        return tier_idx, g, b, c

    def get_thresholds(self):
        with self._lock:
            return list(self.thresholds)

    def set_ui_visible(self, visible):
        with self._lock:
            self.ui_visible = bool(visible)

    def set_manual_values(self, gamma, brightness, contrast):
        with self._lock:
            self.gamma = float(gamma)
            self.brightness = float(brightness)
            self.contrast = float(contrast)
        self._apply_hardware(self.gamma, self.contrast, self.brightness)

    def restore_default(self):
        self._apply_hardware(1.0, 1.0, 1.0, force=True)

    def get_snapshot(self):
        with self._lock:
            return (
                self.gamma,
                self.brightness,
                self.contrast,
                self.ramp_1d.copy(),
                self.ramp_version,
                self.luma_255,
                self.histogram.copy(),
                self.mode,
                self.auto_paused,
                self.current_tier_idx,
            )

    def _get_tier_index(self, luma):
        for idx, (threshold, _, _, _) in enumerate(self.thresholds):
            if luma >= threshold:
                return idx
        return len(self.thresholds) - 1

    def _apply_hardware(self, gamma, contrast, brightness, force=False):
        if not force and self._last_applied[0] is not None:
            lg, lc, lb = self._last_applied
            if abs(gamma - lg) < 0.004 and abs(contrast - lc) < 0.004 and abs(brightness - lb) < 0.004:
                return

        ramp_1d = compute_ramp_1d(gamma, contrast, brightness)
        ramp_3 = np.tile(ramp_1d, 3)
        c_ramp = (ctypes.c_ushort * 768).from_buffer(ramp_3)

        for dev in self._monitors:
            hdc = gdi32.CreateDCW(dev, None, None, None)
            if hdc:
                gdi32.SetDeviceGammaRamp(hdc, ctypes.byref(c_ramp))
                gdi32.DeleteDC(hdc)

        hdc = user32.GetDC(None)
        if hdc:
            gdi32.SetDeviceGammaRamp(hdc, ctypes.byref(c_ramp))
            user32.ReleaseDC(None, hdc)

        with self._lock:
            self._last_applied = (gamma, contrast, brightness)
            self.ramp_1d = ramp_1d
            self.ramp_version += 1

    def _ensure_camera(self, need_capture):
        if need_capture and self._camera is None:
            try:
                self._camera = dxcam.create(output_color="RGB")
                if self._camera is not None:
                    self._camera.start(target_fps=60, video_mode=False)
            except Exception:
                self._camera = None
        elif not need_capture and self._camera is not None:
            try:
                self._camera.stop()
            except Exception:
                pass
            self._camera = None

    def _loop(self):
        try:
            while self.running:
                with self._lock:
                    mode = self.mode
                    paused = self.auto_paused
                    visible = self.ui_visible
                    refresh_rate = self.refresh_rate
                    smoothing = self.smoothing
                    ramp_lut_8 = (self.ramp_1d >> 8).astype(np.uint16)

                need_capture = (mode == "auto") or visible
                self._ensure_camera(need_capture)

                if not need_capture or self._camera is None:
                    time.sleep(0.1)
                    continue

                frame = self._camera.get_latest_frame()
                if frame is not None:
                    sub = frame[::4, ::4]

                    if mode == "auto":
                        luma = float(np.mean(sub)) / 255.0
                        with self._lock:
                            self.luma_255 = luma * 255.0
                            tier_idx = self._get_tier_index(luma)
                            self.current_tier_idx = tier_idx
                            if not paused:
                                _, tg, tb, tc = self.thresholds[tier_idx]
                                self.gamma += (tg - self.gamma) * smoothing
                                self.contrast += (tc - self.contrast) * smoothing
                                self.brightness += (tb - self.brightness) * smoothing
                                g, c, b = self.gamma, self.contrast, self.brightness
                            else:
                                g = None
                        if g is not None:
                            self._apply_hardware(g, c, b)

                    if visible:
                        luma_px = (
                            ramp_lut_8[sub[:, :, 0]] * 54
                            + ramp_lut_8[sub[:, :, 1]] * 183
                            + ramp_lut_8[sub[:, :, 2]] * 19
                        ) >> 8
                        hist = np.bincount(luma_px.ravel(), minlength=256).astype(np.float32)
                        with self._lock:
                            self.histogram = hist

                time.sleep(refresh_rate)
        finally:
            self._ensure_camera(False)