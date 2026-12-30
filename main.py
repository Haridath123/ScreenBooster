import ctypes
from ctypes import wintypes
import configparser
import numpy as np
import mss
import time
import sys
import os
import threading
import keyboard

# Optional histogram / LUT curve display
try:
    import cv2
    import dxcam
    import win32api
    import win32gui
    import win32con
    HISTOGRAM_AVAILABLE = True
except ImportError:
    HISTOGRAM_AVAILABLE = False
    print("Note: Histogram/LUT display requires cv2, dxcam, pywin32. Install with: pip install opencv-python dxcam pywin32")

# Resolve folder next to the .exe (when frozen) or main.py (when running as script)
if getattr(sys, 'frozen', False):
    APP_DIR = os.path.dirname(sys.executable)
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))

CONFIG_PATH = os.path.join(APP_DIR, "config.ini")

DEFAULT_CONFIG = """\
[General]
# Screen analysis interval in seconds (0.01 = 10ms / 100Hz max)
refresh_rate = 0.01
# Transition speed (0.05 - 0.9, lower = smoother)
smoothing = 0.5
# Downscale resolution for luma analysis (performance)
analysis_width = 384
analysis_height = 216

[Display]
# Enable/disable taskbar luminance histogram overlay
show_histogram = true
# Enable/disable separate Gamma Panel-style LUT curve window
show_lut_window = true
# LUT curve canvas size in pixels (256 = 1:1 with 256-entry ramp)
lut_win_size = 256
# Subtle 45-degree diagonal & quarter gridlines (false = pure black)
lut_show_grid = false

[ManualControls]
# Amount to change per Ctrl+Alt keypress
adjustment_step = 0.05
min_gamma = 0.5
max_gamma = 3.0
min_brightness = 0.5
max_brightness = 1.5
min_contrast = 0.5
max_contrast = 2.0

[ManualPresets]
# Top-row keys (1-0): gamma, brightness, contrast
1 = 1.0,  1.0, 1.0
2 = 1.1,  1.1, 1.0
3 = 1.2,  1.2, 1.0
4 = 1.3,  1.3, 1.05
5 = 1.5,  1.3, 1.081
6 = 1.65, 1.4, 1.121
7 = 1.75, 1.5, 1.15
8 = 1.7,  1.7, 1.35
9 = 1.85, 1.8, 1.45
0 = 1.9,  1.9, 1.55

[AutoThresholds]
# Format: luma_threshold (0.0-1.0), gamma, brightness, contrast
# Add or remove tiers freely; they are auto-sorted highest to lowest.
tier_1 = 0.392, 1.0, 1.0,  1.0
tier_2 = 0.275, 1.4, 1.0,  1.0
tier_3 = 0.196, 1.6, 1.1,  1.15
tier_4 = 0.137, 1.8, 1.1,  1.25
tier_5 = 0.098, 2.0, 1.15, 1.35
tier_6 = 0.059, 2.2, 1.2,  1.45
tier_7 = 0.0,   2.4, 1.2,  1.55
"""

DEFAULT_MANUAL_PRESETS = {
    '1': {'gamma': 1.0,  'brightness': 1.0, 'contrast': 1.0},
    '2': {'gamma': 1.1,  'brightness': 1.1, 'contrast': 1.0},
    '3': {'gamma': 1.2,  'brightness': 1.2, 'contrast': 1.0},
    '4': {'gamma': 1.3,  'brightness': 1.3, 'contrast': 1.05},
    '5': {'gamma': 1.5,  'brightness': 1.3, 'contrast': 1.081},
    '6': {'gamma': 1.65, 'brightness': 1.4, 'contrast': 1.121},
    '7': {'gamma': 1.75, 'brightness': 1.5, 'contrast': 1.15},
    '8': {'gamma': 1.7,  'brightness': 1.7, 'contrast': 1.35},
    '9': {'gamma': 1.85, 'brightness': 1.8, 'contrast': 1.45},
    '0': {'gamma': 1.9,  'brightness': 1.9, 'contrast': 1.55},
}

DEFAULT_LUMA_THRESHOLDS = [
    (0.392, 1.0, 1.0,  1.0),
    (0.275, 1.4, 1.0,  1.0),
    (0.196, 1.6, 1.1,  1.15),
    (0.137, 1.8, 1.1,  1.25),
    (0.098, 2.0, 1.15, 1.35),
    (0.059, 2.2, 1.2,  1.45),
    (0.0,   2.4, 1.2,  1.55),
]


