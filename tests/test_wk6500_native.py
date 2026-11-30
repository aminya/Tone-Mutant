import unittest
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from PySide6.QtWidgets import QApplication
from services.wk6500_native import NativeImage
from ui.wk6500_native_editor import WK6500NativeEditor


class NativeToneTests(unittest.TestCase):
    def test_source_selftest_exercises_wk_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "report.json"
            subprocess.run([sys.executable, "main.py", "--self-test", str(report)], check=True, timeout=30)
            data = json.loads(report.read_text(encoding="utf-8"))
            self.assertTrue(data["wk6500_mode"])
            self.assertTrue(data["wk6500_sysex_ui"])

    def test_tone_round_trip_and_edit_preserve_header_unknown_and_trailer(self):
        header = bytearray(276)
        header[:4] = b"TN7F"
        header[12] = 84
        payload = bytearray(range(84))
        payload[22] = 64
        original = bytes(header + payload + b"unknown trailer")
        image = NativeImage.parse(original)
        self.assertEqual(image.to_bytes(), original)
        self.assertEqual(image.tone_parameter("attack"), 0)
        image.set_tone_parameter("attack", -5)
        result = image.to_bytes()
        self.assertEqual(result[:298], original[:298])
        self.assertEqual(result[298], 59)
        self.assertEqual(result[299:], original[299:])

    def test_dsp_extract_and_replace_only_touches_embedded_region(self):
        header = bytearray(276)
        header[:4] = b"TN7F"
        header[12] = 84
        image = NativeImage.parse(bytes(header + bytearray(range(84))))
        self.assertEqual(image.embedded_dsp(), bytes(range(34, 70)))
        image.replace_embedded_dsp(bytes([7] * 36))
        self.assertEqual(image.embedded_dsp(), bytes([7] * 36))
        self.assertEqual(image.payload[70:], bytes(range(70, 84)))

    def test_export_embedded_dsp_preserves_ds7_template_header_and_trailer(self):
        tone_header = bytearray(276)
        tone_header[:4] = b"TN7F"
        tone_header[12] = 84
        tone = NativeImage.parse(bytes(tone_header + bytearray(range(84))))
        dsp_header = bytearray(276)
        dsp_header[:4] = b"DS7F"
        dsp_header[12] = 36
        template = NativeImage.parse(bytes(dsp_header + bytearray(36) + b"tail"))
        result = tone.export_dsp_to_template(template)
        self.assertEqual(result, bytes(dsp_header) + bytes(range(34, 70)) + b"tail")
        self.assertEqual(template.payload, bytearray(36))

    def test_invalid_container_and_out_of_range_edits_are_rejected(self):
        with self.assertRaises(ValueError):
            NativeImage.parse(b"TN7F")
        header = bytearray(276)
        header[:4] = b"DS7F"
        header[12] = 36
        image = NativeImage.parse(bytes(header + bytearray(36)))
        with self.assertRaises(ValueError):
            image.set_dsp_parameter(0, 128)
        with self.assertRaises(ValueError):
            image.tone_parameter("attack")

    def test_comparison_reports_offsets_and_preserves_original_bytes(self):
        header = bytearray(276)
        header[:4] = b"TN7F"
        header[12] = 84
        image = NativeImage.parse(bytes(header + bytearray(range(84))))
        bulk = bytearray(range(84))
        bulk[22] = 127
        self.assertEqual(image.compare_payload(bytes(bulk)), [(22, 22, 127)])

    def test_comparison_supports_different_lengths_and_explicit_alignment(self):
        header = bytearray(276)
        header[:4] = b"TN7F"
        header[12] = 84
        payload = bytes(range(84))
        image = NativeImage.parse(bytes(header) + payload)
        comparison = image.compare_payload_region(b"xx" + payload + b"zz", bulk_offset=2)
        self.assertEqual(comparison["compared"], 84)
        self.assertEqual(comparison["differences"], [])
        self.assertEqual(comparison["native_unmatched"], 0)
        self.assertEqual(comparison["bulk_unmatched"], 4)
        comparison = image.compare_payload_region(payload[:10], bulk_offset=0)
        self.assertEqual(comparison["compared"], 10)
        self.assertEqual(comparison["native_unmatched"], 74)
        comparison = image.compare_payload_region(payload[4:], bulk_offset=-4)
        self.assertEqual(comparison["compared"], 80)
        self.assertEqual(comparison["differences"], [])
        self.assertEqual(comparison["native_unmatched"], 4)
        with self.assertRaises(ValueError):
            image.compare_payload_region(payload, bulk_offset=84)

    def test_editor_changes_raw_tone_and_dsp_without_touching_header(self):
        app = QApplication.instance() or QApplication([])
        header = bytearray(276)
        header[:4] = b"TN7F"
        header[12] = 84
        editor = WK6500NativeEditor()
        editor.set_image(NativeImage.parse(bytes(header + bytearray(84))))
        editor.tone_controls[22].setValue(45)
        editor.dsp_controls[20].setValue(99)
        editor.tone_controls[0].setValue(3)
        editor.tone_controls[2].setValue(17)
        editor.dsp_controls[29].setValue(4)
        editor.tone_name.setText("Test tone")
        editor.tone_name.setModified(True)
        editor.tone_name.editingFinished.emit()
        self.assertEqual(editor.image.to_bytes()[:276], bytes(header))
        self.assertEqual(editor.image.payload[22], 45)
        self.assertEqual(editor.image.payload[54], 99)
        self.assertEqual(editor.image.payload[0], 3)
        self.assertEqual(editor.image.payload[2], 17)
        self.assertEqual(editor.image.payload[63], 4)
        self.assertEqual(editor.image.payload[5:21], b"Test tone       ")
        editor.close()

    def test_unchanged_names_preserve_original_padding_bytes(self):
        app = QApplication.instance() or QApplication([])
        header = bytearray(276)
        header[:4] = b"TN7F"
        header[12] = 84
        payload = bytearray(84)
        payload[5:21] = b"Tone" + bytes(12)
        payload[34:50] = b"DSP" + bytes(13)
        editor = WK6500NativeEditor()
        editor.set_image(NativeImage.parse(bytes(header + payload)))
        editor.tone_name.editingFinished.emit()
        editor.dsp_name.editingFinished.emit()
        self.assertEqual(editor.image.payload, payload)
        editor.close()

    def test_candidate_tone_values_are_opt_in_and_preserve_outliers(self):
        app = QApplication.instance() or QApplication([])
        header = bytearray(276)
        header[:4] = b"TN7F"
        header[12] = 84
        payload = bytearray(84)
        payload[22], payload[29] = 64, 255
        editor = WK6500NativeEditor()
        editor.set_image(NativeImage.parse(bytes(header + payload)))
        editor.candidate_mode.setChecked(True)
        self.assertEqual(editor.tone_controls[22].value(), 0)
        self.assertEqual(editor.tone_controls[29].value(), 255)
        self.assertEqual(editor.image.payload, payload)
        editor.tone_controls[22].setValue(-5)
        self.assertEqual(editor.image.payload[22], 59)
        editor.candidate_mode.setChecked(False)
        self.assertEqual(editor.tone_controls[22].value(), 59)
        self.assertEqual(editor.image.payload[29], 255)
        editor.candidate_mode.setChecked(True)
        other = bytearray(payload)
        other[22] = 200
        editor.set_image(NativeImage.parse(bytes(header + other)))
        self.assertEqual(editor.tone_controls[22].value(), 200)
        self.assertEqual(editor.image.payload, other)
        editor.close()

    def test_native_dsp_schema_changes_labels_without_modifying_bytes(self):
        app = QApplication.instance() or QApplication([])
        header = bytearray(276)
        header[:4] = b"DS7F"
        header[12] = 36
        payload = bytearray(range(36))
        editor = WK6500NativeEditor()
        editor.set_image(NativeImage.parse(bytes(header + payload)))
        editor.dsp_schema.setCurrentIndex(editor.dsp_schema.findData(1))
        self.assertIn("Resonance", editor.dsp_controls[20].accessibleName())
        self.assertEqual(editor.image.payload, payload)
        self.assertEqual(editor.dsp_controls[20].maximum(), 255)
        editor.close()
