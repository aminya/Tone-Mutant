import unittest

from PySide6.QtWidgets import QApplication

from constants.constants import WK_6500
from models.tone import Tone
from services.midi_service import MidiService
from ui.wk6500_window import WK6500Window


class WK6500ControlsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_control_changes_send_documented_midi_on_selected_channel(self):
        sent = []
        window = WK6500Window(sent.append)
        self.assertEqual(sent, [])
        window.controls[0x49].setValue(65)
        self.assertEqual(sent, ["B0 49 41"])
        window.channel.setCurrentIndex(15)
        window.controls[0x5B].setValue(127)
        self.assertEqual(sent[-1], "BF 5B 7F")
        window.close()

    def test_ctx_operations_are_rejected_for_wk6500(self):
        class Core:
            tone = Tone()

        core = Core()
        core.tone.configure_model(WK_6500)
        service = object.__new__(MidiService)
        service.core = core
        with self.assertRaises(ValueError):
            service.send_sysex("F0 44 19 01 7F F7")
        with self.assertRaises(ValueError):
            service.send_custom_midi_msg("F0 44 19 01 7F F7")
        with self.assertRaises(ValueError):
            service.provide_midi_ports()
