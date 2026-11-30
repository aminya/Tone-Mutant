"""Experimental offline editing of user-provided TN7/DS7 files."""

from pathlib import Path

from PySide6.QtCore import QRegularExpression
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QGridLayout, QInputDialog,
                               QLabel, QMessageBox, QLineEdit, QPushButton, QScrollArea, QSpinBox, QVBoxLayout,
                               QWidget)

from constants.wk6500_dsp import DSP_ALGORITHM_IDS, DSP_SCHEMAS
from services.wk6500_native import NativeImage, TONE_DSP_OFFSET, TONE_FIELDS
from ui.i18n import tr


class WK6500NativeEditor(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.image = None
        self.source = None
        self.loading = False
        self.candidate_offsets = {}
        layout = QVBoxLayout(self)
        warning = QLabel(tr("Experimental offline format editing: WK-6500 compatibility and checksums are not verified. "
                            "Values default to raw bytes; optional candidate interpretations are unverified. "
                            "Save a separate copy and retain your original."))
        warning.setWordWrap(True)
        layout.addWidget(warning)
        buttons = QGridLayout()
        layout.addLayout(buttons)
        for index, (title, callback) in enumerate((("Open TN7/DS7", self.open_file), ("Save copy", self.save_file),
                                                   ("Import DSP", self.import_dsp), ("Export DSP image", self.export_dsp),
                                                   ("Export DS7 from template", self.export_ds7),
                                                   ("Compare bulk backup", self.compare_bulk))):
            button = QPushButton(tr(title), self)
            button.clicked.connect(callback)
            buttons.addWidget(button, index // 2, index % 2)
        self.info = QLabel(tr("No native file loaded"), self)
        layout.addWidget(self.info)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        content = QWidget(scroll)
        self.form = QFormLayout(content)
        scroll.setWidget(content)
        layout.addWidget(scroll)
        self.tone_controls = {}
        self.dsp_controls = {}
        self.tone_labels = {}
        self.dsp_labels = {}
        self.candidate_mode = QCheckBox(tr("Show candidate tone values (unverified)"), self)
        self.candidate_mode.setAccessibleDescription(tr(
            "Opt-in candidate interpretation. Out-of-range bytes stay raw; meanings are not hardware verified."
        ))
        self.form.addRow(self.candidate_mode)
        self.dsp_schema = QComboBox(self)
        self.dsp_schema.setAccessibleName(tr("DSP parameter reference"))
        self.dsp_schema.addItem(tr("Select a DSP reference (does not change the file)"), None)
        for number, schema in DSP_SCHEMAS.items():
            self.dsp_schema.addItem(f"{number:02d}: {schema['name']} (ID {DSP_ALGORITHM_IDS[number]:02X})", number)
        self.form.addRow(tr("DSP parameter reference"), self.dsp_schema)
        self.tone_name = self._add_name(tr("Tone name"), False)
        self.dsp_name = self._add_name(tr("DSP name"), True)
        # Candidate fields from the WK-7600 source, exposed as raw bytes so no
        # unverified 16-bit or signed conversion is applied to existing files.
        for offset, name in ((0, "bank"), (1, "number"), (2, "program byte 1"),
                             (3, "program byte 2"), (4, "DSP flags"),
                             (70, "modulation effect (WK-7600 candidate)"),
                             (71, "modulation vibrato depth (WK-7600 candidate)")):
            self._add_control(self.tone_controls, offset, f"Tone {name} (byte {offset})", False)
        for name, (offset, _, _, _) in TONE_FIELDS.items():
            self._add_control(self.tone_controls, offset, f"Tone {name} (byte {offset})", False)
        for offset, name in ((16, "reverb"), (17, "active"), (18, "type"),
                             *((20 + i, f"parameter {i + 1}") for i in range(8)),
                             (29, "modulation assigned parameter (WK-7600 candidate)"),
                             (30, "modulation on value (WK-7600 candidate)"),
                             (31, "modulation off value (WK-7600 candidate)"),
                             (32, "rotary assigned parameter (WK-7600 candidate)"),
                             (33, "rotary on value (WK-7600 candidate)"),
                             (34, "rotary off value (WK-7600 candidate)")):
            self._add_control(self.dsp_controls, offset, f"DSP {name} (byte {offset})", True)
        self.candidate_mode.toggled.connect(self._refresh_candidate_fields)
        self.dsp_schema.currentIndexChanged.connect(self._update_dsp_reference)
        self._set_controls_enabled(False)

    def _add_control(self, controls, offset, label, dsp):
        control = QSpinBox(self)
        control.setRange(0, 255)
        control.setAccessibleName(tr(label))
        control.valueChanged.connect(lambda value, index=offset, is_dsp=dsp: self._change(index, value, is_dsp))
        field_label = QLabel(tr(label))
        field_label.setBuddy(control)
        self.form.addRow(field_label, control)
        controls[offset] = control
        (self.dsp_labels if dsp else self.tone_labels)[offset] = field_label

    def _add_name(self, label, dsp):
        field = QLineEdit(self)
        field.setMaxLength(16)
        field.setAccessibleName(label)
        field.setValidator(QRegularExpressionValidator(QRegularExpression("[ -~]{0,16}"), field))
        field.editingFinished.connect(lambda: self._change_name(field, dsp))
        self.form.addRow(label, field)
        return field

    def _change_name(self, field, dsp):
        if (self.loading or self.image is None or not field.isModified() or not field.hasAcceptableInput() or
                (not dsp and self.image.kind != "TN7")):
            return
        start = (TONE_DSP_OFFSET if self.image.kind == "TN7" else 0) if dsp else 5
        self.image.payload[start:start + 16] = field.text().encode("ascii").ljust(16, b" ")
        field.setModified(False)

    def _set_controls_enabled(self, enabled):
        for control in (*self.tone_controls.values(), *self.dsp_controls.values()):
            control.setEnabled(enabled)
        self.tone_name.setEnabled(enabled)
        self.dsp_name.setEnabled(enabled)

    def _change(self, offset, value, dsp):
        if self.loading or self.image is None:
            return
        target = offset + (TONE_DSP_OFFSET if dsp and self.image.kind == "TN7" else 0)
        self.image.payload[target] = value + (self.candidate_offsets.get(offset, 0) if not dsp else 0)

    def _refresh_candidate_fields(self):
        if self.image is None or self.image.kind != "TN7":
            self.candidate_offsets.clear()
            return
        self.loading = True
        try:
            self.candidate_offsets.clear()
            for name, (offset, minimum, maximum, bias) in TONE_FIELDS.items():
                control = self.tone_controls[offset]
                raw = self.image.payload[offset]
                use_candidate = self.candidate_mode.isChecked() and minimum <= raw - bias <= maximum
                if use_candidate:
                    control.setRange(minimum, maximum)
                    control.setValue(raw - bias)
                    self.candidate_offsets[offset] = bias
                    label = f"Tone {name} (candidate, byte {offset})"
                    description = tr("Candidate interpretation; not verified on WK-6500.")
                else:
                    control.setRange(0, 255)
                    control.setValue(raw)
                    label = f"Tone {name} (raw byte {offset})"
                    description = tr("Raw native byte; no candidate conversion applied.")
                self.tone_labels[offset].setText(tr(label))
                control.setAccessibleName(tr(label))
                control.setAccessibleDescription(description)
        finally:
            self.loading = False

    def _update_dsp_reference(self):
        schema = DSP_SCHEMAS.get(self.dsp_schema.currentData(), {})
        parameters = {item["number"]: item["name"] for item in schema.get("parameters", [])}
        for number in range(1, 9):
            offset = 19 + number
            name = parameters.get(number)
            label = f"DSP parameter {number} (byte {offset})"
            if name:
                label += f": {name}"
            self.dsp_labels[offset].setText(tr(label))
            self.dsp_controls[offset].setAccessibleName(tr(label))
            self.dsp_controls[offset].setAccessibleDescription(tr(
                "Name is a manual reference only. Native byte scaling and WK-6500 compatibility are unverified."
            ))

    def set_image(self, image):
        self.image = image
        self.candidate_offsets.clear()
        self.loading = True
        try:
            self.tone_name.setEnabled(image.kind == "TN7")
            self.tone_name.setText(bytes(image.payload[5:21]).decode("ascii", errors="replace").rstrip(" \x00")
                                   if image.kind == "TN7" else "")
            dsp_start = TONE_DSP_OFFSET if image.kind == "TN7" else 0
            self.dsp_name.setEnabled(True)
            self.dsp_name.setText(bytes(image.payload[dsp_start:dsp_start + 16]).decode("ascii", errors="replace").rstrip(" \x00"))
            for offset, control in self.tone_controls.items():
                control.setEnabled(image.kind == "TN7")
                control.setRange(0, 255)
                control.setValue(image.payload[offset] if image.kind == "TN7" else 0)
            for offset, control in self.dsp_controls.items():
                control.setEnabled(True)
                target = offset + (TONE_DSP_OFFSET if image.kind == "TN7" else 0)
                control.setValue(image.payload[target])
        finally:
            self.loading = False
        self.candidate_mode.setEnabled(image.kind == "TN7")
        self._refresh_candidate_fields()
        self.info.setText(tr("Source model: {}. Candidate format; not hardware verified.").format(image.source_model))

    def open_file(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("Open TN7/DS7"), "", "Casio files (*.tn7 *.ds7)")
        if not path:
            return
        try:
            self.set_image(NativeImage.parse(Path(path).read_bytes()))
            self.source = Path(path).resolve()
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, tr("Unable to open file"), str(error))

    def save_file(self):
        if self.image is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, tr("Save copy"), "", f"Casio {self.image.kind} (*.{self.image.kind.lower()})")
        if not path:
            return
        try:
            target = Path(path)
            if self.source is not None and target.resolve() == self.source:
                raise ValueError("Choose a different file to preserve the original")
            with target.open("xb") as stream:
                stream.write(self.image.to_bytes())
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, tr("Unable to save file"), str(error))

    def import_dsp(self):
        if self.image is None or self.image.kind != "TN7":
            return
        path, _ = QFileDialog.getOpenFileName(self, tr("Import DSP"), "", "DSP files (*.ds7 *.bin)")
        if path:
            try:
                data = Path(path).read_bytes()
                if data.startswith(b"DS7F"):
                    data = bytes(NativeImage.parse(data).payload)
                self.image.replace_embedded_dsp(data)
                self.set_image(self.image)
            except (OSError, ValueError) as error:
                QMessageBox.warning(self, tr("Unable to import DSP"), str(error))

    def export_dsp(self):
        if self.image is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, tr("Export DSP image"), "", "Raw DSP image (*.bin)")
        if path:
            try:
                data = self.image.embedded_dsp() if self.image.kind == "TN7" else bytes(self.image.payload)
                with Path(path).open("xb") as stream:
                    stream.write(data)
            except OSError as error:
                QMessageBox.warning(self, tr("Unable to export DSP"), str(error))

    def compare_bulk(self):
        if self.image is None:
            return
        path, _ = QFileDialog.getOpenFileName(self, tr("Compare bulk backup"), "", "JSON backup (*.json)")
        if not path:
            return
        try:
            from tools.wk6500_backup import parse_backup
            backup = parse_backup(Path(path).read_text(encoding="utf-8"))
            expected = 3 if self.image.kind == "TN7" else 19
            if backup["category"] != expected:
                raise ValueError("Backup and native file have different categories")
            bulk = backup["image"]
            native = bytes(self.image.payload)
            suggested = bulk.find(native)
            if suggested < 0:
                partial = native.find(bulk)
                suggested = -partial if partial >= 0 else 0
            alignment, confirmed = QInputDialog.getInt(
                self, tr("Payload alignment"),
                tr("Bulk offset aligned with native byte zero (negative skips native bytes):"),
                suggested, -len(native) + 1, len(bulk) - 1)
            if not confirmed:
                return
            comparison = self.image.compare_payload_region(bulk, alignment)
            summary = tr("Compared {} bytes; native unmatched: {}; bulk unmatched: {}.").format(
                comparison["compared"], comparison["native_unmatched"], comparison["bulk_unmatched"])
            detail = "\n".join(f"native {n:02X}, bulk {b:02X}: {left:02X} → {right:02X}"
                               for n, b, left, right in comparison["differences"])
            QMessageBox.information(self, tr("Payload comparison"),
                                    summary + "\n" + (detail or tr("No differences in the overlapping region.")))
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, tr("Unable to compare"), str(error))

    def export_ds7(self):
        if self.image is None or self.image.kind != "TN7":
            return
        template_path, _ = QFileDialog.getOpenFileName(self, tr("Choose DS7 template"), "", "Casio DSP (*.ds7)")
        if not template_path:
            return
        try:
            template = NativeImage.parse(Path(template_path).read_bytes())
            data = self.image.export_dsp_to_template(template)
            output, _ = QFileDialog.getSaveFileName(self, tr("Export DS7 from template"), "", "Casio DSP (*.ds7)")
            if output:
                with Path(output).open("xb") as stream:
                    stream.write(data)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, tr("Unable to export DSP"), str(error))
