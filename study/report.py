"""Prints the study's tables from `results.json`. Makes no model call."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

RESULTS = Path(__file__).parent / "results.json"

type Run = dict[str, Any]


def recorded() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(RESULTS.read_text())
    return data


def rounds() -> list[list[Run]]:
    """Every round, oldest first. The server changed between them."""
    return [part["runs"] for part in recorded()["rounds"]]


def checked(run: Run) -> bool:
    return bool(run["checks"])


def first_would_import(run: Run) -> bool:
    """A draft that was never checked is the first one and the one handed over."""
    return run["checks"][0]["ready"] is True if checked(run) else handed_over_would_import(run)


def handed_over_would_import(run: Run) -> bool:
    return run["given_draft_imports"] is True


def count(runs: list[Run], assistant: str, test: Callable[[Run], bool]) -> int:
    return sum(test(run) for run in runs if run["assistant"] == assistant)


def names() -> dict[str, str]:
    """The assistants, without the setting each ran at."""
    return {key: model.split(",")[0] for key, model in recorded()["models"].items()}


def prompt_only() -> list[Run]:
    """The same requests with the pasted prompt and no server."""
    runs: list[Run] = recorded()["prompt_only"]["runs"]
    return runs


def from_the_prompt(run: Run) -> bool:
    return run["draft_imports"] is True


def both_ways() -> str:
    """The prompt alone against the last version of the server, ten requests to each model."""
    server = [run for runs in rounds()[5:] for run in runs]
    rows: list[tuple[str, list[Run], Callable[[Run], bool]]] = [
        ("Only the prompt", prompt_only(), from_the_prompt),
        ("With the server, first draft", server, first_would_import),
        ("With the server, draft handed over", server, handed_over_would_import),
    ]
    lines = [f"| Drafts that would import | {' | '.join(names().values())} | All |"]
    lines.append("|---|--:|--:|--:|--:|--:|")
    for title, runs, test in rows:
        cells = [count(runs, a, test) for a in names()]
        lines.append(f"| {title} | {' | '.join(map(str, cells))} | {sum(cells)} of {len(runs)} |")
    return "\n".join(lines)


def by_round() -> str:
    """Out of ten sessions each: first drafts that would import, then drafts handed over."""
    lines = [f"| Round | {' | '.join(names().values())} |", "|---|--:|--:|--:|--:|"]
    for number, runs in enumerate(rounds(), 1):
        ran = {run["assistant"] for run in runs}
        cells = [
            f"{count(runs, a, first_would_import)} → {count(runs, a, handed_over_would_import)}"
            if a in ran
            else ""
            for a in names()
        ]
        lines.append(f"| {number} | {' | '.join(cells)} |")
    return "\n".join(lines)


if __name__ == "__main__":
    print(both_ways(), by_round(), sep="\n\n")
