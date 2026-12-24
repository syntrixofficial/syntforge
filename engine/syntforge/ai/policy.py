"""Effort routing and cost accounting for Claude calls.

Claude Opus 5.6 supports five effort levels and defaults to medium. SyntForge states the level on
every request and spends more only where it changes the outcome: reviewing tolerance chains that
span several printed parts, and repairing something that has already failed once.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from ..report import Report, Status

MODEL = "claude-opus-5-6"


class Effort(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    XHIGH = "xhigh"
    MAX = "max"


class Task(StrEnum):
    EXTRACT_SPEC = "extract_spec"
    REVIEW = "review"
    CUSTOM_FEATURE = "custom_feature"


@dataclass(frozen=True)
class Decision:
    effort: Effort
    reason: str
    max_tokens: int


# Thinking counts towards max_tokens, so higher effort gets a larger ceiling.
CEILING = {Effort.LOW: 8_000, Effort.MEDIUM: 16_000, Effort.HIGH: 32_000, Effort.XHIGH: 64_000, Effort.MAX: 64_000}


def choose_effort(task: Task, *, attempt: int = 1, report: Report | None = None) -> Decision:
    def decide(effort: Effort, reason: str) -> Decision:
        return Decision(effort, reason, CEILING[effort])

    if task is Task.REVIEW and report is not None:
        chains = [c for c in report.checks if c.id.startswith("stack-")]
        tight = [c for c in chains if c.status is not Status.PASS]
        if report.count(Status.FAIL):
            return decide(Effort.HIGH, "a check failed, so the cause has to be found")
        if tight or len(chains) >= 4:
            return decide(Effort.HIGH, f"{len(chains)} multi-part tolerance chains to reason about")
        return decide(Effort.MEDIUM, "standard enclosure with short tolerance chains")
    if attempt >= 3:
        return decide(Effort.HIGH, "two attempts at medium effort did not pass validation")
    return decide(Effort.MEDIUM, "standard generation")


@dataclass(frozen=True)
class Price:
    """US dollars per million tokens."""

    input: float
    output: float
    cache_read: float
    cache_write: float


# List prices for Claude Opus 5.6, checked 24 December 2026. Update here when they change.
PRICES = {MODEL: Price(4.0, 20.0, 0.20, 5.0)}


@dataclass(frozen=True)
class Usage:
    model: str
    task: Task
    effort: Effort
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    @property
    def cost_usd(self) -> float:
        p = PRICES[self.model]
        total = (self.input_tokens * p.input + self.output_tokens * p.output
                 + self.cache_read_tokens * p.cache_read + self.cache_write_tokens * p.cache_write)  # fmt: skip
        return total / 1_000_000
