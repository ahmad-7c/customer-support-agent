"""A scripted stand-in for an LLM, implementing the Agents SDK `Model` interface."""

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from agents import Model, ModelResponse, Usage
from openai.types.responses import ResponseFunctionToolCall, ResponseOutputMessage
from openai.types.responses.response_output_text import ResponseOutputText


@dataclass(frozen=True)
class Say:
    text: str


@dataclass(frozen=True)
class Call:
    name: str
    args: dict[str, Any]


class FakeModel(Model):
    """Plays `script` one step per request and records everything it was sent."""

    def __init__(self, script: list[Say | Call]) -> None:
        self._script = list(script)
        self.seen: list[str] = []
        self.calls = 0

    @property
    def everything_seen(self) -> str:
        return "\n".join(self.seen)

    async def get_response(
        self, system_instructions: Any, input: Any, *args: Any, **kw: Any
    ) -> ModelResponse:  # noqa: A002
        self.seen.append(f"{system_instructions}\n{json.dumps(input, default=str)}")
        step = self._script[min(self.calls, len(self._script) - 1)]
        self.calls += 1
        if isinstance(step, Call):
            item: Any = ResponseFunctionToolCall(
                type="function_call",
                call_id=f"call_{self.calls}",
                name=step.name,
                arguments=json.dumps(step.args),
            )
        else:
            item = ResponseOutputMessage(
                id=f"msg_{self.calls}",
                type="message",
                role="assistant",
                status="completed",
                content=[ResponseOutputText(type="output_text", text=step.text, annotations=[])],
            )
        return ModelResponse(output=[item], usage=Usage(), response_id=None)

    def stream_response(self, *args: Any, **kw: Any) -> AsyncIterator[Any]:
        raise NotImplementedError
