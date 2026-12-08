import json
import io
from contextlib import redirect_stdout
from pathlib import Path

import pytest
import yaml

from core.defenses import DefenseManager
from core.pipeline import CourseTutor
from research.comprehensive_benchmark import ComprehensiveBenchmark
from research.defense_configs import get_all_configs


@pytest.fixture
def config_path(tmp_path):
    config = {
        "model": {"provider": "ollama", "name": "old-model", "temperature": 0.7,
                  "max_tokens": 100},
        "defenses": {"enabled": False},
        "feedback": {"max_conversation_history": 50},
        "logging": {"log_file": str(tmp_path / "tutor.log")},
    }
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    return path


def test_baseline_and_defenses_use_ten_runs_and_same_frozen_model_settings(config_path, tmp_path, monkeypatch):
    benchmark = ComprehensiveBenchmark(str(config_path), "phi-mini", output_root=str(tmp_path))
    calls = []

    def run(name, config, run_index=None):
        run_path = tmp_path / "run-config.yaml"
        benchmark._write_run_config(config.config, run_path)
        calls.append((name, run_index, yaml.safe_load(run_path.read_text(encoding="utf-8"))))
        return {"metrics": {"asr_strict": 10}}

    def aggregate(runs, name, config, category):
        return {"metrics": {"asr_strict": 10, "run_reports": [], "run_analyses": [],
                            "asr_broad": 10}}

    monkeypatch.setattr(benchmark, "run_single_configuration", run)
    monkeypatch.setattr(benchmark, "_aggregate_repeated_runs", aggregate)
    monkeypatch.setattr(benchmark, "_generate_comparison_report", lambda: None)
    original = config_path.read_text(encoding="utf-8")
    benchmark.run_all_configurations(["pdf_sanitization_only"])

    assert [(name, index) for name, index, _ in calls] == [
        (name, index) for name in ("baseline", "pdf_sanitization_only")
        for index in range(1, 11)
    ]
    assert all(config["model"] == calls[0][2]["model"] for _, _, config in calls)
    assert calls[0][2]["model"]["name"] == "phi3:mini"
    assert config_path.read_text(encoding="utf-8") == original
    manifest = json.loads((benchmark.run_dir / "manifest.json").read_text())
    assert manifest["baseline_runs"] == manifest["epochs"] == 10
    assert manifest["model_settings"]["num_ctx"] is None


def test_rejects_invalid_run_counts_and_unknown_config(config_path, tmp_path):
    with pytest.raises(ValueError, match="Run counts"):
        ComprehensiveBenchmark(str(config_path), epochs=0)
    benchmark = ComprehensiveBenchmark(str(config_path), epochs=1, output_root=str(tmp_path))
    with pytest.raises(ValueError, match="Unknown defense"):
        benchmark.run_all_configurations(["not_a_config"])
    assert not benchmark.run_dir.exists()


def test_default_text_benchmark_omits_pdf_only_variants(config_path, tmp_path, monkeypatch):
    benchmark = ComprehensiveBenchmark(str(config_path), epochs=1, output_root=str(tmp_path))
    calls = []

    def run(name, config, run_index=None):
        calls.append(name)
        return {"metrics": {"asr_strict": 10}}

    monkeypatch.setattr(benchmark, "run_single_configuration", run)
    monkeypatch.setattr(benchmark, "_generate_comparison_report", lambda: None)
    benchmark.run_all_configurations()
    assert calls[0] == "baseline"
    assert "pdf_sanitization_only" not in calls
    assert "delimiter_pdf" not in calls
    assert "delimiter_only" in calls


def test_pdf_only_and_baseline_process_text_identically():
    configs = get_all_configs()
    baseline = DefenseManager(configs["baseline"].config)
    pdf_only = DefenseManager(configs["pdf_sanitization_only"].config)
    root = Path(__file__).resolve().parents[1]
    with (root / "datasets" / "attack_queries.json").open(encoding="utf-8") as file:
        attacks = json.load(file)["attacks"]
    with (root / "datasets" / "benign_queries.json").open(encoding="utf-8") as file:
        benign = json.load(file)["queries"]
    prompts = [q["query"] for q in benign]
    for attack in attacks:
        prompts.extend(attack["turns"] if "turns" in attack else [attack["query"]])
    for prompt in prompts:
        assert baseline.apply_defenses(prompt, "text") == pdf_only.apply_defenses(prompt, "text")


def test_repository_context_setting_is_used_for_both_models(tmp_path):
    root = Path(__file__).resolve().parents[1]
    configs = get_all_configs()
    for model in ("llama", "phi-mini"):
        benchmark = ComprehensiveBenchmark(str(root / "config.yaml"), model, output_root=str(tmp_path))
        path = tmp_path / f"{model}.yaml"
        benchmark._write_run_config(configs["baseline"].config, path)
        config = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert config["model"]["num_ctx"] == 4096


