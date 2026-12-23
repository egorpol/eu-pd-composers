# LLM style-label ledger

Append-only, committed record of model style judgements for research agreement
work. **This ledger is the replayable record** — the dump refresh pipeline must
never call a model. `scripts/apply_llm_styles.py` deterministically replays the
committed ledger into the dump's four `llm_style_*` columns.

## Files

| File | Role |
|---|---|
| `style_labels.jsonl` | One JSON object per line for each composer, condition, labeller and draw |
| `runs.jsonl` | One JSON object per labelling run (args, CLI version, counts, failures) |
| `pilot_ids.txt` | Deterministic ~100-composer pilot sample (`scripts/pilot_sample.py`) |
| `sensitivity_ids.txt` | Deterministic 500-composer stratified sensitivity & replicate sample (`scripts/sensitivity_sample.py`) |

`style_labels.jsonl` is created by the maintainer's pilot / full runs
(`scripts/llm_style_pass.py`). Do not invent ledger rows by hand.

## `style_labels.jsonl` fields

| Field | Meaning |
|---|---|
| `composer_id` | Wikidata Q-id (dump key) |
| `condition` | `closed` (model knowledge only) or `grounded` (Wikipedia lead supplied) |
| `backend` | `codex`, `cursor`, `claude` (Claude Code CLI, `claude -p`), or `antigravity` (sensitivity workflow) |
| `model` | Pinned model id passed to the CLI |
| `effort` | Reasoning effort (codex, claude); empty string when unused |
| `prompt_version` | Per condition (`PROMPT_VERSIONS`): `closed` = `style-v1`; `grounded` = `style-v2` (lead + own knowledge). `style-v1` grounded rows are the strict lead-only variant, kept as a finding |
| `input_hash` | sha256 of canonical JSON `{"prompt_version","record"}` for the input sent to the model |
| `styles` | 0–3 vocabulary slugs, most characteristic first |
| `primary_period` | One of `ERA_SLUGS` or `unknown` |
| `confidence` | `low` \| `medium` \| `high` |
| `run_id` | Run that produced this line |
| `batch_id` | Batch within the run |
| `created_at` | UTC timestamp |
| `replicate` | Optional positive integer draw number. Omitted on primary rows |

Provenance for agreement: compare ledger `styles` / `primary_period` to dump
Wikidata `style_tags` (`style_tags_src=wikidata`) and to IMSLP work periods
(`imslp_style`), mapped via `scripts/style_vocab.py`. None of these sources is
ground truth; disagreement is the finding.

## Dump replay policy

The pipeline uses only `condition=grounded`, `prompt_version=style-v2` and these
exact `(backend, model, effort)` labellers: `(codex, gpt-6.1-sol, low)`,
`(cursor, grok-4.7-low, "")` and `(claude, claude-haiku-5-5, low)` (run on r020,
2026-10-28; in the dump since r021). The first two make the consensus; all three
are recorded in `llm_style_votes` and `llm_period_votes`. Closed-book, earlier
prompts and sensitivity runs remain research records. Policy constants live in
`scripts/apply_llm_styles.py`; [docs/LLM_STYLES.md](../../docs/LLM_STYLES.md)
compares the three labellers.

Replay ignores replicate rows. The latest `created_at` per composer/labeller wins (later line for ties), even
when `input_hash` differs. Consensus is the styles shared by the first two, in Codex
order; the primary period is kept only when both agree and it is not `unknown`.
Votes retain disagreement and empty-list abstention. `llm_style_src` is set
when both consensus labellers have a row, distinguishing no consensus from missing labels.
Meta records the policy, ledger SHA-256 and counts. Legacy unledgered LLM styles
are retired from `style_tags`; the ledger is the only LLM composer-style source.

## Resume / skip rule

Before calling a model, `llm_style_pass.py` skips a composer when the ledger
already contains a line with the same:

`(composer_id, condition, model, effort, prompt_version, input_hash)`

Changing the input record (e.g. a refreshed Wikipedia lead) changes
`input_hash` and therefore re-labels. Changing `prompt_version` likewise.

## Test–retest replicates

Pass `--replicate N` to `scripts/llm_style_pass.py` to run a separate draw on
`data/llm_ledger/sensitivity_ids.txt`. Each positive integer has its own resume
scope. Primary rows share the baseline scope, including any rows with
`"replicate": null`. The runner adds `"replicate": N` to each replicate label
and to the corresponding `args` in `runs.jsonl`. Primary output keeps the
existing schema.

The default agreement report, `--three-way`, `--sensitivity`, `apply_llm_styles.py`,
and `gold_set.py` use primary rows only. Use `--replicates` to compare baseline and
replicate draws on matching input hashes, with aggregate output in Markdown and
optional JSON.

```sh
python scripts/style_agreement.py --dump r021 --replicates \
  --ids data/llm_ledger/sensitivity_ids.txt
```

## Related scripts

- `scripts/style_vocab.py` — controlled vocabulary + IMSLP/Wikidata maps
- `scripts/fetch_wikipedia_leads.py` — cache Wikipedia leads (`wikipedia_lead`)
- `scripts/llm_style_pass.py` — labelling runner (ledger writer)
- `scripts/apply_llm_styles.py` — offline grounded-consensus replay into dumps
- `scripts/style_agreement.py` — markdown/JSON agreement report; `--three-way` compares the full-pass labellers on composers whose input hash all of them share; `--sensitivity` compares 4th-vendor / reasoning-tier sensitivity runs on shared inputs
- `scripts/pilot_sample.py` — stratified pilot id list
- `scripts/sensitivity_sample.py` — stratified 500-composer sensitivity & replicate id list
