import ctypes
import numpy as np
import mss
import time
import sys
import os
import threading
import keyboard
from ctypes import wintypes

# Optional histogram display
try:
    import cv2
    import dxcam
    import win32api
    import win32gui
    import win32con
    HISTOGRAM_AVAILABLE = True
except ImportError:
    HISTOGRAM_AVAILABLE = False
    print("Note: Histogram display requires cv2, dxcam, pywin32. Install with: pip install opencv-python dxcam pywin32")

# Hardware access
gdi32 = ctypes.WinDLL('gdi32')
user32 = ctypes.windll.user32

# Fast screen capture with mss
sct = mss.MSS()

# Configuration
REFRESH_RATE = 0.01  # Screen analysis interval (seconds) - 100Hz max realistic
SMOOTHING = 0.5       # Transition speed (0.05-0.9) - lower = smoother
ANALYSIS_RESOLUTION = (384, 216)  # Downscale for performance
SHOW_HISTOGRAM = True  # Enable/disable luminance histogram display

# Manual mode presets (1-0 keys)
MANUAL_PRESETS = {
    '1': {'gamma': 1.0, 'brightness': 1.0, 'contrast': 1.0},    # Default
    '2': {'gamma': 1.2, 'brightness': 1.0, 'contrast': 1.1},    # Slight boost
    '3': {'gamma': 1.4, 'brightness': 1.0, 'contrast': 1.2},    # Moderate boost
    '4': {'gamma': 1.6, 'brightness': 1.0, 'contrast': 1.3},    # High boost
    '5': {'gamma': 1.8, 'brightness': 1.0, 'contrast': 1.4},    # Very high boost
    '6': {'gamma': 2.0, 'brightness': 1.0, 'contrast': 1.5},    # Extreme boost
    '7': {'gamma': 2.2, 'brightness': 1.0, 'contrast': 1.6},    # Maximum boost
    '8': {'gamma': 2.4, 'brightness': 1.0, 'contrast': 1.7},    # Ultra boost
    '9': {'gamma': 2.6, 'brightness': 1.0, 'contrast': 1.8},    # Maximum ultra boost
    '0': {'gamma': 2.8, 'brightness': 1.0, 'contrast': 1.9},    # Extreme dark mode
}

# Manual mode adjustment step sizes
ADJUSTMENT_STEP = 0.05  # Amount to change per keypress
MIN_GAMMA = 0.5
MAX_GAMMA = 3.0
MIN_BRIGHTNESS = 0.5
MAX_BRIGHTNESS = 1.5
MIN_CONTRAST = 0.5
MAX_CONTRAST = 2.0

# Luma thresholds and corresponding gamma/contrast/brightness values
# luma ≥ 100/255 (0.392): no boost
# 70/255 ≤ luma < 100/255: gamma 1.4, brightness 1, contrast 1.1
# 50/255 ≤ luma < 70/255: gamma 1.8, brightness 1, contrast 1.3
# 35/255 ≤ luma < 50/255: gamma 2.0, brightness 1, contrast 1.4
# 25/255 ≤ luma < 35/255: gamma 2.4, brightness 1, contrast 1.6
# 15/255 ≤ luma < 25/255: gamma 21.7, brightness 1, contrast 1.8
# luma < 15/255: gamma 2.7, brightness 1, contrast 1.8

LUMA_THRESHOLDS = [
    (0.392, 0.99, 0.99, 1.0),    # ≥ 100/255: no boost
    (0.275, 1.4, 0.99, 1.1),    # 70/255 ≤ luma < 100/255
    (0.196, 1.8, 0.99, 1.3),    # 50/255 ≤ luma < 70/255
    (0.137, 2.0, 0.99, 1.4),    # 35/255 ≤ luma < 50/255
    (0.098, 2.4, 0.99, 1.6),    # 25/255 ≤ luma < 35/255
    (0.059, 2.7, 0.99, 1.8),    # 15/255 ≤ luma < 25/255
    (0.0,   2.7, 0.99, 1.8),    # < 15/255
]

# Current state
current_gamma = 1.0
current_contrast = 1.0
current_brightness = 1.0
running = True

# Histogram state
histogram_running = False
histogram_thread = None  # Will be initialized when needed

def check_admin_privileges():
    """Check if running with administrator privileges"""
    try:
        return ctypes.windll.shell32.IsUserAnAdmin()
    except:
        return False

