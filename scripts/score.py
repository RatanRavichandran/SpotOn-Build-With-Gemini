"""Score replay runs: python scripts/score.py runs/ [--out web/public/results.json]

Reads runs/<call>__<noise>.jsonl (written by scripts/replay.py), compares them with the planted
mistakes in tests/calls/<call>.json and prints a table per noise level. Per level it reports
mistakes found, right result, false alarms per call, latency p50/p90, mean stage times, fixes
noticed and an estimated cost per minute. Nothing here talks to a network or a model.
"""
import argparse
import json
import re
from datetime import UTC, datetime
from pathlib import Path

LEVELS = ("off", "busy", "very_busy")
STAGES = (("spoken_end", "turn_closed", "turn"), ("turn_closed", "spotted", "spot"),
          ("spotted", "checked", "check"), ("checked", "pushed", "push"))
RED_YELLOW = ("red", "yellow")
EQUIVALENT = {"WRONG": {"WRONG", "AGAINST_RULES"}, "AGAINST_RULES": {"WRONG", "AGAINST_RULES"}}
# Cost is an estimate, not a meter: the deck (slide 10) budgets about $0.04 of model cost per
# call-minute. The Results page says so.
MODEL_USD_PER_MIN = 0.04
INR_PER_USD = 88.0
ROOT = Path(__file__).resolve().parent.parent


def percentile(values: list[float], pct: float) -> float | None:
    """Linear-interpolated percentile (the same as numpy's default); None for no data."""
    if not values:
        return None
    ordered = sorted(values)
    pos = (len(ordered) - 1) * pct / 100
    lo = int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo), 3)


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.lower()))


def _attribute(note_text: str, t_recv: float, rep_turns: list[tuple[int, dict]],
               timing: list[dict] | None) -> int | None:
    """Which script turn a note is about.

    Best word overlap wins, among turns that had started when the note arrived. Ties go to the
    turn that ended latest (the closest before the note), not the earliest. With no overlap at all
    (for example a Devanagari transcript of a Roman-script line) the latest turn that had already
    ended is used. Without timing, a tie goes to the later turn and zero overlap is unattributed.
    """
    words = _tokens(note_text)
    best, best_key = None, (0.0, -1.0)
    for i, turn in rep_turns:
        if timing and i < len(timing) and timing[i]["start"] > t_recv:
            continue
        score = len(words & _tokens(turn["text"])) / len(words) if words else 0.0
        if score <= 0:
            continue
        key = (score, timing[i]["end"] if timing and i < len(timing) else float(i))
        if key > best_key:
            best, best_key = i, key
    if best is not None:
        return best
    if timing:
        ended = [i for i, _ in rep_turns if i < len(timing) and timing[i]["end"] <= t_recv]
        return ended[-1] if ended else None
    return None


def score_call(script: dict, events: list[dict], timing: list[dict] | None = None) -> dict:
    """Score one run. A mistake counts as FOUND when a red or a yellow note lands on its turn:
    by design a wrong CUSTOMER_FACT is yellow, not red. `right_result` is stricter: the note's
    result must equal the planted expected_result (WRONG and AGAINST_RULES are interchangeable)."""
    turns = script["turns"]
    rep_turns = [(i, t) for i, t in enumerate(turns) if t["speaker"] == "rep"]
    notes = [e for e in events if e.get("type") == "note"]
    updates = [e for e in events if e.get("type") == "note_update" and e.get("status") == "fixed"]

    first_on_turn: dict[int, dict] = {}
    false_alarms = 0
    for e in notes:
        n = e["note"]
        if n["color"] not in RED_YELLOW:
            continue
        i = _attribute(n["check"]["text"], e.get("t_recv", 0.0), rep_turns, timing)
        if i is not None and turns[i].get("planted"):
            first_on_turn.setdefault(i, e)  # more notes on a planted turn are not false alarms
        else:
            false_alarms += 1

    planted = [(i, t["planted"]) for i, t in enumerate(turns) if t.get("planted")]
    found = right = expected_fix = noticed = 0
    for i, plant in planted:
        e = first_on_turn.get(i)
        has_fix = plant.get("fixed_by_turn") is not None
        expected_fix += has_fix
        if e is None:
            continue
        found += 1
        want = plant["expected_result"]
        accepted = EQUIVALENT.get(want, {want}) | set(plant.get("also_accept", []))
        right += e["note"]["check"]["result"] in accepted
        if has_fix:
            noticed += any(u["note_id"] == e["note"]["id"] and u.get("t_recv", 0) >= e.get("t_recv", 0)
                           for u in updates)
    return {"planted": len(planted), "found": found, "right_result": right,
            "false_alarms": false_alarms, "fixes_expected": expected_fix, "fixes_noticed": noticed}


def _stage_ms(timings: dict) -> dict[str, float]:
    return {name: (timings[b] - timings[a]) * 1000 for a, b, name in STAGES if a in timings and b in timings}


def _load_run(path: Path) -> tuple[dict, list[dict]]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    header = rows[0] if rows and rows[0].get("type") == "run" else {}
    return header, [r for r in rows if r.get("type") != "run"]


