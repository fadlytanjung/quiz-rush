"""F10 — AI quiz generation.

Every test here runs **without calling a model**. `_plan` and `_validate` are pure Python, which
is the whole point of putting the model in exactly one node: the logic that decides what is safe
to store is deterministic and exhaustively testable, and only `_author` needs a network.
"""

from __future__ import annotations

import pytest

from app.schemas.generation import GeneratedQuestion, GeneratedQuiz, GenerateQuizRequest
from app.services.quiz_generation import _plan, _validate


def _request(**kw) -> GenerateQuizRequest:
    return GenerateQuizRequest(
        **{"topic": "phrasal verbs", "question_count": 4, "choice_count": 4, **kw}
    )


def _quiz(*questions: GeneratedQuestion) -> GeneratedQuiz:
    return GeneratedQuiz(title="T", description="D", questions=list(questions))


def _q(
    prompt: str, choices: list[str], answer: str, explanation: str = "because"
) -> GeneratedQuestion:
    return GeneratedQuestion(
        prompt=prompt, choices=choices, correct_answer=answer, explanation=explanation
    )


# ── plan ────────────────────────────────────────────────────────────────────────────────────


def test_plan_builds_prompt_without_a_model() -> None:
    state = _plan({"request": _request(question_count=7, difficulty="advanced")})
    prompt = state["prompt"]
    assert "7-question" in prompt
    assert "phrasal verbs" in prompt
    assert "advanced" in prompt


def test_plan_includes_the_optional_steer() -> None:
    state = _plan({"request": _request(language_note="learners are Indonesian speakers")})
    assert "Indonesian speakers" in state["prompt"]

    plain = _plan({"request": _request()})
    assert "Additional context" not in plain["prompt"]


# ── validate: the layer that makes generated content safe ───────────────────────────────────


def test_answer_index_is_computed_after_shuffling() -> None:
    """The core guarantee: whatever position the model used, we recompute the index.

    The model is asked for the answer as TEXT precisely so the server owns the index. This test
    is what proves the mapping survives the shuffle.
    """
    state = _validate(
        {
            "request": _request(),
            "draft": _quiz(_q("Which means to postpone?", ["defer", "deter", "defy"], "defer")),
        }
    )
    question = state["questions"][0]
    assert sorted(question["choices"]) == ["defer", "defy", "deter"]
    # Whatever the shuffle produced, the index must point at the right word.
    assert question["choices"][question["correct_index"]] == "defer"


def test_shuffle_breaks_position_bias() -> None:
    """Models overwhelmingly emit the correct answer first. The shuffle must destroy that.

    With 40 questions whose answer is always listed first, a working shuffle cannot leave every
    `correct_index` at 0. This asserts the bias is gone, not merely discouraged by the prompt.
    """
    questions = [
        _q(f"Question {i}?", ["right", "wrong1", "wrong2", "wrong3"], "right") for i in range(40)
    ]
    state = _validate({"request": _request(), "draft": _quiz(*questions)})

    indices = [q["correct_index"] for q in state["questions"]]
    assert len(state["questions"]) == 40
    # Every question still points at the right answer...
    for q in state["questions"]:
        assert q["choices"][q["correct_index"]] == "right"
    # ...and they are not all in position 0. P(all 40 land on 0) = (1/4)^40.
    assert len(set(indices)) > 1, "shuffle did not distribute the correct answers"


def test_drops_question_whose_answer_is_not_a_choice() -> None:
    """The model paraphrased its own option — unrecoverable, so the question is dropped."""
    state = _validate(
        {
            "request": _request(),
            "draft": _quiz(
                _q("Good one?", ["a", "b", "c"], "a"),
                _q("Bad one?", ["x", "y", "z"], "something else entirely"),
            ),
        }
    )
    assert len(state["questions"]) == 1
    assert state["questions"][0]["prompt"] == "Good one?"

    warning = next(w for w in state["warnings"] if w.action == "dropped")
    assert "not one of the choices" in warning.issue
    assert warning.prompt == "Bad one?"


def test_case_only_answer_mismatch_is_repaired() -> None:
    """A capitalisation difference is a typo, not a lost answer — match it and continue."""
    state = _validate(
        {
            "request": _request(),
            "draft": _quiz(_q("Which?", ["Defer", "deter", "defy"], "defer")),
        }
    )
    assert len(state["questions"]) == 1
    question = state["questions"][0]
    assert question["choices"][question["correct_index"]] == "Defer"


def test_duplicate_choices_are_deduped() -> None:
    state = _validate(
        {
            "request": _request(),
            "draft": _quiz(_q("Which?", ["a", "b", "a", "c"], "a")),
        }
    )
    question = state["questions"][0]
    assert sorted(question["choices"]) == ["a", "b", "c"]
    assert question["choices"][question["correct_index"]] == "a"
    assert any(w.action == "repaired" for w in state["warnings"])


def test_question_left_with_too_few_choices_is_dropped() -> None:
    """Deduping can collapse a question below two real options — the CHECK constraint would
    reject it anyway, so fail here with an explanation instead of an IntegrityError."""
    state = _validate(
        {
            "request": _request(),
            "draft": _quiz(_q("Which?", ["same", "same", "SAME"], "same")),
        }
    )
    assert state["questions"] == []
    assert any("needs 2-6" in w.issue for w in state["warnings"])


def test_duplicate_prompts_are_dropped() -> None:
    state = _validate(
        {
            "request": _request(),
            "draft": _quiz(
                _q("Same question?", ["a", "b"], "a"),
                _q("same QUESTION?", ["c", "d"], "c"),
            ),
        }
    )
    assert len(state["questions"]) == 1
    assert any(w.issue == "duplicate question" for w in state["warnings"])


def test_time_limit_comes_from_the_request_not_the_model() -> None:
    """Timing is a product decision, so the model does not get to set it."""
    state = _validate(
        {
            "request": _request(time_limit_seconds=45),
            "draft": _quiz(_q("Which?", ["a", "b"], "a")),
        }
    )
    assert state["questions"][0]["time_limit_seconds"] == 45


def test_blank_explanation_becomes_null() -> None:
    state = _validate(
        {
            "request": _request(),
            "draft": _quiz(_q("Which?", ["a", "b"], "a", explanation="   ")),
        }
    )
    assert state["questions"][0]["explanation"] is None


def test_every_surviving_question_satisfies_the_db_constraints() -> None:
    """Whatever comes out of the validator must be insertable.

    These are exactly the CHECK constraints on `questions` (docs/03 §2.2). Asserting them here
    means a generation can never fail at the database boundary.
    """
    messy = _quiz(
        _q("A?", ["1", "2", "3", "4"], "3"),
        _q("B?", ["x", "x", "y"], "y"),
        _q("C?", ["p", "q"], "nope"),
        _q("D?", ["m", "n", "o", "p", "q", "r"], "r"),
    )
    state = _validate({"request": _request(), "draft": messy})

    assert state["questions"], "validator dropped everything"
    for question in state["questions"]:
        assert 2 <= len(question["choices"]) <= 6
        assert 0 <= question["correct_index"] < len(question["choices"])
        assert question["time_limit_seconds"] > 0
        assert len({c.lower() for c in question["choices"]}) == len(question["choices"])


@pytest.mark.parametrize("count", [1, 5, 20])
def test_request_bounds(count: int) -> None:
    assert _request(question_count=count).question_count == count


def test_request_rejects_out_of_range_counts() -> None:
    with pytest.raises(ValueError):
        _request(question_count=0)
    with pytest.raises(ValueError):
        _request(question_count=21)
