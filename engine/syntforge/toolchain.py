"""Single gateway to the external engineering tools.

Every subprocess the engine starts goes through :func:`run`, which applies a
timeout and a minimal environment, so untrusted design input never reaches a
shell and secrets of the host process are not visible to the tools.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path


class ToolError(RuntimeError):
    def __init__(self, tool: str, message: str, output: str = "") -> None:
        tail = output.strip()[-300:]
        super().__init__(f"{tool}: {message}" + (f" | {tail}" if tail else ""))
        self.tool, self.output = tool, output


@dataclass(frozen=True)
class Result:
    code: int
    out: str


_PASS_ENV = ("PATH", "LANG", "LC_ALL", "TMPDIR", "CCACHE_DIR")


def run(
    cmd: Sequence[str | Path], *, cwd: Path | None = None, timeout: float = 120, env: Mapping[str, str] | None = None,
    check: bool = True,
) -> Result:  # fmt: skip
    base = {k: os.environ[k] for k in _PASS_ENV if k in os.environ}
    base.setdefault("HOME", os.environ.get("SYNTFORGE_TOOL_HOME", "/tmp"))  # noqa: S108
    base |= env or {}
    name = Path(str(cmd[0])).name
    try:
        p = subprocess.run(
            [str(c) for c in cmd], cwd=cwd, env=base, timeout=timeout, check=False,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
        )  # fmt: skip
    except FileNotFoundError as e:
        raise ToolError(name, "is not installed") from e
    except subprocess.TimeoutExpired as e:
        raise ToolError(name, f"did not finish within {timeout:g} s") from e
    if check and p.returncode:
        raise ToolError(name, f"exited with code {p.returncode}", p.stdout[-6000:])
    return Result(p.returncode, p.stdout)


def _words(var: str, default: str) -> tuple[str, ...]:
    return tuple(shlex.split(os.environ.get(var, default)))


@dataclass(frozen=True)
class Toolchain:
    kicad_cli: tuple[str, ...] = field(default_factory=lambda: _words("SYNTFORGE_KICAD_CLI", "kicad-cli"))
    kicad_python: tuple[str, ...] = field(default_factory=lambda: _words("SYNTFORGE_KICAD_PYTHON", "/usr/bin/python3"))
    openscad: tuple[str, ...] = field(default_factory=lambda: _words("SYNTFORGE_OPENSCAD", "openscad"))
    idf_env: str = field(default_factory=lambda: os.environ.get("SYNTFORGE_IDF_ENV", "/opt/esp/env.sh"))

    def versions(self) -> dict[str, str]:
        """What this installation will verify with; recorded in every report for traceability."""
        out: dict[str, str] = {}
        probes = {
            "KiCad": [*self.kicad_cli, "version"], "OpenSCAD": [*self.openscad, "--version"],
            "avr-gcc": ["avr-gcc", "-dumpversion"], "cppcheck": ["cppcheck", "--version"],
        }  # fmt: skip
        for name, cmd in probes.items():
            try:
                out[name] = run(cmd, timeout=30).out.strip().splitlines()[-1].removeprefix("OpenSCAD version ").removeprefix("Cppcheck ")
            except (ToolError, IndexError):
                out[name] = "not available"
        out["ESP-IDF"] = self.idf_version()
        return out

    def idf_version(self) -> str:
        cmake = Path(self.idf_env).parent / "idf" / "tools" / "cmake" / "version.cmake"
        if not cmake.is_file():
            return "not available"
        parts = dict(re.findall(r"IDF_VERSION_(MAJOR|MINOR|PATCH) (\d+)", cmake.read_text()))
        return "ESP-IDF v{MAJOR}.{MINOR}.{PATCH}".format(**parts)


@lru_cache(maxsize=1)
def toolchain() -> Toolchain:
    return Toolchain()


def have(tool: str) -> bool:
    return shutil.which(tool) is not None
