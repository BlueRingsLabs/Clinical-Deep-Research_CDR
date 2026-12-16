"""Exercise Anthropic SDK requests against a local HTTP API."""

import asyncio
import json
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Any

import anthropic
import pytest

from cdr.config import LLMSettings
from cdr.core.exceptions import LLMError
from cdr.llm import anthropic_provider
from cdr.llm.anthropic_provider import AnthropicProvider
from cdr.llm.base import Message

CURRENT_CLAUDE_MODEL = "claude-sonnet-5-5"
SAMPLING_API_VERSION = "2026-10-21"
SAMPLING_PARAMETERS = {"temperature", "top_p", "top_k"}
SAMPLING_WARNING = "no longer accepts sampling parameters"


class _Requests(list[dict[str, Any]]):
    """Request bodies, plus the headers each request arrived with."""

    def __init__(self) -> None:
        super().__init__()
        self.headers: list[dict[str, str]] = []


class _RecordingHTTPServer(ThreadingHTTPServer):
    requests: _Requests

    def __init__(self, server_address: tuple[str, int], handler: type[BaseHTTPRequestHandler]):
        self.requests = _Requests()
        super().__init__(server_address, handler)


@pytest.fixture(autouse=True)
def _reset_sampling_warnings() -> Iterator[None]:
    """The provider warns once per process; give every test a fresh slate."""
    anthropic_provider._warned_sampling_parameters.clear()
    yield
    anthropic_provider._warned_sampling_parameters.clear()


