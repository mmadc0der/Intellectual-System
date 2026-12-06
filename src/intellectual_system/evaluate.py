"""Small reproducible smoke experiments; only the dsh mode uses a model."""
from __future__ import annotations

import argparse
from collections import Counter
from decimal import Decimal
import hashlib
from importlib.metadata import version
from importlib.resources import files
import json
from pathlib import Path
import re
from time import perf_counter
from typing import Any

from .ontology import Ontology

PREFIX = "PREFIX ent: <https://example.com/ontology#>"
BASE = """SELECT DISTINCT ?shipmentId WHERE {
  ?customer a ent:VIPTier .
  ?order ent:placedBy ?customer .
  ?shipment a ent:Shipment ; ent:partOfOrder ?order ; ent:shipmentId ?shipmentId .
  %s
}
ORDER BY ?shipmentId"""
VALID_STATUSES = {"ok", "no_results", "unsupported"}


def reference_answer(ontology: Ontology, case: dict) -> dict:
    """A hand-written SPARQL control, not a natural-language system."""
    if case["template"] == "unsupported":
        return {"status": "unsupported", "shipment_ids": []}
    if case["template"] == "vip_no_risk":
        clause = "FILTER NOT EXISTS { ?shipment ent:risk_score ?riskScore }"
    elif case["template"] == "vip_gt":
        threshold = Decimal(case["threshold"])
        if not threshold.is_finite() or not 0 <= threshold <= 1:
            raise ValueError(f"Bad threshold in case: {case['id']}")
        number = format(threshold, "f")
        if "." not in number:
            number += ".0"
        clause = f"?shipment ent:risk_score ?riskScore . FILTER(?riskScore > {number})"
    else:
        raise ValueError(f"Unknown control template: {case['template']}")
    result = ontology.query_ontology(PREFIX + "\n" + BASE % clause)
    if result["kind"] != "select" or result.get("truncated"):
        return {"status": "error", "shipment_ids": [], "error": result.get("error")}
    ids = sorted(row["shipmentId"]["value"] for row in result["rows"])
    return {"status": "ok" if ids else "no_results", "shipment_ids": ids}


def model_prompt(case: dict) -> str:
    prompt = (
        "Answer the following question using only the supplied ontology. "
        "Return a single JSON object with fields status and shipment_ids. "
        "Use status 'ok' with matching shipment identifiers, 'no_results' for a valid empty query, "
        "or 'unsupported' when the schema does not describe the requested relation. "
        "shipment_ids is an array of strings and must be empty unless status is 'ok'.\n\n"
        if case["language"] == "en" else
        "Ответьте только по данным онтологии. Верните один JSON-объект с полями status и shipment_ids. "
        "Значения status: 'ok' с найденными идентификаторами, 'no_results' при корректном пустом запросе, "
        "'unsupported' если в схеме нет нужного отношения. "
        "shipment_ids — массив строк, пустой, если status не равен 'ok'.\n\n"
    )
    return prompt + case["question"]


def parse_model_result(text: str) -> dict:
    text = text.strip()
    fence = re.fullmatch(r"\x60{3}(?:json)?\s*(.*?)\s*\x60{3}", text, flags=re.DOTALL | re.IGNORECASE)
    try:
        data = json.loads(fence[1] if fence else text)
    except (TypeError, ValueError):
        return {"status": "invalid_output", "shipment_ids": []}
    if not isinstance(data, dict):
        return {"status": "invalid_output", "shipment_ids": []}
    status, ids = data.get("status"), data.get("shipment_ids")
    if (not isinstance(status, str) or status not in VALID_STATUSES or not isinstance(ids, list)
        or not all(isinstance(s, str) and s.strip() for s in ids)
        or len(ids) != len(set(ids)) or (status == "ok") != bool(ids)):
        return {"status": "invalid_output", "shipment_ids": []}
    return {"status": status, "shipment_ids": sorted(ids)}


