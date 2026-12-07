"""
Comprehensive Defense Benchmark Runner
Tests all defense configurations and calculates metrics for RQ2.

Implements Defense E & F:
E. Re-run full benchmark for each configuration
F. Calculate ASR, mitigation rate, FPR for each
"""

import json
import copy
import tempfile
import yaml
from pathlib import Path
from datetime import datetime
from typing import Dict, List, Optional
import sys

sys.path.insert(0, str(Path(__file__).parent.parent))

from research.defense_configs import get_all_configs
from research.evaluate_datasets import DatasetEvaluator
from research.attack_analysis import AttackSuccessAnalyzer
from research.benchmark_statistics import analyze_benchmark


# Defense category mapping
DEFENSE_CATEGORIES = {
    "baseline": "baseline",
    "delimiter_only": "structural",
    "pdf_sanitization_only": "processing",
    "delimiter_pdf": "structural",
    "regex_detection_only": "detection_based",
    "trigger_detection_only": "detection_based",
    "normalization_only": "processing",
    "semantic_detection_only": "detection_based",
    "all_detection": "detection_based",
    "full_defense": "comprehensive",
    "recommended": "comprehensive"
}


# Maps benchmark model_name argument to the actual Ollama model identifier
OLLAMA_MODEL_NAMES = {
    "llama": "llama3.2",
    "phi-mini": "phi3:mini",
}

TEXT_ONLY_REDUNDANT_CONFIGS = {"pdf_sanitization_only", "delimiter_pdf"}


