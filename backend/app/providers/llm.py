"""The single entry point for every model call.

One rule, carried over from the other services in this stack: **all LLM access goes through this
module**, using LangChain's structured output. No raw REST to Gemini anywhere in the app. That
keeps model choice, API keys, retries and token accounting in one place instead of scattered
across whatever called `httpx` that week.

`structured(Schema)` returns a model bound to a Pydantic schema, so a generation node gets a
typed object back rather than a string it has to parse and defend against.
"""

from __future__ import annotations

import logging
from typing import Any, TypeVar

from pydantic import BaseModel

from app.core.config import get_settings

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

_models: dict[str, Any] = {}


class LLMProvider:
    """LangChain-backed chat models, consumed by the LangGraph nodes in `services/`."""

    @classmethod
    def chat(cls, *, temperature: float = 0.7, model: str | None = None) -> Any:
        from langchain_google_genai import ChatGoogleGenerativeAI

        settings = get_settings()
        if not settings.generation_enabled:
            raise RuntimeError("GEMINI_API_KEY is not configured")

        name = model or settings.gemini_model
        key = f"{name}:{temperature}"
        # Cached per (model, temperature): constructing one is cheap but not free, and generation
        # is called in a loop when a request asks for several batches.
        if key not in _models:
            _models[key] = ChatGoogleGenerativeAI(
                model=name,
                google_api_key=settings.gemini_api_key,
                temperature=temperature,
                timeout=settings.generation_timeout_seconds,
                max_retries=2,
            )
        return _models[key]

    @classmethod
    def structured(
        cls, schema: type[T], *, temperature: float = 0.7, model: str | None = None
    ) -> Any:
        """A chat model bound to a Pydantic schema — type-safe output, no hand-parsing.

        Generation runs warm (default 0.7): quiz questions should vary between runs. The
        *validation* that follows is what makes the variety safe (see `quiz_generation.py`).
        """
        return cls.chat(temperature=temperature, model=model).with_structured_output(schema)


def reset_cache() -> None:
    """Drop cached models — used by tests that swap settings."""
    _models.clear()