def load_config():
    """Create config.ini if missing, then load all settings with safe fallbacks."""
    if not os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                f.write(DEFAULT_CONFIG)
            print(f"Created default config: {CONFIG_PATH}")
        except Exception as e:
            print(f"Warning: Could not create config.ini ({e}). Using built-in defaults.")

    cfg = configparser.ConfigParser()
    try:
        cfg.read(CONFIG_PATH, encoding="utf-8")
    except Exception as e:
        print(f"Warning: Could not parse config.ini ({e}). Using built-in defaults.")

    settings = {
        "refresh_rate": cfg.getfloat("General", "refresh_rate", fallback=0.01),
        "smoothing": cfg.getfloat("General", "smoothing", fallback=0.5),
        "analysis_width": cfg.getint("General", "analysis_width", fallback=384),
        "analysis_height": cfg.getint("General", "analysis_height", fallback=216),
        "show_histogram": cfg.getboolean("Display", "show_histogram", fallback=True),
        "show_lut_window": cfg.getboolean("Display", "show_lut_window", fallback=True),
        "lut_win_size": cfg.getint("Display", "lut_win_size", fallback=256),
        "lut_show_grid": cfg.getboolean("Display", "lut_show_grid", fallback=False),
        "adjustment_step": cfg.getfloat("ManualControls", "adjustment_step", fallback=0.05),
        "min_gamma": cfg.getfloat("ManualControls", "min_gamma", fallback=0.5),
        "max_gamma": cfg.getfloat("ManualControls", "max_gamma", fallback=3.0),
        "min_brightness": cfg.getfloat("ManualControls", "min_brightness", fallback=0.5),
        "max_brightness": cfg.getfloat("ManualControls", "max_brightness", fallback=1.5),
        "min_contrast": cfg.getfloat("ManualControls", "min_contrast", fallback=0.5),
        "max_contrast": cfg.getfloat("ManualControls", "max_contrast", fallback=2.0),
    }

    # Parse ManualPresets
    presets = {}
    if cfg.has_section("ManualPresets"):
        for key, val in cfg.items("ManualPresets"):
            try:
                parts = [float(x.strip()) for x in val.split(",")]
                if len(parts) == 3:
                    presets[key.strip()] = {
                        "gamma": parts[0],
                        "brightness": parts[1],
                        "contrast": parts[2],
                    }
            except ValueError:
                print(f"Warning: Skipping invalid ManualPresets entry '{key} = {val}'")
    if not presets:
        presets = DEFAULT_MANUAL_PRESETS.copy()

    # Parse AutoThresholds (sorted highest threshold to lowest)
    thresholds = []
    if cfg.has_section("AutoThresholds"):
        for key, val in cfg.items("AutoThresholds"):
            try:
                parts = [float(x.strip()) for x in val.split(",")]
                if len(parts) == 4:
                    thresholds.append(tuple(parts))
            except ValueError:
                print(f"Warning: Skipping invalid AutoThresholds entry '{key} = {val}'")
    if thresholds:
        thresholds.sort(key=lambda t: t[0], reverse=True)
    else:
        thresholds = list(DEFAULT_LUMA_THRESHOLDS)

    return settings, presets, thresholds


# Hardware access
gdi32 = ctypes.WinDLL('gdi32')
user32 = ctypes.windll.user32

# 64-bit handle definitions (fixes OverflowError on 64-bit Windows)
user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.ReleaseDC.restype = ctypes.c_int

gdi32.CreateDCW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p]
gdi32.CreateDCW.restype = wintypes.HDC
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.DeleteDC.restype = wintypes.BOOL
gdi32.GetDeviceGammaRamp.argtypes = [wintypes.HDC, ctypes.c_void_p]
gdi32.GetDeviceGammaRamp.restype = wintypes.BOOL
gdi32.SetDeviceGammaRamp.argtypes = [wintypes.HDC, ctypes.c_void_p]
gdi32.SetDeviceGammaRamp.restype = wintypes.BOOL

# 64-bit safe GDI/User32 signatures for per-pixel alpha layered window
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateDIBSection.argtypes = [
    wintypes.HDC, ctypes.c_void_p, wintypes.UINT,
    ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD
]
gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL
user32.UpdateLayeredWindow.argtypes = [
    wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT),
    ctypes.POINTER(wintypes.SIZE), wintypes.HDC, ctypes.POINTER(wintypes.POINT),
    wintypes.COLORREF, ctypes.c_void_p, wintypes.DWORD
]
user32.UpdateLayeredWindow.restype = wintypes.BOOL


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


# Fast screen capture with mss
sct = mss.MSS()

# Load configuration from config.ini
CFG, MANUAL_PRESETS, LUMA_THRESHOLDS = load_config()

REFRESH_RATE = CFG["refresh_rate"]
SMOOTHING = CFG["smoothing"]
ANALYSIS_RESOLUTION = (CFG["analysis_width"], CFG["analysis_height"])
SHOW_HISTOGRAM = CFG["show_histogram"]
SHOW_LUT_WINDOW = CFG["show_lut_window"]
LUT_WIN_SIZE = CFG["lut_win_size"]
LUT_SHOW_GRID = CFG["lut_show_grid"]

