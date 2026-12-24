# Architecture

## The principle: Claude proposes, deterministic code decides

A language model can write a plausible schematic that is wrong. So the model never writes a netlist, a verdict or a file that ships unchecked.

| Step | Done by | Kept honest by |
|---|---|---|
| Brief to spec | Claude Opus 5.6, structured output | Pydantic validation, then the user confirms assumptions and exclusions |
| Spec to circuit | Vetted sub-circuits, calculated values | Electrical rules, KiCad ERC, netlist read back from the drawing |
| Circuit to board | Placement and `sfroute` | KiCad DRC, schematic parity |
| Board to case | Parametric OpenSCAD | Boolean solids, sweeps, tolerance stacks |
| Circuit to firmware | Fixed sources plus a generated `board.h` | Sanitized host tests, cross-compiler, simulation |
| Custom case feature | Claude writes OpenSCAD geometry | Syntax allowlist, then every case check, up to three repair rounds |
| Design review | Claude Opus 5.6 | Shown as advice; it cannot change a result |

One circuit model (`circuit/ir.py`) feeds the schematic, board, case and firmware pin map, so they cannot disagree.

## Effort routing

`ai/policy.py` sets `output_config.effort` on every call:

| Call | Effort |
|---|---|
| Reading a brief, writing a case feature | `medium` |
| Third attempt, after two failures | `high` |
| Design review, short tolerance chains | `medium` |
| Design review with four or more tolerance chains, a tight chain, or any failed check | `high` |

Thinking is always on for this model and counts towards `max_tokens`, so the ceiling rises with effort and calls are streamed. Every call records
tokens, effort and cost per tenant, and a monthly allowance stops spending.

## Services

```
browser ── api (FastAPI) ── PostgreSQL ── worker × n (KiCad, OpenSCAD, compilers)
                 └────────── package storage (disk or S3) ──────────┘
```

- The queue is a PostgreSQL function using `for update skip locked`. A worker sends a heartbeat; a build that goes silent is retried once.
- A build takes about 40 s for an ATmega328P design and about three minutes for an ESP32-C3 design on two cores.
- Workers are stateless. Scale them on queue length.

## AWS, London region

ECS on Fargate for the API behind an ALB, RDS PostgreSQL, S3 with KMS (`SF_S3_BUCKET`). Run workers on ECS with 2 vCPU and 6 GB. The worker image is
large, so EC2 capacity with a warm image cache starts builds faster than Fargate.

## Choices worth knowing

- **Python instead of .NET for the back end.** KiCad's API, the geometry libraries and the Anthropic SDK are Python. A .NET gateway in front is
  possible later: the HTTP contract is in `/api/openapi.json`.
- **Own router.** Freerouting left nets open on dense boards and differed between runs. `sfroute` routes every example and test design at the first
  board size, and gives the same result every time. KiCad's DRC judges it.
- **OpenSCAD 2021.01** is the version Ubuntu ships. STEP is exported for the board only; the case comes as `.scad` and STL.

## Example designs

`api/app/gallery/` holds finished designs that anyone may open without an account. They are files that ship with the app, separate from every team's
data, and served by `api/app/examples.py`. `order.json` lists them in the order people see them.

To add or refresh one, build it with `python deploy/make_example.py source.json api/app/gallery`, add its name to `order.json`, then take its picture
with `deploy/example_pictures.py`. Rebuild all of them when the spec format or the checks change; a test fails if a spec is no longer valid.
