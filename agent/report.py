"""Prints the table of the agent's measured runs from `results.json`. Makes no model call."""

import json
from pathlib import Path
from typing import Any

RESULTS = Path(__file__).parent / "results.json"

type Run = dict[str, Any]


def recorded() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(RESULTS.read_text())
    return data


def runs() -> list[Run]:
    kept: list[Run] = recorded()["runs"]
    return kept


def failed(run: Run) -> bool:
    """The rule in `requests.toml`: it didn't end waiting for a yes, or its draft didn't import."""
    return run["stop"] != "waiting" or run["imports"] is not True


def wasted(run: Run) -> int:
    return sum(run["wasted"].values())


def _yes(value: bool | None) -> str:
    return "" if value is None else ("yes" if value else "no")


def _keys(run: Run) -> str:
    return f"{run['keys_right']} of {run['questions']}" if run["questions"] else ""


def by_request() -> str:
    """One row for each request, in the order they ran."""
    lines = [
        "| Request | Stopped as | Imports | Passed its first check | Calls to Claude "
        "| Answer keys found right | Cost |",
        "|---|---|---|---|--:|--:|--:|",
    ]
    for run in runs():
        lines.append(
            f"| `{run['request']}` | `{run['stop']}` | {_yes(run['imports'])} "
            f"| {_yes(run['first_check_ready'])} | {run['calls']} | {_keys(run)} "
            f"| ${run['cost']:.2f} |"
        )
    return "\n".join(lines)


def main() -> None:
    kept = runs()
    print(by_request())
    print()
    print(f"{sum(map(failed, kept))} of {len(kept)} runs failed.")
    print(f"They cost ${sum(run['cost'] for run in kept):.2f} in all.")


if __name__ == "__main__":
    main()
