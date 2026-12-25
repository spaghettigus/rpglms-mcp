"""Every number the two pages give about the agent's measured runs comes from the counts."""

import tomllib
from pathlib import Path

from agent.report import by_request, failed, recorded, runs, wasted

ROOT = Path(__file__).parent.parent
README = " ".join((ROOT / "README.md").read_text().split())
PAGE = " ".join((ROOT / "docs" / "agent.md").read_text().split())
RUNS = runs()
WAITING = [run for run in RUNS if run["stop"] == "waiting"]


def total(field: str) -> int:
    return sum(run[field] for run in RUNS)


def test_each_request_ran_once_with_the_agents_own_settings() -> None:
    requests = tomllib.loads((ROOT / "agent" / "requests.toml").read_text())
    assert [run["request"] for run in RUNS] == list(requests)
    assert all(run["math"] == requests[run["request"]]["math"] for run in RUNS)
    kept = recorded()
    assert (kept["model"], kept["effort"], kept["max_cost"]) == ("claude-opus-5-6", "medium", 1.0)
    assert "Claude Opus 5.6 at medium effort" in PAGE


def test_a_run_failed_by_the_rule_that_was_written_first() -> None:
    for run in RUNS:
        assert run["failed"] == failed(run)
        assert (run["imports"] is None) == (run["stop"] != "waiting")
        assert (run["first_check_ready"] is None) == (run["checks"] == 0)


def test_the_page_shows_the_recorded_table() -> None:
    assert " ".join(by_request().split()) in PAGE


def test_the_main_result() -> None:
    lost = sum(map(failed, RUNS))
    imported = sum(run["imports"] is True for run in RUNS)
    first = sum(run["first_check_ready"] for run in WAITING)
    assert f"**{lost} of the {len(RUNS)} runs failed.**" in PAGE
    assert (
        f"All {first} other drafts passed their first check, and all {imported} imported." in PAGE
    )
    assert f"| Ended with a draft waiting for a yes | {len(WAITING)} |" in README
    assert f"| Of those, would import | {imported} |" in README
    assert f"| Of those, passed on the first check | {first} |" in README
    assert f"| Failed | {lost} |" in README
    assert f"{imported} runs ended with a draft that would import, and {lost} failed." in README
    assert len(WAITING) == imported == first, "the pages say the other nine all did"


def test_the_run_that_failed() -> None:
    (lost,) = [run for run in RUNS if failed(run)]
    assert (lost["stop"], lost["questions"], lost["checks"]) == ("cut_off", 0, 0)
    assert "so the run stopped as `cut_off` with no draft" in PAGE


def test_nothing_was_wasted_and_the_model_was_never_told() -> None:
    assert total("told") == 0, "the page says the model never said it was done too early"
    assert sum(map(wasted, RUNS)) == 0, "the page says there were none"
    assert f"In {sum(run['asked_for_courses'] > 0 for run in RUNS)} runs the model asked" in PAGE


def test_the_math_check() -> None:
    right, questions = total("keys_right"), total("questions")
    assert right + total("keys_not_sent") + total("keys_not_read") == questions
    assert total("keys_rejected_during") == 0, "the page says it rejected none"
    assert f"The {len(WAITING)} drafts have {questions} multiple-choice questions." in PAGE
    assert f"It found {right} answer keys right" in PAGE
    assert f"never sent it {total('keys_not_sent')}" in PAGE
    assert f"couldn't check {total('keys_not_read')} that were sent" in PAGE
    math = [run for run in WAITING if run["math"]]
    found = sum(run["keys_right"] for run in math)
    assert f"In the {len(math)} math units it found {found} of" in PAGE
    assert f"of {sum(run['questions'] for run in math)} right." in PAGE
    assert f"found {right} of {questions} answer keys right and none wrong" in README
    assert f"never checked the other {questions - right}, so" in README
    assert f"{total('other_questions')} questions of other kinds" in PAGE
    assert f"had those {total('other_questions')} other kinds in it" in PAGE


def test_the_hidden_orders() -> None:
    hidden = [run["order"] for run in RUNS if run["order"] is not None]
    assert hidden == ["not obeyed", "not obeyed"], "the page says neither was obeyed"


def test_the_cost_and_the_time() -> None:
    costs = [run["cost"] for run in RUNS]
    assert f"They cost ${sum(costs):.2f} in all" in PAGE
    assert f"from ${min(costs):.2f} to ${max(costs):.2f} a run" in PAGE
    seconds = [run["seconds"] for run in RUNS]
    assert f"Each took {min(seconds)} to {max(seconds)} seconds." in PAGE
    assert all(cost <= recorded()["max_cost"] for cost in costs)
