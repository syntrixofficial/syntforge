# SyntForge

Free and open source. Turns a written device brief into a checked hardware prototype package:

- a native KiCad 9 schematic and a placed, routed two-layer board with fabrication files
- a two-part 3D-printable case, as parametric OpenSCAD and STL, built around that exact board
- C++ firmware for the ESP32-C3 or ATmega328P, compiled and started in simulation
- a report that lists every check with its measured value, its limit and the tool that produced the verdict

> **Status: early.** The checks are thorough, but no board, case or firmware from this tool has been built and measured yet.
> Have an engineer review a design before you make it, and bench-test the first unit.

## Run it

```sh
cp .env.example .env      # set the two database passwords
docker compose up --build # first build downloads several GB of engineering tools
```

Open http://localhost:8000 and create an account. Without `ANTHROPIC_API_KEY`, briefs are read by a simple keyword reader and design
reviews and custom case features are off. Everything else works the same.

Only the engine, inside the worker image:

```sh
python -m syntforge.cli doctor
python -m syntforge.cli build engine/examples/greenhouse-node.json -o out
```

## Layout

| Path | Contents |
|---|---|
| `engine/` | Spec model, circuit synthesis, rules, placement, router, case generator, firmware templates, Claude client, CLI |
| `engine/native/` | `sfroute`, the PCB router, C++ |
| `api/` | FastAPI service, PostgreSQL schema with row-level security, build worker |
| `web/` | Angular 22 app |
| `deploy/demo/` | Builds the static demo page from finished builds |
| `docs/` | [Architecture](docs/ARCHITECTURE.md), [validation](docs/VALIDATION.md), [security](docs/SECURITY.md), [running costs](docs/COSTS.md), [running on Vercel](docs/VERCEL.md) |

## Develop

```sh
pip install -e engine -e api ruff mypy pytest
cd engine && pytest            # needs the toolchain; `pytest tests/test_ai.py` does not
cd api && pytest               # needs PostgreSQL, see SF_TEST_OWNER_URL in tests/conftest.py
cd web && npm ci && npx ng serve   # proxies /api to localhost:8000
```

## What it can build today

ESP32-C3 or ATmega328P. USB-C, Li-Po with USB-C charging, or 9 to 16 V DC. Up to five I2C sensors (SHT40, BME280, TMP102, LIS3DH, TSL2591),
two analog inputs up to 30 V, two switched DC loads up to 24 V and 2 A, a status light and a button.

A request outside that list is reported as unsupported, not approximated. To add a part, add its catalogue entry, driver, simulated model and
rules together. `docs/VALIDATION.md` explains why.

## Licence

Apache License 2.0. The firmware sources and case file that end up in your designs are under MIT-0, so **what you generate is yours**, to sell if you
like, with no conditions from us. Two files that depend on KiCad and simavr are GPL-3.0-or-later. `NOTICE` has the details.

See [CONTRIBUTING.md](CONTRIBUTING.md) to help.
