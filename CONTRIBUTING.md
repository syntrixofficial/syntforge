# Contributing

Bug reports, measurements from real hardware, new parts and fixes are all welcome.

**The most useful contribution right now is a measured board or a printed case.** Nothing from this tool has been built yet. Open an issue with the
spec, what you built and what you measured, including what went wrong.

## Adding a part

A part is only offered when the tool can check it. One pull request brings all of these:

1. a catalogue entry in `circuit/catalog.py`, with a link to the datasheet page for every figure
2. its circuit in `circuit/synth.py` and any new rule in `circuit/rules.py`
3. a driver in `firmware/templates/common/`, integer arithmetic only
4. a simulated model in `firmware/templates/test/devices.h`, tested with an example from the datasheet
5. a test that injects a fault and shows that a check catches it

## Ground rules

- Deterministic code decides. Claude's output is never trusted without a check, and never changes a verdict.
- A check that cannot run reports "skipped", not "pass".
- The same spec gives the same files.

## Before you open a pull request

```sh
ruff format engine api && ruff check engine api && mypy engine/syntforge --ignore-missing-imports
cd engine && pytest      # needs the toolchain, or run it in the worker image
cd api && pytest         # needs PostgreSQL
cd web && npx ng build
```

Contributions are licensed under the terms in `NOTICE`. No separate agreement is needed.
