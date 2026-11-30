"""Packaged startup verification with simulated devices; no MIDI ports are opened."""
import json
import os
from pathlib import Path
import traceback


def run_selftest(output):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    import rtmidi2
    from PySide6.QtCore import QLocale, QTimer, QTranslator, Qt
    from PySide6.QtWidgets import QApplication
    from ui.i18n import _catalog, current_language, install_qt_language, tr
    from ui.main_window import MainWindow
    from ui.wk6500_native_editor import WK6500NativeEditor
    from services.wk6500_native import NativeImage
    from constants.constants import WK_6500
    from utils.utils import resource_path

    class NoMidi:
        sent = []
        ports = []
        callback = None
        def close_port(self): pass
        def send_message(self, message): self.sent.append(message)

    report = {"ok": False, "hardware": "simulated; no actual MIDI ports"}
    original_in, original_out = rtmidi2.MidiIn, rtmidi2.MidiOut
    rtmidi2.MidiIn = rtmidi2.MidiOut = NoMidi
    try:
        app = QApplication.instance() or QApplication([])
        language = current_language()
        report["language"] = language
        report["qt_translation"] = install_qt_language(app)
        report["right_to_left"] = app.layoutDirection() == Qt.RightToLeft
        report["compiled_catalog"] = isinstance(_catalog(language)[0], QTranslator) and language != "en"
        app.setStyleSheet(Path(resource_path("resources/style.qss")).read_text(encoding="utf-8"))
        window = MainWindow()
        window.resize(1280, 800)
        window.show()

        def finish():
            try:
                panel = window.central_widget
                tabs = [panel.tab_widget.tabText(i) for i in range(panel.tab_widget.count())]
                assert tabs[0] == tr("Main Params"), tabs
                assert (tr("Experimental") in tabs) == window.expert_mode_enabled, tabs
                assert Path(resource_path("captures/ctx800-survey-20261019.json")).is_file()
                assert not NoMidi.sent
                assert report["qt_translation"]
                assert app.layoutDirection() == QLocale(language).textDirection()
                window.core.tone.configure_model(WK_6500)
                window.reload_menu_bar()
                window.apply_device_mode()
                assert window.wk6500_panel.isVisible() and not window.central_widget.isVisible()
                editor = window.wk6500_panel.findChild(WK6500NativeEditor)
                header = bytearray(276)
                header[:4], header[12] = b"TN7F", 84
                editor.set_image(NativeImage.parse(bytes(header + bytearray(84))))
                assert editor.image.kind == "TN7"
                parameter_panel = window.wk6500_panel.parameter_panel
                assert parameter_panel.presets.count() == 9
                assert not parameter_panel.timer.isActive()
                assert not NoMidi.sent
                report.update(ok=True, tabs=tabs, wk6500_mode=True, wk6500_sysex_ui=True,
                              midi_messages_sent=len(NoMidi.sent),
                              experimental_rows=panel.experimental_page.table.rowCount())
            except Exception:
                report["error"] = traceback.format_exc()
            finally:
                window.exit_call()
                app.quit()

        QTimer.singleShot(350, finish)
        app.exec()
    except Exception:
        report["error"] = traceback.format_exc()
    finally:
        rtmidi2.MidiIn, rtmidi2.MidiOut = original_in, original_out
        Path(output).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if report["ok"] else 1