ADJUSTMENT_STEP = CFG["adjustment_step"]
MIN_GAMMA = CFG["min_gamma"]
MAX_GAMMA = CFG["max_gamma"]
MIN_BRIGHTNESS = CFG["min_brightness"]
MAX_BRIGHTNESS = CFG["max_brightness"]
MIN_CONTRAST = CFG["min_contrast"]
MAX_CONTRAST = CFG["max_contrast"]

# Current state
current_gamma = 1.0
current_contrast = 1.0
current_brightness = 1.0
current_luma_display = None  # None in manual mode, 0-255 float in auto mode
running = True

# Histogram / LUT window state
histogram_running = False
histogram_thread = None

# Latest applied hardware ramp snapshot for the LUT curve window
lut_lock = threading.Lock()
latest_lut_ramp = None
latest_lut_params = (1.0, 1.0, 1.0)  # (gamma, brightness, contrast)
latest_lut_version = 0


def check_admin_privileges():
    """Check if running with administrator privileges"""
    try:
        return ctypes.windll.shell32.IsUserAnAdmin()
    except Exception:
        return False


def apply_settings(gamma, contrast, brightness=1.0):
    """Apply hardware gamma, contrast, and brightness adjustments to all monitors"""
    global latest_lut_ramp, latest_lut_params, latest_lut_version
    try:
        ramp = (ctypes.c_ushort * 768)()

        for i in range(256):
            n = i / 255.0

            # Apply brightness first
            n = max(0.0, n * brightness)

            # Apply gamma
            gamma_corrected = n ** (1.0 / gamma)

            # Apply contrast
            if contrast != 1.0:
                if contrast > 1.0:
                    contrast_adjusted = (gamma_corrected - 0.5) * contrast + 0.5
                    gamma_corrected = max(0.0, min(1.0, contrast_adjusted))

                    if gamma_corrected > 0.7:
                        highlight_boost = (gamma_corrected - 0.7) * 0.2
                        gamma_corrected = min(1.0, gamma_corrected + highlight_boost)
                else:
                    contrast_adjusted = (gamma_corrected - 0.5) * contrast + 0.5
                    gamma_corrected = max(0.0, min(1.0, contrast_adjusted))

            # Clamp before 16-bit conversion to prevent c_ushort wraparound when brightness > 1.0
            gamma_corrected = max(0.0, min(1.0, gamma_corrected))

            # Convert to 16-bit for hardware
            res = int(gamma_corrected * 65535.0)
            ramp[i] = ramp[i + 256] = ramp[i + 512] = res

        # Snapshot exact 3x256 ramp for the LUT curve window
        ramp_snapshot = np.ctypeslib.as_array(ramp).reshape(3, 256).copy()
        with lut_lock:
            latest_lut_ramp = ramp_snapshot
            latest_lut_params = (float(gamma), float(brightness), float(contrast))
            latest_lut_version += 1

        # Store monitor device names
        monitor_devices = []

        # Callback to enumerate display devices
        def monitor_callback(hmonitor, hdc, rect, data):
            monitor_info = ctypes.create_string_buffer(104)  # MONITORINFOEX size
            ctypes.memset(monitor_info, 0, 104)
            monitor_info_raw = ctypes.cast(monitor_info, ctypes.POINTER(ctypes.c_int))
            monitor_info_raw[0] = 104  # cbSize

            if user32.GetMonitorInfoW(hmonitor, monitor_info):
                # Extract device name from MONITORINFOEX (offset 40)
                device_name = ctypes.wstring_at(ctypes.addressof(monitor_info) + 40)
                monitor_devices.append(device_name)
            return 1

        # Define callback type with 64-bit safe handle types
        MONITORENUMPROC = ctypes.WINFUNCTYPE(
            ctypes.c_int,
            wintypes.HMONITOR,
            wintypes.HDC,
            ctypes.POINTER(wintypes.RECT),
            wintypes.LPARAM
        )

        # Enumerate all monitors
        user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(monitor_callback), 0)

        # Apply gamma ramp to each monitor device
        success_count = 0
        for device_name in monitor_devices:
            try:
                hdc = gdi32.CreateDCW(device_name, None, None, None)
                if hdc:
                    result = gdi32.SetDeviceGammaRamp(hdc, ctypes.byref(ramp))
                    gdi32.DeleteDC(hdc)
                    if result:
                        success_count += 1
            except Exception as e:
                print(f"Error applying to {device_name}: {e}")

        # Also apply to primary DC as fallback
        hdc = user32.GetDC(None)
        gdi32.SetDeviceGammaRamp(hdc, ctypes.byref(ramp))
        user32.ReleaseDC(None, hdc)

        return success_count > 0
    except Exception as e:
        print(f"Error applying display settings: {e}")
        return False


