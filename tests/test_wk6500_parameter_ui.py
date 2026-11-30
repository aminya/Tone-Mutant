"""Simulated native-Qt checks for the WK-6500 parameter panel."""

import unittest

from PySide6.QtWidgets import QApplication

from services.wk6500_protocol import Address, decode_packet, encode_parameter_send
from ui.wk6500_parameter_panel import WK6500ParameterPanel


class WK6500ParameterPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.sent = []
        def send(message):
            self.sent.append(bytes.fromhex(message))
            return True
        self.panel = WK6500ParameterPanel(send)

    def tearDown(self):
        self.panel.cancel_pending()
        self.panel.close()

    def verify_model(self, name=b"WK-6500 "):
        model = Address(0, 0, 0, (0, 0, 0, 0), 0)
        self.panel.receive_midi(encode_parameter_send(model, name, count=8))

    def test_read_verifies_model_then_correlates_response(self):
        self.panel.category.setValue(2)
        self.panel.parameter.setValue(0x6A)
        self.panel.start_read()
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(decode_packet(self.sent[0]).address.parameter, 0)
        self.verify_model()
        self.assertEqual(len(self.sent), 2)
        requested = decode_packet(self.sent[1])
        self.assertEqual(requested.action, 0)
        self.assertEqual(requested.address.parameter, 0x6A)
        self.panel.receive_midi(encode_parameter_send(requested.address, b"\x01\x01"))
        self.assertIn("01 01", self.panel.result.toPlainText())
        self.assertFalse(self.panel.timer.isActive())

    def test_writes_require_model_and_never_target_stored_memory(self):
        self.panel.category.setValue(3)
        self.panel.memory.setValue(2)
        self.panel.data.setText("40")
        self.panel.start_write()
        self.assertEqual(self.sent, [])
        self.panel.memory.setValue(0)
        self.panel.start_write()
        self.assertEqual(len(self.sent), 1)
        self.verify_model(b"WK-7500 ")
        self.assertEqual(len(self.sent), 1)
        self.assertFalse(self.panel.timer.isActive())
        self.panel.start_write()
        self.verify_model()
        self.assertEqual(decode_packet(self.sent[-1]).action, 1)
        self.assertIn("not acknowledged", self.panel.result.toPlainText())

    def test_failed_send_does_not_claim_success(self):
        panel = WK6500ParameterPanel(lambda _: False)
        panel.start_read()
        self.assertFalse(panel.timer.isActive())
        self.assertIn("failed", panel.result.toPlainText().lower())
        panel.close()

    def test_candidate_preset_fills_address_without_transmitting(self):
        self.panel.presets.setCurrentIndex(8)
        self.assertEqual(self.panel.category.value(), 19)
        self.assertEqual(self.panel.parameter.value(), 3)
        self.assertEqual(self.panel.count.value(), 8)
        self.assertEqual(self.sent, [])

    def test_cancelled_operation_ignores_late_identity_response(self):
        self.panel.category.setValue(3)
        self.panel.data.setText("40")
        self.panel.start_write()
        self.assertEqual(len(self.sent), 1)
        self.panel.cancel_pending()
        self.verify_model()
        self.assertEqual(len(self.sent), 1)
