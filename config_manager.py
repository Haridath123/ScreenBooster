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
tier_1 = 0.392, 1.0, 1.0,  1.0
tier_2 = 0.275, 1.4, 1.0,  1.0
tier_3 = 0.196, 1.6, 1.1,  1.15
tier_4 = 0.137, 1.8, 1.1,  1.25
tier_5 = 0.098, 2.0, 1.15, 1.35
tier_6 = 0.059, 2.2, 1.2,  1.45
tier_7 = 0.0,   2.4, 1.2,  1.55

[Profiles]
# Format: name = gamma, brightness, contrast, hotkey
Preset 1 = 1.00, 1.00, 1.00, 1
Preset 2 = 1.10, 1.10, 1.00, 2
Preset 3 = 1.20, 1.20, 1.00, 3
Preset 4 = 1.30, 1.30, 1.05, 4
Preset 5 = 1.50, 1.30, 1.081, 5
Preset 6 = 1.65, 1.40, 1.121, 6
Preset 7 = 1.75, 1.50, 1.15, 7
Preset 8 = 1.70, 1.70, 1.35, 8
Preset 9 = 1.85, 1.80, 1.45, 9
Preset 0 = 1.90, 1.90, 1.55, 0
"""

DEFAULT_PROFILES = {
    "Preset 1": {"gamma": 1.0,  "brightness": 1.0, "contrast": 1.0,   "hotkey": "1"},
    "Preset 2": {"gamma": 1.1,  "brightness": 1.1, "contrast": 1.0,   "hotkey": "2"},
    "Preset 3": {"gamma": 1.2,  "brightness": 1.2, "contrast": 1.0,   "hotkey": "3"},
    "Preset 4": {"gamma": 1.3,  "brightness": 1.3, "contrast": 1.05,  "hotkey": "4"},
    "Preset 5": {"gamma": 1.5,  "brightness": 1.3, "contrast": 1.081, "hotkey": "5"},
    "Preset 6": {"gamma": 1.65, "brightness": 1.4, "contrast": 1.121, "hotkey": "6"},
    "Preset 7": {"gamma": 1.75, "brightness": 1.5, "contrast": 1.15,  "hotkey": "7"},
    "Preset 8": {"gamma": 1.7,  "brightness": 1.7, "contrast": 1.35,  "hotkey": "8"},
    "Preset 9": {"gamma": 1.85, "brightness": 1.8, "contrast": 1.45,  "hotkey": "9"},
    "Preset 0": {"gamma": 1.9,  "brightness": 1.9, "contrast": 1.55,  "hotkey": "0"},
}

DEFAULT_LUMA_THRESHOLDS = [
    (0.392, 1.0, 1.0, 1.0),
    (0.275, 1.4, 1.0, 1.0),
    (0.196, 1.6, 1.1, 1.15),
    (0.137, 1.8, 1.1, 1.25),
    (0.098, 2.0, 1.15, 1.35),
    (0.059, 2.2, 1.2, 1.45),
    (0.0, 2.4, 1.2, 1.55),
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
            cfg.set("Profiles", name, f"{p['gamma']}, {p['brightness']}, {p['contrast']}, {p['hotkey']}")
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            cfg.write(f)

    return settings, thresholds, profiles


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