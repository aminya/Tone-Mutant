"""Experimental WK-6500 IPR/IPS utility for explicitly supplied addresses.

Writes to stored tone and DSP memory are intentionally prohibited; use the
backup-first bulk restore utility for user slots. An IPS changes instrument
state and addresses must be established through read-only discovery first.
"""

import argparse
import json
import time

from services.wk6500_protocol import Address, decode_packet, encode_parameter_request, encode_parameter_send
from tools.wk6500_backup import MidiConnection
from tools.wk6500_probe import discovery_queries, run_probe


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=int)
    parser.add_argument("--output", required=True, type=int)
    parser.add_argument("--input-name", help="Require the input index to retain this exact name")
    parser.add_argument("--output-name", help="Require the output index to retain this exact name")
    parser.add_argument("--category", required=True, type=lambda x: int(x, 0))
    parser.add_argument("--memory", required=True, type=int)
    parser.add_argument("--set", dest="parameter_set", type=int, default=0)
    parser.add_argument("--parameter", required=True, type=lambda x: int(x, 0))
    parser.add_argument("--block", nargs=4, type=int, default=[0, 0, 0, 0])
    parser.add_argument("--index", type=int, default=0)
    parser.add_argument("--count", type=int, default=1)
    parser.add_argument("--write-hex", help="Explicitly send IPS data bytes as space-separated hex")
    parser.add_argument("--timeout", type=float, default=1.0)
    args = parser.parse_args()
    if not 0.1 <= args.timeout <= 10:
        parser.error("Timeout must be 0.1–10 seconds")
    address = Address(args.category, args.memory, args.parameter_set, tuple(args.block), args.parameter)
    if args.write_hex is not None:
        if args.memory != 0 or args.category not in (2, 3, 19):
            parser.error("Experimental IPS is restricted to patch, tone or DSP user area 0")
        try:
            request = encode_parameter_send(address, bytes.fromhex(args.write_hex), args.index, args.count)
        except ValueError as error:
            parser.error(str(error))
    else:
        try:
            request = encode_parameter_request(address, args.index, args.count)
        except ValueError as error:
            parser.error(str(error))
    identity = run_probe(args.input, args.output, discovery_queries(0, 0, 16)[:1], args.timeout,
                         args.input_name, args.output_name)
    if identity.get("stopped"):
        raise RuntimeError(identity["stopped"])
    connection = MidiConnection(args.input, args.output, args.input_name, args.output_name)
    result = {"sent": request.hex(" ").upper(), "received": [],
              "scope": "experimental parameter address; hardware behavior unverified"}
    try:
        connection.send(request)
        if args.write_hex is None:
            deadline = time.monotonic() + args.timeout
            while time.monotonic() < deadline:
                try:
                    raw = connection.receive(max(0.001, deadline - time.monotonic()))
                except TimeoutError:
                    break
                result["received"].append(raw.hex(" ").upper())
                try:
                    response = decode_packet(raw)
                except ValueError:
                    continue
                if response.action == 1 and response.address == address and response.index == args.index:
                    result["value"] = response.data.hex(" ").upper()
                    break
    finally:
        connection.close()
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