def calculate_luma(img_array):
    """Calculate luma using equal channel weighting from numpy array"""
    r_channel = img_array[:, :, 0] / 255.0
    g_channel = img_array[:, :, 1] / 255.0
    b_channel = img_array[:, :, 2] / 255.0

    luma_equal = (r_channel + g_channel + b_channel) / 3.0
    return np.mean(luma_equal)


def get_target_settings(luma):
    """Get target gamma, contrast, brightness based on luma"""
    for threshold, gamma, brightness, contrast in LUMA_THRESHOLDS:
        if luma >= threshold:
            return gamma, contrast, brightness
    return 2.7, 1.8, 1.0  # Fallback for very dark


def cleanup():
    """Restore default settings"""
    global running, histogram_running, histogram_thread
    running = False
    histogram_running = False

    # Wait for histogram thread to finish
    if histogram_thread and histogram_thread.is_alive():
        histogram_thread.join(timeout=2)

    print("\nRestoring default settings...")
    if apply_settings(1.0, 1.0):
        print("Settings restored successfully!")
    else:
        print("Warning: Could not restore settings")


def signal_handler(sig, frame):
    cleanup()
    sys.exit(0)


# Manual mode functions
def apply_preset(preset_key):
    """Apply a preset from MANUAL_PRESETS"""
    global current_gamma, current_brightness, current_contrast
    if preset_key in MANUAL_PRESETS:
        preset = MANUAL_PRESETS[preset_key]
        current_gamma = preset['gamma']
        current_brightness = preset['brightness']
        current_contrast = preset['contrast']
        apply_settings(current_gamma, current_contrast, current_brightness)
        print(f"\nPreset {preset_key}: γ={current_gamma:.2f} B={current_brightness:.2f} C={current_contrast:.2f}")
        return True
    return False


def adjust_value(value, increase, min_val, max_val, step):
    """Adjust a value within bounds"""
    if increase:
        return min(value + step, max_val)
    else:
        return max(value - step, min_val)


def manual_mode():
    """Manual mode with keyboard controls"""
    global current_gamma, current_brightness, current_contrast, current_luma_display
    global running, histogram_running, histogram_thread

    current_luma_display = None

    # Force histogram on for manual mode (+ LUT window if enabled)
    if HISTOGRAM_AVAILABLE and (histogram_thread is None or not histogram_thread.is_alive()):
        print("Starting histogram display...")
        histogram_thread = threading.Thread(
            target=histogram_display,
            args=(True, SHOW_LUT_WINDOW),
            daemon=True
        )
        histogram_thread.start()
        time.sleep(0.5)

    print("\n" + "="*60)
    print("MANUAL MODE")
    print("="*60)
    print("\nControls:")
    print("  1-0 (top row):     Select preset")
    print("  Ctrl+Alt+b:        Increase brightness")
    print("  Ctrl+Alt+Shift+b:  Decrease brightness")
    print("  Ctrl+Alt+g:        Increase gamma")
    print("  Ctrl+Alt+Shift+g:  Decrease gamma")
    print("  Ctrl+Alt+c:        Increase contrast")
    print("  Ctrl+Alt+Shift+c:  Decrease contrast")
    print("  Ctrl+C:            Exit")
    print("\nPresets:")
    for key, preset in MANUAL_PRESETS.items():
        print(f"  {key}: γ={preset['gamma']:.1f} B={preset['brightness']:.1f} C={preset['contrast']:.1f}")
    print("="*60 + "\n")

    # Apply default preset
    if '1' in MANUAL_PRESETS:
        apply_preset('1')
    elif MANUAL_PRESETS:
        apply_preset(next(iter(MANUAL_PRESETS)))

    # Setup key-down listener
    def on_key_press(event):
        global current_gamma, current_brightness, current_contrast

        if not event.name:
            return

        key = event.name.lower()
        is_keypad = getattr(event, 'is_keypad', False)
        ctrl_pressed = keyboard.is_pressed('ctrl')
        alt_pressed = keyboard.is_pressed('alt')
        shift_pressed = keyboard.is_pressed('shift')

        # Preset keys (1-0) — top row only (ignore Numpad)
        if key in MANUAL_PRESETS and not is_keypad and not ctrl_pressed and not alt_pressed:
            apply_preset(key)

        # Brightness, Gamma, Contrast controls (only when Ctrl+Alt are held)
        elif ctrl_pressed and alt_pressed:
            if key == 'b':
                current_brightness = adjust_value(current_brightness, not shift_pressed, MIN_BRIGHTNESS, MAX_BRIGHTNESS, ADJUSTMENT_STEP)
                apply_settings(current_gamma, current_contrast, current_brightness)
                print(f"\rBrightness: {current_brightness:.2f} (g: gamma, c: contrast)    ", end="", flush=True)

            elif key == 'g':
                current_gamma = adjust_value(current_gamma, not shift_pressed, MIN_GAMMA, MAX_GAMMA, ADJUSTMENT_STEP)
                apply_settings(current_gamma, current_contrast, current_brightness)
                print(f"\rGamma: {current_gamma:.2f} (b: brightness, c: contrast)    ", end="", flush=True)

            elif key == 'c':
                current_contrast = adjust_value(current_contrast, not shift_pressed, MIN_CONTRAST, MAX_CONTRAST, ADJUSTMENT_STEP)
                apply_settings(current_gamma, current_contrast, current_brightness)
                print(f"\rContrast: {current_contrast:.2f} (b: brightness, g: gamma)    ", end="", flush=True)

    keyboard.on_press(on_key_press)

    try:
        print("Current settings: γ={:.2f} B={:.2f} C={:.2f}".format(current_gamma, current_brightness, current_contrast))
        while running:
            time.sleep(0.1)
    except KeyboardInterrupt:
        pass
    finally:
        keyboard.unhook_all()


