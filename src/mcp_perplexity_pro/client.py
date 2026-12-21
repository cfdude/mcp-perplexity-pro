"""Async client for the Perplexity API.

Every failure leaves this module as a ``PerplexityError``: FastMCP would otherwise replace an
escaping ``httpx2`` error with its own fixed message and the category would be lost.
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, TypeVar

import httpx2
from pydantic import BaseModel, ValidationError

from mcp_perplexity_pro.errors import PerplexityError, error_from_response
from mcp_perplexity_pro.models import (
    AgentRun,
    CancelResponse,
    DecisionsResponse,
    EmbeddingsResponse,
    ModelList,
    OrchestratorListing,
    OrchestratorResponse,
    SearchResponse,
)
from mcp_perplexity_pro.probe_media import probe_input_body
from mcp_perplexity_pro.settings import Settings

M = TypeVar("M", bound=BaseModel)

logger = logging.getLogger(__name__)

_REQUEST_ID_HEADERS = ("x-request-id", "request-id")

# A response id goes into a request path, so it is checked first: ``resp_`` plus 1 to 100 of
# letters, digits, hyphen and underscore. ``fullmatch`` (not ``$``) so a trailing newline fails.
_RESPONSE_ID = re.compile(r"resp_[A-Za-z0-9_-]{1,100}", re.ASCII)


def is_response_id(value: object) -> bool:
    """True for ``resp_`` plus 1 to 100 letters, digits, hyphens or underscores."""
    return isinstance(value, str) and _RESPONSE_ID.fullmatch(value) is not None


# The matrix probe (``probe_effort``): a fixed tiny prompt, no tools, one 30 s limit.
PROBE_INPUT = "Reply with the single word OK."
PROBE_MAX_OUTPUT_TOKENS = 300
PROBE_TIMEOUT = httpx2.Timeout(30.0)
PROBE_INPUT_MAX_OUTPUT_TOKENS = 150

_TIMEOUT_NAMES = (
    (httpx2.ConnectTimeout, "connect"),
    (httpx2.ReadTimeout, "read"),
    (httpx2.WriteTimeout, "write"),
    (httpx2.PoolTimeout, "pool"),
)


# The response headers an Orchestrator call keeps: the request id and rate limits for diagnosis and
# the ``x-perplexity-autoroute-*`` facts of a routed call. Nothing else (no cookies).
_ORCHESTRATOR_HEADER_PREFIXES = ("x-ratelimit-", "x-perplexity-autoroute-")
ORCHESTRATOR_PREFIX = "/orchestrator/v1"
# A 402 here is "this key's usage tier may not call this model", the same thing a 403 means for
# zero data retention; every other API keeps the shared mapping (orchestrator-api design D5).
ORCHESTRATOR_STATUS_CATEGORIES = {402: "forbidden"}


@dataclass(frozen=True)
class OrchestratorCall:
    """A parsed Orchestrator response with the diagnostic headers it came with (lower-case)."""

    response: OrchestratorResponse
    headers: dict[str, str]


class PerplexityClient:
    """Bearer-authenticated JSON client.

    ``transport`` (for tests, an ``httpx2.MockTransport``) or ``http`` (a ready
    ``httpx2.AsyncClient`` the caller owns) may be injected; otherwise the client builds and
    owns its own. The base URL and credential come from settings on every request, so an
    injected client needs no configuration of its own.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        http: httpx2.AsyncClient | None = None,
        transport: httpx2.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        jitter: Callable[[], float] = random.random,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._sleep = sleep
        self._jitter = jitter
        self._clock = clock
        self._settings = settings
        self._owns_http = http is None
        self._http = http or httpx2.AsyncClient(transport=transport)
        self._timeout = httpx2.Timeout(
            connect=settings.connect_timeout,
            read=settings.read_timeout,
            write=settings.read_timeout,
            pool=settings.connect_timeout,
        )
        # A synchronous Agent run can take longer than any other call (design D12).
        self._agent_timeout = httpx2.Timeout(
            connect=settings.connect_timeout,
            read=settings.agent_read_timeout,
            write=settings.agent_read_timeout,
            pool=settings.connect_timeout,
        )

    async def aclose(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    def _secrets(self) -> tuple[str, ...]:
        return (self._settings.api_key.get_secret_value(),)

    def _timeout_error(
        self, exc: httpx2.TimeoutException, timeout: httpx2.Timeout | None = None
    ) -> PerplexityError:
        kind = next((name for cls, name in _TIMEOUT_NAMES if isinstance(exc, cls)), "request")
        limit = getattr(timeout or self._timeout, kind, None)  # the one that was in effect
        seconds = f" ({limit:g}s)" if isinstance(limit, int | float) else ""
        return PerplexityError(
            "network_timeout",
            f"The Perplexity API {kind} timeout{seconds} elapsed.",
            secrets=self._secrets(),
        )

    async def _send(
        self, method: str, path: str, json: Any, timeout: httpx2.Timeout | None = None
    ) -> httpx2.Response:
        return await self._http.request(
            method,
            self._settings.base_url + path,
            json=json,
            headers={
                "Authorization": f"Bearer {self._settings.api_key.get_secret_value()}",
                "Accept": "application/json",
            },
            timeout=timeout or self._timeout,
        )

    @staticmethod
    def _log_call(
        method: str,
        path: str,
        attempt: int,
        started: float,
        response: httpx2.Response | None,
    ) -> None:
        """One diagnostic record per upstream call; never a body, header value or credential."""
        elapsed_ms = round((time.monotonic() - started) * 1000, 1)
        status = response.status_code if response is not None else None
        request_id = None
        if response is not None:
            request_id = next(
                (response.headers[h] for h in _REQUEST_ID_HEADERS if h in response.headers), None
            )
        logger.info(
            "upstream %s %s -> %s request_id=%s attempt=%d elapsed_ms=%s",
            method,
            path,
            status if status is not None else "no response",
            request_id,
            attempt,
            elapsed_ms,
            extra={
                "http_method": method,
                "http_path": path,
                "http_status": status,
                "request_id": request_id,
                "attempt": attempt,
                "elapsed_ms": elapsed_ms,
            },
        )

    def _backoff(self, attempt: int) -> float:
        """Exponential backoff (1s, 2s, 4s ...) scaled by jitter in [0.5, 1.5), capped."""
        delay = 2.0 ** (attempt - 1) * (0.5 + self._jitter())
        return min(delay, self._settings.max_retry_wait)

    def _retry_after(self, value: str | None) -> float | None:
        """Seconds from a ``Retry-After`` header (delta-seconds or HTTP date), else None."""
        if value is None:
            return None
        value = value.strip()
        try:
            seconds = float(value)
        except ValueError:
            try:
                when = parsedate_to_datetime(value)
            except (TypeError, ValueError):
                return None
            if when.tzinfo is None:
                when = when.replace(tzinfo=UTC)
            seconds = (when - self._clock()).total_seconds()
        if seconds != seconds or seconds == float("inf"):  # NaN or infinite
            return None
        return max(seconds, 0.0)

    async def request_json(
        self,
        method: str,
        path: str,
        json: Any = None,
        *,
        timeout: httpx2.Timeout | None = None,
        attempts: int | None = None,
        on_response: Callable[[httpx2.Response], None] | None = None,
        status_categories: Mapping[int, str] | None = None,
    ) -> Any:
        """Send a request, applying the retry rules, and return the parsed 2xx JSON body.

        A POST creates work and is replayed only after a 429 (never billed) or a connect
        failure (provably not sent). A GET is also retried on 5xx, timeouts and any
        connection failure. Every other failure is raised as ``PerplexityError`` at once.
        ``timeout`` replaces the general timeout for this call only; ``attempts`` replaces
        ``max_attempts`` for it (the routing classifier makes one attempt, so a 429 is reported
        at once instead of being slept on until its deadline). ``on_response`` receives the 2xx
        response (its headers) just before its body is returned, once per call; an exception it
        raises is logged and ignored, so a billed body is never lost. ``status_categories`` maps
        a status to a category for this call only (the Orchestrator API's 402). Both default to
        off, and neither changes which responses are retried.
        """
        is_read = method.upper() == "GET"
        attempts = attempts if attempts is not None else self._settings.max_attempts
        for attempt in range(1, attempts + 1):
            wait: float | None = None  # set when this attempt may be retried
            started = time.monotonic()
            try:
                response = await self._send(method, path, json, timeout)
            except httpx2.TimeoutException as exc:
                self._log_call(method, path, attempt, started, None)
                error = self._timeout_error(exc, timeout)
                not_sent = isinstance(exc, httpx2.ConnectTimeout)
                retryable = is_read or not_sent
            except httpx2.HTTPError as exc:
                self._log_call(method, path, attempt, started, None)
                detail = (
                    "the connection failed"
                    if isinstance(exc, httpx2.ConnectError)
                    else "no response was received"
                )
                error = PerplexityError(
                    "network_timeout",
                    f"Could not reach the Perplexity API: {detail} ({type(exc).__name__}).",
                    secrets=self._secrets(),
                )
                retryable = is_read or isinstance(exc, httpx2.ConnectError)
            else:
                self._log_call(method, path, attempt, started, response)
                if response.status_code < 300:
                    try:
                        body = response.json()
                    except ValueError:
                        raise PerplexityError(
                            "unexpected_response",
                            f"{path} returned a body that is not JSON.",
                            status=response.status_code,
                        ) from None
                    if on_response is not None:
                        try:
                            on_response(response)
                        except Exception:  # a hook must never lose a billed response
                            logger.warning(
                                "on_response hook for %s raised; ignored", path, exc_info=True
                            )
                    return body
                error = error_from_response(
                    response.status_code,
                    response.text,
                    secrets=self._secrets(),
                    categories=status_categories,
                )
                if response.status_code == 429:
                    asked = self._retry_after(response.headers.get("retry-after"))
                    if asked is not None and asked > self._settings.max_retry_wait:
                        raise error  # waiting this out is worse than failing now
                    wait = asked
                    retryable = True
                else:
                    retryable = is_read and response.status_code >= 500

            if not retryable or attempt == attempts:
                raise error
            await self._sleep(wait if wait is not None else self._backoff(attempt))
        raise AssertionError("unreachable")  # pragma: no cover

    def _parse(self, model: type[M], data: Any, path: str) -> M:
        try:
            return model.model_validate(data)
        except ValidationError as exc:
            first = exc.errors()[0]
            field = ".".join(str(part) for part in first["loc"]) or "<body>"
            raise PerplexityError(
                "unexpected_response",
                f"{path} response is missing or has an invalid required field {field!r}.",
            ) from None

    async def list_models(self) -> ModelList:
        path = "/v1/models"
        return self._parse(ModelList, await self.request_json("GET", path), path)

    @staticmethod
    def _check_response_id(response_id: str) -> str:
        if not is_response_id(response_id):
            raise PerplexityError(
                "invalid_request",
                "A response id is 'resp_' followed by 1 to 100 letters, digits, '-' or '_'.",
            )
        return response_id

    async def create_run(self, body: dict[str, Any], *, background: bool) -> AgentRun:
        """``POST /v1/agent``. A synchronous run (``background`` false) gets the agent read
        timeout; a background submit returns at once and keeps the general one."""
        path = "/v1/agent"
        data = await self.request_json(
            "POST", path, json=body, timeout=None if background else self._agent_timeout
        )
        return self._parse(AgentRun, data, path)

    async def probe_effort(self, model: str, level: str | None) -> AgentRun:
        """``POST /v1/agent`` with a tiny prompt and ``reasoning.effort`` ``level`` (the control
        passes ``None`` and sends no ``reasoning``): one attempt and a 30 s limit, never stored.

        A 429 is reported at once instead of slept on: the matrix probe is a background round
        and a retry sleep would stall it (the same exception as the Decisions classifier)."""
        path = "/v1/agent"
        body: dict[str, Any] = {
            "model": model,
            "input": PROBE_INPUT,
            "store": False,
            "max_output_tokens": PROBE_MAX_OUTPUT_TOKENS,
        }
        if level is not None:
            body["reasoning"] = {"effort": level}
        data = await self.request_json("POST", path, json=body, timeout=PROBE_TIMEOUT, attempts=1)
        return self._parse(AgentRun, data, path)

    async def probe_input(self, model: str, kind: str) -> AgentRun:
        """``POST /v1/agent`` with one fixed tiny attachment (``kind`` is ``image`` or
        ``document``): one attempt, 30 s, ``store`` false, ``max_output_tokens`` 150, no tools.
        A 429 is reported at once, like ``probe_effort``."""
        path = "/v1/agent"
        body = probe_input_body(model, kind, PROBE_INPUT_MAX_OUTPUT_TOKENS)
        data = await self.request_json("POST", path, json=body, timeout=PROBE_TIMEOUT, attempts=1)
        return self._parse(AgentRun, data, path)

    async def get_run(self, response_id: str) -> AgentRun:
        """``GET /v1/agent/{id}``: a run's current snapshot (retried like any read)."""
        self._check_response_id(response_id)
        data = await self.request_json("GET", f"/v1/agent/{response_id}")
        return self._parse(AgentRun, data, "/v1/agent/{id}")

    async def cancel_run(self, response_id: str) -> CancelResponse:
        """``POST /v1/agent/{id}/cancel`` (never replayed; the 400 for an unknown run and for a
        finished one is the same, so the caller must fetch first, design D9)."""
        self._check_response_id(response_id)
        data = await self.request_json("POST", f"/v1/agent/{response_id}/cancel")
        return self._parse(CancelResponse, data, "/v1/agent/{id}/cancel")

    async def search(self, body: dict[str, Any]) -> SearchResponse:
        """``POST /search`` (never replayed after a response other than 429: it is billed)."""
        path = "/search"
        return self._parse(SearchResponse, await self.request_json("POST", path, json=body), path)

    async def decide(
        self, body: dict[str, Any], *, attempts: int | None = None
    ) -> DecisionsResponse:
        """``POST /v1/decisions`` (billed: never replayed after a response other than 429)."""
        path = "/v1/decisions"
        data = await self.request_json("POST", path, json=body, attempts=attempts)
        return self._parse(DecisionsResponse, data, path)

    async def embed(self, body: dict[str, Any]) -> EmbeddingsResponse:
        """``POST /v1/embeddings`` (billed: never replayed after a response other than 429)."""
        path = "/v1/embeddings"
        data = await self.request_json("POST", path, json=body)
        return self._parse(EmbeddingsResponse, data, path)

    async def orchestrator_complete(self, body: dict[str, Any]) -> OrchestratorCall:
        """``POST /orchestrator/v1/chat/completions`` (billed: never replayed after a response
        other than 429, or after a timeout once sent). Non-streaming, with the Agent read timeout
        because a reasoning model with a large ``max_tokens`` can exceed the general one. 402 is
        ``forbidden`` for this API only. Returns the tolerant response and its diagnostic
        headers."""
        path = f"{ORCHESTRATOR_PREFIX}/chat/completions"
        headers: dict[str, str] = {}

        def keep(response: httpx2.Response) -> None:
            headers.update(
                (name.lower(), value)
                for name, value in response.headers.items()
                if name.lower() == "x-request-id"
                or name.lower().startswith(_ORCHESTRATOR_HEADER_PREFIXES)
            )

        data = await self.request_json(
            "POST",
            path,
            json=body,
            timeout=self._agent_timeout,
            on_response=keep,
            status_categories=ORCHESTRATOR_STATUS_CATEGORIES,
        )
        return OrchestratorCall(self._parse(OrchestratorResponse, data, path), headers)

    async def list_orchestrator_models(self) -> OrchestratorListing:
        """``GET /orchestrator/v1/models``: the models the key's usage tier can call, with base
        pricing (free; retried like any read). ``data`` must be a list; an entry without a text
        ``id`` is skipped and logged, so one odd entry never hides the rest."""
        path = f"{ORCHESTRATOR_PREFIX}/models"
        body = await self.request_json(
            "GET", path, status_categories=ORCHESTRATOR_STATUS_CATEGORIES
        )
        entries = body.get("data") if isinstance(body, dict) else None
        if not isinstance(entries, list):
            raise PerplexityError(
                "unexpected_response",
                f"{path} response is missing or has an invalid required field 'data'.",
            )
        kept = [e for e in entries if isinstance(e, dict) and isinstance(e.get("id"), str)]
        if len(kept) != len(entries):
            logger.warning(
                "orchestrator listing: %d of %d entries have no text id and were skipped",
                len(entries) - len(kept),
                len(entries),
            )
        return self._parse(OrchestratorListing, {**body, "data": kept}, path)
