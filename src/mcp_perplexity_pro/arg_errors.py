"""Plain-language text for a tool call whose arguments failed schema validation.

FastMCP raises a pydantic ``ValidationError`` whose text echoes every input value and links to
pydantic's documentation. This module builds one sentence per problem from the pydantic error
*locations and types* and the tool's input schema, and never reads an input value: values can be
huge or secret. Pure: no FastMCP, no I/O.
"""

import difflib
import re
from collections.abc import Mapping, Sequence
from typing import Any

from mcp_perplexity_pro.redaction import redact_text

MAX_SENTENCES = 8
MAX_SCAN = 2000  # characters of a name read before redaction
MAX_NAME = 40  # an argument name comes from the caller: cut and cleaned before it is shown
MAX_DESCRIPTION = 160
# The ONE argument that carries a call's text, in the order a tool is likely to name it.
MAIN_ARGUMENTS = ("query", "message", "text", "prompt")
# Names an agent tries for that argument (the OpenAI and 1.x styles included).
ALIASES = frozenset(
    {"messages", "message", "prompt", "question", "query", "input", "text", "q", "content"}
)
_UNSAFE = re.compile(r"[^A-Za-z0-9_.\-\[\]]")
_LOC_LINE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.\-\[\]]*$")
_BARE_TYPES = {
    "string": "string",
    "integer": "whole number",
    "number": "number",
    "boolean": "true or false",
    "object": "object",
    "array": "list",
    "null": "null",
}


def clean(name: object, secrets: tuple[str, ...] = ()) -> str:
    """An argument name made safe to show: secrets and key-shaped tokens removed FIRST (a cut
    first could leave a recognisable key prefix), unusual characters become ``?``, long ones are
    cut."""
    text = _UNSAFE.sub("?", redact_text(str(name)[:MAX_SCAN], secrets))
    return text[:MAX_NAME] + ("..." if len(text) > MAX_NAME else "")


def _resolve(node: Any, defs: Mapping[str, Any]) -> Any:
    if isinstance(node, Mapping) and isinstance(node.get("$ref"), str):
        return defs.get(node["$ref"].rsplit("/", 1)[-1], {})
    return node


def _type_phrase(node: Any, defs: Mapping[str, Any]) -> str:
    """What the schema says an argument must be, e.g. ``a string or a list of strings``."""
    node = _resolve(node, defs)
    if not isinstance(node, Mapping):
        return "a valid value"
    if "enum" in node and isinstance(node["enum"], list) and node["enum"]:
        return "one of " + ", ".join(f"`{clean(v)}`" for v in node["enum"][:8])
    options = node.get("anyOf") or node.get("oneOf")
    if isinstance(options, list):
        phrases = [
            _type_phrase(o, defs)
            for o in options
            if not (isinstance(o, Mapping) and o.get("type") == "null")
        ]
        unique = list(dict.fromkeys(phrases))
        return " or ".join(unique) if unique else "a valid value"
    kind = node.get("type")
    if kind == "array":
        item = _resolve(node.get("items"), defs)
        item_kind = item.get("type") if isinstance(item, Mapping) else None
        if item_kind in ("string", "integer", "number", "boolean", "object"):
            plural = {"string": "strings", "integer": "whole numbers", "number": "numbers"}
            return f"a list of {plural.get(item_kind, item_kind + 's')}"
        return "a list"
    if isinstance(kind, str) and kind in _BARE_TYPES:
        word = _BARE_TYPES[kind]
        return word if word in ("true or false", "null") else f"a {word}"
    return "a valid value"


def _property(schema: Mapping[str, Any], name: str) -> Any:
    props = schema.get("properties")
    return props.get(name) if isinstance(props, Mapping) else None


def _description(prop: Any) -> str:
    text = prop.get("description") if isinstance(prop, Mapping) else None
    if not isinstance(text, str) or not text.strip():
        return ""
    text = " ".join(text.split())
    return text[:MAX_DESCRIPTION] + ("..." if len(text) > MAX_DESCRIPTION else "")


def main_argument(schema: Mapping[str, Any]) -> str | None:
    props = schema.get("properties")
    if not isinstance(props, Mapping):
        return None
    return next((name for name in MAIN_ARGUMENTS if name in props), None)


def _suggestion(name: str, schema: Mapping[str, Any], given: frozenset[str]) -> str | None:
    """A real argument the caller probably meant: the alias table first, then a close match."""
    props = schema.get("properties")
    if not isinstance(props, Mapping):
        return None
    main = main_argument(schema)
    if name.lower() in ALIASES and main:
        return main if main not in given else None  # an alias never falls through to fuzzy
    candidates = [p for p in props if p not in given]
    close = difflib.get_close_matches(name.lower(), candidates, n=1, cutoff=0.6)
    return close[0] if close else None


