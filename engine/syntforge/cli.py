"""Command line entry point: ``syntforge build spec.json -o out``."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pydantic import ValidationError

from .pipeline import build
from .report import Status
from .spec import DeviceSpec
from .toolchain import toolchain

MARK = {Status.PASS: "ok  ", Status.WARN: "WARN", Status.FAIL: "FAIL", Status.SKIP: "skip"}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="syntforge", description="Turn a functional spec into a verified hardware prototype package.")
    sub = p.add_subparsers(dest="command", required=True)
    b = sub.add_parser("build", help="build and verify a device")
    b.add_argument("spec", type=Path, help="spec file, JSON")
    b.add_argument("-o", "--out", type=Path, required=True)
    b.add_argument("--revision", default="1")
    sub.add_parser("schema", help="print the JSON schema of the spec")
    sub.add_parser("doctor", help="show which engineering tools are installed")
    args = p.parse_args(argv)
    if args.command == "schema":
        print(json.dumps(DeviceSpec.model_json_schema(), indent=2))
        return 0
    if args.command == "doctor":
        versions = toolchain().versions()
        for tool, version in versions.items():
            print(f"{tool:10} {version}")
        return int("not available" in versions.values())
    try:
        spec = DeviceSpec.model_validate_json(args.spec.read_text(encoding="utf-8"))
    except (OSError, ValidationError) as e:
        print(e, file=sys.stderr)
        return 2
    result = build(spec, args.out, revision=args.revision, progress=lambda s, state: print(f"{s}: {state}", file=sys.stderr))
    for c in result.report.checks:
        print(f"{MARK[c.status]} {c.title:50} {c.measured:28} {c.limit}")
        if c.status is not Status.PASS:
            print(f"     {c.detail}")
    counts = {s.value: result.report.count(s) for s in Status}
    print(f"\n{result.verdict.upper()}: {counts}")
    return int(result.verdict is Status.FAIL)


if __name__ == "__main__":
    sys.exit(main())
