"""Fakes for ``client.messages.stream``, shared by the lambda and evals tests.

They model the slice of the anthropic 0.88.0 ``MessageStream`` the chat agent
uses: the manager is a context manager, its stream has ``text_stream`` (an
iterator of text deltas), ``current_message_snapshot`` and
``get_final_message()``. Every fake records how far the stream was read and
whether the context exited before it was exhausted, which is how a test sees
that generation was stopped early.
"""

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

# What ``message_start`` reports as output_tokens in a real stream snapshot: a
# placeholder, not a final count.
SNAPSHOT_OUTPUT_TOKENS = 1


def text_response(
    text: str,
    *,
    input_tokens: int = 100,
    output_tokens: int = 20,
    cache_read_input_tokens: int = 0,
    cache_creation_input_tokens: int = 0,
    stop_reason: str = "end_turn",
    model: str = "claude-fake-model",
) -> SimpleNamespace:
    """A final message with one text block."""
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=text)],
        stop_reason=stop_reason,
        model=model,
        usage=SimpleNamespace(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cache_read_input_tokens=cache_read_input_tokens,
            cache_creation_input_tokens=cache_creation_input_tokens,
        ),
    )


def tool_use_response(*calls: tuple[str, str, dict], **usage: int) -> SimpleNamespace:
    """A final ``tool_use`` message; each call is ``(id, name, input)``."""
    response = text_response("", **usage)
    response.content = [
        SimpleNamespace(type="tool_use", id=i, name=n, input=inp) for i, n, inp in calls
    ]
    response.stop_reason = "tool_use"
    return response


def chunked(text: str, size: int = 5) -> list[str]:
    """Split ``text`` into deltas of about ``size`` words (spaces kept)."""
    words = text.split(" ")
    return [
        " ".join(words[i : i + size]) + (" " if i + size < len(words) else "")
        for i in range(0, len(words), size)
    ]


class FakeMessageStream:
    """What ``with client.messages.stream(...) as stream`` yields."""

    def __init__(self, chunks: list[str], final: Any) -> None:
        self._chunks = chunks
        self._final = final
        self.consumed = 0
        self.text_stream = self._text()

    def _text(self) -> Iterator[str]:
        while self.consumed < len(self._chunks):
            chunk = self._chunks[self.consumed]
            self.consumed += 1
            yield chunk

    @property
    def exhausted(self) -> bool:
        return self.consumed >= len(self._chunks)

    @property
    def current_message_snapshot(self) -> SimpleNamespace:
        """Like the SDK snapshot: message_start usage, output_tokens not final."""
        usage = self._final.usage
        return SimpleNamespace(
            model=getattr(self._final, "model", None),
            stop_reason=None if not self.exhausted else self._final.stop_reason,
            usage=SimpleNamespace(
                input_tokens=usage.input_tokens,
                output_tokens=SNAPSHOT_OUTPUT_TOKENS if not self.exhausted else usage.output_tokens,
                cache_read_input_tokens=getattr(usage, "cache_read_input_tokens", 0),
                cache_creation_input_tokens=getattr(usage, "cache_creation_input_tokens", 0),
            ),
        )

    def get_final_message(self) -> Any:
        for _ in self.text_stream:  # like until_done: read the rest
            pass
        return self._final


class FakeStreamManager:
    """The context manager ``messages.stream`` returns."""

    def __init__(self, chunks: list[str], final: Any) -> None:
        self.stream = FakeMessageStream(chunks, final)
        self.entered = False
        self.exited = False
        self.exited_early = False

    def __enter__(self) -> FakeMessageStream:
        self.entered = True
        return self.stream

    def __exit__(self, *exc_info: object) -> None:
        self.exited = True
        self.exited_early = not self.stream.exhausted


class StreamingFakeClient:
    """A client whose ``messages.stream`` plays scripted ``(chunks, final)`` plans.

    ``stream_calls`` holds the kwargs of each call, ``managers`` the managers
    handed out, and ``create_calls`` any call to ``messages.create`` (a test of
    the cap-on path asserts there are none; each plan's ``final`` is returned
    by ``create`` so the cap-off path can run on the same script).
    """

    def __init__(self, *plans: tuple[list[str], Any]) -> None:
        self.messages = self
        self._plans = list(plans)
        self.stream_calls: list[dict] = []
        self.create_calls: list[dict] = []
        self.managers: list[FakeStreamManager] = []

    def stream(self, **kwargs: Any) -> FakeStreamManager:
        self.stream_calls.append(kwargs)
        chunks, final = self._plans.pop(0) if len(self._plans) > 1 else self._plans[0]
        manager = FakeStreamManager(list(chunks), final)
        self.managers.append(manager)
        return manager

    def create(self, **kwargs: Any) -> Any:
        self.create_calls.append(kwargs)
        return (self._plans.pop(0) if len(self._plans) > 1 else self._plans[0])[1]
