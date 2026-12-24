"""Advice on the questions in a draft that would import, but could be better."""

from collections.abc import Sequence

from rpglms_mcp.rpglms import Question

# Below this many questions, a run of long answers is easily chance.
MIN_QUESTIONS = 5


def longest_answer_note(questions: Sequence[Question]) -> str | None:
    """Warns when students could score well by picking the longest choice.

    With four choices, chance makes the answer the longest about one time in four. This speaks up
    at half. RPGLMS shuffles the choices for each student, which hides where the answer sits but not
    how long it is.
    """
    lines = [q.line for q in questions if _answer_is_longest(q)]
    if len(questions) < MIN_QUESTIONS or len(lines) * 2 < len(questions):
        return None
    where = ", ".join(str(line) for line in lines)
    return (
        f"In {len(lines)} of {len(questions)} multiple-choice questions the right answer is the "
        "longest choice, so a student can guess it without knowing it. "
        f"Even out the lengths in the questions on lines {where}."
    )


def _answer_is_longest(question: Question) -> bool:
    as_long = [c for c in question.choices if len(c) >= len(question.answer)]
    return len(question.choices) > 1 and len(as_long) == 1
