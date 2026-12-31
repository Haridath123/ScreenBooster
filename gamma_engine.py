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
    # 1. Gamma curve
    g = np.power(_X_NORM, 1.0 / max(0.05, float(gamma)))

    # 2. Contrast (slope around 0.5 midpoint)
    if contrast != 1.0:
        g = (g - 0.5) * float(contrast) + 0.5

    # 3. Brightness (true vertical offset; 1.0 = 0% shift)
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
        self.thresholds = thresholds

        self._lock = threading.Lock()
        self._monitors = enumerate_monitors()

        self.mode = settings["default_mode"] if settings["default_mode"] in ("auto", "manual") else "auto"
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
            if mode == "manual":
                self.luma_255 = None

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
            )

    def _get_target_settings(self, luma):
        for threshold, gamma, brightness, contrast in self.thresholds:
            if luma >= threshold:
                return gamma, contrast, brightness
        return 2.4, 1.55, 1.2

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
                    self._camera.start(target_fps=30, video_mode=False)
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
                    visible = self.ui_visible
                    ramp_lut_8 = (self.ramp_1d >> 8).astype(np.uint16)

                need_capture = (mode == "auto") or visible
                self._ensure_camera(need_capture)

                if not need_capture or self._camera is None:
                    time.sleep(0.1)
                    continue

                frame = self._camera.get_latest_frame()
                if frame is not None:
                    # 4x stride downsample keeps CPU tiny while staying accurate
                    sub = frame[::4, ::4]

                    if mode == "auto":
                        luma = float(np.mean(sub)) / 255.0
                        tg, tc, tb = self._get_target_settings(luma)
                        with self._lock:
                            self.gamma += (tg - self.gamma) * self.smoothing
                            self.contrast += (tc - self.contrast) * self.smoothing
                            self.brightness += (tb - self.brightness) * self.smoothing
                            self.luma_255 = luma * 255.0
                            g, c, b = self.gamma, self.contrast, self.brightness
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

                time.sleep(self.refresh_rate)
        finally:
            self._ensure_camera(False)