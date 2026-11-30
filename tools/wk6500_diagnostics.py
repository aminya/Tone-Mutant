"""Console entry point for WK-6500 identity, parameter and slot diagnostics."""

import argparse
import sys

from tools import wk6500_backup, wk6500_metadata, wk6500_parameter, wk6500_probe


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tool", choices=("probe", "parameter", "metadata", "backup"),
                        help="Use TOOL --help for that tool's options")
    args = parser.parse_args(sys.argv[1:2])
    remaining = sys.argv[2:]
    tool = {"probe": wk6500_probe, "parameter": wk6500_parameter,
            "metadata": wk6500_metadata, "backup": wk6500_backup}[args.tool]
    old_argv = sys.argv
    try:
        sys.argv = [f"{old_argv[0]} {args.tool}", *remaining]
        return tool.main()
    finally:
        sys.argv = old_argv


if __name__ == "__main__":
    raise SystemExit(main())
