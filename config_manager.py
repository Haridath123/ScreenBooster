import configparser
import os
import sys

if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(sys.executable)
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))

CONFIG_PATH = os.path.join(APP_DIR, "config.ini")

DEFAULT_CONFIG = """\
[General]
# Startup mode: auto or manual
default_mode = auto
# Screen analysis interval in seconds (0.033 = ~30Hz)
refresh_rate = 0.033
# Transition speed (0.05 - 0.9, lower = smoother)
smoothing = 0.35

[Display]
lut_show_grid = false
always_on_top = false

[ManualControls]
min_gamma = 0.5
max_gamma = 3.0
min_brightness = 0.5
max_brightness = 2.0
min_contrast = 0.5
max_contrast = 2.0

[AutoThresholds]
# Format: luma_threshold (0.0-1.0), gamma, brightness, contrast
tier_1 = 0.392, 1.000, 1.000, 1.000
tier_2 = 0.275, 1.100, 1.050, 1.110
tier_3 = 0.196, 1.200, 1.100, 1.230
tier_4 = 0.137, 1.300, 1.150, 1.380
tier_5 = 0.098, 1.390, 1.180, 1.450
tier_6 = 0.059, 1.560, 1.170, 1.500
tier_7 = 0.000, 1.650, 1.190, 1.630

[Profiles]
# Format: name = gamma, brightness, contrast, hotkey
Preset 1 = 1.00, 1.00, 1.00, 1
Preset 2 = 1.10, 1.05, 1.11, 2
Preset 3 = 1.20, 1.10, 1.23, 3
Preset 4 = 1.30, 1.15, 1.38, 4
Preset 5 = 1.39, 1.18, 1.45, 5
Preset 6 = 1.56, 1.17, 1.50, 6
Preset 7 = 1.65, 1.19, 1.63, 7
"""

DEFAULT_PROFILES = {
    "Preset 1": {"gamma": 1.00, "brightness": 1.00, "contrast": 1.00, "hotkey": "1"},
    "Preset 2": {"gamma": 1.10, "brightness": 1.05, "contrast": 1.11, "hotkey": "2"},
    "Preset 3": {"gamma": 1.20, "brightness": 1.10, "contrast": 1.23, "hotkey": "3"},
    "Preset 4": {"gamma": 1.30, "brightness": 1.15, "contrast": 1.38, "hotkey": "4"},
    "Preset 5": {"gamma": 1.39, "brightness": 1.18, "contrast": 1.45, "hotkey": "5"},
    "Preset 6": {"gamma": 1.56, "brightness": 1.17, "contrast": 1.50, "hotkey": "6"},
    "Preset 7": {"gamma": 1.65, "brightness": 1.19, "contrast": 1.63, "hotkey": "7"},
}

DEFAULT_LUMA_THRESHOLDS = [
    (0.392, 1.00, 1.00, 1.00),
    (0.275, 1.10, 1.05, 1.11),
    (0.196, 1.20, 1.10, 1.23),
    (0.137, 1.30, 1.15, 1.38),
    (0.098, 1.39, 1.18, 1.45),
    (0.059, 1.56, 1.17, 1.50),
    (0.000, 1.65, 1.19, 1.63),
]


def _read_parser():
    if not os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            f.write(DEFAULT_CONFIG)
    cfg = configparser.ConfigParser()
    cfg.optionxform = str
    cfg.read(CONFIG_PATH, encoding="utf-8")
    return cfg


