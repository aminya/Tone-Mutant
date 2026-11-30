"""WK-6500 wire messages (Casio 07H MIDI Implementation sections 20–22).

These codecs do not infer edit-buffer addresses or a TN7 file layout.
"""

import binascii
from dataclasses import dataclass

from services.tyrant_midi_service import TyrantMidiService

HEADER = bytes.fromhex("f0 44 16 02 7f")


@dataclass(frozen=True)
class Address:
    category: int
    memory: int
    parameter_set: int
    block: tuple[int, int, int, int]
    parameter: int


@dataclass(frozen=True)
class Packet:
    action: int
    category: int | None = None
    memory: int | None = None
    parameter_set: int | None = None
    address: Address | None = None
    index: int = 0
    count: int = 0
    data: bytes = b""
    image: bytes = b""


class _WKCodec(TyrantMidiService):
    DEVICE_ID = bytes.fromhex("44 16 02 7f")


_codec = _WKCodec()


def _pair(value: int) -> bytes:
    if type(value) is not int or not 0 <= value < 16384:
        raise ValueError("Expected a 14-bit value")
    return bytes((value & 127, value >> 7))


def _byte(value: int) -> int:
    if type(value) is not int or not 0 <= value < 128:
        raise ValueError("Expected a 7-bit value")
    return value


def _validate_address(address: Address) -> None:
    _byte(address.category)
    _byte(address.memory)
    _pair(address.parameter_set)
    _pair(address.parameter)
    if len(address.block) != 4:
        raise ValueError("A block must contain four indices")
    for value in address.block:
        _pair(value)


def _validate_count(count: int) -> None:
    if type(count) is not int or not 1 <= count <= 16384:
        raise ValueError("Array count must be 1–16384")


def _validate_parameter_data(data: bytes, count: int) -> None:
    if (not data or any(value >= 128 for value in data) or len(data) % count or
            not 1 <= len(data) // count <= 5):
        raise ValueError("Individual parameter data must contain complete 1–5 byte MIDI items")
    if len(data) // count == 5 and any(value > 15 for value in data[4::5]):
        raise ValueError("Individual parameter exceeds 32 bits")


def decode_parameter_items(data: bytes, width: int, count: int) -> list[int]:
    """Decode a known parameter width and array count from 7-bit MIDI data."""
    _validate_count(count)
    if type(width) is not int or not 1 <= width <= 32:
        raise ValueError("Parameter width must be 1–32 bits")
    size = (width + 6) // 7
    if len(data) != size * count or any(byte >= 128 for byte in data):
        raise ValueError("Parameter response has an invalid length or MIDI byte")
    values = [sum(byte << (7 * shift) for shift, byte in enumerate(data[start:start + size]))
              for start in range(0, len(data), size)]
    if any(value >= 1 << width for value in values):
        raise ValueError("Parameter response exceeds the documented bit width")
    return values


def _unpack_image(data: bytes) -> bytes:
    try:
        return _codec.midi_7bit_to_8bit(data)
    except Exception as error:  # The shared legacy codec raises generic Exception for malformed padding.
        raise ValueError("Invalid bulk image encoding") from error


def encode_parameter_request(address: Address, index: int = 0, count: int = 1) -> bytes:
    _validate_address(address)
    _pair(index)
    _validate_count(count)
    return _codec.make_packet(category=address.category, memory=address.memory,
                              parameter_set=address.parameter_set, block=list(address.block),
                              parameter=address.parameter, index=index, length=count)


def encode_parameter_send(address: Address, data: bytes, index: int = 0, count: int = 1) -> bytes:
    _validate_address(address)
    _pair(index)
    _validate_count(count)
    _validate_parameter_data(data, count)
    return _codec.make_packet(tx=True, category=address.category, memory=address.memory,
                              parameter_set=address.parameter_set, block=list(address.block),
                              parameter=address.parameter, index=index, length=count, data=data)


def encode_bulk_data(category: int, memory: int, parameter_set: int, image: bytes) -> bytes:
    _byte(category)
    _byte(memory)
    _pair(parameter_set)
    if not 1 <= len(image) <= 128:
        raise ValueError("Bulk payload must contain 1–128 bytes")
    return _codec.make_packet(category=category, memory=memory, parameter_set=parameter_set,
                              command=5, length=len(image), data=image)


def encode_session(action: int, category: int = 0, memory: int = 0,
                   parameter_set: int = 0, data: int = 0) -> bytes:
    if action == 8:
        if data not in (0, 1, 2, 3):
            raise ValueError("Invalid session direction")
        return _codec.make_packet(command=8, sub_command=data)
    if action == 15:
        return HEADER + bytes((action, _byte(data), 0xF7))
    if action == 9:
        return HEADER + bytes((action, 0xF7))
    if action not in (2, 4, 10, 11, 13, 14):
        raise ValueError("Invalid session action")
    _byte(category)
    _byte(memory)
    _pair(parameter_set)
    return _codec.make_packet(command=action, category=category, memory=memory, parameter_set=parameter_set)


def _value(data: bytes) -> int:
    return data[0] + (data[1] << 7)


def decode_packet(packet: bytes) -> Packet:
    if len(packet) < 7 or not packet.startswith(HEADER) or packet[-1] != 0xF7:
        raise ValueError("Not a WK-6500 SysEx packet")
    if any(value >= 128 for value in packet[1:-1]):
        raise ValueError("SysEx contains invalid data bytes")
    action = packet[5]
    if action in (0, 1):
        if len(packet) < 25 or (action == 0 and len(packet) != 25):
            raise ValueError("Invalid individual parameter packet")
        address = Address(packet[6], packet[7], _value(packet[8:10]),
                          tuple(_value(packet[i:i + 2]) for i in range(10, 18, 2)),
                          _value(packet[18:20]))
        count = _value(packet[22:24]) + 1
        if action == 1:
            _validate_parameter_data(packet[24:-1], count)
        return Packet(action, address.category, address.memory, address.parameter_set,
                      address, _value(packet[20:22]), count, packet[24:-1])
    if action in (3, 5):
        if len(packet) < 19:
            raise ValueError("Bulk packet too short")
        length = _value(packet[10:12])
        encoded = packet[12:-6]
        image = _unpack_image(encoded)[:length]
        if len(image) != length or _codec.midi_8bit_to_7bit(image) != encoded:
            raise ValueError("Invalid bulk image encoding")
        try:
            expected_crc = _unpack_image(packet[-6:-1])
        except ValueError as error:
            raise ValueError("Invalid bulk CRC") from error
        if (len(expected_crc) < 4 or _codec.midi_8bit_to_7bit(expected_crc[:4]) != packet[-6:-1] or
                int.from_bytes(expected_crc[:4], "little") != binascii.crc32(packet[1:-6])):
            raise ValueError("Invalid bulk CRC")
        return Packet(action, packet[6], packet[7], _value(packet[8:10]), image=image)
    if action in (2, 4, 10, 11, 13, 14) and len(packet) == 11:
        return Packet(action, packet[6], packet[7], _value(packet[8:10]))
    if action in (8, 15) and len(packet) == 8:
        return Packet(action, data=packet[6:7])
    if action == 9 and len(packet) == 7:
        return Packet(action)
    raise ValueError("Unsupported or malformed WK-6500 packet")
