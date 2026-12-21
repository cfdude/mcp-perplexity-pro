---
name: spec-counts-from-one-capture-go-stale
kind: process-failure
trigger: Writing a spec scenario or a test that states a COUNT or a closed list of an external vendor's data (models on a page, entries in a listing) taken from one capture, when the vendor's page and the live API are two different sources.
cost: In orchestrator-api the spec hard-coded counts from a 2026-11-19 capture. By 2026-12-20 the live listing held 58 entries against the page's 48 text models (10 ids the page's text tables do not hold: nine image and video ids and `openai/gpt-5`). The drift was caught only because Gate 1 re-fetched the live page; task 1.2 then stopped until the spec was amended (`b4b08ac`), so one dependent chain of seven tasks waited on a coordinator round trip.
enforced_in: `tests/test_pricing_orchestrator_table.py` (the table is pinned to the recorded page, with each set compared by equality to the page's ids, never to a typed number), `tests/test_orchestrator_tier_report.py` (listing ids partition into text, non-text and unknown), and `tests/test_pricing_orchestrator_live.py` (the live tripwire that re-fetches the page and the listing; run with `-m live`); the spec scenarios now name the page's text models instead of a count.
---

State a vendor fact as a relation to a recorded fixture ("the table's ids equal the page's text
model ids") and never as a typed number. A count copied from a capture is a claim about the
capture's day, and it fails silently the first time the vendor adds a row. Re-fetch the live
source before the spec is frozen, and keep a live-marked test that does so on demand.

Related: `docs-lie-probe-the-api-first.md` covers the docs disagreeing with the API on one day;
this one covers a correct capture going stale afterwards.