# Histogram & LUT curve display functions
def get_gamma_luts(display_name=None):
    """Returns (R, G, B) 256-entry uint16 LUTs (0-255) from the active GPU gamma ramp."""
    if not HISTOGRAM_AVAILABLE:
        return None

    hdc = gdi32.CreateDCW("DISPLAY", display_name, None, None) if display_name else user32.GetDC(0)
    if not hdc:
        return None

    ramp = (ctypes.c_ushort * 256 * 3)()
    ok = gdi32.GetDeviceGammaRamp(hdc, ctypes.byref(ramp))

    if display_name:
        gdi32.DeleteDC(hdc)
    else:
        user32.ReleaseDC(0, hdc)

    if not ok:
        return None

    # 16-bit (0-65535) ramp -> 8-bit (0-255) values stored as uint16 for fast luma math
    lut = (np.ctypeslib.as_array(ramp) >> 8).astype(np.uint16)
    return lut[0], lut[1], lut[2]


def draw_lut_curve(ramp_3x256, gamma, brightness, contrast, luma_255=None, size=256, show_grid=True):
    """Render a pure Gamma Panel-style tone-transfer curve from a 3x256 16-bit LUT."""
    img = np.zeros((size, size, 3), dtype=np.uint8)

    if show_grid:
        for frac in (0.25, 0.5, 0.75):
            pos = int(round(frac * (size - 1)))
            cv2.line(img, (pos, 0), (pos, size - 1), (28, 28, 28), 1)
            cv2.line(img, (0, pos), (size - 1, pos), (28, 28, 28), 1)
        cv2.line(img, (0, size - 1), (size - 1, 0), (55, 55, 55), 1, cv2.LINE_AA)

    x_coords = np.linspace(0, size - 1, 256).astype(np.int32)
    norm = ramp_3x256.astype(np.float32) / 65535.0
    y_coords = np.clip(np.round((1.0 - norm) * (size - 1)), 0, size - 1).astype(np.int32)

    # White line when R/G/B match; separate BGR-colored curves if they ever diverge
    if np.array_equal(ramp_3x256[0], ramp_3x256[1]) and np.array_equal(ramp_3x256[1], ramp_3x256[2]):
        pts = np.column_stack((x_coords, y_coords[0]))
        cv2.polylines(img, [pts], False, (255, 255, 255), 1, cv2.LINE_AA)
    else:
        for ch_idx, color in ((2, (255, 80, 80)), (1, (80, 255, 80)), (0, (80, 80, 255))):
            pts = np.column_stack((x_coords, y_coords[ch_idx]))
            cv2.polylines(img, [pts], False, color, 1, cv2.LINE_AA)

    # Clipped percentage excluding natural endpoints (input 0->0, input 255->65535)
    blk_clip = float(np.mean(ramp_3x256[:, 1:] == 0) * 100.0)
    wht_clip = float(np.mean(ramp_3x256[:, :-1] >= 65535) * 100.0)

    # Top-left readout with 1px black drop-shadow so it stays legible over high curves
    scale = max(0.32, 0.38 * (size / 256.0))
    thick = max(1, int(round(size / 256.0)))
    pad_x = max(6, int(round(8 * (size / 256.0))))
    line_y = max(14, int(round(16 * (size / 256.0))))
    line_step = max(12, int(round(14 * (size / 256.0))))

    lines = [
        (f"G:{gamma:.2f} B:{brightness:.2f} C:{contrast:.2f}", (245, 245, 245)),
        (f"Clip B:{blk_clip:.1f}% W:{wht_clip:.1f}%", (175, 175, 175)),
        (f"Luma: {luma_255:.0f}" if luma_255 is not None else "Manual", (150, 150, 150)),
    ]

    for i, (text, color) in enumerate(lines):
        y = line_y + i * line_step
        cv2.putText(img, text, (pad_x + 1, y + 1), cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), thick + 1, cv2.LINE_AA)
        cv2.putText(img, text, (pad_x, y), cv2.FONT_HERSHEY_SIMPLEX, scale, color, thick, cv2.LINE_AA)

    return img