def apply_settings(gamma, contrast, brightness=1.0):
    """Apply hardware gamma, contrast, and brightness adjustments to all monitors"""
    try:
        ramp = (ctypes.c_ushort * 768)()
        
        for i in range(256):
            n = i / 255.0
            
            # Apply brightness first
            n = n * brightness
            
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
            
            # Convert to 16-bit for hardware
            res = int(gamma_corrected * 65535.0)
            ramp[i] = ramp[i + 256] = ramp[i + 512] = res
        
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
        
        # Define callback type
        MONITORENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.POINTER(ctypes.c_int), ctypes.c_ulong)
        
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
    global current_gamma, current_brightness, current_contrast, running, histogram_running, histogram_thread
    
    # Force histogram on for manual mode
    if HISTOGRAM_AVAILABLE and (histogram_thread is None or not histogram_thread.is_alive()):
        print("Starting histogram display...")
        histogram_thread = threading.Thread(target=histogram_display, daemon=True)
        histogram_thread.start()
        time.sleep(0.5)
    
    print("\n" + "="*60)
    print("MANUAL MODE")
    print("="*60)
    print("\nControls:")
    print("  1-0: Select preset")
    print("  Ctrl+b:   Increase brightness")
    print("  Ctrl+Shift+b: Decrease brightness")
    print("  Ctrl+g:   Increase gamma")
    print("  Ctrl+Shift+g: Decrease gamma")
    print("  Ctrl+c:   Increase contrast")
    print("  Ctrl+Shift+c: Decrease contrast")
    print("  Ctrl+Q: Exit")
    print("\nPresets:")
    for key, preset in MANUAL_PRESETS.items():
        print(f"  {key}: γ={preset['gamma']:.1f} B={preset['brightness']:.1f} C={preset['contrast']:.1f}")
    print("="*60 + "\n")
    
    # Apply default preset
    apply_preset('1')
    
    # Setup keyboard hooks
    def on_key_press(event):
        global current_gamma, current_brightness, current_contrast, running
        
        # Check for Ctrl and Shift keys
        ctrl_pressed = keyboard.is_pressed('ctrl')
        shift_pressed = keyboard.is_pressed('shift')
        
        # Preset keys (1-0) - work without Ctrl
        if event.name in MANUAL_PRESETS:
            apply_preset(event.name)
        
        # Exit on Ctrl+Q
        elif ctrl_pressed and event.name == 'q':
            running = False
            return
        
        # Only process b/g/c if Ctrl is held (safety measure)
        elif ctrl_pressed:
            # Brightness controls
            if event.name == 'b':
                if shift_pressed:
                    current_brightness = adjust_value(current_brightness, False, MIN_BRIGHTNESS, MAX_BRIGHTNESS, ADJUSTMENT_STEP)
                else:
                    current_brightness = adjust_value(current_brightness, True, MIN_BRIGHTNESS, MAX_BRIGHTNESS, ADJUSTMENT_STEP)
                apply_settings(current_gamma, current_contrast, current_brightness)
                print(f"\rBrightness: {current_brightness:.2f} (g: gamma, c: contrast)    ", end="", flush=True)
            
            # Gamma controls
            elif event.name == 'g':
                if shift_pressed:
                    current_gamma = adjust_value(current_gamma, False, MIN_GAMMA, MAX_GAMMA, ADJUSTMENT_STEP)
                else:
                    current_gamma = adjust_value(current_gamma, True, MIN_GAMMA, MAX_GAMMA, ADJUSTMENT_STEP)
                apply_settings(current_gamma, current_contrast, current_brightness)
                print(f"\rGamma: {current_gamma:.2f} (b: brightness, c: contrast)    ", end="", flush=True)
            
            # Contrast controls (Ctrl+c or Ctrl+Shift+c)
            elif event.name == 'c':
                if shift_pressed:
                    current_contrast = adjust_value(current_contrast, False, MIN_CONTRAST, MAX_CONTRAST, ADJUSTMENT_STEP)
                else:
                    current_contrast = adjust_value(current_contrast, True, MIN_CONTRAST, MAX_CONTRAST, ADJUSTMENT_STEP)
                apply_settings(current_gamma, current_contrast, current_brightness)
                print(f"\rContrast: {current_contrast:.2f} (b: brightness, g: gamma)    ", end="", flush=True)
    
    keyboard.hook(on_key_press)
    
    try:
        print("Current settings: γ={:.2f} B={:.2f} C={:.2f}".format(current_gamma, current_brightness, current_contrast))
        while running:
            time.sleep(0.1)
    except KeyboardInterrupt:
        pass
    finally:
        keyboard.unhook_all()

