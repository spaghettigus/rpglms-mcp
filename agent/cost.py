"""Prices, and the cap on what one run may spend.

The cap is checked before each call, against the most that call could cost. So a run can stop
early with money left, and it can't go over.
"""

import json
import math
from dataclasses import dataclass

from ed_eval.harness import Json, JsonObject

PRICES_FROM = "https://platform.claude.com/docs/en/about-claude/pricing"
PRICES_READ_ON = "2026-12-24"


@dataclass(frozen=True)
class Price:
    """Dollars for a million tokens."""

    input: float
    cache_write: float  # The five-minute cache, which is the only one this agent asks for.
    cache_read: float
    output: float

    @property
    def dearest_input(self) -> float:
        return max(self.input, self.cache_write, self.cache_read)


# A model that isn't here can't run, because nothing could cap what it spends.
PRICES = {
    "claude-opus-5-6": Price(input=4.00, cache_write=5.00, cache_read=0.20, output=20.00),
    "claude-opus-5-5": Price(input=4.00, cache_write=5.00, cache_read=0.20, output=20.00),
    "claude-sonnet-5-6": Price(input=2.00, cache_write=2.50, cache_read=0.10, output=10.00),
}

# The most output one call is given. Most units and their thinking fit. One of the ten measured
# runs didn't, and stopped as `cut_off`.
MOST_OUTPUT_TOKENS = 16_000

# Below this the model can't finish a thought, so the run stops instead of paying for half of one.
LEAST_USEFUL_TOKENS = 1_024

# What the API adds that the request doesn't show. It's 285 tokens for tools on these models.
UNSEEN_TOKENS = 1_000


class UnknownModel(Exception):
    def __init__(self, model: str) -> None:
        super().__init__(
            f"There are no prices here for {model}, so nothing could cap what it spends. "
            f"The models with prices: {', '.join(PRICES)}."
        )


def most_input_tokens(request: JsonObject) -> int:
    """No request can have more input tokens than this.

    A token is never less than one byte of text, so the bytes of everything the model reads are a
    ceiling. It's about three times the real count, which makes a run stop a little sooner than it
    has to. After each call the loop checks what the API counted against it.
    """
    reads = {part: request.get(part) for part in ("system", "tools", "messages")}
    return len(json.dumps(reads, ensure_ascii=False).encode()) + UNSEEN_TOKENS


class Budget:
    """What one run has spent, and what its next call may."""

    def __init__(self, model: str, cap: float) -> None:
        if model not in PRICES:
            raise UnknownModel(model)
        if not (math.isfinite(cap) and cap >= 0):
            raise ValueError(f"The cap has to be an amount of dollars, and {cap} isn't one.")
        self.price = PRICES[model]
        self.cap = cap
        self.spent = 0.0

    def room_for(self, request: JsonObject) -> int:
        """The most output tokens the next call can have without the run passing its cap.

        It assumes every input token is billed at the dearest input price.
        """
        input_at_most = most_input_tokens(request) * self.price.dearest_input / 1e6
        left = self.cap - self.spent - input_at_most
        return min(MOST_OUTPUT_TOKENS, int(left * 1e6 / self.price.output))

    def charge(self, usage: JsonObject) -> float:
        """Adds what a call cost, from the usage the API reported."""
        cost = (
            _count(usage, "input_tokens") * self.price.input
            + _count(usage, "cache_creation_input_tokens") * self.price.cache_write
            + _count(usage, "cache_read_input_tokens") * self.price.cache_read
            + _count(usage, "output_tokens") * self.price.output
        ) / 1e6
        self.spent += cost
        return cost

    def charge_the_most(self, request: JsonObject) -> float:
        """For a call that died before it said what it used. It may have cost nothing."""
        cost = (
            most_input_tokens(request) * self.price.dearest_input
            + _count(request, "max_tokens") * self.price.output
        ) / 1e6
        self.spent += cost
        return cost


def input_tokens(usage: JsonObject) -> int:
    """Every input token a call was billed for, cached or not."""
    return sum(
        _count(usage, kind)
        for kind in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
    )


def _count(usage: JsonObject, kind: str) -> int:
    value: Json = usage.get(kind)
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"usage.{kind} isn't a count")
    return value
