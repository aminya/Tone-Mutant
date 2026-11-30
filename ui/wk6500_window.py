"""Live MIDI control changes documented for the Casio WK-6500."""

from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QLabel, QPushButton, QScrollArea, QSpinBox, QTabWidget, QVBoxLayout, QWidget

from constants.enums import ParameterType
from constants.wk6500_dsp import DSP_ALGORITHM_IDS, DSP_SCHEMAS, SETTING_TABLES, setting_label
from models.parameter import Parameter
from ui.gui_helper import GuiHelper
from ui.i18n import tr
from ui.wk6500_native_editor import WK6500NativeEditor
from ui.wk6500_parameter_panel import WK6500ParameterPanel
from ui.wk6500_storage_panel import WK6500StoragePanel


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
    ("DSP Parameter 1", 0x10, 64),
    ("DSP Parameter 2", 0x11, 64),
    ("DSP Parameter 3", 0x12, 64),
    ("DSP Parameter 4", 0x13, 64),
    ("DSP Parameter 5", 0x50, 64),
    ("DSP Parameter 6", 0x51, 64),
    ("DSP Parameter 7", 0x52, 64),
    ("DSP Parameter 8", 0x53, 64),
)


class WK6500Window(QWidget):
    """Send documented channel controls without using CT-X tone packets."""

    def __init__(self, send_message, parent=None):
        super().__init__(parent)
        self.send_message = send_message
        self._receiving = False
        self.known_controls = set()
        self._loopback_channel = 0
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
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        content = QWidget(scroll)
        form = QFormLayout(content)
        scroll.setWidget(content)
        tabs = self.tabs = QTabWidget(self)
        tabs.addTab(scroll, tr("Live MIDI"))
        tabs.addTab(WK6500NativeEditor(self), tr("Experimental TN7/DS7"))
        self.parameter_panel = WK6500ParameterPanel(self.send_message, self)
        parameter_scroll = QScrollArea(self)
        parameter_scroll.setWidgetResizable(True)
        parameter_scroll.setWidget(self.parameter_panel)
        tabs.addTab(parameter_scroll, tr("Experimental SysEx"))
        self.storage_panel = None
        if parent is not None and hasattr(parent, "core"):
            self.storage_panel = WK6500StoragePanel(
                parent.core.midi_service, self, before_transfer=self.prepare_storage_transfer
            )
            tabs.addTab(self.storage_panel, tr("User storage"))
        layout.addWidget(tabs)
        self.channel = QComboBox(self)
        self.channel.setAccessibleName(tr("MIDI channel"))
        for channel in range(1, 17):
            self.channel.addItem(str(channel), channel - 1)
        form.addRow(tr("MIDI channel"), self.channel)
        self.source_channel = QComboBox(self)
        self.source_channel.setAccessibleName(tr("Keyboard output channel"))
        for channel in range(1, 17):
            self.source_channel.addItem(str(channel), channel - 1)
        form.addRow(tr("Keyboard output channel"), self.source_channel)
        self.source_channel.currentIndexChanged.connect(self.source_channel_changed)
        self.loopback = QCheckBox(tr("Route keyboard notes to selected Group B channel"), self)
        self.loopback.setAccessibleDescription(tr(
            "First disable Local Control on the keyboard. Enable only with the keyboard's own MIDI ports. "
            "Disable routing before changing ports."
        ))
        self.loopback.toggled.connect(self.set_loopback)
        form.addRow(self.loopback)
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
        self.dsp_enable = QCheckBox(tr("DSP line enabled"), self)
        self.dsp_enable.toggled.connect(self.set_dsp_enable)
        form.addRow(self.dsp_enable)
        self.dsp_schema = QComboBox(self)
        self.dsp_schema.setAccessibleName(tr("DSP parameter reference"))
        self.dsp_schema.addItem(tr("Select a DSP reference (does not change the keyboard)"), None)
        for number, schema in DSP_SCHEMAS.items():
            self.dsp_schema.addItem(f"{number:02d}: {schema['name']} (ID {DSP_ALGORITHM_IDS[number]:02X})", number)
        form.addRow(tr("DSP parameter reference"), self.dsp_schema)
        self.controls = {}
        self.control_labels = {}
        self.parameters = {}
        for name, controller, initial in WK6500_CONTROLS:
            parameter = Parameter(controller, name, name, ParameterType.KNOB, [0, 127])
            parameter.value = initial
            controls = GuiHelper.create_knob_input(parameter, self.send_parameter)
            label = QLabel(tr(name))
            label.setBuddy(controls.itemAt(0).widget())
            form.addRow(label, controls)
            self.controls[controller] = controls.itemAt(0).widget()
            self.control_labels[controller] = label
            self.parameters[controller] = parameter
        self.channel.currentIndexChanged.connect(self.reset_channel)
        self.dsp_schema.currentIndexChanged.connect(self.update_dsp_labels)
        for controller in (0x10, 0x11, 0x12, 0x13, 0x50, 0x51, 0x52, 0x53):
            self.controls[controller].valueChanged.connect(self.update_dsp_labels)

    def prepare_storage_transfer(self):
        self.loopback.setChecked(False)
        self.parameter_panel.cancel_pending()

    def set_storage_busy(self, busy):
        storage_index = self.tabs.indexOf(self.storage_panel)
        for index in range(self.tabs.count()):
            self.tabs.setTabEnabled(index, not busy or index == storage_index)

    def update_dsp_labels(self):
        selected = self.dsp_schema.currentData()
        schema = DSP_SCHEMAS.get(selected, {})
        params = {entry["number"]: entry for entry in schema.get("parameters", [])}
        for index, controller in enumerate((0x10, 0x11, 0x12, 0x13, 0x50, 0x51, 0x52, 0x53), 1):
            entry = params.get(index)
            label = f"DSP Parameter {index}"
            if entry:
                label += f": {entry['name']}"
            self.control_labels[controller].setText(tr(label))
            self.controls[controller].setAccessibleName(tr(label))
            self.parameters[controller].name = label
            table = entry.get("setting_table") if entry else None
            if table in SETTING_TABLES:
                meaning = setting_label(table, self.controls[controller].value())
                ranges = "; ".join(f"{low}-{high}: {name}" for low, high, _, name in SETTING_TABLES[table])
                description = f"{label}. {meaning}. 07H table {table}: {ranges}"
            else:
                description = label
            self.controls[controller].setToolTip(description)
            self.controls[controller].setAccessibleDescription(description)

    def reset_channel(self):
        if self.loopback.isChecked():
            self.release_loopback()
        self._loopback_channel = self.channel.currentData()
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

    def set_dsp_enable(self, enabled: bool) -> None:
        status = 0xB0 + self.channel.currentData()
        for controller, value in ((0x62, 1), (0x63, 2), (0x06, 127 if enabled else 0), (0x26, 0)):
            self.send_message(f"{status:02X} {controller:02X} {value:02X}")

    def set_loopback(self, enabled: bool) -> None:
        if enabled:
            self._loopback_channel = self.channel.currentData()
        else:
            self.release_loopback()

    def source_channel_changed(self) -> None:
        if self.loopback.isChecked():
            self.release_loopback()

    def release_loopback(self) -> None:
        status = 0xB0 + self._loopback_channel
        self.send_message(f"{status:02X} 40 00")
        self.send_message(f"{status:02X} 7B 00")

    def receive_performance(self, message) -> None:
        if not self.loopback.isChecked() or len(message) != 3 or message[0] & 0x0F != self.source_channel.currentData():
            return
        kind = message[0] & 0xF0
        if kind not in (0x80, 0x90, 0xA0, 0xB0, 0xE0):
            return
        if kind == 0xB0 and message[1] not in (64, 66, 67):
            return
        if not all(0 <= value < 128 for value in message[1:]):
            return
        routed = [kind | self.channel.currentData(), *message[1:]]
        self.send_message(" ".join(f"{byte:02X}" for byte in routed))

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
