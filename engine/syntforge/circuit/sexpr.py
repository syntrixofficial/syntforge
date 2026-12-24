"""Minimal, dependency-free S-expression reader/writer for KiCad files.

Atoms that were quoted in the source are wrapped in :class:`Q` so that a
read -> write round trip preserves KiCad's quoting rules.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

_TOKEN = re.compile(r'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|([^\s()"]+))')


class Q(str):
    """A string atom that must be written with quotes."""

    __slots__ = ()


def parse(text: str) -> list[Any]:
    stack: list[list[Any]] = [[]]
    pos, end = 0, len(text)
    while pos < end:
        m = _TOKEN.match(text, pos)
        if not m:
            if text[pos:].strip():
                raise ValueError(f"Malformed S-expression near offset {pos}")
            break
        pos = m.end()
        if m.group(1):
            stack.append([])
        elif m.group(2):
            if len(stack) == 1:
                raise ValueError("Unbalanced ')' in S-expression")
            node = stack.pop()
            stack[-1].append(node)
        elif m.group(3) is not None:
            stack[-1].append(Q(m.group(3).replace('\\"', '"').replace("\\\\", "\\")))
        else:
            stack[-1].append(m.group(4))
    if len(stack) != 1:
        raise ValueError("Unbalanced '(' in S-expression")
    if len(stack[0]) != 1:
        raise ValueError("Expected exactly one root expression")
    root: list[Any] = stack[0][0]
    return root


def dumps(node: Any, indent: int = 0) -> str:
    if isinstance(node, Q):
        return '"' + node.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'
    if isinstance(node, bool):
        return "yes" if node else "no"
    if isinstance(node, float):
        return f"{node:.4f}".rstrip("0").rstrip(".") or "0"
    if not isinstance(node, list):
        return str(node)
    if not any(isinstance(c, list) for c in node):
        return "(" + " ".join(dumps(c) for c in node) + ")"
    pad = "\t" * (indent + 1)
    parts: list[str] = []
    for child in node:
        if isinstance(child, list):
            parts.append("\n" + pad + dumps(child, indent + 1))
        else:
            parts.append((" " if parts else "") + dumps(child))
    return "(" + "".join(parts) + "\n" + "\t" * indent + ")"


def find(node: list[Any], tag: str) -> list[Any] | None:
    return next(iter(find_all(node, tag)), None)


def find_all(node: list[Any], tag: str) -> Iterator[list[Any]]:
    for child in node:
        if isinstance(child, list) and child and child[0] == tag:
            yield child
