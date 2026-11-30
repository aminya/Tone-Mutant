"""Handshake transfer of opaque WK-6500 user tone/DSP images.

The caller is responsible for model identification, ports, and durable backups.
No assumptions about the contents of the returned bytes are made.
"""

import time
from collections.abc import Callable

from services.wk6500_protocol import HEADER, decode_packet, encode_bulk_data, encode_session

MAX_IMAGE_BYTES = 65536
MAX_RETRIES = 3


def _validate(category: int, memory: int, parameter_set: int) -> None:
    if memory != 2 or (category == 3 and not 0 <= parameter_set < 10) or (
        category == 19 and not 0 <= parameter_set < 100
    ) or category not in (3, 19):
        raise ValueError("Only documented WK-6500 user tone and DSP slots are supported")


def _next(send, receive, expected, category, memory, parameter_set, previous, timeout):
    retries = 0
    deadline = time.monotonic() + timeout
    while True:
        try:
            if time.monotonic() >= deadline:
                raise TimeoutError("WK-6500 response deadline reached")
            raw = receive(max(0.001, deadline - time.monotonic()))
        except TimeoutError:
            retries += 1
            if retries > MAX_RETRIES:
                raise TimeoutError("WK-6500 handshake timed out")
            send(encode_session(15, data=0))
            deadline = time.monotonic() + timeout
            continue
        try:
            if not bytes(raw).startswith(HEADER):
                continue
            packet = decode_packet(bytes(raw))
        except ValueError as error:
            retries += 1
            if retries > MAX_RETRIES:
                raise ValueError("Too many malformed or corrupt packets") from error
            send(encode_session(15, data=2 if "CRC" in str(error) else 1))
            continue
        if packet.action == 9:  # EXI resets the timeout.
            deadline = time.monotonic() + timeout
            continue
        if packet.action == 11:
            raise RuntimeError("WK-6500 rejected the transfer")
        if packet.action == 15:
            retries += 1
            if retries > MAX_RETRIES or previous is None:
                raise RuntimeError("WK-6500 reported a transfer error")
            send(previous)
            deadline = time.monotonic() + timeout
            continue
        if packet.action not in expected:
            if time.monotonic() >= deadline:
                raise TimeoutError("WK-6500 did not send the expected packet")
            continue
        if packet.action != 10 or previous is None or previous[5] != 8:
            if (packet.category, packet.memory, packet.parameter_set) != (category, memory, parameter_set):
                continue
        return packet


def download(send: Callable[[bytes], None], receive: Callable[[float], bytes],
             category: int, memory: int, parameter_set: int, timeout: float = 2.0) -> bytes:
    _validate(category, memory, parameter_set)
    start = encode_session(8, data=2)
    send(start)
    try:
        _next(send, receive, {10}, category, memory, parameter_set, start, timeout)
        request = encode_session(4, category, memory, parameter_set)
        send(request)
        image = bytearray()
        previous = request
        while True:
            packet = _next(send, receive, {5, 13}, category, memory, parameter_set, previous, timeout)
            if packet.action == 13:
                if not image:
                    raise ValueError("Instrument returned an empty image")
                send(encode_session(14, category, memory, parameter_set))
                return bytes(image)
            image.extend(packet.image)
            if len(image) > MAX_IMAGE_BYTES:
                raise ValueError("Instrument image exceeds the safety limit")
            previous = encode_session(10, category, memory, parameter_set)
            send(previous)
    except Exception:
        send(encode_session(11, category, memory, parameter_set))
        raise


def upload(send: Callable[[bytes], None], receive: Callable[[float], bytes], category: int,
           memory: int, parameter_set: int, image: bytes, timeout: float = 2.0) -> None:
    _validate(category, memory, parameter_set)
    if not 1 <= len(image) <= MAX_IMAGE_BYTES:
        raise ValueError("Invalid image length")
    start = encode_session(8, data=3)
    send(start)
    try:
        _next(send, receive, {10}, category, memory, parameter_set, start, timeout)
        for offset in range(0, len(image), 128):
            packet = encode_bulk_data(category, memory, parameter_set, image[offset:offset + 128])
            send(packet)
            _next(send, receive, {10}, category, memory, parameter_set, packet, timeout)
        send(encode_session(13, category, memory, parameter_set))
        send(encode_session(14, category, memory, parameter_set))
    except Exception:
        send(encode_session(11, category, memory, parameter_set))
        raise
