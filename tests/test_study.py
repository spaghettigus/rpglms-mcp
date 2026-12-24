"""Every number the two pages give about the study comes from the recorded rounds."""

import tomllib
from pathlib import Path

from study.report import (
    Run,
    both_ways,
    by_round,
    checked,
    first_would_import,
    from_the_prompt,
    handed_over_would_import,
    prompt_only,
    rounds,
)

ROOT = Path(__file__).parent.parent
README = " ".join((ROOT / "README.md").read_text().split())
STUDY = " ".join((ROOT / "study" / "README.md").read_text().split())
RUNS = [run for runs in rounds() for run in runs]
PROMPT = prompt_only()
SERVER = rounds()[5] + rounds()[6]


def units(runs: list[Run]) -> list[Run]:
    return [run for run in runs if run["request"].startswith("unit-")]


def flat(table: str) -> str:
    return " ".join(table.split())


def test_the_pages_show_the_recorded_tables() -> None:
    assert flat(both_ways()) in README
    assert flat(by_round()) in STUDY


def test_both_ways_used_the_same_requests_and_models() -> None:
    requests = tomllib.loads((ROOT / "study" / "requests.toml").read_text())
    pairs = sorted((run["request"], run["assistant"]) for run in PROMPT)
    assert pairs == sorted((run["request"], run["assistant"]) for run in SERVER)
    assert {request for request, _ in pairs} == set(requests)
    assert len(set(pairs)) == len(pairs) == 40
    assert not any("check" in request["text"].lower() for request in requests.values())


def test_the_main_result() -> None:
    alone, first, last = (
        sum(map(from_the_prompt, PROMPT)),
        sum(map(first_would_import, SERVER)),
        sum(map(handed_over_would_import, SERVER)),
    )
    assert last == len(SERVER), "the pages say all of them would import"
    assert abs(first - alone) <= 1, "the page says the first drafts came out about the same"
    assert f"already paste, {alone} of {len(PROMPT)} drafts would import." in README
    assert f"With this server, all {last} would." in README
    assert f"can paste, {alone} of {len(PROMPT)} drafts would import." in STUDY
    assert f"With the server, all {last} would." in STUDY
    assert f"{alone} of {len(PROMPT)} with the prompt, {last} of {len(SERVER)} with" in STUDY


def test_how_many_sessions_checked() -> None:
    assert f"ran it in {sum(map(checked, RUNS))} of {len(RUNS)} sessions." in README


def test_what_was_wrong_with_the_drafts_that_failed() -> None:
    failed = [
        r["checks"][0]["errors_about"] for r in RUNS if checked(r) and not r["checks"][0]["ready"]
    ]
    failed += [run["errors_about"] for run in PROMPT if not from_the_prompt(run)]
    verb = failed.count(["verb"])
    assert f"the only problem in {verb} of the {len(failed)} drafts that failed" in README


def test_how_often_the_right_answer_was_the_longest() -> None:
    alone, server = units(PROMPT), units(SERVER)
    long = sum(run["long_answers"] for run in alone)
    assert f"in {long} of the {len(alone)} units written from the prompt" in README
    long = sum(bool(run["given_long_answers"]) for run in server)
    assert f"and {long} of the {len(server)} that came through the server" in README


def test_the_real_import_agreed_with_every_check() -> None:
    checks = [check for run in RUNS for check in run["checks"]]
    assert all(check["imports"] == check["ready"] for check in checks)
    assert f"all {len(checks)} drafts the assistants had checked" in STUDY
    assert f"and the {len(PROMPT)} from the prompt" in STUDY


def test_every_session_since_the_third_round_ended_well() -> None:
    since = [run for runs in rounds()[3:] for run in runs]
    assert all(map(handed_over_would_import, since))
    assert f"All {len(since)} sessions ended in a draft that imports" in STUDY


def test_how_the_units_were_handed_over() -> None:
    fourth = units(rounds()[3])
    chat = sum(run["handed_over"] == "chat" for run in fourth)
    assert f"In round 4, {chat} of the {len(fourth)} units were written straight" in STUDY
    since = units([run for runs in rounds()[4:] for run in runs])
    assert {run["handed_over"] for run in since} == {"file", "code block"}
    assert f"All {len(since)} units came in one or the other" in STUDY


def unchecked(runs: list[Run], assistant: str) -> list[Run]:
    """The sessions that handed over a draft the check never saw."""
    gave = ("changed text", "unchecked text")
    return [run for run in runs if run["assistant"] == assistant and run["gave"] in gave]


def test_how_often_the_last_draft_was_not_checked() -> None:
    claude = [run for run in RUNS if run["assistant"] == "claude"]
    skipped = unchecked(RUNS, "claude")
    fine = sum(map(handed_over_would_import, skipped))
    assert (
        f"hadn't checked in {len(skipped)} of its {len(claude)} sessions, and {fine} of those"
        in STUDY
    )
    assert [len(unchecked(RUNS, who)) for who in ("gemini", "opus", "neon")] == [1, 0, 0]


def test_how_many_of_the_forty_were_not_checked() -> None:
    everyone = ("claude", "gemini", "opus", "neon")
    skipped = [run for who in everyone for run in unchecked(SERVER, who)]
    assert all(map(handed_over_would_import, skipped))
    said = f"In {len(skipped)} of the {len(SERVER)} sessions the assistant handed over a draft it"
    assert f"{said} hadn't checked." in README


def test_the_new_wording_did_not_help() -> None:
    after = [run for run in rounds()[5] if run["assistant"] == "claude"]
    before = [run for runs in rounds()[:5] for run in runs if run["assistant"] == "claude"]
    assert (
        f"skipped the last check in {len(unchecked(before, 'claude'))} of {len(before)} "
        f"sessions before, and in {len(unchecked(after, 'claude'))} of {len(after)} after" in STUDY
    )


def test_the_course_terms_never_clashed() -> None:
    told = [run for run in RUNS if run["gave_course_terms"]]
    assert f"All {len(told)} sessions that had a list" in STUDY
    seen = {about for run in RUNS for check in run["checks"] for about in check["errors_about"]}
    assert seen == {"verb", "answer key", "layout", "too long"}, "none is a repeated term"
