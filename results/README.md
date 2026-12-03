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

## Older results (before this convention)

Existing folders keep their original names and are not renamed:

- `final_results/`: one consolidated copy of each `comprehensive_benchmark_report_<timestamp>.json`
- `baseline-runs-temp-0/`, `defense-runs-temp-0/`, `temp-0-all-*`, `temp-0.7-all-*`: per-run detail files
- `e4_v2/`: essay-feedback experiment outputs (`combined.csv`, per-model JSON) and manual annotation
- `E4_manual_review.xlsx`, `temp-0-all-10/temp-0-all-10-review.xlsx`: manual review sheets
