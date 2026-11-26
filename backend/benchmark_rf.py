"""Resume the 132-case live RF benchmark, or summarize its saved judgments offline."""
import argparse
import asyncio
from collections import Counter
import hashlib
import json

from dotenv import load_dotenv

from check_rf_quality import check
from record_store import write_json
from settings import BACKEND, Settings
from text_models import litellm


CORPUS = BACKEND / "test/fixtures/rf_quality_132_cases.json"
RESULTS = BACKEND / "data/rf-quality-132-live.json"
METRICS = BACKEND / "data/rf-quality-132-metrics.json"


def scores(tp, fp, fn):
    def ratio(a, b):
        return a / b if b else None
    return dict(tp=tp, fp=fp, fn=fn, precision=ratio(tp, tp + fp),
                recall=ratio(tp, tp + fn), f1=ratio(2 * tp, 2 * tp + fp + fn))


def summarize(samples, report):
    rows = {r["id"]: r for r in report["cases"] if r["status"] == "complete"}
    counts = {s["targetRf"]: Counter() for s in samples}
    exact = 0
    mismatches = []
    for s in samples:
        row = rows.get(s["id"])
        if row is None:
            continue
        target = counts[s["targetRf"]]
        target["tested"] += 1
        expected = {(e["rfCode"], e["countAtSeq"]) for e in s["expectedRedFlags"]}
        missed = set(map(tuple, row["missedRF"]))
        extra = set(map(tuple, row["falseRF"]))
        if not missed <= expected or extra & expected:
            raise ValueError(f"Saved judgment disagrees with corpus: {s['id']}")
        for key, events in (("tp", expected - missed), ("fp", extra), ("fn", missed)):
            for code, _ in events:
                counts[code][key] += 1
        if missed or extra:
            mismatches.append(dict(id=s["id"], missedRF=sorted(missed), falseRF=sorted(extra)))
        else:
            exact += 1
    totals = sum(counts.values(), Counter())
    completed = totals["tested"]
    return dict(model=report["model"], matchUnit=["caseId", "rfCode", "countAtSeq"],
                corpusSize=len(samples), completed=completed, remaining=len(samples)-completed,
                exactMatches=exact, exactMatchAccuracy=exact/completed if completed else None,
                micro=scores(totals["tp"], totals["fp"], totals["fn"]),
                perRF={k: dict(targetCasesCompleted=v["tested"], **scores(v["tp"], v["fp"], v["fn"]))
                       for k, v in sorted(counts.items())}, mismatches=mismatches)


async def run(live):
    raw = CORPUS.read_bytes()
    samples = json.loads(raw)
    digest = hashlib.sha256(raw).hexdigest()
    load_dotenv(BACKEND / ".env", override=True)
    settings = Settings.from_env()
    report = json.loads(RESULTS.read_text(encoding="utf-8")) if RESULTS.exists() else {
        "model": settings.evaluation_model, "cases": []}
    if report.get("corpusSha256", digest) != digest:
        raise ValueError("Saved report belongs to a different corpus.")
    if live and report["model"] != settings.evaluation_model:
        raise ValueError("Saved report belongs to a different model.")
    rows = {r["id"]: r for r in report["cases"]}
    if len(rows) != len(report["cases"]) or rows.keys() - {s["id"] for s in samples}:
        raise ValueError("Unexpected or duplicate case IDs in saved report.")
    if live:
        for sample in samples:
            case_id = sample["id"]
            if rows.get(case_id, {}).get("status") == "complete":
                continue
            for attempt in range(2):
                try:
                    response = await check([sample], settings, stop_on_quota=True)
                    break
                except (litellm.APIError, litellm.RateLimitError) as error:
                    if error.status_code != 429:
                        raise
                    message = str(error.message).lower()
                    daily = any(token in message for token in ("per day", "perday", "per_day"))
                    if daily or attempt:
                        print(f"{case_id}: HTTP 429 ({'daily quota' if daily else 'rate limit'})", flush=True)
                        response = None
                        break
                    await asyncio.sleep(60)
            if response is None:
                break
            rows[case_id] = response["cases"][0]
            report.update(corpusSha256=digest, cases=[rows[s["id"]] for s in samples if s["id"] in rows])
            write_json(RESULTS, report)
            print(case_id, rows[case_id]["status"], flush=True)
            if rows[case_id].get("code") == "evaluation_provider_error":
                break
            await asyncio.sleep(8)
    metrics = summarize(samples, report)
    write_json(METRICS, metrics)
    print(json.dumps({k: v for k, v in metrics.items() if k not in ("perRF", "mismatches")}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Call the evaluation model for cases without a completed judgment.")
    asyncio.run(run(parser.parse_args().live))
