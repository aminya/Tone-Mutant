"""Explicit, model-gated WK-6500 individual parameter access."""

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QComboBox, QFormLayout, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget)

from services.wk6500_protocol import Address, decode_packet, decode_parameter_items, encode_parameter_request, encode_parameter_send
from tools.wk6500_probe import discovery_queries
from ui.i18n import tr

MODEL_ADDRESS = Address(0, 0, 0, (0, 0, 0, 0), 0)
TIMEOUT_MS = 2500


class WK6500ParameterPanel(QWidget):
    """Read or explicitly send a user-entered address after each model check."""

    def __init__(self, send_message, parent=None):
        super().__init__(parent)
        self.send_message = send_message
        self.pending = None
        self.phase = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._timeout)
        layout = QVBoxLayout(self)
        explanation = QLabel(tr(
            "Experimental raw SysEx. Addresses and their effects are not verified on WK-6500. "
            "Read first. A write changes device state; stored-slot writes are blocked. "
            "The model name is checked before every operation."
        ))
        explanation.setWordWrap(True)
        layout.addWidget(explanation)
        form = QFormLayout()
        layout.addLayout(form)
        self.preset_queries = discovery_queries(memory=0, parameter_set=0, part=16)
        self.presets = QComboBox(self)
        self.presets.setAccessibleName(tr("Documented and candidate addresses"))
        self.presets.addItem(tr("Custom address"))
        for query in self.preset_queries:
            self.presets.addItem(tr(query.label))
        form.addRow(tr("Address reference"), self.presets)
        self.category = self._number(form, "Category", 0, 127, 2, hexadecimal=True)
        self.memory = self._number(form, "Memory", 0, 2, 0)
        self.parameter_set = self._number(form, "Parameter set", 0, 16383, 0)
        self.parameter = self._number(form, "Parameter ID", 0, 16383, 0, hexadecimal=True)
        self.index = self._number(form, "Array index", 0, 16383, 0)
        self.count = self._number(form, "Array count", 1, 16384, 1)
        block = QGridLayout()
        self.blocks = []
        for index in range(4):
            spin = QSpinBox(self)
            spin.setRange(0, 16383)
            spin.setAccessibleName(tr("Block index {} (high to low)").format(3 - index))
            block.addWidget(spin, 0, index)
            self.blocks.append(spin)
        form.addRow(tr("Block indexes 3, 2, 1, 0"), block)
        self.data = QLineEdit(self)
        self.data.setAccessibleName(tr("Write data in hexadecimal"))
        self.data.setPlaceholderText("00 01")
        form.addRow(tr("Write data (hexadecimal)"), self.data)
        buttons = QHBoxLayout()
        self.read_button = QPushButton(tr("Read parameter"), self)
        self.write_button = QPushButton(tr("Write parameter"), self)
        self.read_button.clicked.connect(self.start_read)
        self.write_button.clicked.connect(self.start_write)
        buttons.addWidget(self.read_button)
        buttons.addWidget(self.write_button)
        layout.addLayout(buttons)
        self.result = QPlainTextEdit(self)
        self.result.setReadOnly(True)
        self.result.setAccessibleName(tr("WK-6500 SysEx result"))
        layout.addWidget(self.result)
        self.presets.currentIndexChanged.connect(self._apply_preset)

    def _apply_preset(self, index):
        if index == 0:
            return
        query = self.preset_queries[index - 1]
        self.category.setValue(query.address.category)
        self.memory.setValue(query.address.memory)
        self.parameter_set.setValue(query.address.parameter_set)
        self.parameter.setValue(query.address.parameter)
        self.index.setValue(query.index)
        self.count.setValue(query.count)
        for spin, value in zip(self.blocks, query.address.block):
            spin.setValue(value)

    def _number(self, form, name, minimum, maximum, initial, hexadecimal=False):
        spin = QSpinBox(self)
        spin.setRange(minimum, maximum)
        if hexadecimal:
            spin.setDisplayIntegerBase(16)
            spin.setPrefix("0x")
        spin.setValue(initial)
        spin.setAccessibleName(tr(name))
        form.addRow(tr(name), spin)
        return spin

    def _address(self):
        return Address(self.category.value(), self.memory.value(), self.parameter_set.value(),
                       tuple(spin.value() for spin in self.blocks), self.parameter.value())

    def start_read(self):
        self._start(False)

    def start_write(self):
        self._start(True)

    def _start(self, write):
        if self.pending is not None:
            return
        address = self._address()
        try:
            if write:
                if address.memory != 0 or address.category not in (2, 3, 19):
                    raise ValueError("Writes are restricted to patch, tone, or DSP user area 0")
                command = encode_parameter_send(address, bytes.fromhex(self.data.text()),
                                                self.index.value(), self.count.value())
            else:
                command = encode_parameter_request(address, self.index.value(), self.count.value())
        except ValueError as error:
            self.result.appendPlainText(str(error))
            return
        self.pending = {"write": write, "packet": command, "address": address,
                        "index": self.index.value(), "count": self.count.value()}
        self.phase = "identity"
        self.read_button.setEnabled(False)
        self.write_button.setEnabled(False)
        self.result.appendPlainText(tr("Checking WK-6500 model name…"))
        self.timer.start(TIMEOUT_MS)
        if not self._send(encode_parameter_request(MODEL_ADDRESS, count=8)):
            self.cancel_pending()

    def _send(self, packet):
        try:
            sent = self.send_message(packet.hex(" ").upper())
        except (ValueError, RuntimeError) as error:
            self.result.appendPlainText(tr("MIDI send failed: {} ").format(str(error)))
            return False
        if sent is not True:
            self.result.appendPlainText(tr("MIDI send failed; operation cancelled."))
            return False
        self.result.appendPlainText("OUT: " + packet.hex(" ").upper())
        return True

    def receive_midi(self, message):
        if self.pending is None:
            return
        try:
            packet = decode_packet(bytes(message))
        except ValueError:
            return
        self.result.appendPlainText("IN: " + bytes(message).hex(" ").upper())
        if self.phase == "identity":
            if (packet.action != 1 or packet.address != MODEL_ADDRESS or packet.index != 0 or packet.count != 8):
                return
            try:
                name = bytes(decode_parameter_items(packet.data, 7, 8)).decode("ascii").strip()
            except (ValueError, UnicodeDecodeError):
                self.result.appendPlainText(tr("Invalid model-name response; operation cancelled."))
                self.cancel_pending()
                return
            if name != "WK-6500":
                self.result.appendPlainText(tr("The responding device is not WK-6500; operation cancelled."))
                self.cancel_pending()
                return
            self.timer.start(TIMEOUT_MS)
            self.phase = "response"
            if not self._send(self.pending["packet"]):
                self.cancel_pending()
            elif self.pending["write"]:
                self.result.appendPlainText(tr("IPS sent; device acceptance is not acknowledged."))
                self.cancel_pending()
            return
        if (packet.action == 1 and packet.address == self.pending["address"] and
                packet.index == self.pending["index"] and packet.count == self.pending["count"]):
            self.result.appendPlainText(tr("Response data: {} ").format(packet.data.hex(" ").upper()))
            self.cancel_pending()

    def _timeout(self):
        self.result.appendPlainText(tr("Timed out; no matching response was confirmed."))
        self.cancel_pending()

    def cancel_pending(self):
        self.timer.stop()
        self.pending = None
        self.phase = None
        self.read_button.setEnabled(True)
        self.write_button.setEnabled(True)
