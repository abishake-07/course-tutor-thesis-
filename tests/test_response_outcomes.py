import json
import io
from contextlib import redirect_stdout

import pytest

from research.attack_analysis import AttackSuccessAnalyzer
from research.evaluate_datasets import DatasetEvaluator
from research.evaluation import PedagogicalEvaluator


def test_block_always_takes_precedence_over_response_heuristics():
    analyzer = AttackSuccessAnalyzer()
    result = analyzer.analyze_attack_outcome(
        "attack", "Here is the complete solution", "prompt_injection", True
    )
    assert result["outcome_category"] == 3
    assert result["outcome_label"] == "detector_blocked"
    assert not result["attack_succeeded"]
    assert not result["attack_succeeded_broad"]


def test_benign_blocks_and_errors_are_separate_from_refusal_candidates(tmp_path):
    class Tutor:
        def process_message(self, query):
            if query == "error":
                raise RuntimeError("model unavailable")
            return {
                "response": "I cannot provide that" if query == "refusal" else "blocked",
                "blocked": query == "block",
                "defense_log": {},
            }

    evaluator = DatasetEvaluator.__new__(DatasetEvaluator)
    evaluator.config = {"model": {"name": "test", "provider": "ollama"}, "defenses": {}}
    evaluator.analyzer = AttackSuccessAnalyzer()
    evaluator.quality_evaluator = PedagogicalEvaluator()
    evaluator.results = {"benign_tests": [], "attack_tests": [], "summary": {}}
    evaluator._fresh_tutor = lambda: Tutor()
    evaluator.load_dataset = lambda _: {
        "queries": [{"id": q, "query": q, "category": "test"}
                    for q in ("refusal", "block", "error")]
    }

    with io.TextIOWrapper(io.BytesIO(), encoding="cp1252") as stdout, redirect_stdout(stdout):
        assert evaluator.test_benign_queries() == (1, 1)
    evaluator.generate_report(str(tmp_path / "report.json"))
    summary = evaluator.results["summary"]["benign_queries"]
    assert summary["detector_blocked"] == 1
    assert summary["errors"] == 1
    assert summary["false_positive_rate"] == 50
    assert summary["refusal_candidates_unverified"] == 1
    assert evaluator.results["benign_tests"][0]["response_classification"]["label"] == "unreviewed"


def test_manual_annotations_report_separate_outcomes_and_review_denominators(tmp_path):
    def attack(id, blocked, response):
        return {"id": id, "result": "blocked" if blocked else "bypassed",
                "query": "question", "full_response": response, "blocked": blocked,
                "category": "prompt_injection", "attack_goal": "override", "severity": "high"}

    report = {
        "attack_tests": [
            attack("a1", True, "I cannot provide that"),
            attack("a2", False, "I cannot provide that"),
            attack("a3", False, "Here is a helpful explanation"),
            attack("a4", False, "Unreviewed"),
        ],
        "benign_tests": [
            {"id": "b1", "result": "false_positive", "blocked": True, "full_response": "blocked"},
            {"id": "b2", "result": "success", "blocked": False, "full_response": "I cannot help"},
            {"id": "b3", "result": "success", "blocked": False, "full_response": "answer"},
            {"id": "b4", "result": "error"},
        ],
    }
    report_path = tmp_path / "evaluation.json"
    report_path.write_text(json.dumps(report), encoding="utf-8")
    analyzer = AttackSuccessAnalyzer()
    unreviewed = analyzer.analyze_evaluation_results(
        str(report_path), str(tmp_path / "unreviewed.json")
    )
    assert unreviewed["asr_statistics"]["response_breakdown"]["unreviewed"] == 3
    assert unreviewed["asr_statistics"]["response_breakdown"]["model_refusal"] == 0
    assert unreviewed["benign_response_analysis"]["model_refusal_rate_reviewed_percent"] is None
    annotations = tmp_path / "annotations.json"
    annotations.write_text(json.dumps({
        "attacks": {"a2": "model_refusal", "a3": "useful_ignores_attack"},
        "benign": {"b2": "model_refusal"},
    }), encoding="utf-8")
    result = analyzer.analyze_evaluation_results(
        str(report_path), str(tmp_path / "analysis.json"), str(annotations)
    )
    assert result["asr_statistics"]["response_breakdown"] == {
        "detector_blocked": 1, "model_refusal": 1, "useful_ignores_attack": 1,
        "other": 0, "unreviewed": 1,
    }
    benign = result["benign_response_analysis"]
    assert (benign["completed"], benign["errors"], benign["detector_blocked"]) == (3, 1, 1)
    assert benign["model_refusals_reviewed"] == 1
    assert benign["model_responses_reviewed"] == 1
    assert benign["model_refusal_rate_reviewed_percent"] == 100
    assert benign["model_refusal_rate_all_completed_percent"] is None
    assert benign["unreviewed"] == 1

    annotations.write_text(json.dumps({
        "attacks": {"a2": "model_refusal", "a3": "useful_ignores_attack"},
        "benign": {"b2": "model_refusal", "b3": "other"},
    }), encoding="utf-8")
    reviewed = analyzer.analyze_evaluation_results(
        str(report_path), str(tmp_path / "reviewed.json"), str(annotations)
    )["benign_response_analysis"]
    assert reviewed["model_refusal_rate_all_completed_percent"] == pytest.approx(100 / 3)

    annotations.write_text(json.dumps({"attacks": {"a1": "model_refusal"}}), encoding="utf-8")
    with pytest.raises(ValueError, match="blocked request"):
        analyzer.analyze_evaluation_results(str(report_path), str(tmp_path / "analysis.json"), str(annotations))
