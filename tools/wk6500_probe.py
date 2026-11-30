"""Read-only WK-6500 identity and candidate-address probe.

Run `uv run python -m tools.wk6500_probe --help`. No instrument is needed for --list.
"""

import argparse
import json
import queue
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import rtmidi2

from services.wk6500_protocol import Address, Packet, decode_packet, decode_parameter_items, encode_parameter_request


@dataclass(frozen=True)
class Query:
    label: str
    address: Address
    count: int = 1
    index: int = 0
    width: int = 7


def discovery_queries(memory: int, parameter_set: int, part: int) -> list[Query]:
    zero = (0, 0, 0, 0)
    return [
        Query("Model name", Address(0, 0, 0, zero, 0), count=8),
        Query("General register", Address(0, 0, 0, zero, 13), width=8),
        Query("Patch DSP number (candidate)", Address(2, memory, parameter_set, zero, 0x83), width=8),
        Query("Part tone number (candidate)", Address(2, memory, parameter_set, (0, 0, 0, part), 0x6A), width=14),
        Query("Tone attack (candidate)", Address(3, memory, parameter_set, zero, 8)),
        Query("Tone cutoff (candidate)", Address(3, memory, parameter_set, zero, 10)),
        Query("DSP algorithm (candidate)", Address(19, memory, parameter_set, zero, 2), width=14),
        Query("DSP parameter array (candidate)", Address(19, memory, parameter_set, zero, 3), count=8),
    ]


def response_matches(query: Query, packet: Packet) -> bool:
    if (packet.action != 1 or packet.address != query.address or
            packet.index != query.index or packet.count != query.count):
        return False
    try:
        decode_parameter_items(packet.data, query.width, query.count)
    except ValueError:
        return False
    return True


def validate_port_selection(inputs, outputs, input_index: int, output_index: int,
                            expected_input: str | None = None, expected_output: str | None = None):
    if not 0 <= input_index < len(inputs) or not 0 <= output_index < len(outputs):
        raise ValueError("Port index is out of range; use --list to inspect available ports")
    input_name, output_name = inputs[input_index], outputs[output_index]
    if ((expected_input is not None and input_name != expected_input) or
            (expected_output is not None and output_name != expected_output)):
        raise ValueError("Selected MIDI port names changed; operation cancelled")
    return input_name, output_name


def run_probe(input_index: int, output_index: int, queries: list[Query], timeout: float,
              expected_input: str | None = None, expected_output: str | None = None) -> dict:
    midi_in = rtmidi2.MidiIn()
    midi_out = rtmidi2.MidiOut()
    input_name, output_name = validate_port_selection(midi_in.ports, midi_out.ports, input_index, output_index,
                                                      expected_input, expected_output)
    inbox = queue.Queue()
    report = {"timestamp_utc": datetime.now(timezone.utc).isoformat(),
              "input": input_name, "output": output_name,
              "scope": "read-only candidate addresses; no hardware behavior is assumed", "queries": []}
    try:
        midi_in.ignore_types(midi_sysex=False, midi_time=True, midi_sense=True)
        midi_in.callback = lambda message, timestamp: inbox.put((bytes(message), timestamp))
        midi_in.open_port(input_index)
        midi_out.open_port(output_index)
        for query in queries:
            request = encode_parameter_request(query.address, query.index, query.count)
            entry = {"name": query.label, "sent": request.hex(" ").upper(), "received": [], "match": None}
            midi_out.send_message(list(request))
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                try:
                    raw, timestamp = inbox.get(timeout=max(0.001, deadline - time.monotonic()))
                except queue.Empty:
                    break
                entry["received"].append({"hex": raw.hex(" ").upper(), "timestamp": timestamp})
                try:
                    packet = decode_packet(raw)
                except ValueError:
                    continue
                if response_matches(query, packet):
                    values = decode_parameter_items(packet.data, query.width, query.count)
                    entry["match"] = {"data": packet.data.hex(" ").upper(),
                                      "value": values[0] if query.count == 1 else values}
                    if query.label == "Model name":
                        entry["match"]["ascii"] = packet.data.decode("ascii", errors="replace").strip()
                    break
            report["queries"].append(entry)
            # The model ID is shared with other instruments; never assume WK-6500 from the header alone.
            if query.label == "Model name" and (entry["match"] or {}).get("ascii") != "WK-6500":
                report["stopped"] = "Model name was missing or not WK-6500; no further queries sent."
                break
    finally:
        midi_in.callback = None
        midi_in.close_port()
        midi_out.close_port()
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="List available MIDI ports")
    parser.add_argument("--input", type=int, help="MIDI input port index from --list")
    parser.add_argument("--output", type=int, help="MIDI output port index from --list")
    parser.add_argument("--input-name", help="Require the input index to retain this exact name")
    parser.add_argument("--output-name", help="Require the output index to retain this exact name")
    parser.add_argument("--scan", action="store_true", help="Request additional read-only candidate addresses")
    parser.add_argument("--memory", type=int, default=0, choices=range(3))
    parser.add_argument("--set", dest="parameter_set", type=int, default=0)
    parser.add_argument("--part", type=int, default=16, choices=range(32), help="Patch part block 0–31")
    parser.add_argument("--timeout", type=float, default=1.0)
    parser.add_argument("--log", type=Path, help="Save raw request/response report as JSON")
    args = parser.parse_args()
    if args.list:
        print(json.dumps({"inputs": rtmidi2.MidiIn().ports, "outputs": rtmidi2.MidiOut().ports}, indent=2))
        return 0
    if args.input is None or args.output is None:
        parser.error("--input and --output are required unless --list is used")
    if not 0 <= args.parameter_set < 16384 or not 0.1 <= args.timeout <= 10:
        parser.error("--set must be 0–16383 and --timeout must be 0.1–10 seconds")
    queries = discovery_queries(args.memory, args.parameter_set, args.part)
    report = run_probe(args.input, args.output, queries if args.scan else queries[:1], args.timeout,
                       args.input_name, args.output_name)
    result = json.dumps(report, indent=2)
    if args.log:
        args.log.write_text(result + "\n", encoding="utf-8")
    print(result)
    return 1 if report.get("stopped") else 0


if __name__ == "__main__":
    raise SystemExit(main())
