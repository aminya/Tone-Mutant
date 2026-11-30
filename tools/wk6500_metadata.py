"""Query 07H section 24.3 metadata after setting its three selector registers.

The selector registers are written temporarily; no tone/DSP image is written.
This is experimental and has not been tested on physical hardware.
"""

import argparse
import json
import time

from services.wk6500_protocol import Address, decode_packet, decode_parameter_items, encode_parameter_request, encode_parameter_send
from tools.wk6500_backup import MidiConnection
from tools.wk6500_probe import discovery_queries, run_probe


# 07H section 24.3: parameter name, item width in bits, array length.
METADATA_FIELDS = {
    0x1C: ("Parameter-set data type", 8, 1),
    0x1D: ("Current parameter-set exists", 1, 1),
    0x1E: ("Current parameter-set protected", 1, 1),
    0x1F: ("Current parameter-set size", 32, 1),
    0x20: ("Current sub-parameter-set total size", 32, 1),
    0x21: ("Current parameter-set name", 8, 16),
    0x22: ("Maximum parameter-set size", 32, 1),
    0x23: ("Maximum parameter-set number", 14, 1),
    0x24: ("Area size", 32, 1),
    0x25: ("Available size", 32, 1),
    0x26: ("Free size", 32, 1),
}


def decode_metadata(parameter: int, data: bytes) -> int | str:
    if parameter not in METADATA_FIELDS:
        raise ValueError("Unsupported metadata parameter")
    _, width, count = METADATA_FIELDS[parameter]
    values = decode_parameter_items(data, width, count)
    if count > 1:
        return bytes(values).decode("ascii", errors="replace").rstrip(" \x00")
    return values[0]


def metadata_sequence(category: int, memory: int, number: int) -> list[bytes]:
    if category not in (3, 19) or memory != 2 or not 0 <= number < (10 if category == 3 else 100):
        raise ValueError("Use a documented user tone or DSP slot")
    def address(parameter):
        return Address(0, 0, 0, (0, 0, 0, 0), parameter)
    commands = [encode_parameter_send(address(0x19), bytes([category])),
                encode_parameter_send(address(0x1A), bytes([memory])),
                encode_parameter_send(address(0x1B), bytes([number & 127, number >> 7]))]
    commands.extend(encode_parameter_request(address(parameter), count=field[2])
                    for parameter, field in METADATA_FIELDS.items())
    return commands


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=int, required=True)
    parser.add_argument("--output", type=int, required=True)
    parser.add_argument("--input-name", help="Require the input index to retain this exact name")
    parser.add_argument("--output-name", help="Require the output index to retain this exact name")
    parser.add_argument("--kind", choices=("tone", "dsp"), required=True)
    parser.add_argument("--slot", type=int, required=True, help="User slot number, starting at 1")
    parser.add_argument("--timeout", type=float, default=1.0)
    args = parser.parse_args()
    category = 3 if args.kind == "tone" else 19
    if not 1 <= args.slot <= (10 if category == 3 else 100) or not 0.1 <= args.timeout <= 10:
        parser.error("Invalid slot or timeout")
    identity = run_probe(args.input, args.output, discovery_queries(0, 0, 16)[:1], args.timeout,
                         args.input_name, args.output_name)
    if identity.get("stopped"):
        raise RuntimeError(identity["stopped"])
    connection = MidiConnection(args.input, args.output, args.input_name, args.output_name)
    events = []
    try:
        commands = metadata_sequence(category, 2, args.slot - 1)
        for index, command in enumerate(commands):
            connection.send(command)
            entry = {"sent": command.hex(" ").upper(), "received": []}
            events.append(entry)
            if index < 3:
                time.sleep(0.03)
                continue
            query = decode_packet(command)
            entry["name"] = METADATA_FIELDS[query.address.parameter][0]
            deadline = time.monotonic() + args.timeout
            while time.monotonic() < deadline:
                try:
                    packet = connection.receive(max(0.001, deadline - time.monotonic()))
                except TimeoutError:
                    break
                entry["received"].append(packet.hex(" ").upper())
                try:
                    response = decode_packet(packet)
                except ValueError:
                    continue
                if (response.action == 1 and response.address == query.address and
                        response.index == query.index and response.count == query.count):
                    entry["value_hex"] = response.data.hex(" ").upper()
                    try:
                        entry["value"] = decode_metadata(query.address.parameter, response.data)
                    except ValueError as error:
                        entry["decode_error"] = str(error)
                    break
    finally:
        connection.close()
    print(json.dumps({"model": "WK-6500", "slot": args.slot, "kind": args.kind,
                      "scope": "selector-register writes and metadata reads", "events": events}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
