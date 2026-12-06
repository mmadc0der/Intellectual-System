import json
from pathlib import Path

from intellectual_system.evaluate import (
    grade, grounding_report, model_prompt, parse_model_result, reference_answer,
)
from intellectual_system.ontology import Ontology

ROOT = Path(__file__).parent.parent


def read_cases(name):
    return json.loads((ROOT / "experiments" / name).read_text(encoding="utf-8"))


def test_reference_control_and_ru_en_parity():
    ontology = Ontology()
    cases = read_cases("cases.json")
    report = grade(cases, lambda case: reference_answer(ontology, case), "reference")
    assert report["correct"] == report["total"] == 10
    assert report["by_language"] == {"en": {"correct": 5, "total": 5}, "ru": {"correct": 5, "total": 5}}
    assert report["statuses"] == {"ok": 6, "no_results": 2, "unsupported": 2}
    assert "S-001" not in model_prompt(cases[0])  # Gold answers never enter the prompt.


def test_distinguish_empty_unsupported_and_invalid():
    assert parse_model_result('{"status":"no_results","shipment_ids":[]}')["status"] == "no_results"
    assert parse_model_result('{"status":"unsupported","shipment_ids":[]}')["status"] == "unsupported"
    for content in (
        '{"status":"ok","shipment_ids":[]}',
        '{"status":"unsupported","shipment_ids":["S-004"]}',
        '{"status":"ok","shipment_ids":["S-001","S-001"]}',
        '{"status":[],"shipment_ids":[]}',
        'None',
    ):
        assert parse_model_result(content)["status"] == "invalid_output"


def test_grounding_experiment_controls():
    report = grounding_report(Ontology(), read_cases("link-cases.json"), [0.55, 1.0])
    low, exact = report["scores"]
    assert low["recall"] >= exact["recall"]
    assert exact["precision"] == 1
    assert exact["recall"] < 1  # At least one intentionally misspelled mention.