@pytest.fixture
def fake_anthropic_api() -> Iterator[tuple[str, _Requests]]:
    """Run a loopback-only HTTP server that returns Anthropic Messages responses."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.server.requests.append(body)  # type: ignore[attr-defined]
            self.server.requests.headers.append(  # type: ignore[attr-defined]
                {key.lower(): value for key, value in self.headers.items()}
            )

            # Like the real API: 2026-10-21 rejects sampling parameters on every
            # model, even at their default values.
            sent = sorted(SAMPLING_PARAMETERS.intersection(body))
            if self.headers.get("anthropic-version") == SAMPLING_API_VERSION and sent:
                self._write_json(
                    400,
                    {
                        "type": "error",
                        "error": {
                            "type": "invalid_request_error",
                            "message": f"{sent[0]}: Extra inputs are not permitted",
                        },
                    },
                )
                return

            if body.get("stream"):
                self._write_stream(body["model"], body.get("test_stop_reason", "end_turn"))
            else:
                response = _message_response(
                    body["model"], body.get("test_stop_reason", "end_turn")
                )
                self._write_json(200, response)

        def _write_json(self, status: int, payload: dict[str, Any]) -> None:
            encoded = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def _write_stream(self, model: str, stop_reason: str) -> None:
            response = _message_response(model, None)
            response["content"] = []
            response["usage"]["output_tokens"] = 0
            events = [("message_start", {"type": "message_start", "message": response})]
            if stop_reason != "refusal":
                events.extend(
                    [
                        (
                            "content_block_start",
                            {
                                "type": "content_block_start",
                                "index": 0,
                                "content_block": {"type": "text", "text": ""},
                            },
                        ),
                        (
                            "content_block_delta",
                            {
                                "type": "content_block_delta",
                                "index": 0,
                                "delta": {"type": "text_delta", "text": "fake streamed response"},
                            },
                        ),
                        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
                    ]
                )
            events.extend(
                [
                    (
                        "message_delta",
                        {
                            "type": "message_delta",
                            "delta": {"stop_reason": stop_reason, "stop_sequence": None},
                            "usage": {"output_tokens": 3},
                        },
                    ),
                    ("message_stop", {"type": "message_stop"}),
                ]
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            for event, data in events:
                chunk = f"event: {event}\ndata: {json.dumps(data)}\n\n".encode()
                self.wfile.write(chunk)
                self.wfile.flush()

        def log_message(self, format: str, *args: Any) -> None:
            del format, args

    server = _RecordingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", server.requests
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def _message_response(model: str, stop_reason: str | None = "end_turn") -> dict[str, Any]:
    return {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [] if stop_reason == "refusal" else [{"type": "text", "text": "fake response"}],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 3, "output_tokens": 2},
    }


def _provider(base_url: str, model: str | None = None) -> AnthropicProvider:
    if model is None:
        return AnthropicProvider(api_key="test-key", base_url=base_url, max_retries=0)
    return AnthropicProvider(model=model, api_key="test-key", base_url=base_url, max_retries=0)


def _messages() -> list[Message]:
    return [Message(role="user", content="hello")]


def test_current_anthropic_model_is_configured_as_default():
    assert LLMSettings.model_fields["anthropic_model"].default == CURRENT_CLAUDE_MODEL


def test_complete_uses_sdk_1_against_fake_http_server(fake_anthropic_api):
    base_url, requests = fake_anthropic_api

    response = _provider(base_url).complete(_messages())

    assert response.content == "fake response"
    assert requests[0]["model"] == CURRENT_CLAUDE_MODEL
    assert "temperature" not in requests[0]


def test_acomplete_uses_sdk_1_against_fake_http_server(fake_anthropic_api):
    base_url, requests = fake_anthropic_api

    response = asyncio.run(_provider(base_url).acomplete(_messages()))

    assert response.content == "fake response"
    assert requests[0]["model"] == CURRENT_CLAUDE_MODEL
    assert "temperature" not in requests[0]


def test_stream_uses_sdk_1_against_fake_http_server(fake_anthropic_api):
    base_url, requests = fake_anthropic_api

    chunks = list(_provider(base_url).stream(_messages()))

    assert "".join(chunk.content for chunk in chunks) == "fake streamed response"
    assert chunks[-1].is_final
    assert requests[0]["model"] == CURRENT_CLAUDE_MODEL
    assert requests[0]["stream"] is True
    assert "temperature" not in requests[0]


def test_astream_uses_sdk_1_against_fake_http_server(fake_anthropic_api):
    base_url, requests = fake_anthropic_api

    async def collect_chunks():
        return [chunk async for chunk in _provider(base_url).astream(_messages())]

    chunks = asyncio.run(collect_chunks())

    assert "".join(chunk.content for chunk in chunks) == "fake streamed response"
    assert chunks[-1].is_final
    assert requests[0]["model"] == CURRENT_CLAUDE_MODEL
    assert requests[0]["stream"] is True
    assert "temperature" not in requests[0]


def test_fake_api_rejects_sampling_parameters_on_2026_10_21(fake_anthropic_api):
    """Guard the fake itself: it must fail like the real API, or the tests below prove nothing."""
    base_url, requests = fake_anthropic_api
    client = anthropic.Anthropic(api_key="test-key", base_url=base_url, max_retries=0)

    with pytest.raises(anthropic.BadRequestError, match="temperature"):
        client.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=16,
            messages=[{"role": "user", "content": "hello"}],
            extra_body={"temperature": 1.0},
        )

    assert requests.headers[0]["anthropic-version"] == SAMPLING_API_VERSION


def test_sdk_sends_api_version_and_bearer_key(fake_anthropic_api):
    base_url, requests = fake_anthropic_api

    _provider(base_url).complete(_messages())

    headers = requests.headers[0]
    assert headers["anthropic-version"] == SAMPLING_API_VERSION
    assert headers["authorization"] == "Bearer test-key"
    assert "x-api-key" not in headers


@pytest.mark.parametrize("mode", ["complete", "acomplete", "stream", "astream"])
@pytest.mark.parametrize(
    "model",
    [
        CURRENT_CLAUDE_MODEL,
        "claude-opus-5-5",
        "claude-opus-4-7",
        "claude-sonnet-4-6",
        "claude-sonnet-4-20250514",
        "claude-3-5-sonnet-20241022",
        "claude-3-haiku-20240307",
        "claude-custom-deployment",
    ],
)
def test_sampling_parameters_are_never_sent(fake_anthropic_api, mode, model):
    base_url, requests = fake_anthropic_api
    provider = _provider(base_url, model=model)
    options = {
        "temperature": 0.2,
        "top_p": 0.8,
        "top_k": 20,
        "extra_body": {"temperature": 0.0, "top_k": 5, "test_stop_reason": "end_turn"},
    }

    if mode == "complete":
        provider.complete(_messages(), **options)
    elif mode == "acomplete":
        asyncio.run(provider.acomplete(_messages(), **options))
    elif mode == "stream":
        list(provider.stream(_messages(), **options))
    else:

        async def collect_chunks():
            return [chunk async for chunk in provider.astream(_messages(), **options)]

        asyncio.run(collect_chunks())

    assert len(requests) == 1
    assert not SAMPLING_PARAMETERS.intersection(requests[0])
    # Non-sampling extra_body entries still go through.
    assert requests[0]["test_stop_reason"] == "end_turn"


def test_default_sampling_values_are_dropped_without_warning(fake_anthropic_api, caplog):
    base_url, requests = fake_anthropic_api
    provider = _provider(base_url, model="claude-sonnet-4-6")

    provider.complete(_messages())
    provider.complete(_messages(), temperature=1.0, top_p=1.0)

    assert len(requests) == 2
    assert all(not SAMPLING_PARAMETERS.intersection(body) for body in requests)
    assert not [record for record in caplog.records if SAMPLING_WARNING in record.message]


def test_non_default_sampling_values_warn_once_per_parameter(fake_anthropic_api, caplog):
    base_url, requests = fake_anthropic_api

    # Two providers: the warning is once per process, not once per instance.
    _provider(base_url, model="claude-sonnet-4-6").complete(_messages(), temperature=0.0)
    _provider(base_url).complete(_messages(), temperature=0.3, top_k=20)
    _provider(base_url).complete(_messages(), temperature=0.3, top_k=20, top_p=0.9)

    assert len(requests) == 3
    warnings = [record.message for record in caplog.records if SAMPLING_WARNING in record.message]
    assert len(warnings) == 3
    assert "temperature=0.0" in warnings[0] and "claude-sonnet-4-6" in warnings[0]
    assert "top_k=20" in warnings[1] and "temperature" not in warnings[1]
    assert "top_p=0.9" in warnings[2] and "top_k" not in warnings[2]


@pytest.mark.parametrize("mode", ["complete", "acomplete", "stream", "astream"])
@pytest.mark.parametrize("model", [CURRENT_CLAUDE_MODEL, "claude-opus-5-5"])
@pytest.mark.parametrize("requested_tokens", [500, 800])
def test_default_thinking_model_uses_minimum_output_budget(
    fake_anthropic_api, mode, model, requested_tokens
):
    base_url, requests = fake_anthropic_api
    provider = _provider(base_url, model=model)

    if mode == "complete":
        provider.complete(_messages(), temperature=1.0, max_tokens=requested_tokens)
    elif mode == "acomplete":
        asyncio.run(provider.acomplete(_messages(), temperature=1.0, max_tokens=requested_tokens))
    elif mode == "stream":
        list(provider.stream(_messages(), temperature=1.0, max_tokens=requested_tokens))
    else:

        async def collect_chunks():
            return [
                chunk
                async for chunk in provider.astream(
                    _messages(), temperature=1.0, max_tokens=requested_tokens
                )
            ]

        asyncio.run(collect_chunks())

    assert requests[0]["max_tokens"] == 4096


def test_non_thinking_model_preserves_requested_output_budget(fake_anthropic_api):
    base_url, requests = fake_anthropic_api

    _provider(base_url, model="claude-sonnet-4-6").complete(
        _messages(), temperature=1.0, max_tokens=500
    )

    assert requests[0]["max_tokens"] == 500


@pytest.mark.parametrize("mode", ["complete", "acomplete", "stream", "astream"])
def test_refusal_stop_reason_raises_llm_error(fake_anthropic_api, mode):
    base_url, _ = fake_anthropic_api
    provider = _provider(base_url)
    options = {"temperature": 1.0, "extra_body": {"test_stop_reason": "refusal"}}

    with pytest.raises(LLMError, match="refused"):
        if mode == "complete":
            provider.complete(_messages(), **options)
        elif mode == "acomplete":
            asyncio.run(provider.acomplete(_messages(), **options))
        elif mode == "stream":
            list(provider.stream(_messages(), **options))
        else:

            async def collect_chunks():
                return [chunk async for chunk in provider.astream(_messages(), **options)]

            asyncio.run(collect_chunks())


@pytest.mark.parametrize("mode", ["complete", "acomplete", "stream", "astream"])
def test_max_tokens_stop_reason_logs_possible_truncation(fake_anthropic_api, caplog, mode):
    base_url, _ = fake_anthropic_api
    provider = _provider(base_url)
    options = {"temperature": 1.0, "extra_body": {"test_stop_reason": "max_tokens"}}

    if mode == "complete":
        provider.complete(_messages(), **options)
    elif mode == "acomplete":
        asyncio.run(provider.acomplete(_messages(), **options))
    elif mode == "stream":
        list(provider.stream(_messages(), **options))
    else:

        async def collect_chunks():
            return [chunk async for chunk in provider.astream(_messages(), **options)]

        asyncio.run(collect_chunks())

    assert any("stopped at max_tokens" in record.message for record in caplog.records)
