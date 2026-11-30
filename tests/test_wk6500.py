import unittest

from PySide6.QtCore import QObject, Signal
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
        count = len(sent)
        window.receive_control(0, 0x49, 12)
        self.assertEqual(window.controls[0x49].value(), 64)
        window.receive_control(15, 0x49, 22)
        self.assertEqual(window.controls[0x49].value(), 22)
        self.assertEqual(len(sent), count)
        window.close()

    def test_snapshot_round_trip_and_reject_bad_input_before_sending(self):
        sent = []
        window = WK6500Window(sent.append)
        window.controls[0x49].setValue(65)
        window.receive_control(0, 0x48, 33)
        snapshot = window.snapshot()
        self.assertEqual(snapshot["controls"], {"72": 33, "73": 65})
        sent.clear()
        window.apply_snapshot(snapshot)
        self.assertEqual(sent, ["B0 48 21", "B0 49 41"])
        sent.clear()
        snapshot["controls"]["73"] = 128
        with self.assertRaises(ValueError):
            window.apply_snapshot(snapshot)
        self.assertEqual(sent, [])
        window.close()

    def test_tone_selection_sends_bank_then_zero_based_program(self):
        sent = []
        window = WK6500Window(sent.append)
        window.channel.setCurrentIndex(2)
        window.bank.setValue(5)
        window.program.setValue(128)
        self.assertEqual(sent, [])
        window.select_tone()
        self.assertEqual(sent, ["B2 00 05", "C2 7F"])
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

    def test_incoming_program_and_control_do_not_trigger_ctx_operations(self):
        class ReceivingCore(QObject):
            wk6500_control_signal = Signal(int, int, int)
            wk6500_program_signal = Signal(int, int)

            def __init__(self):
                super().__init__()
                self.tone = Tone()
                self.tone.configure_model(WK_6500)

            def log(self, message):
                pass

        core = ReceivingCore()
        messages = []
        core.wk6500_control_signal.connect(lambda *args: messages.append(args))
        core.wk6500_program_signal.connect(lambda *args: messages.append(args))
        service = object.__new__(MidiService)
        service.core = core
        service._process_message(([0xB2, 0x49, 70], 0), None)
        service._process_message(([0xC2, 15], 0), None)
        self.assertEqual(messages, [(2, 0x49, 70), (2, 15)])