def histogram_display(show_hist=True, show_lut=True):
    """Run the taskbar luminance histogram and/or LUT curve window on one OpenCV thread"""
    global histogram_running

    if not HISTOGRAM_AVAILABLE or (not show_hist and not show_lut):
        return

    # Enable DPI awareness
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        ctypes.windll.user32.SetProcessDPIAware()

    WIN_NAME = "Live Luminance Histogram"
    LUT_WIN_NAME = "LUT Curve"
    W, H = 500, 47    # 2px per brightness level (0-255)
    BG_ALPHA = 0    # 0 = invisible, 255 = solid black
    FILL_ALPHA = 255  # Opacity of the shaded area under the curve
    lut_size = max(128, int(LUT_WIN_SIZE))

    # Get screen dimensions
    screen_w = win32api.GetSystemMetrics(0)
    screen_h = win32api.GetSystemMetrics(1)

    # Position histogram in bottom-left corner
    hist_x = 800
    hist_y = screen_h - H - 1

    camera = None
    hwnd = None
    hdc_screen = None
    hdc_mem = None
    hbmp = None
    old_bmp = None
    hist_active = bool(show_hist)
    lut_active = bool(show_lut)
    lut_shown_once = False
    last_lut_ver = -1
    last_luma_int = -1
    identity_ramp = np.tile(np.linspace(0, 65535, 256, dtype=np.uint16), (3, 1))

    if hist_active:
        try:
            camera = dxcam.create(output_color="RGB", region=(hist_x + W, 0, screen_w, screen_h))
            if camera is None:
                print("Failed to create DXCamera for histogram. DirectX may not be available.")
                hist_active = False
            else:
                camera.start(target_fps=30, video_mode=False)
        except Exception as e:
            print(f"Error initializing histogram camera: {e}")
            hist_active = False

    if not hist_active and not lut_active:
        return

    if hist_active:
        cv2.namedWindow(WIN_NAME, cv2.WINDOW_NORMAL)
        cv2.waitKey(10)

        # Set borderless layered topmost tool window (per-pixel alpha via UpdateLayeredWindow)
        hwnd = win32gui.FindWindow(None, WIN_NAME)
        if hwnd:
            win32gui.SetWindowLong(hwnd, win32con.GWL_STYLE, win32con.WS_POPUP | win32con.WS_VISIBLE)

            exstyle = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            exstyle = (
                exstyle
                | win32con.WS_EX_LAYERED
                | win32con.WS_EX_TOOLWINDOW
                | win32con.WS_EX_TOPMOST
                | win32con.WS_EX_NOACTIVATE
            ) & ~win32con.WS_EX_APPWINDOW
            win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, exstyle)

            win32gui.SetWindowPos(
                hwnd,
                win32con.HWND_TOPMOST,
                hist_x,
                hist_y,
                W,
                H,
                win32con.SWP_FRAMECHANGED
                | win32con.SWP_SHOWWINDOW
                | win32con.SWP_NOACTIVATE
                | win32con.SWP_NOSENDCHANGING,
            )

        # Create 32-bit top-down DIB section for UpdateLayeredWindow
        hdc_screen = user32.GetDC(None)
        hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth = W
        bmi.biHeight = -H  # Top-down
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0  # BI_RGB

        bits_ptr = ctypes.c_void_p()
        hbmp = gdi32.CreateDIBSection(hdc_mem, ctypes.byref(bmi), 0, ctypes.byref(bits_ptr), None, 0)
        old_bmp = gdi32.SelectObject(hdc_mem, hbmp)

        pt_dst = wintypes.POINT(hist_x, hist_y)
        pt_src = wintypes.POINT(0, 0)
        wnd_size = wintypes.SIZE(W, H)
        blend = BLENDFUNCTION(0, 0, 255, 1)  # AC_SRC_OVER, SourceConstantAlpha=255, AC_SRC_ALPHA

        log_scale = False
        x_coords = np.linspace(0, W - 1, 256).astype(np.int32)
        frame_count = 0
        luts = get_gamma_luts()

        # Pure black (0, 0, 0) semi-transparent background + Lightroom's 5 tonal zone dividers
        base_bg = np.zeros((H, W, 4), dtype=np.uint8)
        base_bg[:, :, 3] = BG_ALPHA
        for frac in (0.2, 0.4, 0.6, 0.8):
            x = int(W * frac)
            cv2.line(base_bg, (x, 0), (x, H), (45, 45, 45, BG_ALPHA), 1)

    if lut_active:
        cv2.namedWindow(LUT_WIN_NAME, cv2.WINDOW_NORMAL)
        cv2.resizeWindow(LUT_WIN_NAME, lut_size, lut_size)
        lut_x = 1
        lut_y = max(0, screen_h - H - lut_size - 48)
        cv2.moveWindow(LUT_WIN_NAME, lut_x, lut_y)

    histogram_running = True

    try:
        while histogram_running and running and (hist_active or lut_active):
            if hist_active:
                frame = camera.get_latest_frame()
                if frame is not None:
                    # Poll gamma ramp every 10 frames
                    if frame_count % 10 == 0:
                        new_luts = get_gamma_luts()
                        if new_luts is not None:
                            luts = new_luts
                    frame_count += 1

                    # 2x subsampled integer Rec. 709 luma
                    sub = frame[::2, ::2]
                    if luts is not None:
                        r_lut, g_lut, b_lut = luts
                        luma = (
                            r_lut[sub[:, :, 0]] * 54
                            + g_lut[sub[:, :, 1]] * 183
                            + b_lut[sub[:, :, 2]] * 19
                        ) >> 8
                    else:
                        luma = (
                            sub[:, :, 0].astype(np.uint16) * 54
                            + sub[:, :, 1].astype(np.uint16) * 183
                            + sub[:, :, 2].astype(np.uint16) * 19
                        ) >> 8

                    hist = np.bincount(luma.ravel(), minlength=256).astype(np.float32)

                    if log_scale:
                        hist = np.log1p(hist)

                    peak = hist.max()
                    if peak > 0:
                        hist = (hist / peak) * (H - 4)

                    y_coords = (H - 1 - hist).astype(np.int32)
                    curve_pts = np.column_stack((x_coords, y_coords))

                    canvas = base_bg.copy()

                    # Shaded fill under the curve
                    poly_pts = np.vstack(([0, H - 1], curve_pts, [W - 1, H - 1]))
                    cv2.fillPoly(canvas, [poly_pts], (110, 125, 130, FILL_ALPHA))

                    # 100% opaque (alpha = 255) crisp white graph line
                    cv2.polylines(canvas, [curve_pts], False, (255, 255, 255, 255), 1, cv2.LINE_AA)

                    # Premultiply RGB by alpha (required by Windows UpdateLayeredWindow)
                    alpha = canvas[:, :, 3:4].astype(np.uint16)
                    canvas[:, :, :3] = ((canvas[:, :, :3].astype(np.uint16) * alpha) // 255).astype(np.uint8)

                    # Push BGRA buffer directly to the layered window
                    ctypes.memmove(bits_ptr, canvas.ctypes.data, canvas.nbytes)
                    if hwnd:
                        user32.UpdateLayeredWindow(
                            hwnd, hdc_screen, ctypes.byref(pt_dst), ctypes.byref(wnd_size),
                            hdc_mem, ctypes.byref(pt_src), 0, ctypes.byref(blend), 2  # ULW_ALPHA
                        )
                        # Re-assert topmost every 30 frames without stealing focus
                        if frame_count % 30 == 0:
                            win32gui.SetWindowPos(
                                hwnd,
                                win32con.HWND_TOPMOST,
                                0, 0, 0, 0,
                                win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE,
                            )

            if lut_active:
                if lut_shown_once:
                    try:
                        if cv2.getWindowProperty(LUT_WIN_NAME, cv2.WND_PROP_VISIBLE) < 1:
                            lut_active = False
                    except cv2.error:
                        lut_active = False

                if lut_active:
                    with lut_lock:
                        ver = latest_lut_version
                        ramp_snap = latest_lut_ramp.copy() if latest_lut_ramp is not None else None
                        g, b, c = latest_lut_params
                    luma_val = current_luma_display
                    luma_int = None if luma_val is None else int(round(luma_val))

                    if ver != last_lut_ver or luma_int != last_luma_int or not lut_shown_once:
                        if ramp_snap is None:
                            ramp_snap = identity_ramp
                        lut_img = draw_lut_curve(
                            ramp_snap, g, b, c,
                            luma_255=luma_val,
                            size=lut_size,
                            show_grid=LUT_SHOW_GRID,
                        )
                        cv2.imshow(LUT_WIN_NAME, lut_img)
                        lut_shown_once = True
                        last_lut_ver = ver
                        last_luma_int = luma_int

            key = cv2.waitKey(16) & 0xFF
            if key in (ord("q"), 27):  # Q or ESC
                break
            elif key == ord("l") and hist_active:
                log_scale = not log_scale
    finally:
        histogram_running = False
        if camera is not None:
            camera.stop()
        if hdc_mem and old_bmp:
            gdi32.SelectObject(hdc_mem, old_bmp)
        if hbmp:
            gdi32.DeleteObject(hbmp)
        if hdc_mem:
            gdi32.DeleteDC(hdc_mem)
        if hdc_screen:
            user32.ReleaseDC(None, hdc_screen)
        cv2.destroyAllWindows()


def main():
    global current_gamma, current_contrast, current_brightness, current_luma_display
    global running, histogram_thread

    # Check for administrator privileges
    if not check_admin_privileges():
        print("\n" + "="*60)
        print("⚠️  WARNING: NOT RUNNING AS ADMINISTRATOR")
        print("="*60)
        print("\nThis app requires Administrator privileges to modify")
        print("display settings. Without admin rights, the screen adjustments")
        print("will not work on most Windows systems.")
        print("\n" + "="*60)
        print("\nContinuing anyway (adjustments will likely fail)...\n")
        time.sleep(2)

    print("Simple Luma Booster")
    print(f"Config: {CONFIG_PATH}")
    print("Press Ctrl+C to stop\n")

    # Ask for mode selection
    print("Select mode:")
    print("  1 - Auto mode (automatic luma-based adjustment)")
    print("  2 - Manual mode (keyboard controls)")

    while True:
        choice = input("\nEnter choice (1 or 2): ").strip()
        if choice in ('1', '2'):
            break
        print("Invalid choice. Please enter 1 or 2.")

    manual_mode_enabled = (choice == '2')

    # Run selected mode
    if manual_mode_enabled:
        manual_mode()
        return

    # Start histogram and/or LUT curve display for auto mode if enabled and available
    if (SHOW_HISTOGRAM or SHOW_LUT_WINDOW) and HISTOGRAM_AVAILABLE:
        print("Starting display overlays...")
        histogram_thread = threading.Thread(
            target=histogram_display,
            args=(SHOW_HISTOGRAM, SHOW_LUT_WINDOW),
            daemon=True
        )
        histogram_thread.start()
        time.sleep(0.5)  # Give it time to initialize
    elif (SHOW_HISTOGRAM or SHOW_LUT_WINDOW) and not HISTOGRAM_AVAILABLE:
        print("Display overlays requested but dependencies not available.")
        print("Install with: pip install opencv-python dxcam pywin32\n")

    try:
        import signal
        signal.signal(signal.SIGINT, signal_handler)

        # Get primary monitor resolution
        screen_width = user32.GetSystemMetrics(0)
        screen_height = user32.GetSystemMetrics(1)

        print(f"Screen resolution: {screen_width}x{screen_height}")
        print(f"Analysis: Full screen every {REFRESH_RATE*1000:.0f}ms")
        print(f"Smoothing: {SMOOTHING} (lower = smoother transitions)\n")

        frame_count = 0
        print_every = 10  # Only print every N frames to reduce I/O overhead

        while running:
            # Ultra-fast capture: mss directly to numpy, no PIL
            monitor = sct.monitors[1]  # Primary monitor
            screenshot = sct.grab(monitor)
            # Convert BGRA to RGB numpy array directly
            img = np.array(screenshot)
            img = img[:, :, :3]  # Drop alpha channel (BGRA -> BGR)
            img = img[:, :, ::-1]  # BGR -> RGB

            # Fast numpy downsampling (stride instead of PIL resize)
            h, w = img.shape[:2]
            target_h, target_w = ANALYSIS_RESOLUTION
            # Calculate stride for downsampling
            stride_h = max(1, h // target_h)
            stride_w = max(1, w // target_w)
            downsampled = img[::stride_h, ::stride_w]

            # Calculate luma
            luma = calculate_luma(downsampled)
            current_luma_display = float(luma * 255.0)

            # Get target settings based on luma
            target_gamma, target_contrast, target_brightness = get_target_settings(luma)

            # Smooth transitions
            current_gamma += (target_gamma - current_gamma) * SMOOTHING
            current_contrast += (target_contrast - current_contrast) * SMOOTHING
            current_brightness += (target_brightness - current_brightness) * SMOOTHING

            # Apply settings
            apply_settings(current_gamma, current_contrast, current_brightness)

            # Display only every N frames to reduce I/O overhead
            frame_count += 1
            if frame_count % print_every == 0:
                luma_255 = luma * 255
                print(f"\rLuma: {luma_255:.0f}      Adjusted: γ{current_gamma:.2f} C{current_contrast:.2f} B{current_brightness:.2f}", end="", flush=True)

            time.sleep(REFRESH_RATE)

    except KeyboardInterrupt:
        print(f"\n\nStopping adjustments...")
    except Exception as e:
        print(f"\n\nError: {e}")
    finally:
        cleanup()


if __name__ == "__main__":
    main()