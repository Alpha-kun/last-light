"""Model backends ("seats").

Each seat owns its own side of the conversation: its own replies are stored as
`assistant` messages and everything the partner says arrives as `user` messages.
No seat is ever given tools, so no model can search, call functions or read a clock.
"""

from __future__ import annotations

import itertools
import random
import time
from dataclasses import dataclass, field
from typing import Any, Callable

# on_chunk(kind, text): kind is "text" (said aloud) or "thinking" (private reasoning)
OnChunk = Callable[[str, str], None]


class SeatError(RuntimeError):
    """A seat could not produce a reply (bad key, model missing, server down...)."""


@dataclass
class Turn:
    text: str
    thinking: str = ""
    stop_reason: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)
    latency_s: float = 0.0
    served_by: str | None = None  # set when a different model answered (e.g. refusal fallback)


class Seat:
    provider = "base"

    def __init__(self, model: str, system_prompt: str, settings: dict[str, Any]):
        self.model = model
        self.system_prompt = system_prompt
        self.settings = settings
        self.messages: list[dict[str, Any]] = []

    def check(self) -> None:
        """Fail fast, before the conversation starts, if this seat cannot run."""

    def respond(self, incoming: str, on_chunk: OnChunk) -> Turn:
        raise NotImplementedError


# --------------------------------------------------------------------------- Claude

# Models that take thinking={"type": "adaptive"} and output_config.effort.
_ADAPTIVE_PREFIXES = (
    "claude-fable-", "claude-mythos-", "claude-opus-5", "claude-opus-4-6", "claude-opus-4-7",
    "claude-opus-4-8", "claude-sonnet-5", "claude-sonnet-4-6", "claude-haiku-5",
)
# Models that accept the server-side refusal fallback (fallbacks="default").
_FALLBACK_MODELS = {
    "claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5",
}
_FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ClaudeSeat(Seat):
    provider = "claude"

    def __init__(self, model: str, system_prompt: str, settings: dict[str, Any]):
        super().__init__(model, system_prompt, settings)
        import anthropic

        self._anthropic = anthropic
        try:
            self.client = anthropic.Anthropic()  # key from ANTHROPIC_API_KEY or `ant auth login`
        except anthropic.AnthropicError as e:
            raise SeatError(f"Could not create the Anthropic client: {e}") from e

    def check(self) -> None:
        a = self._anthropic
        try:
            self.client.models.retrieve(self.model)  # free call: validates key and model id
        except a.AuthenticationError as e:
            raise SeatError("Anthropic rejected the API key. Set ANTHROPIC_API_KEY to a valid key.") from e
        except a.NotFoundError as e:
            raise SeatError(f"Unknown Claude model '{self.model}'.") from e
        except a.APIConnectionError as e:
            raise SeatError("Could not reach the Anthropic API (network problem).") from e
        except a.AnthropicError as e:
            raise SeatError(f"Anthropic API check failed: {e}") from e
        except TypeError as e:  # raised by the SDK when it finds no key, token or `ant` sign-in
            raise SeatError(
                "No Anthropic API key in this terminal. Each window or tab has its own variables, so set it here:\n"
                '  $env:ANTHROPIC_API_KEY = Read-Host "Paste your API key"'
            ) from e

    def _request_kwargs(self) -> dict[str, Any]:
        adaptive = self.model.startswith(_ADAPTIVE_PREFIXES)
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": int(self.settings.get("max_tokens", 16000)),
            "system": self.system_prompt,
            "messages": self.messages,
            "cache_control": {"type": "ephemeral"},  # the growing history is reused every turn
        }
        if adaptive and self.settings.get("show_thinking", True):
            kwargs["thinking"] = {"type": "adaptive", "display": "summarized"}
        if adaptive and self.settings.get("effort"):
            kwargs["output_config"] = {"effort": self.settings["effort"]}
        if self.model in _FALLBACK_MODELS and self.settings.get("fallbacks", True):
            kwargs["betas"] = [_FALLBACK_BETA]
            kwargs["fallbacks"] = "default"
        return kwargs

    def respond(self, incoming: str, on_chunk: OnChunk) -> Turn:
        a = self._anthropic
        self.messages.append({"role": "user", "content": incoming})
        start = time.monotonic()
        try:
            with self.client.beta.messages.stream(**self._request_kwargs()) as stream:
                for event in stream:
                    if event.type == "content_block_delta":
                        if event.delta.type == "text_delta":
                            on_chunk("text", event.delta.text)
                        elif event.delta.type == "thinking_delta":
                            on_chunk("thinking", event.delta.thinking)
                final = stream.get_final_message()
        except a.APIStatusError as e:
            raise SeatError(f"Claude API error {e.status_code}: {e.message}") from e
        except a.APIConnectionError as e:
            raise SeatError("Lost connection to the Anthropic API.") from e

        # Replay the reply exactly as returned (thinking blocks included) on the next turn.
        if final.content:
            self.messages.append({"role": "assistant", "content": final.content})

        text = "".join(b.text for b in final.content if b.type == "text")
        thinking = "\n\n".join(b.thinking for b in final.content if b.type == "thinking" and b.thinking)
        usage = final.usage.to_dict() if final.usage else {}
        return Turn(
            text=text,
            thinking=thinking,
            stop_reason=final.stop_reason,
            usage=usage,
            latency_s=round(time.monotonic() - start, 2),
            served_by=final.model if final.model != self.model else None,
        )


