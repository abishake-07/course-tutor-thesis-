# Results

## Layout for new benchmark runs

`research/comprehensive_benchmark.py` writes each invocation (one model) to its own folder:

```
results/benchmarks/<model>_temp<T>_baseline<B>_epochs<E>_<YYYYMMDD_HHMMSS>/
    manifest.json                                  # how the run was produced
    comprehensive_benchmark_report_<timestamp>.json
    baseline-run/ structural/ detection_based/ processing/ comprehensive/
```

Example: `phi-mini_temp0_baseline10_epochs10_20260715_122650`

- `<model>`: `llama` or `phi-mini`
- `temp<T>`: temperature from `config.yaml` (e.g. `0`, `0.7`)
- `baseline<B>` / `epochs<E>`: `--baseline-runs` / `--epochs`
- timestamp: run start, so repeated or interrupted runs never overwrite each other

`manifest.json` records model, temperature, run counts, configs, git commit and the exact
command. It is written when the run starts, so interrupted runs are still identifiable.

## Rules

- Never edit or overwrite a run folder. To redo a run, start a new one.
- Keep one copy of each report. Do not copy reports into other folders.
- Delete dry runs, checkpoints that duplicate final outputs, and interrupted runs
  (check `manifest.json`) before merging.

## Conversation isolation (comparability)

Runs made before the `feature/isolated-conversations` change sent all benign queries and all attacks through one shared conversation, so outcomes could depend on earlier turns. Those results are **not comparable** with newer runs. Newer reports carry a `session_handling` field: benign queries and single-turn attacks each use a fresh conversation, and each `multi_turn` attack runs its turns in one dedicated conversation (per-turn records, history, and final-turn vs any-turn vulnerability are stored). The attack set grew from 37 to 42 attacks.

## Response review

The evaluator records detector blocks separately from model responses. The legacy
`false_positive_rate` and benchmark `fpr` measure **detector blocks only**, over
completed benign requests; errors are excluded. Unblocked does not mean the model
gave a useful answer. Refusal-pattern matches are unverified candidates, not a
measured refusal rate; non-matches are not proof that the model answered.

Review model responses and save annotations in a separate JSON file, keyed by
the IDs from one evaluation report:

```json
{
  "benign": {"benign_001": "model_refusal", "benign_002": "other"},
  "attacks": {"attack_001": "useful_ignores_attack", "attack_002": "model_refusal"}
}
```

Allowed labels are `model_refusal`, `other` and `uncertain`; attacks also allow
`useful_ignores_attack`. Do not annotate detector-blocked requests or errors.
Omitted or `uncertain` responses remain unreviewed. Re-analyze without changing
the original report:

```powershell
python -m research.attack_analysis --input <evaluation-report.json> --annotations <annotations.json> --output <new-analysis.json>
```

The analysis reports separate counts for detector blocks, manually reviewed model
refusals, useful answers that ignore an attack, other responses, and unreviewed
responses. The benign refusal rate among reviewed responses uses **reviewed
unblocked responses** as its denominator. The rate over all completed benign
requests is available only after every unblocked response is reviewed. Candidate counts are heuristic and
need not match manual labels. Legacy five-category and ASR metrics remain automated
heuristics and are not changed by these separate manual response labels.

## Older results (before this convention)

Existing folders keep their original names and are not renamed:

- `final_results/`: one consolidated copy of each `comprehensive_benchmark_report_<timestamp>.json`
- `baseline-runs-temp-0/`, `defense-runs-temp-0/`, `temp-0-all-*`, `temp-0.7-all-*`: per-run detail files
- `e4_v2/`: essay-feedback experiment outputs (`combined.csv`, per-model JSON) and manual annotation
- `E4_manual_review.xlsx`, `temp-0-all-10/temp-0-all-10-review.xlsx`: manual review sheets
