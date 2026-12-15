"""AI quiz generation — a LangGraph pipeline (docs/10 §3).

    plan ──> author ──> validate ──> END

`author` is the only node that talks to a model. `plan` and `validate` are ordinary Python, and
`validate` is where most of the value is: it is the layer that turns "the model produced
something" into "this is safe to put in front of learners".

The design principle throughout: **never trust generated content structurally.** The model is
asked for the answer as TEXT, and the server decides the index — so the single most common
failure of generated multiple-choice (every correct answer landing in position A) is impossible
here rather than merely discouraged.
"""

from __future__ import annotations

import logging
import random
from typing import TypedDict

from langgraph.graph import END, StateGraph

from app.core.config import Settings
from app.providers.llm import LLMProvider
from app.schemas.generation import (
    GeneratedQuiz,
    GenerateQuizRequest,
    GenerationWarning,
)

log = logging.getLogger(__name__)


AUTHOR_PROMPT = """You are an expert English-language assessment writer for a learning app.

Write a {question_count}-question multiple-choice vocabulary quiz.

Topic: {topic}
Difficulty: {difficulty}
Options per question: {choice_count}
{extra}

Rules:
- Each question tests ONE thing and has exactly one defensible correct answer.
- Distractors must be plausible to a learner at this level — near-misses, common confusions,
  or words from the same semantic field. Never filler, never obviously wrong.
- `correct_answer` must be copied EXACTLY, character for character, from `choices`.
- Vary the question format: definition, gap-fill, closest-in-meaning, correct usage.
- Keep prompts under 120 characters.
- Explanations are one or two sentences and say WHY, not just what.
- Do not number the questions.
"""


class GenState(TypedDict, total=False):
    """Graph state.

    No `Annotated[..., reducer]` channels: the graph is linear and every node returns the whole
    state, so there is nothing to merge. A reducer here would be decoration — and LangGraph
    rejects a non-binary-operator one outright.
    """

    request: GenerateQuizRequest
    prompt: str
    draft: GeneratedQuiz
    questions: list[dict]
    warnings: list[GenerationWarning]
    model: str


# ── Nodes ───────────────────────────────────────────────────────────────────────────────────


def _plan(state: GenState) -> GenState:
    """Build the prompt. Pure Python, so the prompt is testable without a model call."""
    request = state["request"]
    extra = f"\nAdditional context: {request.language_note}" if request.language_note else ""
    return {
        **state,
        "prompt": AUTHOR_PROMPT.format(
            question_count=request.question_count,
            topic=request.topic,
            difficulty=request.difficulty,
            choice_count=request.choice_count,
            extra=extra,
        ),
    }


async def _author(state: GenState) -> GenState:
    """The one node that calls a model."""
    model = LLMProvider.structured(GeneratedQuiz, temperature=0.7)
    draft: GeneratedQuiz = await model.ainvoke(state["prompt"])
    return {**state, "draft": draft}


def _validate(state: GenState) -> GenState:
    """Turn model output into rows we are willing to store.

    Everything here is a real failure seen from real models, not defensive theatre:

    1. `correct_answer` not present in `choices` — the model paraphrased its own option.
       Unrecoverable for that question, so it is dropped.
    2. Duplicate choices — collapses the question to fewer real options. Deduped; dropped if
       that leaves fewer than two.
    3. Duplicate prompts across the quiz — the same question asked twice. Later one dropped.
    4. Choice count outside 2–6, which the database CHECK constraint would reject anyway.
       Better to fail here with an explanation than to surface an IntegrityError.

    Then the important part: **the options are shuffled and the index computed from the shuffled
    list.** Whatever positional bias the model had is erased.
    """
    request = state["request"]
    draft = state["draft"]
    warnings: list[GenerationWarning] = []
    questions: list[dict] = []
    seen_prompts: set[str] = set()

    # Seeded from nothing — real randomness. Generation is not a reproducible operation and
    # pretending otherwise would hide position bias behind a fixed seed.
    rng = random.Random()

    for question in draft.questions:
        prompt = question.prompt.strip()
        if not prompt:
            continue

        key = prompt.lower()
        if key in seen_prompts:
            warnings.append(
                GenerationWarning(prompt=prompt, issue="duplicate question", action="dropped")
            )
            continue

        choices, repaired = _dedupe([c.strip() for c in question.choices if c.strip()])
        if repaired:
            warnings.append(
                GenerationWarning(
                    prompt=prompt, issue="duplicate options removed", action="repaired"
                )
            )

        if not 2 <= len(choices) <= 6:
            warnings.append(
                GenerationWarning(
                    prompt=prompt,
                    issue=f"{len(choices)} options after cleaning (needs 2-6)",
                    action="dropped",
                )
            )
            continue

        answer = question.correct_answer.strip()
        if answer not in choices:
            # Tolerate a case-only mismatch; anything else means the model lost track of its
            # own options and the question cannot be trusted.
            match = next((c for c in choices if c.lower() == answer.lower()), None)
            if match is None:
                warnings.append(
                    GenerationWarning(
                        prompt=prompt,
                        issue="correct_answer is not one of the choices",
                        action="dropped",
                    )
                )
                continue
            answer = match

        rng.shuffle(choices)
        seen_prompts.add(key)
        questions.append(
            {
                "prompt": prompt,
                "choices": choices,
                # Computed AFTER the shuffle — this is what makes position bias impossible.
                "correct_index": choices.index(answer),
                "explanation": (question.explanation or "").strip() or None,
                "time_limit_seconds": request.time_limit_seconds,
            }
        )

    return {**state, "questions": questions, "warnings": warnings}


def _dedupe(choices: list[str]) -> tuple[list[str], bool]:
    seen: set[str] = set()
    unique: list[str] = []
    for choice in choices:
        if choice.lower() not in seen:
            seen.add(choice.lower())
            unique.append(choice)
    return unique, len(unique) != len(choices)


# ── Graph ───────────────────────────────────────────────────────────────────────────────────


def build_graph():
    """Compile the generation graph.

    Linear today. It is a graph rather than three function calls because the next steps are
    already visible — a review node that critiques and revises, a retry edge when validation
    drops too many questions — and those are edges to add, not a rewrite.
    """
    graph = StateGraph(GenState)
    graph.add_node("plan", _plan)
    graph.add_node("author", _author)
    graph.add_node("validate", _validate)

    graph.set_entry_point("plan")
    graph.add_edge("plan", "author")
    graph.add_edge("author", "validate")
    graph.add_edge("validate", END)

    return graph.compile()


_compiled = None


def get_graph():
    global _compiled
    if _compiled is None:
        _compiled = build_graph()
    return _compiled


async def generate(
    request: GenerateQuizRequest, settings: Settings
) -> tuple[str, str, list[dict], list[GenerationWarning]]:
    """Run the graph. Returns `(title, description, questions, warnings)`."""
    result = await get_graph().ainvoke({"request": request})

    draft: GeneratedQuiz = result["draft"]
    questions: list[dict] = result.get("questions", [])
    warnings: list[GenerationWarning] = result.get("warnings", [])

    log.info(
        "quiz generated",
        extra={
            "topic": request.topic,
            "requested": request.question_count,
            "produced": len(questions),
            "dropped": sum(1 for w in warnings if w.action == "dropped"),
            "model": settings.gemini_model,
        },
    )
    return draft.title.strip(), draft.description.strip(), questions, warnings