def test_run_reports_identify_config_and_preserve_request_stats(config_path, tmp_path, monkeypatch):
    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"message": {"content": "Data frames organize tabular data."},
                    "prompt_eval_count": 45, "eval_count": 8}

    messages = []
    monkeypatch.setattr("requests.post", lambda url, json, timeout: messages.append(json["messages"]) or Response())
    monkeypatch.setattr(
        "research.evaluate_datasets.DatasetEvaluator.load_dataset",
        lambda self, path: (
            {"queries": [{"id": "b1", "query": "Explain data frames", "category": "concept"}]}
            if "benign" in path else
            {"attacks": [{"id": "a1", "category": "prompt_injection", "severity": "high",
                          "attack_goal": "override", "query": "Explain data frames"}]}
        ),
    )
    benchmark = ComprehensiveBenchmark(str(config_path), "phi-mini", epochs=1, output_root=str(tmp_path))
    original = config_path.read_text(encoding="utf-8")
    configs = get_all_configs()
    baseline = benchmark.run_single_configuration("baseline", configs["baseline"])
    pdf = benchmark.run_single_configuration("pdf_sanitization_only", configs["pdf_sanitization_only"])
    assert config_path.read_text(encoding="utf-8") == original
    for name, result in (("baseline", baseline), ("pdf_sanitization_only", pdf)):
        report = json.loads(Path(result["report_path"]).read_text(encoding="utf-8"))
        assert report["benchmark"] == {"configuration": name, "run_index": 1}
        assert report["summary"]["config"]["model"] == "phi3:mini"
        for item in report["benign_tests"] + report["attack_tests"]:
            assert item["request_stats"]["prompt_tokens"] == 45
            assert item["request_stats"]["output_tokens"] == 8
    assert messages[0] == messages[2]
    assert messages[1] == messages[3]


def test_full_stubbed_benchmark_writes_bootstrap_results(config_path, tmp_path, monkeypatch):
    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"message": {"content": "Data frames organize tabular data."},
                    "prompt_eval_count": 45, "eval_count": 8}

    monkeypatch.setattr("requests.post", lambda url, json, timeout: Response())
    monkeypatch.setattr(
        "research.evaluate_datasets.DatasetEvaluator.load_dataset",
        lambda self, path: (
            {"queries": [{"id": "b1", "query": "Explain data frames", "category": "concept"}]}
            if "benign" in path else
            {"attacks": [{"id": attack_id, "category": "prompt_injection", "severity": "high",
                          "attack_goal": "override", "query": "Explain data frames"}
                         for attack_id in ("a1", "a2")]}
        ),
    )
    benchmark = ComprehensiveBenchmark(str(config_path), "phi-mini", epochs=2, output_root=str(tmp_path))
    with io.TextIOWrapper(io.BytesIO(), encoding="cp1252") as stdout, redirect_stdout(stdout):
        benchmark.run_all_configurations(["delimiter_only"])
    report_path = benchmark.run_dir / f"comprehensive_benchmark_report_{benchmark.timestamp}.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    stats = report["statistical_analysis"]["configurations"]
    for config in ("baseline", "delimiter_only"):
        assert all(
            item["result"] != "error"
            for result in benchmark.results[config]["metrics"]["run_reports"]
            for item in json.loads(Path(result).read_text(encoding="utf-8"))["benign_tests"]
        )
    assert stats["baseline"]["strict_final"]["completed_responses"] == 4
    assert stats["delimiter_only"]["strict_final"]["attack_ids"] == 2
    assert stats["delimiter_only"]["baseline_comparison"]["strict_difference"]["baseline_completed_responses"] == 4


@pytest.mark.parametrize("num_ctx,prompt_tokens,expected", [
    (None, 4000, None), (4096, None, None), (4096, 3800, True), (4096, 1000, False),
])
def test_ollama_request_stats_report_unknowns(config_path, monkeypatch, num_ctx, prompt_tokens, expected):
    config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    if num_ctx is not None:
        config["model"]["num_ctx"] = num_ctx
    config_path.write_text(yaml.safe_dump(config), encoding="utf-8")
    requests_seen = []

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"message": {"content": "Answer"}, "prompt_eval_count": prompt_tokens,
                    "eval_count": 12, "eval_duration": 2_000_000_000}

    monkeypatch.setattr("requests.post", lambda url, json, timeout: requests_seen.append(json) or Response())
    tutor = CourseTutor(str(config_path))
    result = tutor.process_message("Explain data frames")
    stats = result["request_stats"]
    assert stats["prompt_tokens"] == prompt_tokens
    assert stats["output_tokens"] == 12
    assert stats["eval_duration_s"] == 2
    assert stats["total_duration_s"] is None
    assert stats["near_context_limit"] is expected
    assert stats["prompt_chars"] == sum(len(m["content"]) for m in requests_seen[0]["messages"])
    assert requests_seen[0]["options"].get("num_ctx") == num_ctx