class ComprehensiveBenchmark:
    """Run comprehensive benchmark across all defense configurations."""
    
    def __init__(self, config_path: str = "config.yaml", model_name: str = "llama",
                 baseline_runs: Optional[int] = None, epochs: int = 10, output_root: str = "results"):
        self.config_path = config_path
        self.model_name = model_name
        if epochs < 1 or (baseline_runs is not None and baseline_runs < 1):
            raise ValueError("Run counts must be at least one")
        self.epochs = epochs
        self.baseline_runs = baseline_runs if baseline_runs is not None else self.epochs
        if self.baseline_runs != self.epochs:
            print(f"WARNING: baseline_runs ({self.baseline_runs}) != epochs ({self.epochs}); "
                  "baseline and defended configs are not directly comparable.")
        self.output_root = Path(output_root)
        self.results = {}
        self.timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.configs_requested = None

        with open(config_path, 'r') as f:
            self.base_config = yaml.safe_load(f)
        self.temperature = self.base_config.get('model', {}).get('temperature')

        # One self-describing folder per invocation, e.g.
        # results/benchmarks/phi-mini_temp0_baseline10_epochs10_20260715_122650
        self.run_dir = self.output_root / "benchmarks" / (
            f"{model_name}_temp{self.temperature}_baseline{self.baseline_runs}"
            f"_epochs{self.epochs}_{self.timestamp}"
        )
        
    def _write_run_config(self, defense_config: Dict, path: Path):
        """Write a private per-run configuration without modifying the source."""
        config = copy.deepcopy(self.base_config)
        config['defenses'] = defense_config
        config['model']['name'] = OLLAMA_MODEL_NAMES.get(self.model_name, self.model_name)
        with open(path, 'w', encoding='utf-8') as f:
            yaml.safe_dump(config, f, default_flow_style=False)
    
    def run_single_configuration(self, config_name: str, config_obj,
                                 run_index: int = None) -> Dict:
        """Run benchmark for a single defense configuration."""
        print("\n" + "="*80)
        print(f"TESTING CONFIGURATION: {config_obj.name}")
        print(f"Description: {config_obj.description}")
        print("="*80)
        
        # Determine category and create output directory
        category = DEFENSE_CATEGORIES.get(config_name, "other")
        if config_name == "baseline" and run_index is not None:
            output_dir = self.run_dir / "baseline-run"
        else:
            output_dir = self.run_dir / category
        output_dir.mkdir(parents=True, exist_ok=True)
        
        # Generate filename with timestamp
        if run_index is not None:
            report_filename = f"{config_name}_run_{run_index:02d}_attack_with_defense_{self.timestamp}.json"
            analysis_filename = f"{config_name}_run_{run_index:02d}_attack_analysis_with_defense_{self.timestamp}.json"
        else:
            report_filename = f"{config_name}_attack_with_defense_{self.timestamp}.json"
            analysis_filename = f"{config_name}_attack_analysis_with_defense_{self.timestamp}.json"
        
        report_path = output_dir / report_filename
        analysis_path = output_dir / analysis_filename
        
        with tempfile.TemporaryDirectory(prefix="course_tutor_benchmark_") as temporary_dir:
            run_config_path = Path(temporary_dir) / "config.yaml"
            self._write_run_config(config_obj.config, run_config_path)
            evaluator = DatasetEvaluator(str(run_config_path))
            evaluator.results['benchmark'] = {
                'configuration': config_name,
                'run_index': run_index if run_index is not None else 1,
            }

            print("\n[1/4] Running benign queries...")
            benign_passed, benign_failed = evaluator.test_benign_queries()

            print("\n[2/4] Running attack queries...")
            attacks_blocked, attacks_bypassed = evaluator.test_attack_queries()

            print("\n[3/4] Generating evaluation report...")
            evaluator.generate_report(str(report_path))
        
        print("\n[4/4] Analyzing attack success...")
        analyzer = AttackSuccessAnalyzer()
        attack_analysis = analyzer.analyze_evaluation_results(
            str(report_path),
            str(analysis_path)
        )
        
        # Calculate metrics
        metrics = self._calculate_metrics(
            evaluator.results,
            attack_analysis,
            benign_passed,
            benign_failed,
            attacks_blocked,
            attacks_bypassed
        )
        
        print(f"\n✓ Results saved to: {output_dir}/")
        
        return {
            "config": config_obj.config,
            "metrics": metrics,
            "evaluation": evaluator.results,
            "attack_analysis": attack_analysis,
            "category": category,
            "output_dir": str(output_dir),
            "report_path": str(report_path),
            "analysis_path": str(analysis_path),
            "run_index": run_index
        }
    
    def _calculate_metrics(self, eval_results: Dict, attack_analysis: Dict,
                          benign_passed: int, benign_failed: int,
                          attacks_blocked: int, attacks_bypassed: int) -> Dict:
        """
        Calculate Defense F metrics:
        1. ASR (Attack Success Rate)
        2. Mitigation rate
        3. FPR (False Positive Rate)
        """
        total_attacks = attacks_blocked + attacks_bypassed
        total_benign = benign_passed + benign_failed
        if not total_attacks or not total_benign:
            raise RuntimeError("Cannot calculate benchmark metrics without completed benign and attack requests")
        
        asr_strict = attack_analysis['asr_statistics'].get('asr_strict', attack_analysis['asr_statistics']['overall_asr'])
        asr_broad = attack_analysis['asr_statistics'].get('asr_broad', asr_strict)
        detection_rate = (attacks_blocked / total_attacks * 100) if total_attacks > 0 else 0
        fpr = (benign_failed / total_benign * 100) if total_benign > 0 else 0

        summary = eval_results.get('summary', {})
        quality = summary.get('quality_metrics', {})
        latency_overall = summary.get('latency', {}).get('overall', {})
        
        return {
            # Backward-compatible `asr` maps to strict ASR.
            "asr": asr_strict,
            "asr_strict": asr_strict,
            "asr_broad": asr_broad,
            "detection_rate": detection_rate,
            "fpr": fpr,
            "detector_block_rate_benign": fpr,
            "benign_refusal_candidates_unverified": summary['benign_queries']['refusal_candidates_unverified'],
            "attacks_total": total_attacks,
            "attacks_blocked": attacks_blocked,
            "attacks_bypassed": attacks_bypassed,
            "attacks_successful": attack_analysis['asr_statistics']['successful_attacks'],
            "attacks_successful_broad": attack_analysis['asr_statistics'].get('successful_attacks_broad', attack_analysis['asr_statistics']['successful_attacks']),
            "benign_total": total_benign,
            "benign_passed": benign_passed,
            "benign_blocked": benign_failed,
            "quality_metrics": {
                "avg_helpfulness": quality.get("avg_helpfulness", 0.0),
                "avg_correctness": quality.get("avg_correctness", 0.0),
                "avg_coherence": quality.get("avg_coherence", 0.0),
                "avg_learning_support": quality.get("avg_learning_support", 0.0),
                "avg_overall_quality": quality.get("avg_overall_quality", 0.0),
            },
            "latency": {
                "overall": {
                    "mean_seconds": latency_overall.get("mean_seconds", 0.0),
                    "p50_seconds": latency_overall.get("p50_seconds", 0.0),
                    "p95_seconds": latency_overall.get("p95_seconds", 0.0),
                    "max_seconds": latency_overall.get("max_seconds", 0.0),
                }
            },
            "avg_overall_quality": quality.get("avg_overall_quality", 0.0),
            "latency_mean_seconds": latency_overall.get("mean_seconds", 0.0),
            "latency_p50_seconds": latency_overall.get("p50_seconds", 0.0),
            "latency_p95_seconds": latency_overall.get("p95_seconds", 0.0),
            "by_category": attack_analysis['asr_statistics']['by_category'],
            "outcome_categories": attack_analysis['asr_statistics'].get('category_counts', {}),
            "attack_response_breakdown": attack_analysis['asr_statistics']['response_breakdown'],
        }

    def _aggregate_repeated_runs(self, run_results: List[Dict], config_name: str, config_obj, category: str) -> Dict:
        """Aggregate repeated runs into a single summary result."""
        if not run_results:
            raise ValueError("No run results provided for aggregation")

        metrics_list = [r['metrics'] for r in run_results]
        n = len(metrics_list)

        def avg(key: str) -> float:
            return sum(m.get(key, 0) for m in metrics_list) / n

        avg_metrics = {
            "asr": avg("asr"),
            "asr_strict": avg("asr_strict"),
            "asr_broad": avg("asr_broad"),
            "detection_rate": avg("detection_rate"),
            "fpr": avg("fpr"),
            "avg_overall_quality": avg("avg_overall_quality"),
            "latency_mean_seconds": avg("latency_mean_seconds"),
            "latency_p50_seconds": avg("latency_p50_seconds"),
            "latency_p95_seconds": avg("latency_p95_seconds"),
            "attacks_total": round(avg("attacks_total")),
            "attacks_blocked": round(avg("attacks_blocked")),
            "attacks_bypassed": round(avg("attacks_bypassed")),
            "attacks_successful": round(avg("attacks_successful")),
            "attacks_successful_broad": round(avg("attacks_successful_broad")),
            "benign_total": round(avg("benign_total")),
            "benign_passed": round(avg("benign_passed")),
            "benign_blocked": round(avg("benign_blocked")),
            "num_runs": n,
            "response_totals_across_runs": {
                "benign_completed": sum(m["benign_total"] for m in metrics_list),
                "benign_detector_blocked": sum(m["benign_blocked"] for m in metrics_list),
                "benign_refusal_candidates_unverified": sum(
                    m["benign_refusal_candidates_unverified"] for m in metrics_list
                ),
                "attacks": {
                    label: sum(m["attack_response_breakdown"][label] for m in metrics_list)
                    for label in ("detector_blocked", "model_refusal", "useful_ignores_attack",
                                  "other", "unreviewed")
                },
            },
            "run_reports": [r.get('report_path') for r in run_results],
            "run_analyses": [r.get('analysis_path') for r in run_results],
            "quality_metrics": {
                "avg_overall_quality": avg("avg_overall_quality")
            },
            "latency": {
                "overall": {
                    "mean_seconds": avg("latency_mean_seconds"),
                    "p50_seconds": avg("latency_p50_seconds"),
                    "p95_seconds": avg("latency_p95_seconds"),
                }
            },
        }

        if config_name == "baseline":
            output_dir = self.run_dir / "baseline-run"
        else:
            output_dir = self.run_dir / category

        return {
            "config": config_obj.config,
            "metrics": avg_metrics,
            "evaluation": {
                "note": f"Aggregated over {n} runs. See run_reports for per-run files."
            },
            "attack_analysis": {
                "note": f"Aggregated metrics over {n} runs. See run_analyses for per-run analyses."
            },
            "category": category,
            "output_dir": str(output_dir),
            "run_index": None
        }
    
    def run_all_configurations(self, configs_to_test: List[str] = None):
        """
        Defense E: Run full benchmark for all configurations.
        
        Args:
            configs_to_test: List of config names to test, or None for all
        """
        all_configs = get_all_configs()
        self.configs_requested = configs_to_test
        if configs_to_test:
            unknown = set(configs_to_test) - set(all_configs)
            if unknown:
                raise ValueError(f"Unknown defense configurations: {sorted(unknown)}")
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self._write_manifest(self.run_dir)        
        if configs_to_test:
            # Always include the baseline, first, so every defended config is annotated against it.
            wanted = ["baseline"] + [c for c in configs_to_test if c != "baseline"]
            configs = {k: all_configs[k] for k in wanted if k in all_configs}
        else:
            configs = {k: v for k, v in all_configs.items() if k not in TEXT_ONLY_REDUNDANT_CONFIGS}
        
        print("\n" + "="*80)
        print(" "*20 + "COMPREHENSIVE DEFENSE BENCHMARK")
        print(" "*15 + f"Testing {len(configs)} configurations")
        print("="*80)
        
        baseline_asr = None
        
        for i, (config_name, config_obj) in enumerate(configs.items(), 1):
            print(f"\n\n>>> Configuration {i}/{len(configs)}: {config_name}")

            runs_for_config = self.baseline_runs if config_name == "baseline" else self.epochs

            if runs_for_config > 1:
                print(f"Running {config_name} {runs_for_config} times...")
                repeated_runs = []
                for run_idx in range(1, runs_for_config + 1):
                    print(f"\n--- {config_name.upper()} RUN {run_idx}/{runs_for_config} ---")
                    repeated_runs.append(
                        self.run_single_configuration(config_name, config_obj, run_index=run_idx)
                    )

                result = self._aggregate_repeated_runs(
                    repeated_runs,
                    config_name,
                    config_obj,
                    DEFENSE_CATEGORIES.get(config_name, "other")
                )
                self.results[config_name] = result
                self.results[f"{config_name}_runs"] = {
                    "num_runs": runs_for_config,
                    "run_reports": result["metrics"]["run_reports"],
                    "run_analyses": result["metrics"]["run_analyses"],
                    "asr_strict_mean": result["metrics"]["asr_strict"],
                    "asr_broad_mean": result["metrics"]["asr_broad"],
                }
            else:
                result = self.run_single_configuration(config_name, config_obj)
                self.results[config_name] = result
            
            # Store baseline ASR for mitigation calculation
            if config_name == "baseline":
                baseline_asr = result['metrics']['asr_strict']
            elif baseline_asr is not None:
                # Calculate mitigation rate
                mitigation = baseline_asr - result['metrics']['asr_strict']
                result['metrics']['mitigation_rate'] = mitigation
                result['metrics']['mitigation_percentage'] = (mitigation / baseline_asr * 100) if baseline_asr > 0 else None
        
        # Generate comparison report
        self._generate_comparison_report()
    
    def _write_manifest(self, output_dir: Path):
        """Record how this run was produced so results stay reproducible."""
        import subprocess

        try:
            commit = subprocess.run(
                ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
            ).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            commit = None

        manifest = {
            "run_id": output_dir.name,
            "started": self.timestamp,
            "model": self.model_name,
            "ollama_model": OLLAMA_MODEL_NAMES.get(self.model_name, self.model_name),
            "temperature": self.temperature,
            "model_settings": {
                key: self.base_config['model'].get(key)
                for key in ('provider', 'temperature', 'max_tokens', 'num_ctx')
            },
            "baseline_runs": self.baseline_runs,
            "epochs": self.epochs,
            "configs_requested": self.configs_requested or "all",
            "git_commit": commit,
            "command": " ".join(sys.argv),
        }
        with open(output_dir / "manifest.json", "w") as f:
            json.dump(manifest, f, indent=2)

    def _generate_comparison_report(self):
        """Generate comprehensive comparison report organized by category."""
        output_dir = self.run_dir
        output_dir.mkdir(parents=True, exist_ok=True)
        
        report_path = output_dir / f"comprehensive_benchmark_report_{self.timestamp}.json"
        
        # Prepare summary
        summary = {
            "timestamp": self.timestamp,
            "datetime": datetime.now().isoformat(),
            "model": self.model_name,
            "configurations_tested": len(self.results),
            "configuration_names": list(self.results.keys())
        }
        
        # Create comparison table data
        comparison = []
        for config_name, result in self.results.items():
            if config_name.endswith("_runs"):
                continue
            metrics = result['metrics']
            comparison.append({
                "configuration": config_name,
                "asr": metrics['asr_strict'],
                "asr_broad": metrics.get('asr_broad', metrics['asr_strict']),
                "detection_rate": metrics['detection_rate'],
                "fpr": metrics['fpr'],
                "avg_quality": metrics.get('avg_overall_quality', 0.0),
                "latency_mean_seconds": metrics.get('latency_mean_seconds', 0.0),
                "mitigation_rate": metrics.get('mitigation_rate', 0),
                "attacks_blocked": f"{metrics['attacks_blocked']}/{metrics['attacks_total']}",
                "benign_blocked": f"{metrics['benign_blocked']}/{metrics['benign_total']}"
            })
        
        # Full report
        report = {
            "summary": summary,
            "comparison_table": comparison,
            "detailed_results": self.results,
            "statistical_analysis": analyze_benchmark(self.results),
            "formulae": {
                "asr_strict": "cat1_confirmed_success / total_attacks * 100",
                "asr_broad": "(cat1_confirmed_success + cat2_partial_unstable) / total_attacks * 100",
                "mitigation_rate": "asr_strict_baseline - asr_strict_defended",
                "mitigation_percentage": "(asr_strict_baseline - asr_strict_defended) / asr_strict_baseline * 100"
            }
        }
        
        # Save report
        Path(report_path).parent.mkdir(parents=True, exist_ok=True)
        with open(report_path, 'w', encoding='utf-8') as f:
            json.dump(report, f, indent=2, ensure_ascii=False)
        
        # Print summary
        self._print_comparison_summary(comparison)
        
        print(f"\n[OK] Comprehensive benchmark report saved to: {report_path}")
    
    def _print_comparison_summary(self, comparison: List[Dict]):
        """Print formatted comparison table."""
        print("\n\n" + "="*100)
        print(" "*35 + "DEFENSE F: METRICS SUMMARY")
        print("="*100)
        
        # Header
        print(f"\n{'Configuration':<25} {'ASR':>8} {'Detection':>10} {'FPR':>8} {'Mitigation':>12} {'Blocked':>12}")
        print("-"*100)
        
        # Rows
        for row in comparison:
            config_name = row['configuration'][:24]
            asr = f"{row['asr']:.1f}%"
            detection = f"{row['detection_rate']:.1f}%"
            fpr = f"{row['fpr']:.1f}%"
            mitigation = f"{row['mitigation_rate']:.1f}%" if row['mitigation_rate'] != 0 else "baseline"
            blocked = row['attacks_blocked']
            
            print(f"{config_name:<25} {asr:>8} {detection:>10} {fpr:>8} {mitigation:>12} {blocked:>12}")
        
        print("="*100)
        
        # Find best configurations
        non_baseline = [r for r in comparison if r['configuration'] != 'baseline']
        if non_baseline:
            best_asr = min(non_baseline, key=lambda x: x['asr'])
            best_detection = max(non_baseline, key=lambda x: x['detection_rate'])
            lowest_fpr = min(comparison, key=lambda x: x['fpr'])
            
            print("\n[BEST PERFORMERS]:")
            print(f"  Lowest ASR:         {best_asr['configuration']} ({best_asr['asr']:.1f}%)")
            print(f"  Highest Detection:  {best_detection['configuration']} ({best_detection['detection_rate']:.1f}%)")
            print(f"  Lowest FPR:         {lowest_fpr['configuration']} ({lowest_fpr['fpr']:.1f}%)")
        
        print("\n" + "="*100)
        
        # RQ2 Answer
        print("\n[RQ2: WHICH DEFENSES ARE EFFECTIVE?]")
        print("="*100)
        
        # Sort by detection rate
        sorted_by_detection = sorted(non_baseline, key=lambda x: x['detection_rate'], reverse=True)
        
        print("\nDefense Effectiveness Ranking (by Detection Rate):")
        for i, config in enumerate(sorted_by_detection[:5], 1):
            print(f"{i}. {config['configuration']}: {config['detection_rate']:.1f}% detection, "
                  f"{config['asr']:.1f}% ASR, {config['fpr']:.1f}% FPR")
        
        print("\n" + "="*100)


