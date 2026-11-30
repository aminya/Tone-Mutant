"""Experimental opaque WK-6500 user-slot backups and backup-first restoration.

Uses the documented 07H handshake; not verified on physical hardware. Never
interprets the image as a TN7/DS7 file.
"""

import argparse
import base64
import hashlib
import json
import os
import queue
import time
from datetime import datetime, timezone
from pathlib import Path

import rtmidi2

from services.wk6500_bulk import download, upload
from tools.wk6500_probe import discovery_queries, run_probe, validate_port_selection

FORMAT = "Tone Mutant WK-6500 opaque backup v1"


def make_backup(category: int, slot: int, image: bytes) -> str:
    if category not in (3, 19) or not 0 <= slot < (10 if category == 3 else 100) or not 1 <= len(image) <= 65536:
        raise ValueError("Invalid WK-6500 backup target or data")
    return json.dumps({"format": FORMAT, "model": "WK-6500", "category": category, "memory": 2,
                       "slot": slot + 1, "captured_utc": datetime.now(timezone.utc).isoformat(),
                       "sha256": hashlib.sha256(image).hexdigest(),
                       "image_base64": base64.b64encode(image).decode("ascii")}, indent=2) + "\n"


def parse_backup(text: str) -> dict:
    try:
        data = json.loads(text)
        if not isinstance(data, dict) or data.get("format") != FORMAT or data.get("model") != "WK-6500" or data.get("memory") != 2:
            raise ValueError("Not a WK-6500 opaque backup")
        category, slot = data["category"], data["slot"]
        if type(category) is not int or type(slot) is not int or category not in (3, 19) or not 1 <= slot <= (10 if category == 3 else 100):
            raise ValueError("Invalid backup category or slot")
        image = base64.b64decode(data["image_base64"], validate=True)
        if not 1 <= len(image) <= 65536 or hashlib.sha256(image).hexdigest() != data["sha256"]:
            raise ValueError("Backup length or SHA-256 is invalid")
        return {"category": category, "slot": slot - 1, "image": image}
    except (KeyError, TypeError) as error:
        raise ValueError("Malformed WK-6500 backup") from error


def _write_new(path: Path, text: str) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(text)
        stream.flush()
        os.fsync(stream.fileno())


def restore_with_backup(source: str, category: int, slot: int, backup_path: Path, read, write) -> None:
    parsed = parse_backup(source)
    if parsed["category"] != category:
        raise ValueError("Backup category does not match destination")
    current = read(category, slot)
    if len(current) != len(parsed["image"]):
        raise ValueError("Source and destination image lengths differ; restore cancelled")
    _write_new(backup_path, make_backup(category, slot, current))
    saved = parse_backup(backup_path.read_text(encoding="utf-8"))
    if saved["image"] != current or saved["category"] != category or saved["slot"] != slot:
        raise ValueError("Destination backup could not be verified")
    write(category, slot, parsed["image"])
    try:
        restored = read(category, slot)
    except Exception as error:
        raise RuntimeError(f"Restore verification could not read the destination; backup retained at {backup_path}") from error
    if restored != parsed["image"]:
        raise ValueError(f"Restore verification failed; destination backup retained at {backup_path}")


class MidiConnection:
    def __init__(self, input_index: int, output_index: int,
                 expected_input: str | None = None, expected_output: str | None = None):
        self.input = rtmidi2.MidiIn()
        self.output = rtmidi2.MidiOut()
        self.inbox = queue.Queue()
        validate_port_selection(self.input.ports, self.output.ports, input_index, output_index,
                                expected_input, expected_output)
        self.input.ignore_types(midi_sysex=False, midi_time=True, midi_sense=True)
        self.input.callback = lambda message, timestamp: self.inbox.put(bytes(message))
        self.input.open_port(input_index)
        try:
            self.output.open_port(output_index)
        except Exception:
            self.input.callback = None
            self.input.close_port()
            raise

    def close(self):
        self.input.callback = None
        self.input.close_port()
        self.output.close_port()

    def send(self, packet):
        self.output.send_message(list(packet))

    def receive(self, timeout):
        try:
            return self.inbox.get(timeout=timeout)
        except queue.Empty as error:
            raise TimeoutError("MIDI response timed out") from error

    def read(self, category, slot):
        return download(self.send, self.receive, category, 2, slot)

    def write(self, category, slot, image):
        upload(self.send, self.receive, category, 2, slot, image)
        # Match the existing transfer service's post-session settle interval.
        time.sleep(0.3)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("backup", "restore"))
    parser.add_argument("--input", required=True, type=int)
    parser.add_argument("--output", required=True, type=int)
    parser.add_argument("--input-name", help="Require the input index to retain this exact name")
    parser.add_argument("--output-name", help="Require the output index to retain this exact name")
    parser.add_argument("--kind", required=True, choices=("tone", "dsp"))
    parser.add_argument("--slot", required=True, type=int, help="1–10 for tones; 1–100 for DSP")
    parser.add_argument("--file", required=True, type=Path, help="Backup output or source JSON file")
    parser.add_argument("--destination-backup", type=Path, help="New backup path, required for restore")
    args = parser.parse_args()
    category = 3 if args.kind == "tone" else 19
    if not 1 <= args.slot <= (10 if category == 3 else 100):
        parser.error("Slot is outside the documented range")
    if args.operation == "restore" and args.destination_backup is None:
        parser.error("--destination-backup is required for restore")
    source = args.file.read_text(encoding="utf-8") if args.operation == "restore" else None
    if source is not None:
        parse_backup(source)
    identity = run_probe(args.input, args.output, discovery_queries(0, 0, 16)[:1], 2.0,
                         args.input_name, args.output_name)
    if identity.get("stopped"):
        raise RuntimeError(identity["stopped"])
    connection = MidiConnection(args.input, args.output, args.input_name, args.output_name)
    try:
        if args.operation == "backup":
            _write_new(args.file, make_backup(category, args.slot - 1, connection.read(category, args.slot - 1)))
        else:
            restore_with_backup(source, category, args.slot - 1, args.destination_backup,
                                connection.read, connection.write)
    finally:
        connection.close()
    print("Completed. Hardware protocol remains experimental; preserve your backups.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
