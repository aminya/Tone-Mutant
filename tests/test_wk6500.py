import unittest

from PySide6.QtCore import QObject, Signal
from PySide6.QtCore import QReadWriteLock
from PySide6.QtWidgets import QApplication
import rtmidi2

from constants.constants import WK_6500
from constants.wk6500_dsp import DSP_ALGORITHM_IDS, setting_label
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

    def test_dsp_controls_and_enable_use_documented_controllers(self):
        sent = []
        window = WK6500Window(sent.append)
        window.controls[0x10].setValue(80)
        self.assertEqual(sent, ["B0 10 50"])
        sent.clear()
        window.dsp_enable.setChecked(True)
        self.assertEqual(sent, ["B0 62 01", "B0 63 02", "B0 06 7F", "B0 26 00"])
        window.close()

    def test_selecting_dsp_schema_changes_labels_without_transmission(self):
        sent = []
        window = WK6500Window(sent.append)
        window.dsp_schema.setCurrentIndex(window.dsp_schema.findData(1))
        self.assertIn("Resonance", window.controls[0x10].accessibleName())
        self.assertEqual(sent, [])
        window.close()

    def test_dsp_waveform_setting_ranges_follow_documented_tables(self):
        self.assertEqual(setting_label("36.17", 0x1F), "off")
        self.assertEqual(setting_label("36.17", 0x20), "sin")
        self.assertEqual(setting_label("36.17", 0x7F), "random")
        self.assertEqual(setting_label("36.22", 0x40), "ring modulated signal and input signal")
        self.assertEqual(len(DSP_ALGORITHM_IDS), 46)
        self.assertEqual(DSP_ALGORITHM_IDS[15], 0x41)
        self.assertEqual(DSP_ALGORITHM_IDS[46], 0x75)

    def test_loopback_is_opt_in_and_only_routes_performance(self):
        sent = []
        window = WK6500Window(sent.append)
        window.channel.setCurrentIndex(2)
        window.receive_performance([0x90, 60, 100])
        self.assertEqual(sent, [])
        window.loopback.setChecked(True)
        window.receive_performance([0x90, 60, 100])
        window.receive_performance([0x80, 60, 64])
        window.receive_performance([0xB0, 64, 127])
        window.receive_performance([0xB0, 7, 99])
        self.assertEqual(sent, ["92 3C 64", "82 3C 40", "B2 40 7F"])
        window.loopback.setChecked(False)
        self.assertEqual(sent[-1], "B2 7B 00")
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
            wk6500_performance_signal = Signal(object)
            wk6500_sysex_signal = Signal(object)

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
        core.wk6500_sysex_signal.connect(lambda message: messages.append(tuple(message)))
        service = object.__new__(MidiService)
        service.core = core
        service._process_message(([0xB2, 0x49, 70], 0), None)
        service._process_message(([0xC2, 15], 0), None)
        sysex = [0xF0, 0x44, 0x16, 0x02, 0x7F, 0x0A, 0, 0, 0, 0, 0xF7]
        service._process_message((sysex, 0), None)
        self.assertEqual(messages, [(2, 0x49, 70), (2, 15), tuple(sysex)])

    def test_wk_channel_messages_do_not_accumulate_ctx_sync_jobs(self):
        class Core:
            tone = Tone()
            def log(self, message):
                pass
            def show_error_msg(self, message):
                raise AssertionError(message)
        core = Core()
        core.tone.configure_model(WK_6500)
        service = object.__new__(MidiService)
        service.core = core
        service.lock = QReadWriteLock()
        service.active_sync_job_count = 0
        service.input_open = service.output_open = True
        service.midi_out = rtmidi2.MidiOut()
        self.assertTrue(service.send_custom_midi_msg("90 3C 64"))
        self.assertEqual(service.active_sync_job_count, 0)