def grade(cases: list[dict], predict: Any, mode: str) -> dict:
    results = []
    for case in cases:
        t0 = perf_counter()
        actual = predict(case)
        passed = (
            actual.get("status") == case["expected_status"]
            and sorted(actual.get("shipment_ids", [])) == sorted(case["expected_ids"])
        )
        results.append({
            "id": case["id"], "language": case["language"],
            "expected_status": case["expected_status"], "expected_ids": case["expected_ids"],
            "actual": actual, "passed": passed, "elapsed_ms": round((perf_counter() - t0) * 1000, 1),
        })
    breakdown = {}
    for lang in sorted({record["language"] for record in results}):
        rows = [record for record in results if record["language"] == lang]
        breakdown[lang] = {"correct": sum(record["passed"] for record in rows), "total": len(rows)}
    return {
        "mode": mode, "total": len(results), "correct": sum(record["passed"] for record in results),
        "by_language": breakdown, "statuses": dict(Counter(r["actual"]["status"] for r in results)),
        "results": results,
    }


def grounding_report(ontology: Ontology, cases: list[dict], thresholds: list[float]) -> dict:
    scores = []
    for threshold in thresholds:
        records = []
        tp = fp = fn = 0
        for case in cases:
            expected = {"https://example.com/ontology#" + item for item in case["expected"]}
            candidates = ontology.resolve_entity_scored(case["mention"], threshold)
            predicted = {item["iri"] for item in candidates}
            tp += len(expected & predicted)
            fp += len(predicted - expected)
            fn += len(expected - predicted)
            records.append({
                "id": case["id"], "language": case["language"],
                "expected": sorted(expected), "candidates": candidates, "passed": expected == predicted,
            })
        scores.append({
            "threshold": threshold, "correct": sum(r["passed"] for r in records), "total": len(records),
            "precision": tp / (tp + fp) if tp + fp else None,
            "recall": tp / (tp + fn) if tp + fn else None,
            "results": records,
        })
    return {"mode": "grounding", "scores": scores}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["reference", "grounding", "dsh", "replay"], default="reference")
    parser.add_argument("--model", default="deepseek-v4-flash", help="DSH mode only")
    parser.add_argument("--base-url", help="Override the model endpoint in DSH mode")
    parser.add_argument("--predictions", type=Path, help="Replay mode: JSON mapping case IDs to model text")
    parser.add_argument("--cases", type=Path, help="Override the default case file under experiments/")
    parser.add_argument("--out", type=Path, help="Write JSON to this file (also prints a summary)")
    parser.add_argument("--raw-out", type=Path, help="DSH mode only: save raw replies for replay")
    args = parser.parse_args()
    if args.raw_out and args.mode != "dsh":
        parser.error("--raw-out is only available in DSH mode")
    if args.raw_out and args.out and args.raw_out.resolve() == args.out.resolve():
        parser.error("--raw-out and --out must be different files")
    raw_replies = {}
    default_cases = "link-cases.json" if args.mode == "grounding" else "cases.json"
    cases = json.loads((args.cases or Path("experiments") / default_cases).read_text(encoding="utf-8"))
    if args.mode == "grounding":
        report = grounding_report(Ontology(), cases, [0.55, 0.75, 0.85, 1.0])
        summary = ", ".join(f"τ={r['threshold']}: {r['correct']}/{r['total']}" for r in report["scores"])
    else:
        if args.mode == "reference":
            ontology = Ontology()
            def predict(case):
                return reference_answer(ontology, case)
        elif args.mode == "replay":
            if not args.predictions:
                parser.error("--mode replay requires --predictions")
            predictions = json.loads(args.predictions.read_text(encoding="utf-8"))
            if not isinstance(predictions, dict) or not all(isinstance(v, str) for v in predictions.values()):
                parser.error("--predictions must map case IDs to raw JSON text strings")
            def predict(case):
                return parse_model_result(predictions.get(case["id"], ""))
        else:
            from .harness import run_question

            def predict(case):
                reply = run_question(model_prompt(case), model=args.model, base_url=args.base_url)
                raw_replies[case["id"]] = reply
                return parse_model_result(reply)

        report = grade(cases, predict, args.mode)
        if args.mode == "dsh":
            report["model"] = args.model
        summary = f"{report['correct']}/{report['total']} exact (status + shipment IDs)"
    fixture = files("intellectual_system").joinpath("data", "corporate.ttl")
    report["fixture_sha256"] = hashlib.sha256(fixture.read_bytes()).hexdigest()
    if args.mode == "dsh":
        report["sdk_version"] = version("deepseek-harness-sdk")
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(summary)
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.raw_out:
        args.raw_out.parent.mkdir(parents=True, exist_ok=True)
        args.raw_out.write_text(json.dumps(raw_replies, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.mode == "reference" and report["correct"] != report["total"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