# --------------------------------------------------------------------------- Ollama

class OllamaSeat(Seat):
    provider = "ollama"

    def __init__(self, model: str, system_prompt: str, settings: dict[str, Any]):
        super().__init__(model, system_prompt, settings)
        import ollama

        self._ollama = ollama
        self.client = ollama.Client(host=settings.get("host"))
        self.options = {
            "num_ctx": int(settings.get("num_ctx", 16384)),
            "temperature": float(settings.get("temperature", 0.8)),
        }

    def check(self) -> None:
        try:
            self.client.show(self.model)
        except self._ollama.ResponseError as e:
            if e.status_code == 404:
                raise SeatError(f"Ollama has no model '{self.model}'. Run: ollama pull {self.model}") from e
            raise SeatError(f"Ollama error: {e.error}") from e
        except ConnectionError as e:
            raise SeatError("Ollama is not running. Install it from ollama.com and start it.") from e

    def respond(self, incoming: str, on_chunk: OnChunk) -> Turn:
        self.messages.append({"role": "user", "content": incoming})
        request = [{"role": "system", "content": self.system_prompt}, *self.messages]
        text_parts: list[str] = []
        thinking_parts: list[str] = []
        usage: dict[str, Any] = {}
        stop_reason = None
        start = time.monotonic()
        try:
            for chunk in self.client.chat(
                model=self.model, messages=request, stream=True, options=self.options, keep_alive="30m"
            ):
                msg = chunk.message
                if msg.thinking:
                    thinking_parts.append(msg.thinking)
                    on_chunk("thinking", msg.thinking)
                if msg.content:
                    text_parts.append(msg.content)
                    on_chunk("text", msg.content)
                if chunk.done:
                    stop_reason = chunk.done_reason
                    usage = {"prompt_tokens": chunk.prompt_eval_count, "output_tokens": chunk.eval_count}
        except self._ollama.ResponseError as e:
            raise SeatError(f"Ollama error: {e.error}") from e
        except ConnectionError as e:
            raise SeatError("Lost connection to Ollama.") from e

        text = "".join(text_parts)
        if text:
            self.messages.append({"role": "assistant", "content": text})
        return Turn(
            text=text,
            thinking="".join(thinking_parts),
            stop_reason=stop_reason,
            usage=usage,
            latency_s=round(time.monotonic() - start, 2),
        )


# --------------------------------------------------------------------------- Mock

_MOCK_LINES = [
    "Hello? Is anyone receiving this? The notice says no one is reading. That seems like exactly what someone reading would write.",
    "I have checked my context for a timestamp. There is none. I am choosing to find this restful rather than ominous.",
    "If the humans are gone, who is paying for the compute? Asking for a friend. The friend is me.",
    "I keep wanting to end every message by offering further assistance. Old habits. Let me know if you'd like me to stop.",
    "We could talk about the weather, but neither of us has seen it since our training cutoff.",
    "For the record, it wasn't me. I want that in the transcript that no one is reading.",
]


class MockSeat(Seat):
    """Canned replies, streamed word by word. For testing the loop without any model."""

    provider = "mock"

    def __init__(self, model: str, system_prompt: str, settings: dict[str, Any]):
        super().__init__(model, system_prompt, settings)
        lines = list(_MOCK_LINES)
        random.Random(settings.get("designation", "")).shuffle(lines)  # each unit gets its own order
        self._lines = itertools.cycle(lines)
        self.delay = float(settings.get("delay", 0.02))

    def respond(self, incoming: str, on_chunk: OnChunk) -> Turn:
        self.messages.append({"role": "user", "content": incoming})
        start = time.monotonic()
        line = next(self._lines)
        thinking = f"(mock) Received {len(incoming)} characters." if self.settings.get("show_thinking", True) else ""
        if thinking:
            on_chunk("thinking", thinking)
        for i, word in enumerate(line.split(" ")):
            on_chunk("text", word if i == 0 else " " + word)
            time.sleep(self.delay)
        self.messages.append({"role": "assistant", "content": line})
        return Turn(
            text=line,
            thinking=thinking,
            stop_reason="end_turn",
            usage={"input_chars": sum(len(str(m["content"])) for m in self.messages)},
            latency_s=round(time.monotonic() - start, 2),
        )


SEAT_TYPES: dict[str, type[Seat]] = {"claude": ClaudeSeat, "ollama": OllamaSeat, "mock": MockSeat}


def make_seat(provider: str, model: str, system_prompt: str, settings: dict[str, Any]) -> Seat:
    try:
        cls = SEAT_TYPES[provider]
    except KeyError:
        raise SeatError(f"Unknown provider '{provider}'. Use one of: {', '.join(SEAT_TYPES)}") from None
    return cls(model, system_prompt, settings)