# Histogram display functions (from waveform.py)
def get_gamma_luts(display_name=None):
    """Returns (R, G, B) 256-entry uint16 LUTs (0-255) from the active GPU gamma ramp."""
    if not HISTOGRAM_AVAILABLE:
        return None
    
    # Configure ctypes for gamma ramp if not already done
    if not hasattr(gdi32.GetDeviceGammaRamp, 'argtypes'):
        gdi32.GetDeviceGammaRamp.argtypes = [ctypes.c_int, ctypes.c_void_p]
        gdi32.GetDeviceGammaRamp.restype = wintypes.BOOL
    
    hdc = gdi32.CreateDCW("DISPLAY", display_name, None, None) if display_name else user32.GetDC(0)
    if not hdc:
        return None

    ramp = (ctypes.c_ushort * 256 * 3)()
    # Cast hdc to c_int to handle 64-bit Windows
    ok = gdi32.GetDeviceGammaRamp(ctypes.c_int(hdc), ctypes.byref(ramp))

    if display_name:
        gdi32.DeleteDC(hdc)
    else:
        user32.ReleaseDC(0, hdc)

    if not ok:
        return None

    # 16-bit (0-65535) ramp -> 8-bit (0-255) values stored as uint16 for fast luma math
    lut = (np.ctypeslib.as_array(ramp) >> 8).astype(np.uint16)
    return lut[0], lut[1], lut[2]

def histogram_display():
    """Run the luminance histogram display in a separate thread"""
    global histogram_running
    
    if not HISTOGRAM_AVAILABLE:
        return
    
    # Enable DPI awareness
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        ctypes.windll.user32.SetProcessDPIAware()
    
    # Gamma ramp API setup for histogram
    gdi32_hist = ctypes.windll.gdi32
    user32_hist = ctypes.windll.user32
    
    user32_hist.GetDC.argtypes = [wintypes.HWND]
    user32_hist.GetDC.restype = wintypes.HDC
    user32_hist.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32_hist.ReleaseDC.restype = ctypes.c_int
    
    gdi32_hist.CreateDCW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p]
    gdi32_hist.CreateDCW.restype = wintypes.HDC
    gdi32_hist.DeleteDC.argtypes = [wintypes.HDC]
    gdi32_hist.DeleteDC.restype = wintypes.BOOL
    
    gdi32_hist.GetDeviceGammaRamp.argtypes = [wintypes.HDC, ctypes.c_void_p]
    gdi32_hist.GetDeviceGammaRamp.restype = wintypes.BOOL
    
    WIN_NAME = "Live Luminance Histogram"
    W, H = 500, 47  # 2px per brightness level (0-255)
    
    # Get screen dimensions
    screen_w = win32api.GetSystemMetrics(0)
    screen_h = win32api.GetSystemMetrics(1)
    
    # Position histogram in bottom-left corner
    hist_x = 1
    hist_y = screen_h - H - 1
    
    try:
        # Capture full screen instead of region to avoid invalid region issues
        camera = dxcam.create(output_color="RGB")
        if camera is None:
            print("Failed to create DXCamera for histogram. DirectX may not be available.")
            return
        camera.start(target_fps=30, video_mode=False)
    except Exception as e:
        print(f"Error initializing histogram camera: {e}")
        return
    
    cv2.namedWindow(WIN_NAME, cv2.WINDOW_NORMAL)
    cv2.setWindowProperty(WIN_NAME, cv2.WND_PROP_TOPMOST, 1)
    
    # Force window to render before applying transparency
    cv2.waitKey(10)
    
    # Set window transparency and remove borders using Win32 API
    hwnd = win32gui.FindWindow(None, WIN_NAME)
    if hwnd:
        # True borderless popup
        win32gui.SetWindowLong(hwnd, win32con.GWL_STYLE, win32con.WS_POPUP | win32con.WS_VISIBLE)
        
        # Mark as layered tool window
        exstyle = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
        exstyle = (exstyle | win32con.WS_EX_LAYERED | win32con.WS_EX_TOOLWINDOW) & ~win32con.WS_EX_APPWINDOW
        win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, exstyle)
        win32gui.SetLayeredWindowAttributes(hwnd, 0, 220, win32con.LWA_ALPHA)
        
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
    luts = get_gamma_luts()
    
    # Pre-build background with Lightroom's 5 tonal zone dividers
    base_bg = np.full((H, W, 3), 24, dtype=np.uint8)
    for frac in (0.2, 0.4, 0.6, 0.8):
        x = int(W * frac)
        cv2.line(base_bg, (x, 0), (x, H), (45, 45, 45), 1)
    
    histogram_running = True
    
    try:
        while histogram_running and running:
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
                
                # Filled polygon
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
        histogram_running = False
        if 'camera' in locals() and camera is not None:
            camera.stop()
        cv2.destroyAllWindows()

def main():
    global current_gamma, current_contrast, current_brightness, running, histogram_thread
    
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
    
    # Start histogram display for auto mode if enabled and available
    if SHOW_HISTOGRAM and HISTOGRAM_AVAILABLE:
        print("Starting histogram display...")
        histogram_thread = threading.Thread(target=histogram_display, daemon=True)
        histogram_thread.start()
        time.sleep(0.5)  # Give it time to initialize
    elif SHOW_HISTOGRAM and not HISTOGRAM_AVAILABLE:
        print("Histogram display requested but dependencies not available.")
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
