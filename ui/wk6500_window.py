"""Live MIDI control changes documented for the Casio WK-6500."""

from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel, QPushButton, QSpinBox, QVBoxLayout, QWidget

from constants.enums import ParameterType
from models.parameter import Parameter
from ui.gui_helper import GuiHelper
from ui.i18n import tr


# 07H MIDI Implementation, sections 10.11–10.18. Values are MIDI bytes.
WK6500_CONTROLS = (
    ("Release Time", 0x48, 64),
    ("Attack Time", 0x49, 64),
    ("Filter Cutoff", 0x4A, 64),
    ("Vibrato Rate", 0x4C, 64),
    ("Vibrato Depth", 0x4D, 64),
    ("Vibrato Delay", 0x4E, 64),
    ("Reverb Send", 0x5B, 0),
    ("Chorus Send", 0x5D, 0),
    ("Volume", 0x07, 100),
    ("Pan", 0x0A, 64),
    ("Expression", 0x0B, 127),
    ("Modulation", 0x01, 0),
)


class WK6500Window(QWidget):
    """Send documented channel controls without using CT-X tone packets."""

    def __init__(self, send_message, parent=None):
        super().__init__(parent)
        self.send_message = send_message
        self._receiving = False
        self.known_controls = set()
        self.setWindowTitle(tr("WK-6500 Live Controls"))
        layout = QVBoxLayout(self)
        description = QLabel(tr(
            "Select the WK-6500 MIDI output in Settings. Changes are sent to the selected MIDI "
            "channel. Values are MIDI bytes (0–127); 64 is neutral for the first six controls. "
            "Values update when the keyboard sends changes; the initial values are not read. "
            "Snapshots save changed or received values, not a complete tone."
        ))
        description.setWordWrap(True)
        layout.addWidget(description)
        form = QFormLayout()
        layout.addLayout(form)
        self.channel = QComboBox(self)
        self.channel.setAccessibleName(tr("MIDI channel"))
        for channel in range(1, 17):
            self.channel.addItem(str(channel), channel - 1)
        form.addRow(tr("MIDI channel"), self.channel)
        self.bank = QSpinBox(self)
        self.bank.setRange(0, 127)
        self.bank.setAccessibleName(tr("Tone bank MSB"))
        form.addRow(tr("Tone bank MSB"), self.bank)
        self.program = QSpinBox(self)
        self.program.setRange(1, 128)
        self.program.setAccessibleName(tr("Tone program"))
        form.addRow(tr("Tone program"), self.program)
        select_tone = QPushButton(tr("Select Tone"), self)
        select_tone.clicked.connect(self.select_tone)
        form.addRow(select_tone)
        self.controls = {}
        for name, controller, initial in WK6500_CONTROLS:
            parameter = Parameter(controller, name, name, ParameterType.KNOB, [0, 127])
            parameter.value = initial
            controls = GuiHelper.create_knob_input(parameter, self.send_parameter)
            label = QLabel(tr(name))
            label.setBuddy(controls.itemAt(0).widget())
            form.addRow(label, controls)
            self.controls[controller] = controls.itemAt(0).widget()
        self.channel.currentIndexChanged.connect(self.reset_channel)

    def reset_channel(self):
        self._receiving = True
        try:
            for _, controller, initial in WK6500_CONTROLS:
                self.controls[controller].setValue(initial)
        finally:
            self._receiving = False
        self.known_controls.clear()

    def send_parameter(self, parameter: Parameter) -> None:
        if not self._receiving:
            self.known_controls.add(parameter.id)
            self.send_control(parameter.id, parameter.value)

    def select_tone(self):
        channel = self.channel.currentData()
        self.send_message(f"{0xB0 + channel:02X} 00 {self.bank.value():02X}")
        self.send_message(f"{0xC0 + channel:02X} {self.program.value() - 1:02X}")
        self.reset_channel()

    def send_control(self, controller: int, value: int) -> None:
        status = 0xB0 + self.channel.currentData()
        self.send_message(f"{status:02X} {controller:02X} {value:02X}")

    def receive_control(self, channel: int, controller: int, value: int) -> None:
        if channel != self.channel.currentData():
            return
        if controller == 0:
            self.bank.setValue(value)
            return
        if controller not in self.controls:
            return
        control = self.controls[controller]
        # GuiHelper links the spin box and dial. Blocking only the outgoing callback
        # would leave the dial stale, so update through its normal signal with a guard.
        self._receiving = True
        try:
            control.setValue(value)
        finally:
            self._receiving = False
        self.known_controls.add(controller)

    def receive_program(self, channel: int, program: int) -> None:
        if channel == self.channel.currentData():
            self.program.setValue(program + 1)
            self.reset_channel()

    def snapshot(self):
        return {
            "format": "Tone Mutant WK-6500 controls v1",
            "channel": self.channel.currentData() + 1,
            "controls": {str(cc): self.controls[cc].value() for cc in sorted(self.known_controls)},
        }

    def apply_snapshot(self, data):
        if not isinstance(data, dict) or data.get("format") != "Tone Mutant WK-6500 controls v1":
            raise ValueError("Not a WK-6500 control snapshot")
        channel = data.get("channel")
        controls = data.get("controls")
        if type(channel) is not int or not 1 <= channel <= 16 or not isinstance(controls, dict):
            raise ValueError("Invalid WK-6500 channel or controls")
        validated = []
        for key, value in controls.items():
            if not isinstance(key, str) or not key.isascii() or not key.isdigit():
                raise ValueError("Invalid WK-6500 controller")
            controller = int(key)
            if str(controller) != key or controller not in self.controls or type(value) is not int or not 0 <= value <= 127:
                raise ValueError("Invalid WK-6500 control value")
            validated.append((controller, value))
        self.channel.setCurrentIndex(channel - 1)
        for controller, value in validated:
            self.receive_control(channel - 1, controller, value)
            self.send_control(controller, value)
