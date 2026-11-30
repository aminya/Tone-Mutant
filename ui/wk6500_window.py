"""Live MIDI control changes documented for the Casio WK-6500."""

from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel, QVBoxLayout, QWidget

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
)


class WK6500Window(QWidget):
    """Send documented channel controls without using CT-X tone packets."""

    def __init__(self, send_message, parent=None):
        super().__init__(parent)
        self.send_message = send_message
        self.setWindowTitle(tr("WK-6500 Live Controls"))
        layout = QVBoxLayout(self)
        description = QLabel(tr(
            "Select the WK-6500 MIDI output in Settings. Changes are sent to the selected MIDI "
            "channel. Values are MIDI bytes (0–127); 64 is neutral for the first six controls. "
            "Initial values are not read from the keyboard. These controls do not save tones."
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
        self.controls = {}
        for name, controller, initial in WK6500_CONTROLS:
            parameter = Parameter(controller, name, name, ParameterType.KNOB, [0, 127])
            parameter.value = initial
            controls = GuiHelper.create_knob_input(parameter, self.send_parameter)
            label = QLabel(tr(name))
            label.setBuddy(controls.itemAt(0).widget())
            form.addRow(label, controls)
            self.controls[controller] = controls.itemAt(0).widget()

    def send_parameter(self, parameter: Parameter) -> None:
        self.send_control(parameter.id, parameter.value)

    def send_control(self, controller: int, value: int) -> None:
        status = 0xB0 + self.channel.currentData()
        self.send_message(f"{status:02X} {controller:02X} {value:02X}")
