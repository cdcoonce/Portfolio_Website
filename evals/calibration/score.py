"""Score a human- or reviewer-labeled calibration sheet against the sampler's key.

Compares the judge's verdicts with the reviewer's, item by item, and reports raw
counts, per-side agreement with Wilson intervals, a noisy inverse-probability
weighted estimate for latest-prompt strata, and every disagreement.

Usage: ``uv run python -m evals.calibration.score --labels <sheet.md> [--key sample_key.json]``.
Exit code 2 means the labels are incomplete or inconsistent with the key.
"""

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

OUT_DIR = Path(__file__).resolve().parent
DEFAULT_KEY = OUT_DIR / "sample_key.json"
SMALL_N = 10
Z95 = 1.96

_HEADING = re.compile(r"^##\s+\d+\.\s+(item-[0-9a-f]+)\s*$", re.MULTILINE)
_VERDICT = re.compile(r"^human_verdict:[ \t]*(.*)$", re.MULTILINE)
_NOTE = re.compile(r"^note:[ \t]*(.*)$", re.MULTILINE)
_CONCERN = re.compile(r"^concern:[ \t]*(.*)$", re.MULTILINE)


class LabelError(Exception):
    """The labels cannot be scored; carries the ids at fault."""

    def __init__(self, problems: dict[str, list[str]]) -> None:
        self.problems = problems
        super().__init__("; ".join(f"{k}: {', '.join(v)}" for k, v in problems.items()))


def wilson(k: int, n: int, z: float = Z95) -> tuple[float, float]:
    """Wilson score interval for ``k`` successes in ``n`` trials."""
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def _last(pattern: re.Pattern[str], text: str) -> str | None:
    found = pattern.findall(text)
    return found[-1].strip() if found else None


def parse_sheet(text: str) -> tuple[str, dict[str, dict[str, Any]], list[str]]:
    """Return (first header line, id -> fields, duplicated ids)."""
    matches = list(_HEADING.finditer(text))
    first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    entries: dict[str, dict[str, Any]] = {}
    dupes: list[str] = []
    for idx, m in enumerate(matches):
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        section = text[m.end() : end]
        item_id = m.group(1)
        if item_id in entries:
            if item_id not in dupes:
                dupes.append(item_id)
            continue
        entries[item_id] = {
            "verdict": _last(_VERDICT, section) or "",
            "note": _last(_NOTE, section) or "",
            "concern": _last(_CONCERN, section) or "",
        }
    return first, entries, dupes


def _has_concern(concern: str) -> bool:
    return concern.strip().rstrip(".").lower() not in ("", "none", "n/a", "no")


def _interval_text(k: int, n: int) -> str:
    lo, hi = wilson(k, n)
    text = f"{k} of {n}  (Wilson 95%: {lo:.0%} to {hi:.0%})"
    if n < SMALL_N:
        text += f"  [small n ({n} < {SMALL_N}): interval is very wide, read with care]"
    return text


