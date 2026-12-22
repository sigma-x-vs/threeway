"""Connection to any OpenAI-compatible model: OpenAI, Azure OpenAI's v1 endpoint, or a local server."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0


@dataclass
class Model:
    client: object
    name: str
    usage: Usage = field(default_factory=Usage)

    def chat(self, **kwargs):
        start = time.perf_counter()
        response = self.client.chat.completions.create(model=self.name, **kwargs)
        self.usage.calls += 1
        self.usage.seconds += time.perf_counter() - start
        if response.usage:
            self.usage.input_tokens += response.usage.prompt_tokens
            self.usage.output_tokens += response.usage.completion_tokens
        return response.choices[0].message


def from_env() -> Model | None:
    """Returns None when no model is configured, so the app still runs on rules alone."""
    name, key, base = (os.environ.get(k) or None for k in ("LLM_MODEL", "LLM_API_KEY", "LLM_BASE_URL"))
    if not name or not (key or base):
        return None
    from openai import OpenAI

    return Model(OpenAI(api_key=key or "not-needed", base_url=base, timeout=60, max_retries=2), name)
