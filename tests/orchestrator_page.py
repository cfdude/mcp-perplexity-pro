"""Read the model tables of Perplexity's Orchestrator models page (markdown).

The page (``docs/orchestrator/models.md``) is the reference for the Orchestrator price table in
``pricing.py`` (orchestrator-pricing-tiers, design D2). ``extract_model_page`` pulls the TEXT-model
tables out of the page text, one table per vendor tab, verbatim; ``parse_models`` turns those rows
into ``{id: {...}}`` with exact integer nano-USD per token. The recorded excerpt
(``fixtures/orchestrator_models_page.json``) and the live page go through the same two functions,
so a difference in either is a difference in prices and never in wording.

The Image Models and Video Models sections are priced per image or per second and are not text
models: their tables are excluded from the excerpt, and only their ids are recorded (under
``excluded_non_text_models``) so a test can prove none of them reached the price table.
"""

import re
from decimal import Decimal

PAGE_URL = "https://docs.perplexity.ai/docs/orchestrator/models.md"

_TAB = re.compile(r"^> \[tab\] (.+)$")
_MODEL_ID = re.compile(r"`([a-z0-9]+/[A-Za-z0-9._-]+)`")
_NON_TEXT_ID = re.compile(r"^\| \[`([a-z0-9]+/[A-Za-z0-9._-]+)`\]")
# "0.10 (≤100k) 0.50 (>100k)" or "2.00 (\<200k) 4.00 (≥200k)" or "8.00"
_RATE = re.compile(r"([0-9]+(?:\.[0-9]+)?)(?:\s*\(\\?([<>≤≥]=?)\s*([0-9]+)k\))?")
_PER_MILLION_TO_NANO_PER_TOKEN = Decimal(1000)  # dollars per 1M tokens -> nano-USD per token
EXPECTED_COLUMNS = (
    "Model",
    "Usage tier",
    "Context window",
    "Max output",
    "Input (\\$/1M)",
    "Output (\\$/1M)",
    "Cache read (\\$/1M)",
)


def extract_model_page(markdown: str) -> dict:
    """The text-model tables (one per vendor tab, verbatim without the quote prefix), the prose
    notes of each tab, and the ids of the image and video models the price table must exclude."""
    tabs: dict[str, dict[str, list[str]]] = {}
    excluded: list[str] = []
    current = None
    section = "text"
    for line in markdown.splitlines():
        if line.startswith("## "):
            heading = line[3:].strip()
            if heading in ("Image Models", "Video Models"):
                section = "non-text"
            elif section == "non-text":
                section = "done"  # Access by Usage Tier and later: nothing more to record
            current = None
            continue
        if section == "non-text":
            match = _NON_TEXT_ID.match(line)
            if match and match.group(1) not in excluded:
                excluded.append(match.group(1))
            continue
        if section != "text":
            continue
        tab = _TAB.match(line)
        if tab:
            current = tab.group(1).strip()
            tabs[current] = {"table": [], "notes": []}
        elif current and line.startswith("> |"):
            tabs[current]["table"].append(line[2:])
        elif current and line.startswith("> ") and line[2:].strip():
            tabs[current]["notes"].append(line[2:].strip())
    for name, tab_data in tabs.items():
        if len(tab_data["table"]) < 3:  # a header, a separator and at least one row
            raise ValueError(f"no model table in the {name!r} tab")
        header = [c.strip() for c in tab_data["table"][0].strip().strip("|").split("|")]
        if tuple(header) != EXPECTED_COLUMNS:
            raise ValueError(f"the {name!r} tab has columns {header}, expected {EXPECTED_COLUMNS}")
    if not tabs:
        raise ValueError("the page has no [tab] model tables")
    return {"tabs": tabs, "excluded_non_text_models": excluded}


def _nano(dollars: str) -> int:
    value = Decimal(dollars) * _PER_MILLION_TO_NANO_PER_TOKEN
    if value != value.to_integral_value():
        raise ValueError(f"{dollars} per 1M tokens is not a whole number of nano-USD per token")
    return int(value)


def parse_rate_cell(cell: str) -> dict:
    """One rate cell: ``{"base": nano}`` or ``{"base": nano, "long": nano, "boundary": ">272k"}``.

    The boundary is the long-context side of the cell as the page writes it, with ``≤``/``≥``
    spelled ``<=``/``>=`` and the markdown escape of ``<`` removed."""
    found = _RATE.findall(cell.replace("\\$", "$"))
    if len(found) == 1 and not found[0][1]:
        return {"base": _nano(found[0][0])}
    if len(found) != 2 or not found[0][1] or not found[1][1]:
        raise ValueError(f"cannot read the rate cell {cell!r}")
    (low_dollars, low_op, low_k), (high_dollars, high_op, high_k) = found
    if low_k != high_k:
        raise ValueError(f"the two sides of {cell!r} disagree on the threshold")
    normal = {"≤": "<=", "≥": ">="}
    low_op, high_op = normal.get(low_op, low_op), normal.get(high_op, high_op)
    if (low_op, high_op) not in {("<=", ">"), ("<", ">=")}:
        raise ValueError(f"the boundary of {cell!r} is not one of the page's known pairs")
    return {
        "base": _nano(low_dollars),
        "long": _nano(high_dollars),
        "boundary": f"{high_op}{high_k}k",
    }


def parse_models(tabs: dict[str, dict[str, list[str]]]) -> dict[str, dict]:
    """``{model id: {"tier": int, "input": rate, "output": rate, "cache_read": rate}}`` where each
    rate is ``parse_rate_cell``'s mapping. A duplicate id is an error."""
    models: dict[str, dict] = {}
    for tab in tabs.values():
        for row in tab["table"][2:]:
            cells = [c.strip() for c in row.strip().strip("|").split("|")]
            model, tier, _context, _max_out, input_cell, output_cell, cache_cell = cells
            ids = _MODEL_ID.findall(model)
            if len(ids) != 1:
                raise ValueError(f"no model id in {model!r}")
            if ids[0] in models:
                raise ValueError(f"{ids[0]} appears twice on the page")
            match = re.fullmatch(r"Tier (\d+)", tier)
            if match is None:
                raise ValueError(f"cannot read the tier {tier!r} of {ids[0]}")
            models[ids[0]] = {
                "tier": int(match.group(1)),
                "input": parse_rate_cell(input_cell),
                "output": parse_rate_cell(output_cell),
                "cache_read": parse_rate_cell(cache_cell),
            }
    return models
