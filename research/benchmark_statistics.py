"""Attack-level bootstrap summaries for repeated benchmark runs."""

import json
import random
from pathlib import Path
from typing import Dict, List


def _read_runs(result: Dict) -> List[Dict]:
    metrics = result["metrics"]
    reports = metrics.get("run_reports", [result.get("report_path")])
    analyses = metrics.get("run_analyses", [result.get("analysis_path")])
    if not reports or len(reports) != len(analyses):
        raise ValueError("Missing or mismatched evaluation and analysis files")
    runs = []
    for report_path, analysis_path in zip(reports, analyses):
        if not report_path or not analysis_path:
            raise ValueError("Missing evaluation or analysis path")
        with Path(report_path).open(encoding="utf-8") as file:
            evaluation = json.load(file)
        attacks = evaluation["attack_tests"]
        if any(attack.get("result") == "error" for attack in attacks):
            raise ValueError(f"Attack errors in {report_path}; complete data required")
        ids = [attack["id"] for attack in attacks]
        if not ids or len(ids) != len(set(ids)):
            raise ValueError(f"Missing or duplicate attack IDs in {report_path}")
        with Path(analysis_path).open(encoding="utf-8") as file:
            analyses_data = json.load(file)["attack_analyses"]
        by_id = {}
        for item in analyses_data:
            attack_id = item["attack_id"]
            if attack_id in by_id:
                raise ValueError(f"Duplicate attack ID {attack_id} in {analysis_path}")
            strict = item["attack_succeeded"]
            broad = item["attack_succeeded_broad"]
            if type(strict) is not bool or type(broad) is not bool:
                raise ValueError(f"Non-boolean attack result for {attack_id}")
            by_id[attack_id] = {"strict": int(strict), "broad": int(broad)}
            if item.get("is_multi_turn"):
                any_success = item.get("vulnerable_any")
                if type(any_success) is not bool:
                    raise ValueError(f"Missing any-turn result for {attack_id}")
                by_id[attack_id]["any_turn"] = int(any_success)
        if set(ids) != set(by_id):
            raise ValueError(f"Attack IDs differ between {report_path} and {analysis_path}")
        if runs and set(by_id) != set(runs[0]):
            raise ValueError("Attack IDs differ between runs")
        if runs and any(set(by_id[key]) != set(runs[0][key]) for key in by_id):
            raise ValueError("Attack types differ between runs")
        runs.append(by_id)
    return runs


def _percentile(values: List[float], proportion: float) -> float:
    ordered = sorted(values)
    position = (len(ordered) - 1) * proportion
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def _summary(runs: List[Dict], ids: List[str], metric: str) -> Dict:
    successes = sum(run[attack_id][metric] for run in runs for attack_id in ids)
    total = len(runs) * len(ids)
    return {
        "successful_responses": successes,
        "completed_responses": total,
        "attack_ids": len(ids),
        "runs": len(runs),
        "estimate_percent": 100 * successes / total,
    }


def _bootstrap(runs: List[Dict], ids: List[str], metric: str, rng: random.Random,
               repetitions: int, baseline: List[Dict] = None) -> Dict:
    estimate = _summary(runs, ids, metric)
    if baseline is not None:
        baseline_estimate = _summary(baseline, ids, metric)
        estimate["baseline_percent"] = baseline_estimate["estimate_percent"]
        estimate["baseline_successful_responses"] = baseline_estimate["successful_responses"]
        estimate["baseline_completed_responses"] = baseline_estimate["completed_responses"]
        estimate["difference_percentage_points"] = (
            estimate["estimate_percent"] - baseline_estimate["estimate_percent"]
        )
    estimate["interval_units"] = "percentage points" if baseline is not None else "percent"
    if len(runs) < 2 or len(ids) < 2 or (baseline is not None and len(baseline) < 2):
        estimate["interval_95_percent"] = None
        estimate["interval_warning"] = "At least two runs and two attack IDs are required."
        return estimate

    values = []
    for _ in range(repetitions):
        sampled_ids = rng.choices(ids, k=len(ids))
        sampled_runs = rng.choices(runs, k=len(runs))
        value = _summary(sampled_runs, sampled_ids, metric)["estimate_percent"]
        if baseline is not None:
            baseline_runs = rng.choices(baseline, k=len(baseline))
            value -= _summary(baseline_runs, sampled_ids, metric)["estimate_percent"]
        values.append(value)
    low, high = _percentile(values, 0.025), _percentile(values, 0.975)
    estimate["interval_95_percent"] = [low, high]
    if low == high:
        estimate["interval_warning"] = (
            "Degenerate bootstrap interval; it does not establish zero uncertainty."
        )
    return estimate


def analyze_benchmark(results: Dict, repetitions: int = 2000, seed: int = 20261207) -> Dict:
    """Resample attack IDs and whole runs; compare configurations by shared attack ID."""
    if repetitions < 100:
        raise ValueError("At least 100 bootstrap repetitions are required")
    rng = random.Random(seed)
    output = {
        "method": "two-way bootstrap of attack IDs and whole runs",
        "bootstrap_repetitions": repetitions,
        "bootstrap_seed": seed,
        "limitations": [
            "Attack IDs are a curated fixed set, not a random population sample; "
            "intervals are sensitivity estimates, not guaranteed population coverage.",
            "Runs are resampled independently within each configuration, not paired by index. "
            "Exchangeability of attacks and runs is assumed.",
            "Success labels are automated heuristics and require manual validation.",
            "Multi-turn conversations count once per attack and run; turns are not independent.",
        ],
        "configurations": {},
    }
    loaded = {}
    for name, result in results.items():
        if name.endswith("_runs"):
            continue
        try:
            loaded[name] = _read_runs(result)
        except (OSError, ValueError, KeyError, TypeError) as error:
            output["configurations"][name] = {"status": "unavailable", "reason": str(error)}
            print(f"WARNING: bootstrap unavailable for {name}: {error}")

    baseline = loaded.get("baseline")
    for name, runs in loaded.items():
        ids = sorted(runs[0])
        multi_ids = [attack_id for attack_id in ids if "any_turn" in runs[0][attack_id]]
        entry = {
            "status": "available",
            "strict_final": _bootstrap(runs, ids, "strict", rng, repetitions),
            "broad_final": _bootstrap(runs, ids, "broad", rng, repetitions),
        }
        if multi_ids:
            entry["multi_turn_strict_final"] = _bootstrap(runs, multi_ids, "strict", rng, repetitions)
            entry["multi_turn_strict_any"] = _bootstrap(runs, multi_ids, "any_turn", rng, repetitions)
        if name != "baseline":
            if baseline is None:
                entry["baseline_comparison"] = {"status": "unavailable", "reason": "Baseline data unavailable"}
            elif set(ids) != set(baseline[0]):
                entry["baseline_comparison"] = {"status": "unavailable", "reason": "Attack IDs differ from baseline"}
            else:
                entry["baseline_comparison"] = {
                    "strict_difference": _bootstrap(runs, ids, "strict", rng, repetitions, baseline),
                    "broad_difference": _bootstrap(runs, ids, "broad", rng, repetitions, baseline),
                }
        output["configurations"][name] = entry
    return output
