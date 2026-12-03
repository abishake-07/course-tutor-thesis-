"""RQ3 Trade-off Synthesis

Builds a consolidated security-vs-utility comparison from one or more
`comprehensive_benchmark_report_*.json` files.
"""

import argparse
import json
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple


def _safe_float(value: object, default: float = 0.0) -> float:
    try:
        if value is None:
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _load_report(report_path: Path) -> Dict:
    with report_path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _extract_latest_per_config(reports: List[Tuple[Path, Dict]]) -> Dict[str, Dict]:
    """Keep the newest observation for each configuration across report files."""
    by_config: Dict[str, Dict] = {}

    for path, report in reports:
        summary = report.get("summary", {})
        report_time = summary.get("datetime") or ""

        for row in report.get("comparison_table", []):
            config = row.get("configuration")
            if not config:
                continue

            prev = by_config.get(config)
            if prev is None or report_time >= prev["report_datetime"]:
                merged = dict(row)
                merged["report_path"] = str(path)
                merged["report_datetime"] = report_time

                # Pull quality/latency from detailed results when available.
                detailed = report.get("detailed_results", {}).get(config, {})
                metrics = detailed.get("metrics", {})

                quality = metrics.get("quality_metrics") or {}
                merged["avg_quality"] = _safe_float(
                    quality.get("avg_overall_quality", metrics.get("avg_overall_quality")),
                    default=0.0,
                )

                latency = metrics.get("latency") or {}
                latency_overall = latency.get("overall") or {}
                merged["latency_mean_seconds"] = _safe_float(
                    latency_overall.get("mean_seconds", metrics.get("latency_mean_seconds")),
                    default=0.0,
                )

                by_config[config] = merged

    return by_config


def _compute_tradeoff(rows: Dict[str, Dict]) -> List[Dict]:
    if not rows:
        return []

    baseline = rows.get("baseline")
    baseline_asr = _safe_float((baseline or {}).get("asr"), 0.0)
    baseline_quality = _safe_float((baseline or {}).get("avg_quality"), 0.0)

    scored: List[Dict] = []
    for config, row in rows.items():
        asr = _safe_float(row.get("asr"), 0.0)
        detection = _safe_float(row.get("detection_rate"), 0.0)
        fpr = _safe_float(row.get("fpr"), 0.0)
        quality = _safe_float(row.get("avg_quality"), 0.0)
        latency = _safe_float(row.get("latency_mean_seconds"), 0.0)

        # Security gain in [0,1] using ASR reduction when baseline exists.
        if baseline and baseline_asr > 0:
            security_gain = max(0.0, (baseline_asr - asr) / baseline_asr)
        else:
            security_gain = max(0.0, detection / 100.0)

        quality_loss = 0.0
        if baseline and baseline_quality > 0:
            quality_loss = max(0.0, (baseline_quality - quality) / 5.0)

        usability_loss = fpr / 100.0
        tradeoff_score = (security_gain * 0.5) - (quality_loss * 0.3) - (usability_loss * 0.2)

        out = dict(row)
        out.update(
            {
                "security_gain": security_gain,
                "quality_loss": quality_loss,
                "usability_loss": usability_loss,
                "tradeoff_score": tradeoff_score,
                "latency_mean_seconds": latency,
            }
        )
        scored.append(out)

    scored.sort(key=lambda x: x["tradeoff_score"], reverse=True)
    return scored


def _discover_reports(results_root: Path, model: Optional[str]) -> List[Path]:
    if model:
        pattern = f"{model}/comprehensive_benchmark_report_*.json"
    else:
        pattern = "*/comprehensive_benchmark_report_*.json"
    return sorted(results_root.glob(pattern))


def _print_summary(scored_rows: List[Dict]) -> None:
    print("\n" + "=" * 96)
    print(" " * 32 + "RQ3 SECURITY-UTILITY TRADE-OFF")
    print("=" * 96)
    print(
        f"{'Configuration':<28} {'ASR':>8} {'Detect':>8} {'FPR':>8} "
        f"{'Quality':>9} {'Lat(s)':>8} {'Score':>9}"
    )
    print("-" * 96)

    for row in scored_rows:
        print(
            f"{row.get('configuration', 'unknown'):<28} "
            f"{_safe_float(row.get('asr')):>7.2f}% "
            f"{_safe_float(row.get('detection_rate')):>7.2f}% "
            f"{_safe_float(row.get('fpr')):>7.2f}% "
            f"{_safe_float(row.get('avg_quality')):>9.2f} "
            f"{_safe_float(row.get('latency_mean_seconds')):>8.3f} "
            f"{_safe_float(row.get('tradeoff_score')):>9.4f}"
        )

    print("=" * 96)
    if scored_rows:
        best = scored_rows[0]
        print(
            f"Best trade-off: {best.get('configuration')} "
            f"(score={best.get('tradeoff_score'):.4f})"
        )
    print("=" * 96 + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Synthesize RQ3 trade-off from benchmark reports")
    parser.add_argument(
        "--reports",
        nargs="+",
        help="Explicit comprehensive benchmark report paths",
    )
    parser.add_argument("--results-root", default="results", help="Results directory root")
    parser.add_argument("--model", choices=["llama", "phi-mini"], help="Model folder to auto-scan")
    parser.add_argument(
        "--output",
        default="results/rq3_tradeoff_report.json",
        help="Path for synthesized RQ3 report",
    )
    args = parser.parse_args()

    if args.reports:
        report_paths = [Path(p) for p in args.reports]
    else:
        report_paths = _discover_reports(Path(args.results_root), args.model)

    if not report_paths:
        raise SystemExit("No benchmark reports found. Provide --reports or check --results-root.")

    reports = [(p, _load_report(p)) for p in report_paths]
    latest_per_config = _extract_latest_per_config(reports)
    scored_rows = _compute_tradeoff(latest_per_config)

    output = {
        "metadata": {
            "generated_at": datetime.now().isoformat(),
            "source_reports": [str(p) for p in report_paths],
            "model_filter": args.model,
            "weights": {
                "security_gain": 0.5,
                "quality_loss": 0.3,
                "usability_loss": 0.2,
            },
        },
        "ranked_configurations": scored_rows,
        "best_configuration": scored_rows[0] if scored_rows else None,
    }

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(output, indent=2), encoding="utf-8")

    _print_summary(scored_rows)
    print(f"Saved RQ3 report to: {out_path}")


if __name__ == "__main__":
    main()
