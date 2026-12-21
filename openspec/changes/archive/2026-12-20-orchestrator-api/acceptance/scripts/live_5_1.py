#!/usr/bin/env python3
"""orchestrator-api task 5.1: live acceptance through run_complete.

Reads PERPLEXITY_API_KEY from the environment (never printed or written); outputs pass through
redact_text. Own temporary data dir. Stops at COST_STOP. Run from the repo root:

    PERPLEXITY_API_KEY=... uv run python openspec/changes/orchestrator-api/acceptance/scripts/live_5_1.py
"""

import asyncio
import json
import os
import sys
import tempfile
import uuid
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import httpx2
from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT / "src"))

from mcp_perplexity_pro.client import PerplexityClient  # noqa: E402
from mcp_perplexity_pro.errors import PerplexityError  # noqa: E402
from mcp_perplexity_pro.orchestrator import build_request, run_complete, tier_report  # noqa: E402
from mcp_perplexity_pro.redaction import redact_text  # noqa: E402
from mcp_perplexity_pro.settings import Settings  # noqa: E402
from mcp_perplexity_pro.storage.engine import create_engine_for  # noqa: E402
from mcp_perplexity_pro.storage.migrate import migrate  # noqa: E402

OUT = ROOT / "openspec/changes/orchestrator-api/acceptance"
COST_STOP = Decimal("0.10")
LUNA = "openai/gpt-6-luna"
WITH_LONG = os.environ.get("LONG_CONTEXT") == "1"


async def main() -> None:
    data = Path(tempfile.mkdtemp(prefix="pplx-orch-5-1-"))
    cfg = Settings(api_key=os.environ["PERPLEXITY_API_KEY"], data_dir=data, max_attempts=2)
    migrate(cfg)
    engine = create_engine_for(cfg)
    http = httpx2.AsyncClient(timeout=httpx2.Timeout(150.0))
    client = PerplexityClient(cfg, http=http)
    app = SimpleNamespace(settings=cfg, client=client, engine=engine)
    spent = Decimal(0)
    report: dict = {}

    async def step(name, body, project=None):
        nonlocal spent
        if spent >= COST_STOP:
            report[name] = {"skipped": "cost stop"}
            return
        try:
            r = await run_complete(app, tool="acceptance_orchestrator", project=project, body=body)
            if r.cost_usd:
                spent += Decimal(r.cost_usd)
            d = r.digest
            report[name] = {
                "status": r.status, "model": d.model, "finish": d.finish_reason,
                "usage": d.usage, "cost_usd": r.cost_usd, "cost_source": r.cost_source,
                "autoroute": {"outcome": d.outcome, "route": d.route, "confidence": d.confidence, "effort": d.effort},
                "latency_ms": r.latency_ms,
            }
        except PerplexityError as e:
            report[name] = {"error": f"[{e.category}] {redact_text(str(e))[:300]}"}

    msg = lambda t: [{"role": "user", "content": t}]  # noqa: E731
    await step("a_direct", build_request(model=LUNA, messages=msg("Reply with the single word ok."), max_tokens=64))
    routing = {
        "default_model": LUNA,
        "routes": [{"name": "code_review", "description": "Reviewing or writing code", "model": LUNA}],
    }
    await step("b_auto_custom_routing", build_request(model="perplexity/auto", messages=msg("Say hi in one word."), max_tokens=64, routing=routing))
    big = "The quick brown fox jumps over the lazy dog. " * 700 + f" nonce {uuid.uuid4()}"
    cache_body = build_request(model=LUNA, messages=msg(big + "\nReply with the single word ok."), max_tokens=64, prompt_cache_key=f"acc-{uuid.uuid4()}")
    await step("c1_cache_first", cache_body)
    await step("c2_cache_repeat", cache_body)
    await step("d_tier_402", build_request(model="anthropic/claude-opus-5-5", messages=msg("hi"), max_tokens=16))
    if WITH_LONG:
        long_text = ("lorem ipsum dolor sit amet consectetur " * int(os.environ.get("LONG_REPEAT", "8200"))) + f" nonce {uuid.uuid4()}"
        await step("e_long_context", build_request(model=LUNA, messages=msg(long_text + "\nReply with the single word ok."), max_tokens=16))

    async with engine.connect() as conn:
        rows = (await conn.execute(text(
            "SELECT tool, api, model, preset, status, input_tokens, output_tokens, cache_read_tokens,"
            " cache_creation_tokens, cost_nano_usd, cost_source, price_table FROM usage_events ORDER BY id"))).fetchall()
    report["events"] = [dict(r._mapping) for r in rows]
    report["sum_cost_nano"] = sum(r["cost_nano_usd"] or 0 for r in report["events"])
    listing = await client.list_orchestrator_models()
    rep = tier_report(listing)
    report["tier_report"] = {"tier_min": rep.tier_min, "tier_max": rep.tier_max, "callable": len(rep.callable), "unknown": list(rep.unknown)[:10]} if hasattr(rep, "tier_min") else str(rep)[:500]
    report["data_dir"] = str(data)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "live-5-1.json").write_text(redact_text(json.dumps(report, indent=2, default=str)))
    print(redact_text(json.dumps(report, indent=2, default=str)))
    await http.aclose()
    await engine.dispose()


asyncio.run(main())