def _unknown(
    tool: str,
    name: str,
    schema: Mapping[str, Any],
    given: frozenset[str],
    secrets: tuple[str, ...] = (),
) -> str:
    shown = clean(name, secrets)
    out = f"Unknown argument `{shown}`: {tool} does not take it."
    suggestion = _suggestion(name, schema, given)
    if suggestion:
        out += f" Did you mean `{suggestion}`?"
    if tool == "perplexity_ask" and name == "messages":
        out += (
            " perplexity_ask takes ONE `query` string; for a multi-turn conversation use "
            "perplexity_chat (action `send` with a `message`; the first send also needs a "
            "`title`, later sends pass the `chat_id`)."
        )
    return out


_LIMITS = {
    "string_too_long": "is too long",
    "too_long": "has too many items",
    "string_too_short": "is too short",
    "too_short": "has too few items",
    "greater_than": "is too small",
    "greater_than_equal": "is too small",
    "less_than": "is too large",
    "less_than_equal": "is too large",
}
_TYPE_ERRORS = (
    "_type",
    "_parsing",
    "_from_float",
    "model_type",
    "dict_type",
    "is_instance_of",
    "union_tag_invalid",
)


def _limit_text(error: Mapping[str, Any]) -> str:
    ctx = error.get("ctx")
    if isinstance(ctx, Mapping):
        for key in ("max_length", "min_length", "gt", "ge", "lt", "le"):
            value = ctx.get(key)
            if isinstance(value, int | float) and not isinstance(value, bool):
                word = {
                    "max_length": "at most",
                    "min_length": "at least",
                    "gt": "above",
                    "ge": "at least",
                    "lt": "below",
                    "le": "at most",
                }[key]
                return f" ({word} {value})"
    return ""


def explain(
    tool: str,
    schema: Mapping[str, Any],
    errors: Sequence[Mapping[str, Any]],
    given: Sequence[str] = (),
    secrets: tuple[str, ...] = (),
) -> str | None:
    """One sentence per problem, or ``None`` when no error could be interpreted.

    ``errors`` is pydantic's ``ValidationError.errors()``; only each error's ``type``, ``loc`` and
    ``ctx`` limits are read, never ``input``. ``given`` is the call's argument NAMES.
    """
    defs = schema.get("$defs") if isinstance(schema.get("$defs"), Mapping) else {}
    given_set = frozenset(str(g) for g in given)
    sentences: list[str] = []
    seen: set[tuple[str, str]] = set()
    for error in errors:
        loc = error.get("loc")
        kind = error.get("type")
        if not isinstance(loc, Sequence) or isinstance(loc, str) or not loc:
            continue
        top = str(loc[0])
        key = (str(kind), top if kind != "unexpected_keyword_argument" else str(loc[-1]))
        is_type = isinstance(kind, str) and kind.endswith(_TYPE_ERRORS)
        if is_type:
            key = ("type", top)  # a union reports one error per branch: one sentence
        if key in seen:
            continue
        seen.add(key)
        prop = _property(schema, top)
        if kind == "missing_argument" or kind == "missing":
            desc = _description(prop)
            sentences.append(
                f"Missing required argument `{clean(top, secrets)}`"
                + (f" ({desc})." if desc else ".")
            )
        elif kind == "unexpected_keyword_argument":
            sentences.append(_unknown(tool, str(loc[-1]), schema, given_set, secrets))
        elif is_type and prop is not None:
            sentences.append(
                f"Argument `{clean(top, secrets)}` must be {_type_phrase(prop, defs)}."
            )
        elif kind in _LIMITS:
            path = ".".join(clean(p, secrets) for p in loc)
            sentences.append(f"Argument `{path}` {_LIMITS[kind]}{_limit_text(error)}.")
        elif kind in ("literal_error", "enum") and prop is not None:
            sentences.append(
                f"Argument `{clean(top, secrets)}` must be {_type_phrase(prop, defs)}."
            )
        else:
            sentences.append(f"Argument `{'.'.join(clean(p, secrets) for p in loc)}` is not valid.")
        if len(sentences) >= MAX_SENTENCES:
            break
    return " ".join(sentences) if sentences else None


def fallback(text: str, secrets: tuple[str, ...] = ()) -> str:
    """A plain sentence naming the argument paths of a validation text that carries no
    structured errors. Only the location lines are read; the rest (which quotes values) is not."""
    paths = [line.strip() for line in text.split("\n") if line and not line[0].isspace()]
    paths = [clean(p, secrets) for p in paths if _LOC_LINE.match(p) and " " not in p]
    if not paths:
        return "The arguments are not valid."
    shown = ", ".join(f"`{p}`" for p in dict.fromkeys(paths[:MAX_SENTENCES]))
    return f"These arguments are not valid: {shown}."
