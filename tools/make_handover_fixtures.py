"""Write the handover test files under tests/data/handover from ai-handover itself.

    python tools/make_handover_fixtures.py --ai-handover-tests path/to/ai-handover/tests

Needs ai-handover installed (its design must be the one the classes were generated from) and its tests folder for
fill.py. Each file holds an input handover and what ai-handover makes of it (state_from_doc, then build_doc), so CI
can check loading and writing without ai-handover. Validation is not stored: problems() calls ai-handover, and
tests/test_handover_parity.py compares it live where ai-handover is installed.
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "tests" / "data" / "handover"
NOW = "2026-12-16T00:00:00Z"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ai-handover-tests", required=True, help="folder with ai-handover's fill.py")
    args = ap.parse_args()
    sys.path.insert(0, args.ai_handover_tests)
    from ai_handover import core
    from fill import fill

    design = core.load_design()

    def raw(form: str, values: dict) -> dict:
        return {"apiVersion": core.API, "kind": "Handover", "metadata": {"form": form}, "sections": values}

    cases = {f"fill-{form}{'-bad' if bad else ''}": raw(form, fill(design, form, bad)["values"])
             for form in ("ml", "genai") for bad in (False, True)}
    cases["built-genai"] = core.build_doc(core.state_from_doc(cases["fill-genai"], design)[0], design, NOW)
    cases["blank-ml"] = core.build_doc(core.blank_state(design, "ml"), design, NOW)
    cases["empty-genai"] = raw("genai", {})
    odd = copy.deepcopy(cases["built-genai"])
    odd["sections"]["no_such_section"] = {"a": 1}
    odd["sections"]["project"]["no_such_input"] = "kept"
    odd["sections"]["purpose"]["pattern"] = ["Chat assistant", "Something else"]
    odd["sections"]["project"]["go_live"] = "20/11/2026"
    odd["unmapped"] = {"older": {"q": 2}}
    cases["odd-inputs"] = odd

    OUT.mkdir(parents=True, exist_ok=True)
    states = {}
    for name, doc in cases.items():
        state, _ = core.state_from_doc(copy.deepcopy(doc), design)
        states[name] = state
        built = core.build_doc(state, design, NOW)
        sid = core.system_id(state)
        given = str((doc["sections"].get("project") or {}).get("system_id") or "")
        out = {"design": design["design"]["version"], "input": doc,
               "expected": {"sections": built["sections"], "unmapped": built.get("unmapped")},
               "generated_system_id": sid if sid != given else None}
        (OUT / f"{name}.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    diffs = []
    for a, b in (("fill-ml", "fill-ml-bad"), ("fill-ml", "fill-genai"), ("fill-genai-bad", "fill-ml"), ("built-genai", "odd-inputs")):
        diffs.append({"old": a, "new": b, "changed": sorted(x["key"] for x in core.changed_fields(states[a], states[b], design))})
    (OUT / "diffs.json").write_text(json.dumps(diffs, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {len(cases) + 1} files to {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
