"""Hardware-free tests for exclusive MIDI leases and the native process UI."""

import sys
import unittest

from PySide6.QtCore import QEventLoop, QReadWriteLock, QTimer
from PySide6.QtWidgets import QApplication

from constants.constants import WK_6500
from models.tone import Tone
from services.midi_service import MidiService
from ui.wk6500_storage_panel import WK6500StoragePanel


class WK6500StorageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def new_service(self):
        class Core:
            def __init__(self):
                self.tone = Tone()
                self.tone.configure_model(WK_6500)
        service = object.__new__(MidiService)
        service.core = Core()
        service.lock = QReadWriteLock()
        service.midi_in = service.midi_out = None
        service.input_open = service.output_open = False
        service.external_transfer_active = False
        return service

    def test_exclusive_lease_prevents_reopen_until_released(self):
        service = self.new_service()
        service.begin_external_transfer()
        self.assertTrue(service.external_transfer_active)
        with self.assertRaises(RuntimeError):
            service.check_and_reopen_midi_ports()
        with self.assertRaises(RuntimeError):
            service.open_midi_ports()
        with self.assertRaises(RuntimeError):
            service.begin_external_transfer()
        service.end_external_transfer(reopen=False)
        self.assertFalse(service.external_transfer_active)

    def test_real_subprocess_releases_lease_and_reports_status(self):
        service = self.new_service()
        panel = WK6500StoragePanel(
            service,
            port_selector=lambda: (0, 1, "Input A", "Output B"),
            command_factory=lambda args: (sys.executable, ["-c", "print('simulated metadata result')"]),
            release_ports=lambda: service.end_external_transfer(reopen=False),
        )
        loop = QEventLoop()
        panel.transfer_finished.connect(loop.quit)
        panel.start_operation("metadata")
        self.assertTrue(service.external_transfer_active)
        QTimer.singleShot(10000, loop.quit)
        loop.exec()
        self.assertFalse(service.external_transfer_active)
        self.assertIn("simulated metadata result", panel.result.toPlainText())
        self.assertIn("completed", panel.result.toPlainText().lower())
        panel.close()

    def test_restore_command_includes_explicit_destination_backup(self):
        args = WK6500StoragePanel.command_arguments("restore", 0, 1, "Input A", "Output B",
                                                    "tone", 3, "source.json", "before.json")
        self.assertIn("--destination-backup", args)
        self.assertEqual(args[args.index("--destination-backup") + 1], "before.json")
        self.assertEqual(args[args.index("--input-name") + 1], "Input A")

    def test_missing_executable_releases_lease(self):
        service = self.new_service()
        panel = WK6500StoragePanel(
            service,
            port_selector=lambda: (0, 1, "Input A", "Output B"),
            command_factory=lambda args: ("definitely-missing-wk6500-diagnostic.exe", []),
            release_ports=lambda: service.end_external_transfer(reopen=False),
        )
        loop = QEventLoop()
        panel.transfer_finished.connect(loop.quit)
        QTimer.singleShot(0, lambda: panel.start_operation("metadata"))
        QTimer.singleShot(10000, loop.quit)
        loop.exec()
        self.assertFalse(service.external_transfer_active)
        self.assertFalse(panel.busy)
        self.assertIn("failed", panel.result.toPlainText().lower())
        panel.close()