def score(sheet_text: str, key: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Score a sheet against a key. Raises ``LabelError`` if it cannot be scored."""
    header, entries, dupes = parse_sheet(sheet_text)
    problems: dict[str, list[str]] = {}
    unknown = sorted(i for i in entries if i not in key)
    unlabeled = sorted(i for i in key if i not in entries or not entries[i]["verdict"])
    invalid = sorted(
        i
        for i in key
        if i in entries
        and entries[i]["verdict"]
        and entries[i]["verdict"].strip().lower() not in ("pass", "fail")
    )
    for name, ids in (
        ("unlabeled", unlabeled),
        ("invalid verdict", invalid),
        ("not in key", unknown),
        ("duplicated", sorted(dupes)),
    ):
        if ids:
            problems[name] = ids
    if problems:
        raise LabelError(problems)

    rows: list[dict[str, Any]] = []
    for item_id in sorted(key, key=lambda i: key[i].get("number", 0)):
        meta, ent = key[item_id], entries[item_id]
        rows.append(
            {
                "id": item_id,
                "dataset": meta["dataset"],
                "case_id": meta["case_id"],
                "category": meta["category"],
                "judge": meta["judge_verdict"].lower(),
                "reviewer": ent["verdict"].strip().lower(),
                "judge_reasoning": meta.get("judge_reasoning", ""),
                "note": ent["note"],
                "concern": ent["concern"],
                "older_prompt": bool(meta.get("older_prompt")),
                "length_capped": bool(meta.get("length_capped")),
                "probability": float(meta["inclusion_probability"]),
                "stratum": meta.get("stratum", ""),
            }
        )

    table = {j: {r: 0 for r in ("pass", "fail")} for j in ("pass", "fail")}
    for row in rows:
        table[row["judge"]][row["reviewer"]] += 1

    def agree(subset: list[dict[str, Any]]) -> dict[str, int]:
        return {"k": sum(r["judge"] == r["reviewer"] for r in subset), "n": len(subset)}

    fails = [r for r in rows if r["judge"] == "fail"]
    latest = [r for r in rows if not r["older_prompt"]]
    weights = [(1 / r["probability"], r["judge"] == r["reviewer"]) for r in latest]
    total_w = sum(w for w, _ in weights)
    weighted = sum(w for w, a in weights if a) / total_w if total_w else None

    disagreements = [r for r in rows if r["judge"] != r["reviewer"]]
    concerned = [r for r in rows if r["judge"] == r["reviewer"] and _has_concern(r["concern"])]
    return {
        "labels_header": header,
        "n_items": len(rows),
        "table": table,
        "agreement_judge_fail": agree(fails),
        "agreement_judge_fail_latest": agree([r for r in fails if not r["older_prompt"]]),
        "agreement_judge_fail_older": agree([r for r in fails if r["older_prompt"]]),
        "agreement_judge_pass": agree([r for r in rows if r["judge"] == "pass"]),
        "weighted_agreement_latest": {"estimate": weighted, "n_items": len(latest)},
        "n_older_excluded": len(rows) - len(latest),
        "disagreements": disagreements,
        "agreements_with_concern": concerned,
    }


def _row_text(r: dict[str, Any]) -> list[str]:
    flags = f"older_prompt={r['older_prompt']}, length_capped={r['length_capped']}"
    return [
        f"- {r['id']}  {r['dataset']}/{r['case_id']}  category={r['category']}",
        f"    judge={r['judge'].upper()}  reviewer={r['reviewer'].upper()}  {flags}",
        f"    judge reasoning: {r['judge_reasoning']}",
        f"    reviewer note: {r['note'] or '(none)'}",
        f"    concern: {r['concern'] or '(none)'}",
    ]


def render(result: dict[str, Any]) -> str:
    """Render the human-readable report."""
    t = result["table"]
    out: list[str] = []
    if result["labels_header"]:
        out.append(f"Labels: {result['labels_header']}")
    out += [
        f"Items scored: {result['n_items']}",
        "",
        "Judge verdict x reviewer verdict (counts)",
        "                  reviewer PASS  reviewer FAIL",
        f"  judge PASS      {t['pass']['pass']:>13}  {t['pass']['fail']:>13}",
        f"  judge FAIL      {t['fail']['pass']:>13}  {t['fail']['fail']:>13}",
        "",
        "Agreement (reviewer matches judge)",
        f"  judge FAIL, all:     {_interval_text(**result['agreement_judge_fail'])}",
        f"    latest prompt:     {_interval_text(**result['agreement_judge_fail_latest'])}",
        f"    older prompt:      {_interval_text(**result['agreement_judge_fail_older'])}",
        f"  judge PASS:          {_interval_text(**result['agreement_judge_pass'])}",
        "",
    ]
    w = result["weighted_agreement_latest"]
    if w["estimate"] is None:
        out.append("Weighted agreement (latest-prompt strata): no latest-prompt items.")
    else:
        out.append(
            f"Weighted agreement, latest-prompt strata only: {w['estimate']:.0%} "
            f"(NOISY; rests on {w['n_items']} items, inverse-probability weights)"
        )
    out.append(
        f"  {result['n_older_excluded']} older-prompt items are excluded: they have no "
        "matching PASS population."
    )
    out += ["", f"Disagreements ({len(result['disagreements'])})"]
    for r in result["disagreements"]:
        out += _row_text(r)
    out += ["", f"Agreements where the reviewer raised a concern ({len(result['agreements_with_concern'])})"]
    for r in result["agreements_with_concern"]:
        out += _row_text(r)
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--labels", type=Path, required=True)
    parser.add_argument("--key", type=Path, default=DEFAULT_KEY)
    parser.add_argument("--json", type=Path, default=None, dest="json_out")
    args = parser.parse_args(argv)
    key = json.loads(args.key.read_text(encoding="utf-8"))
    try:
        result = score(args.labels.read_text(encoding="utf-8"), key)
    except LabelError as err:
        for name, ids in err.problems.items():
            print(f"error: {name}: {', '.join(ids)}", file=sys.stderr)
        return 2
    print(render(result), end="")
    if args.json_out:
        args.json_out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
