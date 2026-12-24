import pytest

from rpglms_mcp.notes import longest_answer_note
from rpglms_mcp.rpglms import Question


def questions(longest: int, others: int) -> list[Question]:
    choices = ["short", "a longer choice", "medium one"]
    answers = ["a longer choice"] * longest + ["short"] * others
    return [Question(line=n, choices=choices, answer=a) for n, a in enumerate(answers, 1)]


@pytest.mark.parametrize(
    ("longest", "others", "speaks"),
    [(3, 3, True), (3, 2, True), (2, 3, False), (3, 4, False), (4, 0, False), (0, 0, False)],
)
def test_it_speaks_up_at_half_of_five_or_more(longest: int, others: int, speaks: bool) -> None:
    assert (longest_answer_note(questions(longest, others)) is not None) is speaks


def test_it_names_the_questions_to_fix() -> None:
    note = longest_answer_note(questions(3, 2))
    assert note is not None
    assert "In 3 of 5 multiple-choice questions" in note
    assert "lines 1, 2, 3." in note


@pytest.mark.parametrize(
    "choices",
    [["same", "size"], ["same", "size", "no"], ["same"], ["same", "same"], ["same", "same", "a"]],
)
def test_a_tie_gives_nothing_away(choices: list[str]) -> None:
    tied = [Question(line=n, choices=choices, answer="same") for n in range(6)]
    assert longest_answer_note(tied) is None
