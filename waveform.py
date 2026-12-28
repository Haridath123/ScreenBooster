import cv2
import dxcam
import numpy as np
import sys
import win32api
import win32gui
import win32con
import ctypes
from ctypes import wintypes

# Enable DPI awareness
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    ctypes.windll.user32.SetProcessDPIAware()

# Gamma ramp API setup
gdi32 = ctypes.windll.gdi32
user32 = ctypes.windll.user32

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


def get_gamma_luts(display_name=None):
    """Returns (R, G, B) 256-entry uint16 LUTs (0-255) from the active GPU gamma ramp."""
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

WIN_NAME = "Live Luminance Histogram"
W, H = 500, 47  # 2px per brightness level (0-255)

# Get screen dimensions
screen_w = win32api.GetSystemMetrics(0)
screen_h = win32api.GetSystemMetrics(1)

# Position histogram in bottom-left corner
hist_x = 1
hist_y = screen_h - H - 1

try:
    camera = dxcam.create(output_color="RGB", region=(hist_x + W, 0, screen_w, screen_h))
    if camera is None:
        raise RuntimeError("Failed to create DXCamera. DirectX may not be available.")
    camera.start(target_fps=30, video_mode=False)
except Exception as e:
    print(f"Error initializing camera: {e}", file=sys.stderr)
    sys.exit(1)

cv2.namedWindow(WIN_NAME, cv2.WINDOW_NORMAL)
cv2.setWindowProperty(WIN_NAME, cv2.WND_PROP_TOPMOST, 1)

# Force window to render before applying transparency
cv2.waitKey(10)

# Set window transparency and remove borders using Win32 API
hwnd = win32gui.FindWindow(None, WIN_NAME)
if hwnd:
    # True borderless popup (removes leftover WS_OVERLAPPED / WS_SYSMENU chrome)
    win32gui.SetWindowLong(hwnd, win32con.GWL_STYLE, win32con.WS_POPUP | win32con.WS_VISIBLE)

    # Mark as layered tool window so window managers/snappers skip it
    exstyle = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
    exstyle = (exstyle | win32con.WS_EX_LAYERED | win32con.WS_EX_TOOLWINDOW) & ~win32con.WS_EX_APPWINDOW
    win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, exstyle)
    win32gui.SetLayeredWindowAttributes(hwnd, 0, 220, win32con.LWA_ALPHA)

    # SWP_NOSENDCHANGING stops WM_WINDOWPOSCHANGING hooks from rewriting x/y
    win32gui.SetWindowPos(
        hwnd,
        win32con.HWND_TOPMOST,
        hist_x,
        hist_y,
        W,
        H,
        win32con.SWP_FRAMECHANGED | win32con.SWP_SHOWWINDOW | win32con.SWP_NOSENDCHANGING,
    )

log_scale = False
x_coords = np.linspace(0, W - 1, 256).astype(np.int32)
frame_count = 0
luts = get_gamma_luts()  # Pass r"\\.\DISPLAY2" if monitoring a second display

# Pre-build background with Lightroom's 5 tonal zone dividers
base_bg = np.full((H, W, 3), 24, dtype=np.uint8)
for frac in (0.2, 0.4, 0.6, 0.8):
    x = int(W * frac)
    cv2.line(base_bg, (x, 0), (x, H), (45, 45, 45), 1)

try:
    while True:
        frame = camera.get_latest_frame()
        if frame is not None:
            # Poll gamma ramp every 10 frames
            if frame_count % 10 == 0:
                new_luts = get_gamma_luts()
                if new_luts is not None:
                    luts = new_luts
            frame_count += 1

            # 2x subsampled integer Rec. 709 luma (fast, exact 0-255 range)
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

            # Filled polygon (Lightroom-style translucent slate fill)
            poly_pts = np.vstack(([0, H - 1], curve_pts, [W - 1, H - 1]))
            canvas = base_bg.copy()
            overlay = canvas.copy()
            cv2.fillPoly(overlay, [poly_pts], (110, 125, 130))
            cv2.addWeighted(overlay, 0.45, canvas, 0.55, 0, canvas)

            # Crisp white top outline
            cv2.polylines(canvas, [curve_pts], False, (240, 240, 240), 1, cv2.LINE_AA)

            cv2.imshow(WIN_NAME, canvas)

        key = cv2.waitKey(16) & 0xFF
        if key in (ord("q"), 27):  # Q or ESC
            break
        elif key == ord("l"):
            log_scale = not log_scale
finally:
    if 'camera' in locals() and camera is not None:
        camera.stop()
    cv2.destroyAllWindows()
