import sys
from PySide6.QtWidgets import QApplication
from config_manager import load_config
from gamma_engine import GammaEngine
from hotkeys import WinHotkeyManager
from gui import MainWindow


def main():
    settings, presets, thresholds, profiles = load_config()

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    hotkeys = WinHotkeyManager()
    app.installNativeEventFilter(hotkeys)

    engine = GammaEngine(settings, thresholds)
    engine.start()

    window = MainWindow(engine, hotkeys, settings, presets, profiles)
    window.show()

    exit_code = app.exec()
    hotkeys.unregister_all()
    engine.stop()
    sys.exit(exit_code)


if __name__ == "__main__":
    main()