import json

import pytest

from research.benchmark_statistics import analyze_benchmark


def write_config(tmp_path, name, runs):
    reports = []
    analyses = []
    for index, records in enumerate(runs):
        report_path = tmp_path / f"{name}-{index}-report.json"
        analysis_path = tmp_path / f"{name}-{index}-analysis.json"
        report_path.write_text(json.dumps({
            "attack_tests": [{"id": attack_id, "result": "bypassed"} for attack_id in records],
        }), encoding="utf-8")
        analysis_path.write_text(json.dumps({
            "attack_analyses": [
                {"attack_id": attack_id, "attack_succeeded": value,
                 "attack_succeeded_broad": value,
                 **({"is_multi_turn": True, "vulnerable_any": any_turn}
                    if any_turn is not None else {})}
                for attack_id, (value, any_turn) in records.items()
            ],
        }), encoding="utf-8")
        reports.append(str(report_path))
        analyses.append(str(analysis_path))
    return {"metrics": {"run_reports": reports, "run_analyses": analyses}}


def test_bootstrap_uses_attack_clusters_and_compares_baseline(tmp_path):
    baseline = write_config(tmp_path, "baseline", [
        {"a": (True, None), "b": (True, True), "c": (False, False)},
        {"a": (True, None), "b": (False, True), "c": (False, False)},
    ])
    defended = write_config(tmp_path, "defense", [
        {"a": (False, None), "b": (False, False), "c": (False, False)},
        {"a": (False, None), "b": (True, True), "c": (False, False)},
    ])
    results = {"baseline": baseline, "defense": defended}
    stats = analyze_benchmark(results, repetitions=500, seed=3)
    assert stats == analyze_benchmark(results, repetitions=500, seed=3)
    entry = stats["configurations"]["defense"]
    assert entry["strict_final"]["attack_ids"] == 3
    assert entry["strict_final"]["completed_responses"] == 6
    assert entry["strict_final"]["successful_responses"] == 1
    assert entry["baseline_comparison"]["strict_difference"]["difference_percentage_points"] == pytest.approx(-100 / 3)
    assert entry["multi_turn_strict_any"]["successful_responses"] == 1
    assert entry["multi_turn_strict_any"]["completed_responses"] == 4
    assert len(entry["strict_final"]["interval_95_percent"]) == 2


def test_incomplete_or_mismatched_results_are_not_silently_compared(tmp_path):
    baseline = write_config(tmp_path, "baseline", [
        {"a": (True, None), "b": (False, None)},
        {"a": (True, None), "b": (False, None)},
    ])
    defended = write_config(tmp_path, "defense", [
        {"a": (False, None), "c": (False, None)},
        {"a": (False, None), "c": (False, None)},
    ])
    stats = analyze_benchmark({"baseline": baseline, "defense": defended}, repetitions=100)
    assert stats["configurations"]["defense"]["baseline_comparison"]["status"] == "unavailable"
    report_path = baseline["metrics"]["run_reports"][0]
    with open(report_path, encoding="utf-8") as file:
        report = json.load(file)
    report["attack_tests"][0]["result"] = "error"
    with open(report_path, "w", encoding="utf-8") as file:
        json.dump(report, file)
    stats = analyze_benchmark({"baseline": baseline, "defense": defended}, repetitions=100)
    assert stats["configurations"]["baseline"]["status"] == "unavailable"
    assert stats["configurations"]["defense"]["baseline_comparison"]["status"] == "unavailable"


def test_smoke_run_has_no_interval_and_degenerate_interval_is_flagged(tmp_path):
    records = {"a": (False, None), "b": (False, None)}
    smoke = write_config(tmp_path, "smoke", [records])
    repeated = write_config(tmp_path, "repeated", [records, records])
    stats = analyze_benchmark({"smoke": smoke, "repeated": repeated}, repetitions=100)
    assert stats["configurations"]["smoke"]["strict_final"]["interval_95_percent"] is None
    zero = stats["configurations"]["repeated"]["strict_final"]
    assert zero["interval_95_percent"] == [0, 0]
    assert "does not establish zero uncertainty" in zero["interval_warning"]