def load_config():
    cfg = _read_parser()
    dirty = False

    # Remove legacy unused [ManualPresets] section from older config.ini files
    if cfg.has_section("ManualPresets"):
        cfg.remove_section("ManualPresets")
        dirty = True

    settings = {
        "default_mode": cfg.get("General", "default_mode", fallback="auto").lower(),
        "refresh_rate": cfg.getfloat("General", "refresh_rate", fallback=0.033),
        "smoothing": cfg.getfloat("General", "smoothing", fallback=0.35),
        "lut_show_grid": cfg.getboolean("Display", "lut_show_grid", fallback=False),
        "always_on_top": cfg.getboolean("Display", "always_on_top", fallback=False),
        "min_gamma": cfg.getfloat("ManualControls", "min_gamma", fallback=0.5),
        "max_gamma": cfg.getfloat("ManualControls", "max_gamma", fallback=3.0),
        "min_brightness": cfg.getfloat("ManualControls", "min_brightness", fallback=0.5),
        "max_brightness": cfg.getfloat("ManualControls", "max_brightness", fallback=2.0),
        "min_contrast": cfg.getfloat("ManualControls", "min_contrast", fallback=0.5),
        "max_contrast": cfg.getfloat("ManualControls", "max_contrast", fallback=2.0),
    }

    thresholds = []
    if cfg.has_section("AutoThresholds"):
        for _, val in cfg.items("AutoThresholds"):
            try:
                parts = [float(x.strip()) for x in val.split(",")]
                if len(parts) == 4:
                    thresholds.append(tuple(parts))
            except ValueError:
                pass
    thresholds = sorted(thresholds, key=lambda t: t[0], reverse=True) if thresholds else list(DEFAULT_LUMA_THRESHOLDS)

    profiles = {}
    if cfg.has_section("Profiles"):
        for name, val in cfg.items("Profiles"):
            parts = [x.strip() for x in val.split(",")]
            if len(parts) >= 3:
                try:
                    profiles[name] = {
                        "gamma": float(parts[0]),
                        "brightness": float(parts[1]),
                        "contrast": float(parts[2]),
                        "hotkey": parts[3] if len(parts) >= 4 and parts[3] else "None",
                    }
                except ValueError:
                    pass

    if not profiles or list(profiles.keys()) == ["Default"]:
        profiles = {k: v.copy() for k, v in DEFAULT_PROFILES.items()}
        if not cfg.has_section("Profiles"):
            cfg.add_section("Profiles")
        for name, p in profiles.items():
            cfg.set("Profiles", name, f"{p['gamma']:.2f}, {p['brightness']:.2f}, {p['contrast']:.2f}, {p['hotkey']}")
        dirty = True

    if dirty:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            cfg.write(f)

    return settings, thresholds, profiles


def save_general_settings(refresh_rate, smoothing):
    """Persist refresh_rate (seconds) and smoothing under [General] in config.ini."""
    cfg = _read_parser()
    if not cfg.has_section("General"):
        cfg.add_section("General")
    cfg.set("General", "refresh_rate", f"{float(refresh_rate):.4f}")
    cfg.set("General", "smoothing", f"{float(smoothing):.2f}")
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        cfg.write(f)


def save_display_option(key, value):
    """Persist a single setting under [Display] in config.ini."""
    cfg = _read_parser()
    if not cfg.has_section("Display"):
        cfg.add_section("Display")
    cfg.set("Display", key, str(value))
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        cfg.write(f)


def save_thresholds(thresholds):
    """Persist [AutoThresholds] (sorted highest to lowest) to config.ini."""
    cfg = _read_parser()
    if cfg.has_section("AutoThresholds"):
        cfg.remove_section("AutoThresholds")
    cfg.add_section("AutoThresholds")
    ordered = sorted(thresholds, key=lambda t: t[0], reverse=True)
    for idx, (thresh, g, b, c) in enumerate(ordered, start=1):
        cfg.set("AutoThresholds", f"tier_{idx}", f"{thresh:.3f}, {g:.3f}, {b:.3f}, {c:.3f}")
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        cfg.write(f)


def save_profile(name, gamma, brightness, contrast, hotkey="None"):
    cfg = _read_parser()
    if not cfg.has_section("Profiles"):
        cfg.add_section("Profiles")
    hk = hotkey.strip() if hotkey else "None"
    cfg.set("Profiles", name, f"{gamma:.2f}, {brightness:.2f}, {contrast:.2f}, {hk}")
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        cfg.write(f)


def delete_profile(name):
    cfg = _read_parser()
    if cfg.has_section("Profiles") and cfg.has_option("Profiles", name):
        cfg.remove_option("Profiles", name)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            cfg.write(f)