"""Experimental TN7/DS7 offline editor, based on WK-7600 format research.

Layout compatibility, checksums and hardware acceptance on the WK-6500 are not verified.
Never use this module to upload a modified image to a device.
"""

from dataclasses import dataclass

PAYLOAD_OFFSET = 276
TONE_LENGTH = 84
DSP_LENGTH = 36
TONE_DSP_OFFSET = 34

# Candidate offsets in the native file payload, not MIDI parameter identifiers.
TONE_FIELDS = {
    "attack": (22, -64, 63, 64), "release": (23, -64, 63, 64),
    "cutoff": (24, -64, 63, 64), "vibrato_type": (25, 0, 3, 0),
    "vibrato_depth": (26, -64, 63, 64), "vibrato_rate": (27, -64, 63, 64),
    "vibrato_delay": (28, -64, 63, 64), "octave": (29, -2, 2, 64),
    "volume": (30, 0, 127, 0), "touch": (31, 0, 127, 0),
    "reverb": (32, 0, 127, 0), "chorus": (33, 0, 127, 0),
}


@dataclass
class NativeImage:
    kind: str
    header: bytes
    payload: bytearray
    trailer: bytes

    @classmethod
    def parse(cls, data: bytes):
        magic = data[:4]
        if magic not in (b"TN7F", b"DS7F"):
            raise ValueError("Not a recognized TN7/DS7 container")
        length = TONE_LENGTH if magic == b"TN7F" else DSP_LENGTH
        if len(data) < PAYLOAD_OFFSET + length or int.from_bytes(data[12:16], "little") != length:
            raise ValueError("Unexpected native container size")
        return cls(magic[:3].decode("ascii"), data[:PAYLOAD_OFFSET],
                   bytearray(data[PAYLOAD_OFFSET:PAYLOAD_OFFSET + length]), data[PAYLOAD_OFFSET + length:])

    def to_bytes(self) -> bytes:
        return self.header + bytes(self.payload) + self.trailer

    def compare_payload(self, other: bytes) -> list[tuple[int, int, int]]:
        if len(other) != len(self.payload):
            raise ValueError("Payload lengths differ")
        return [(offset, left, right) for offset, (left, right) in
                enumerate(zip(self.payload, other)) if left != right]

    def compare_payload_region(self, other: bytes, bulk_offset: int = 0) -> dict:
        """Compare at an explicit alignment, including unequal image lengths.

        A positive offset aligns native byte zero with that offset in the bulk
        image; a negative offset skips bytes at the start of the native payload.
        Unmatched bytes are reported separately rather than silently discarded.
        """
        if type(bulk_offset) is not int or not -len(self.payload) < bulk_offset < len(other):
            raise ValueError("Alignment has no overlapping bytes")
        native_start = max(0, -bulk_offset)
        bulk_start = max(0, bulk_offset)
        compared = min(len(self.payload) - native_start, len(other) - bulk_start)
        differences = [(native_start + index, bulk_start + index, self.payload[native_start + index],
                        other[bulk_start + index]) for index in range(compared)
                       if self.payload[native_start + index] != other[bulk_start + index]]
        return {"native_start": native_start, "bulk_start": bulk_start, "compared": compared,
                "native_unmatched": len(self.payload) - compared, "bulk_unmatched": len(other) - compared,
                "differences": differences}

    @property
    def source_model(self) -> str:
        return self.header[4:12].decode("ascii", errors="replace").rstrip("\x00 ")

    def tone_parameter(self, name: str) -> int:
        if self.kind != "TN7" or name not in TONE_FIELDS:
            raise ValueError("Unsupported tone field")
        offset, minimum, maximum, bias = TONE_FIELDS[name]
        value = self.payload[offset] - bias
        if not minimum <= value <= maximum:
            raise ValueError("Native tone field is outside the candidate range")
        return value

    def set_tone_parameter(self, name: str, value: int) -> None:
        if self.kind != "TN7" or name not in TONE_FIELDS:
            raise ValueError("Unsupported tone field")
        offset, minimum, maximum, bias = TONE_FIELDS[name]
        if type(value) is not int or not minimum <= value <= maximum:
            raise ValueError("Tone field value is outside the candidate range")
        self.payload[offset] = value + bias

    def embedded_dsp(self) -> bytes:
        if self.kind != "TN7":
            raise ValueError("Only a tone has an embedded DSP")
        return bytes(self.payload[TONE_DSP_OFFSET:TONE_DSP_OFFSET + DSP_LENGTH])

    def replace_embedded_dsp(self, data: bytes) -> None:
        if self.kind != "TN7" or len(data) != DSP_LENGTH:
            raise ValueError("An embedded DSP image must have 36 bytes")
        self.payload[TONE_DSP_OFFSET:TONE_DSP_OFFSET + DSP_LENGTH] = data

    def export_dsp_to_template(self, template):
        if self.kind != "TN7" or not isinstance(template, NativeImage) or template.kind != "DS7":
            raise ValueError("Export requires a TN7 tone and a DS7 template")
        return template.header + self.embedded_dsp() + template.trailer

    def set_dsp_parameter(self, index: int, value: int) -> None:
        if not 0 <= index < 8 or type(value) is not int or not 0 <= value <= 127:
            raise ValueError("DSP parameter index or value is out of range")
        offset = TONE_DSP_OFFSET if self.kind == "TN7" else 0
        self.payload[offset + 20 + index] = value