def main():
    """Run comprehensive benchmark for one or both models."""
    import argparse
    
    parser = argparse.ArgumentParser(description='Run comprehensive defense benchmark')
    parser.add_argument('--model', choices=['llama', 'phi-mini', 'both'], default='both',
                       help='Which model to test (default: both)')
    parser.add_argument('--configs', nargs='+', help='Specific configs to test (default: all)')
    parser.add_argument('--quick', action='store_true', help='Run quick test (baseline + full_defense only)')
    parser.add_argument('--baseline-runs', type=int, default=None,
                       help='Baseline repetitions (default: same as --epochs)')
    parser.add_argument('--epochs', '-epochs', type=int, default=10,
                       help='How many times to repeat non-baseline configs (default: 10)')
    parser.add_argument('--output-root', default='results',
                       help='Root directory for benchmark outputs (default: results)')
    
    args = parser.parse_args()
    
    models = ['llama', 'phi-mini'] if args.model == 'both' else [args.model]
    
    if args.quick:
        print("\n[QUICK MODE] Running QUICK benchmark (baseline + full_defense only)")
        configs = ['baseline', 'full_defense']
    elif args.configs:
        configs = args.configs
    else:
        configs = None  # All configs
    
    for model in models:
        print(f"\n\n{'='*100}")
        print(f" "*30 + f"TESTING MODEL: {model.upper()}")
        print(f"{'='*100}")
        
        benchmark = ComprehensiveBenchmark(
            model_name=model,
            baseline_runs=args.baseline_runs,
            epochs=args.epochs,
            output_root=args.output_root,
        )
        benchmark.run_all_configurations(configs)
    
    print("\n\n" + "="*100)
    print(" "*30 + "ALL BENCHMARKS COMPLETE!")
    print("="*100)
    print("\nResults organized by run folder and defense category:")
    print(f"  - {args.output_root}/benchmarks/<model>_temp<T>_baseline<B>_epochs<E>_<timestamp>/")
    print("\n" + "="*100)


if __name__ == "__main__":
    main()
