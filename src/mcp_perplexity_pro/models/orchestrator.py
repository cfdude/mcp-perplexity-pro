"""Orchestrator API payloads (shapes from ``tests/fixtures/orchestrator_*``).

Parsing is tolerant, like every billed API here: ``choices``, ``usage``, ``model`` and ``id`` are
kept as received and optional, so a billed 200 with an odd body is never lost to a schema quibble.
``orchestrator.digest`` and ``orchestrator.orchestrator_usage`` own every judgment about a value.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict


class OrchestratorResponse(BaseModel):
    """``POST /orchestrator/v1/chat/completions`` 200 body."""

    model_config = ConfigDict(extra="allow")

    id: Any = None
    model: Any = None
    choices: Any = None
    usage: Any = None


class OrchestratorModel(BaseModel):
    """One ``GET /orchestrator/v1/models`` entry: the id and the base ``pricing`` as received."""

    model_config = ConfigDict(extra="allow")

    id: str
    pricing: Any = None


class OrchestratorListing(BaseModel):
    """The listing with every entry that has a text ``id`` (the client skips and logs the rest)."""

    model_config = ConfigDict(extra="allow")

    data: list[OrchestratorModel]
