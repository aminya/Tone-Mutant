"""Query 07H section 24.3 metadata after setting its three selector registers.

The selector registers are written temporarily; no tone/DSP image is written.
This is experimental and has not been tested on physical hardware.
"""

import argparse
import json
import time

from services.wk6500_protocol import Address, decode_packet, encode_parameter_request, encode_parameter_send
from tools.wk6500_backup import MidiConnection
from tools.wk6500_probe import discovery_queries, run_probe


def metadata_sequence(category: int, memory: int, number: int) -> list[bytes]:
    if category not in (3, 19) or memory != 2 or not 0 <= number < (10 if category == 3 else 100):
        raise ValueError("Use a documented user tone or DSP slot")
    def address(parameter):
        return Address(0, 0, 0, (0, 0, 0, 0), parameter)
    commands = [encode_parameter_send(address(0x19), bytes([category])),
                encode_parameter_send(address(0x1A), bytes([memory])),
                encode_parameter_send(address(0x1B), bytes([number & 127, number >> 7]))]
    commands.extend(encode_parameter_request(address(parameter), count=16 if parameter == 0x21 else 1)
                    for parameter in range(0x1C, 0x27))
    return commands


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=int, required=True)
    parser.add_argument("--output", type=int, required=True)
    parser.add_argument("--kind", choices=("tone", "dsp"), required=True)
    parser.add_argument("--slot", type=int, required=True, help="User slot number, starting at 1")
    parser.add_argument("--timeout", type=float, default=1.0)
    args = parser.parse_args()
    category = 3 if args.kind == "tone" else 19
    if not 1 <= args.slot <= (10 if category == 3 else 100) or not 0.1 <= args.timeout <= 10:
        parser.error("Invalid slot or timeout")
    identity = run_probe(args.input, args.output, discovery_queries(0, 0, 16)[:1], args.timeout)
    if identity.get("stopped"):
        raise RuntimeError(identity["stopped"])
    connection = MidiConnection(args.input, args.output)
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
                if response.action == 1 and response.address == query.address and response.index == query.index:
                    entry["value_hex"] = response.data.hex(" ").upper()
                    break
    finally:
        connection.close()
    print(json.dumps({"model": "WK-6500", "slot": args.slot, "kind": args.kind,
                      "scope": "selector-register writes and metadata reads", "events": events}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
