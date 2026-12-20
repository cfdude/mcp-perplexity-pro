"""Capture the Orchestrator models page and listing fixtures (orchestrator-api task 1.1).

Run deliberately, never from the test suite::

    uv run python tests/capture_orchestrator.py

It fetches the public documentation page and, with a key, ``GET /orchestrator/v1/models`` (free),
on the same day, and writes ``tests/fixtures/orchestrator_models_page.json`` and
``orchestrator_models_200.json`` with their ``.meta.json`` sidecars. The key is read in-process,
from ``PERPLEXITY_API_KEY`` or, failing that, from the gitignored ``ecosystem.config.cjs``; it is
never printed or written. Both payloads are key-scanned BEFORE any file is written.
"""

import json
import os
import re
import sys
from datetime import date
from pathlib import Path

import httpx2
from fixture_support import FIXTURE_DIR, find_key_shapes
from orchestrator_page import PAGE_URL, extract_model_page, parse_models

LISTING_URL = "https://api.perplexity.ai/orchestrator/v1/models"
ROOT = Path(__file__).resolve().parent.parent
KEPT_HEADERS = ("x-request-id", "retry-after")


def read_key() -> str:
    key = os.environ.get("PERPLEXITY_API_KEY")
    if key:
        return key
    config = (ROOT / "ecosystem.config.cjs").read_text()
    match = re.search(r"PERPLEXITY_API_KEY['\"]?\s*:\s*['\"]([^'\"]+)['\"]", config)
    if match is None:
        raise SystemExit("no PERPLEXITY_API_KEY in the environment or ecosystem.config.cjs")
    return match.group(1)


def kept_headers(response: httpx2.Response) -> dict[str, str]:
    return {
        k: v
        for k, v in sorted(response.headers.items())
        if k in KEPT_HEADERS or k.startswith(("x-ratelimit-", "x-perplexity-autoroute-"))
    }


def write(name: str, payload: object, meta: dict) -> None:
    (FIXTURE_DIR / f"{name}.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    )
    (FIXTURE_DIR / f"{name}.meta.json").write_text(json.dumps(meta, indent=2) + "\n")


def main() -> int:
    today = date.today().isoformat()
    with httpx2.Client(follow_redirects=True, timeout=30) as http:
        page = http.get(PAGE_URL)
        page.raise_for_status()
        listing = http.get(LISTING_URL, headers={"Authorization": f"Bearer {read_key()}"})
        listing.raise_for_status()

    excerpt = extract_model_page(page.text)
    parse_models(
        excerpt["tabs"]
    )  # refuses a page this parser cannot read, before anything is written
    page_payload = {"source": PAGE_URL, **excerpt}
    listing_payload = listing.json()
    units = sorted({str(m.get("pricing", {}).get("unit")) for m in listing_payload["data"]})

    for name, payload in (("page", page_payload), ("listing", listing_payload)):
        hits = find_key_shapes(json.dumps(payload))
        if hits:
            raise SystemExit(
                f"the {name} payload contains key-shaped strings: {hits}; nothing written"
            )

    write(
        "orchestrator_models_page",
        page_payload,
        {
            "endpoint": "/docs/orchestrator/models.md",
            "method": "GET",
            "http_status": page.status_code,
            "capture_date": today,
            "content_type": page.headers.get("content-type", "text/markdown"),
            "scrubbed": "nothing: public documentation page, no account-specific values",
            "note": "Excerpt, not the whole page: the text-model table of each vendor tab and the "
            "prose notes of each tab, verbatim without the quote prefix; the Image Models and "
            "Video Models tables are excluded and only their model ids are kept under "
            "excluded_non_text_models. Written by tests/capture_orchestrator.py "
            "(extract_model_page in tests/orchestrator_page.py), never by hand.",
        },
    )
    write(
        "orchestrator_models_200",
        listing_payload,
        {
            "endpoint": "/orchestrator/v1/models",
            "method": "GET",
            "http_status": listing.status_code,
            "capture_date": today,
            "content_type": "application/json",
            "scrubbed": "nothing: no account-specific values were present",
            "note": "Request headers and the API key are never recorded. response_headers lists "
            "only x-request-id, retry-after, x-ratelimit-* and x-perplexity-autoroute-*.",
            "request_note": "tier 1 account; lists only the models the tier can call. Written by "
            "tests/capture_orchestrator.py on the same day as orchestrator_models_page.json.",
            "pricing_units_seen": units,
            "response_headers": kept_headers(listing),
        },
    )
    print(f"captured {today}: {len(listing_payload['data'])} listed models, units {units}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
