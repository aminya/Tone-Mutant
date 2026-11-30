"""WK-6500 slot operations through the existing backup-first diagnostics."""

import sys
from pathlib import Path

import rtmidi2
from PySide6.QtCore import QProcess, Signal
from PySide6.QtWidgets import (QComboBox, QFileDialog, QFormLayout, QLabel, QMessageBox,
                               QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget)

from ui.i18n import tr


class WK6500StoragePanel(QWidget):
    busy_changed = Signal(bool)
    transfer_finished = Signal()

    def __init__(self, service, parent=None, *, port_selector=None, command_factory=None,
                 release_ports=None, before_transfer=None):
        super().__init__(parent)
        self.service = service
        self.port_selector = port_selector or self.selected_ports
        self.command_factory = command_factory or self.diagnostic_command
        self.release_ports = release_ports or self.service.end_external_transfer
        self.before_transfer = before_transfer or (lambda: None)
        self.busy = False
        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.MergedChannels)
        self.process.readyReadStandardOutput.connect(self._read_output)
        self.process.finished.connect(self._finished)
        self.process.errorOccurred.connect(self._process_error)

        layout = QVBoxLayout(self)
        description = QLabel(tr(
            "Experimental stored-slot transfers. Close other MIDI applications first. "
            "A restore backs up the destination before writing and checks it afterward. "
            "Do not disconnect the keyboard or close the app during a transfer."
        ))
        description.setWordWrap(True)
        layout.addWidget(description)
        form = QFormLayout()
        layout.addLayout(form)
        self.kind = QComboBox(self)
        self.kind.setAccessibleName(tr("Stored data type"))
        self.kind.addItem(tr("User tone"), "tone")
        self.kind.addItem(tr("User DSP"), "dsp")
        form.addRow(tr("Stored data type"), self.kind)
        self.slot = QSpinBox(self)
        self.slot.setRange(1, 10)
        self.slot.setAccessibleName(tr("User slot"))
        form.addRow(tr("User slot"), self.slot)
        self.kind.currentIndexChanged.connect(self._kind_changed)
        self.metadata_button = QPushButton(tr("Read slot metadata"), self)
        self.backup_button = QPushButton(tr("Back up slot…"), self)
        self.restore_button = QPushButton(tr("Restore slot from backup…"), self)
        self.metadata_button.clicked.connect(lambda: self.start_operation("metadata"))
        self.backup_button.clicked.connect(self.choose_backup)
        self.restore_button.clicked.connect(self.choose_restore)
        for button in (self.metadata_button, self.backup_button, self.restore_button):
            layout.addWidget(button)
        self.result = QPlainTextEdit(self)
        self.result.setReadOnly(True)
        self.result.setAccessibleName(tr("Stored-slot transfer result"))
        layout.addWidget(self.result)

    def _kind_changed(self):
        self.slot.setMaximum(10 if self.kind.currentData() == "tone" else 100)

    def selected_ports(self):
        inputs, outputs = rtmidi2.MidiIn().ports, rtmidi2.MidiOut().ports
        input_name, output_name = self.service.input_name, self.service.output_name
        if not input_name or not output_name or inputs.count(input_name) != 1 or outputs.count(output_name) != 1:
            raise ValueError("Select available, unambiguous MIDI input and output ports in Settings")
        return inputs.index(input_name), outputs.index(output_name), input_name, output_name

    @staticmethod
    def diagnostic_command(arguments):
        if getattr(sys, "frozen", False):
            return str(Path(sys.executable).parent / "ToneMutant-WK6500-Diagnostics.exe"), arguments
        return sys.executable, ["-m", "tools.wk6500_diagnostics", *arguments]

    @staticmethod
    def command_arguments(operation, input_index, output_index, input_name, output_name,
                          kind, slot, source=None, destination=None):
        if operation not in ("metadata", "backup", "restore") or kind not in ("tone", "dsp"):
            raise ValueError("Unsupported stored-slot operation")
        if not 1 <= slot <= (10 if kind == "tone" else 100):
            raise ValueError("Slot is outside the documented range")
        common = ["--input", str(input_index), "--output", str(output_index),
                  "--input-name", input_name, "--output-name", output_name,
                  "--kind", kind, "--slot", str(slot)]
        if operation == "metadata":
            return ["metadata", *common]
        if not source or (operation == "restore" and not destination):
            raise ValueError("A file path and, for restore, a new destination backup path are required")
        args = ["backup", operation, *common, "--file", source]
        if operation == "restore":
            args.extend(("--destination-backup", destination))
        return args

    def choose_backup(self):
        path, _ = QFileDialog.getSaveFileName(self, tr("Save slot backup"), "", "JSON backup (*.json)")
        if path:
            self.start_operation("backup", source=path)

    def choose_restore(self):
        source, _ = QFileDialog.getOpenFileName(self, tr("Choose source backup"), "", "JSON backup (*.json)")
        if not source:
            return
        destination, _ = QFileDialog.getSaveFileName(self, tr("Save destination before restore"), "", "JSON backup (*.json)")
        if not destination:
            return
        answer = QMessageBox.question(
            self, tr("Restore user slot"),
            tr("Restore slot {} from the selected backup? The destination is backed up first, then overwritten. "
               "The transfer is experimental and has not been hardware verified.").format(self.slot.value()),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if answer == QMessageBox.Yes:
            self.start_operation("restore", source=source, destination=destination)

    def start_operation(self, operation, source=None, destination=None):
        if self.busy:
            return
        try:
            input_index, output_index, input_name, output_name = self.port_selector()
            arguments = self.command_arguments(operation, input_index, output_index, input_name, output_name,
                                               self.kind.currentData(), self.slot.value(), source, destination)
            program, arguments = self.command_factory(arguments)
            self.before_transfer()
            self.service.begin_external_transfer()
        except Exception as error:
            self.result.appendPlainText(tr("Unable to start transfer: {}").format(str(error)))
            return
        self.busy = True
        self.busy_changed.emit(True)
        self.kind.setEnabled(False)
        self.slot.setEnabled(False)
        for button in (self.metadata_button, self.backup_button, self.restore_button):
            button.setEnabled(False)
        self.result.appendPlainText(tr("Transfer in progress; do not disconnect the keyboard or close the app."))
        working_directory = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
        self.process.setWorkingDirectory(str(working_directory))
        try:
            self.process.start(program, arguments)
        except Exception as error:
            self._complete(False, str(error))

    def _read_output(self):
        text = bytes(self.process.readAllStandardOutput()).decode("utf-8", errors="replace")
        if text:
            self.result.appendPlainText(text.rstrip())

    def _process_error(self, error):
        if error == QProcess.FailedToStart:
            self._complete(False, self.process.errorString())

    def _finished(self, exit_code, exit_status):
        self._read_output()
        self._complete(exit_code == 0 and exit_status == QProcess.NormalExit, f"exit code {exit_code}")

    def _complete(self, success, detail):
        if not self.busy:
            return
        try:
            self.release_ports()
        except Exception as error:
            success = False
            detail = f"{detail} {error}".strip()
        self.busy = False
        self.kind.setEnabled(True)
        self.slot.setEnabled(True)
        for button in (self.metadata_button, self.backup_button, self.restore_button):
            button.setEnabled(True)
        self.result.appendPlainText(tr("Transfer completed.") if success else tr("Transfer failed: {}").format(detail))
        self.busy_changed.emit(False)
        self.transfer_finished.emit()