def _level(per_call: list[dict], latencies: list[float], stages: dict[str, list[float]], minutes: float) -> dict:
    n = len(per_call)
    total = lambda k: sum(c[k] for c in per_call)  # noqa: E731
    return {
        "calls": n,
        "mistakes_planted": total("planted"),
        "mistakes_found": total("found"),
        "right_result": total("right_result"),
        "false_alarms": total("false_alarms"),
        "false_alarms_per_call": round(total("false_alarms") / n, 2) if n else 0,
        "latency_p50_ms": percentile(latencies, 50),
        "latency_p90_ms": percentile(latencies, 90),
        "stage_ms": {s: round(sum(v) / len(v)) if v else None for s, v in stages.items()},
        "fixes_expected": total("fixes_expected"),
        "fixes_noticed": total("fixes_noticed"),
        "minutes": round(minutes, 1),
        "cost_per_min_inr": round(MODEL_USD_PER_MIN * INR_PER_USD, 2),
    }


def build_results(runs_dir: Path, calls_dir: Path, timing_dir: Path) -> dict:
    runs_dir, calls_dir, timing_dir = Path(runs_dir), Path(calls_dir), Path(timing_dir)
    levels: dict[str, dict] = {}
    measured: list[float] = []
    for path in sorted(runs_dir.glob("*.jsonl")):
        header, events = _load_run(path)
        measured.append(header.get("t0") or path.stat().st_mtime)
        call_id, _, suffix = path.stem.partition("__")
        call_id = header.get("call_id", call_id)
        noise = header.get("noise", suffix or "off")
        script_path = calls_dir / f"{call_id}.json"
        if not script_path.exists():
            continue
        script = json.loads(script_path.read_text(encoding="utf-8"))
        timing_path = timing_dir / call_id / "timing.json"
        timing = json.loads(timing_path.read_text(encoding="utf-8"))["turns"] if timing_path.exists() else None
        acc = levels.setdefault(noise, {"calls": [], "lat": [], "stages": {s[2]: [] for s in STAGES}, "min": 0.0})
        acc["calls"].append(score_call(script, events, timing))
        duration = header.get("duration_s") or (timing[-1]["end"] if timing else 0.0)
        acc["min"] += duration / 60
        for e in events:
            if e.get("type") != "note":
                continue
            if e["note"].get("latency_ms") is not None:
                acc["lat"].append(e["note"]["latency_ms"])
            for name, ms in _stage_ms(e["note"].get("timings", {})).items():
                acc["stages"][name].append(ms)
    out = {k: _level(levels[k]["calls"], levels[k]["lat"], levels[k]["stages"], levels[k]["min"])
           for k in LEVELS if k in levels}
    counts = {k: v["calls"] for k, v in out.items()}
    when = datetime.fromtimestamp(max(measured), UTC) if measured else datetime.now(UTC)
    warnings = []
    if len(set(counts.values())) > 1:
        warnings.append("Levels ran different numbers of calls ("
                        + ", ".join(f"{k}: {n}" for k, n in counts.items()) + "); the columns are not like for like.")
    if not counts:
        size = "no"
    elif len(set(counts.values())) == 1:
        size = str(next(iter(counts.values())))
    else:
        size = f"{min(counts.values())} to {max(counts.values())}"
    return {
        "generated": datetime.now(UTC).isoformat(timespec="seconds"),
        "measured_on": when.date().isoformat(),
        "warnings": warnings,
        "note": f"Measured on {size} scripted calls, {when.day} {when:%b %Y}",
        "cost_basis": "Estimate: about $0.04 of model cost per call-minute (deck slide 10), at 88 INR per USD. Not metered.",
        "levels": out,
    }


def format_table(results: dict) -> str:
    rows = [("level", "calls", "found", "right", "false/call", "p50 ms", "p90 ms", "fixes", "Rs/min")]
    for name, v in results["levels"].items():
        rows.append((name, v["calls"], f'{v["mistakes_found"]}/{v["mistakes_planted"]}',
                     f'{v["right_result"]}/{v["mistakes_planted"]}', v["false_alarms_per_call"],
                     v["latency_p50_ms"], v["latency_p90_ms"],
                     f'{v["fixes_noticed"]}/{v["fixes_expected"]}', v["cost_per_min_inr"]))
    widths = [max(len(str(r[i])) for r in rows) for i in range(len(rows[0]))]
    return "\n".join("  ".join(str(c).ljust(w) for c, w in zip(r, widths)) for r in rows)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("runs", nargs="?", default="runs")
    ap.add_argument("--calls", default=str(ROOT / "tests" / "calls"))
    ap.add_argument("--audio", default=str(ROOT / "web" / "public" / "calls"), help="folder with <id>/timing.json")
    ap.add_argument("--out", default=str(ROOT / "web" / "public" / "results.json"))
    args = ap.parse_args()
    results = build_results(Path(args.runs), Path(args.calls), Path(args.audio))
    print(format_table(results))
    print(results["note"])
    for w in results["warnings"]:
        print("WARNING:", w)
    Path(args.out).write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
