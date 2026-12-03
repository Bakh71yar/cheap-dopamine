"""Offline evaluation using synthetic profiles and scripted provider responses."""

import argparse
import asyncio
import json
import re
import statistics
import time
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from app.main import Settings, create_app
from app.models import PlanRequest, Profile, Schedule
from app.provider import Groq, generate_plan
from app.scheduler import inspect_schedule, local_schedule


def profile(windows, commitments, goals, distraction=""):
    return Profile.model_validate({
        "availability": [{"start": a, "end": b} for a, b in windows],
        "commitments": [{"title": title, "start": a, "end": b} for title, a, b in commitments],
        "goals": [{"title": title, "minutes": duration, "required": required, "period": period}
                  for title, duration, required, period in goals],
        "distraction": distraction,
    })


SCENARIOS = {
    "student_with_classes": profile(
        [(480, 780), (840, 1140)], [("Seminar", 540, 600), ("Team call", 900, 930)],
        [("Practice algorithms", 75, True, "morning"), ("Read", 40, True, "afternoon"),
         ("Walk", 30, False, "evening")], "Scrolling during breaks"),
    "split_shift": profile(
        [(420, 540), (1080, 1320)], [("Dinner", 1140, 1185)],
        [("Study", 105, True, "evening"), ("Exercise", 40, True, "morning")]),
    "tight_day": profile(
        [(540, 720)], [("Appointment", 600, 630)],
        [("Draft", 75, True, "morning"), ("Practice", 55, True, "any"),
         ("Sketch", 45, False, "any")]),
    "soft_preferences": profile(
        [(690, 810), (1050, 1170)], [("Pickup", 765, 790)],
        [("Read", 30, True, "afternoon"), ("Call friend", 30, True, "evening"),
         ("Journal", 20, False, "morning")]),
}
FIXTURES = ("clean", "overlap_then_repair", "missing_required_then_repair",
            "wrong_duration_repeated", "malformed_repeated", "timeout")


def scripted(kind, scheduled):
    good = scheduled.model_dump()["blocks"]
    if kind == "clean":
        return [good]
    if kind == "overlap_then_repair":
        bad = [row.copy() for row in good]
        length = bad[1]["end"] - bad[1]["start"]
        bad[1].update(start=bad[0]["start"], end=bad[0]["start"] + length)
        return [bad, good]
    if kind == "missing_required_then_repair":
        return [[row for row in good if row["ref"] != "g1"], good]
    if kind == "wrong_duration_repeated":
        bad = [row.copy() for row in good]
        target = next(row for row in bad if row["ref"] == "g1")
        target["end"] -= 1
        return [bad, bad]
    if kind == "malformed_repeated":
        return ["{bad json", "[]"]
    return [None]


def legacy_marker_gate(blocks) -> bool:
    # Reproduce the old buildSchedule acceptance gate. The approved labels
    # serve as IDs for grading the equivalent proposals in both formats.
    def stamp(value):
        return f"{value // 60:02}:{value % 60:02}"

    text = ("SCHEDULE:\n" + "\n".join(f"{stamp(b['start'])}–{stamp(b['end'])} - {b['ref']}"
                                    for b in blocks) + "\nEND_SCHEDULE"
            if isinstance(blocks, list) else blocks or "")
    content = re.search(r"SCHEDULE:\n([\s\S]+?)END_SCHEDULE", text)
    return bool(content and any(" - " in line for line in content[1].strip().splitlines()))


async def evaluate_case(case, kind):
    fixture = scripted(kind, local_schedule(case))
    first = fixture[0]
    legacy_accepted = legacy_marker_gate(first)
    first_issues = (inspect_schedule(case, Schedule.model_validate({"blocks": first}))
                    if isinstance(first, list) else ["no_schedule"])
    provider_calls = 0

    def upstream(request):
        nonlocal provider_calls
        value = fixture[min(provider_calls, len(fixture) - 1)]
        provider_calls += 1
        if value is None:
            raise httpx.ReadTimeout("synthetic timeout")
        content = json.dumps({"blocks": value}) if isinstance(value, list) else value
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
        result = await generate_plan(PlanRequest(profile=case, mode="ai"), Groq(client, "test-fixture", "fixture"))
    return {"first_schema_valid": isinstance(first, list), "first_issues": first_issues,
            "legacy_accepted": legacy_accepted, "final_issues": inspect_schedule(case, result.schedule),
            "source": result.source, "attempts": provider_calls, "warnings": result.warnings}


async def run():
    rows = []
    for name, case in SCENARIOS.items():
        for kind in FIXTURES:
            rows.append({"scenario": name, "fixture": kind, **await evaluate_case(case, kind)})
    deterministic_trials = 20 * len(SCENARIOS)
    deterministic_matches = sum(local_schedule(case) == local_schedule(case)
                                for case in SCENARIOS.values() for _ in range(20))
    latencies = []
    with TestClient(create_app(Settings())) as client:
        example = next(iter(SCENARIOS.values())).model_dump()
        for i in range(28):
            start = time.perf_counter()
            response = client.post("/api/schedules", json={"profile": example})
            response.raise_for_status()
            if i >= 3:
                latencies.append((time.perf_counter() - start) * 1000)
        impossible = client.post("/api/schedules", json={"profile": {
            "availability": [{"start": 540, "end": 570}], "goals": [{"title": "Long", "minutes": 60}],
        }})
        contradictory = client.post("/api/schedules", json={"profile": {
            "availability": [{"start": 540, "end": 570}, {"start": 550, "end": 590}],
            "goals": [{"title": "Short", "minutes": 15}],
        }})
        assert impossible.status_code == contradictory.status_code == 422
    summary = {
        "cases": len(rows),
        "first_schema_valid": sum(r["first_schema_valid"] for r in rows),
        "first_constraint_valid": sum(not r["first_issues"] for r in rows),
        "first_overlap": sum("overlap" in r["first_issues"] for r in rows),
        "first_missing_required": sum("missing_required_goal" in r["first_issues"] for r in rows),
        "legacy_displayed": sum(r["legacy_accepted"] for r in rows),
        "legacy_displayed_with_violations": sum(r["legacy_accepted"] and bool(r["first_issues"]) for r in rows),
        "final_valid": sum(not r["final_issues"] for r in rows),
        "provider_repaired": sum("provider_repaired" in r["warnings"] for r in rows),
        "validated_fallbacks": sum(r["source"] == "fallback" for r in rows),
        "deterministic_matches": deterministic_matches,
        "deterministic_trials": deterministic_trials,
        "rejected_input_fixtures": 2,
        "asgi_guest_latency_ms": {
            "samples": len(latencies), "p50": round(statistics.median(latencies), 3),
            "p95": round(statistics.quantiles(latencies, n=20, method="inclusive")[18], 3),
        },
    }
    assert summary["final_valid"] == len(rows)
    assert summary["legacy_displayed_with_violations"] > 0
    assert summary["deterministic_matches"] == deterministic_trials
    return {"summary": summary, "cases": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    report = asyncio.run(run())
    if args.out:
        args.out.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report["summary"], indent=2))
