#!/usr/bin/env python3
"""Deterministic stratified 500-composer sample for LLM sensitivity & replicate runs.

Writes data/llm_ledger/sensitivity_ids.txt (500 unique composer IDs, seeded shuffle):
  - All 100 Gold v2 composers (data/gold/r020/composers_design.tsv)
  - All remaining Wikidata-styled composers (153 total; 135 new beyond Gold v2)
  - All remaining pilot composers (100 total; 59 new beyond Gold v2 ∪ Wikidata,
    bridging directly to the existing medium-effort pilot runs)
  - 100 additional composers with a mapped dominant IMSLP period:
      40 romantic, 40 early_20th_century, 15 modern, 5 other_or_tie
  - 106 additional tail composers without an IMSLP period:
      20 pd, 56 not_pd, 30 unknown_death

Stratification uses pre-LLM external attributes only (never LLM outputs or agreement).
Excludes qa_flags containing not_human or no_composer_occupation, and (when a ledger
is provided) restricts to composers sharing identical input hashes across all three
full-pass labellers in both closed@style-v1 and grounded@style-v2.
"""

from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path
from typing import Any

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import DATA_DIR, dump_tsv_path  # noqa: E402
from llm_style_pass import LEDGER_DIR, load_id_file  # noqa: E402
from pilot_sample import EXCLUDE_FLAGS, _as_str, has_excluded_qa, sample_ids  # noqa: E402
from style_agreement import (  # noqa: E402
    LEDGER_PATH,
    THREE_WAY_CONDITIONS,
    THREE_WAY_LABELLERS,
    composer_refs,
    group_ledger,
    load_ledger,
)

SEED = 20261222
OUT_PATH = LEDGER_DIR / "sensitivity_ids.txt"
DEFAULT_GOLD_DESIGN = DATA_DIR / "gold" / "r020" / "composers_design.tsv"
DEFAULT_PILOT_IDS = LEDGER_DIR / "pilot_ids.txt"

IMSLP_QUOTAS: tuple[tuple[str, int], ...] = (
    ("romantic", 40),
    ("early_20th_century", 40),
    ("modern", 15),
    ("other_or_tie", 5),
)
TAIL_PD_QUOTAS: tuple[tuple[str, int], ...] = (
    ("pd", 20),
    ("not_pd", 56),
    ("unknown_death", 30),
)


def shared_three_way_ids(ledger_path: Path) -> set[str]:
    """Composer IDs sharing an identical input_hash across all 3 full-pass labellers in both conditions."""
    groups = group_ledger(load_ledger(ledger_path))
    per_cond: list[set[str]] = []
    for cond in THREE_WAY_CONDITIONS:
        sets = [groups.get((lab, cond), {}) for lab in THREE_WAY_LABELLERS]
        common = set.intersection(*(set(s) for s in sets))
        per_cond.append(
            {cid for cid in common if len({s[cid].get("input_hash") for s in sets}) == 1}
        )
    return set.intersection(*per_cond) if per_cond else set()


def _imslp_bucket(dom: set[str]) -> str:
    if not dom:
        return "none"
    if len(dom) > 1:
        return "other_or_tie"
    only = next(iter(dom))
    if only in {"romantic", "early_20th_century", "modern"}:
        return only
    return "other_or_tie"


def build_sample(
    composers: pd.DataFrame,
    works: pd.DataFrame,
    *,
    gold_ids: list[str],
    pilot_ids: list[str],
    eligible_ids: set[str] | None = None,
    seed: int = SEED,
    imslp_quotas: tuple[tuple[str, int], ...] = IMSLP_QUOTAS,
    tail_quotas: tuple[tuple[str, int], ...] = TAIL_PD_QUOTAS,
) -> tuple[list[str], dict[str, Any]]:
    """Build deterministic stratified sample; returns (shuffled_ids, aggregate_summary)."""
    rng = random.Random(seed)
    df = composers.copy()
    df["composer_id"] = df["composer_id"].astype(str)
    df = df[~df["qa_flags"].map(has_excluded_qa)].copy()
    if eligible_ids is not None:
        df = df[df["composer_id"].isin(eligible_ids)].copy()

    valid = set(df["composer_id"])
    _, imslp_dom = composer_refs(df, works)
    df["_src"] = df["style_tags_src"].map(_as_str)
    df["_pd"] = df["eu_pd_status"].map(_as_str)
    df["_imslp_bucket"] = df["composer_id"].map(lambda cid: _imslp_bucket(imslp_dom.get(cid, set())))

    chosen: set[str] = set()
    counts: dict[str, int] = {}

    # 1. All eligible Gold v2 composers
    gold_keep = sorted(set(gold_ids) & valid)
    chosen.update(gold_keep)
    counts["gold_v2_total"] = len(gold_keep)
    counts["gold_v2_added"] = len(gold_keep)

    # 2. All eligible Wikidata-styled composers
    wd_all = sorted(df.loc[df["_src"] == "wikidata", "composer_id"].tolist())
    wd_new = [cid for cid in wd_all if cid not in chosen]
    chosen.update(wd_new)
    counts["wikidata_total"] = len(wd_all)
    counts["wikidata_added"] = len(wd_new)

    # 3. All eligible pilot composers (medium-effort bridge)
    pilot_all = sorted(set(pilot_ids) & valid)
    pilot_new = [cid for cid in pilot_all if cid not in chosen]
    chosen.update(pilot_new)
    counts["pilot_total"] = len(pilot_all)
    counts["pilot_added"] = len(pilot_new)

    # 4. Stratified remaining IMSLP-period composers
    rem = df[~df["composer_id"].isin(chosen)].copy()
    imslp_added = 0
    for bucket, quota in imslp_quotas:
        pool = rem.loc[rem["_imslp_bucket"] == bucket, "composer_id"].tolist()
        picked = sample_ids(pool, quota, rng)
        chosen.update(picked)
        counts[f"imslp_{bucket}_added"] = len(picked)
        imslp_added += len(picked)
    counts["imslp_stratified_added"] = imslp_added

    # 5. Stratified remaining tail (no IMSLP period) composers by eu_pd_status
    rem_tail = df[(~df["composer_id"].isin(chosen)) & (df["_imslp_bucket"] == "none")].copy()
    tail_added = 0
    for status, quota in tail_quotas:
        pool = rem_tail.loc[rem_tail["_pd"] == status, "composer_id"].tolist()
        picked = sample_ids(pool, quota, rng)
        chosen.update(picked)
        counts[f"tail_{status}_added"] = len(picked)
        tail_added += len(picked)
    counts["tail_stratified_added"] = tail_added

    # Deterministic seeded shuffle mixes strata uniformly across batches and hides stratum order.
    ordered = sorted(chosen)
    rng.shuffle(ordered)

    # Aggregate coverage summary (never per-composer items).
    selected_df = df[df["composer_id"].isin(chosen)]
    summary: dict[str, Any] = {
        "seed": seed,
        "total": len(ordered),
        "strata_counts": counts,
        "total_with_imslp_period": int((selected_df["_imslp_bucket"] != "none").sum()),
        "total_without_imslp_period": int((selected_df["_imslp_bucket"] == "none").sum()),
        "by_eu_pd_status": {
            str(k): int(v) for k, v in selected_df["_pd"].value_counts().sort_index().items()
        },
    }
    return ordered, summary


def write_ids(path: Path, ids: list[str], *, summary: dict[str, Any], dump: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    sc = summary["strata_counts"]
    lines = [
        "# stratified 500-composer sensitivity & replicate sample for LLM style passes",
        f"# dump={dump} seed={summary['seed']} n={summary['total']} order=seeded_shuffle",
        (
            f"# core: gold_v2={sc['gold_v2_total']} "
            f"wikidata={sc['wikidata_total']} (+{sc['wikidata_added']}) "
            f"pilot_bridge={sc['pilot_total']} (+{sc['pilot_added']})"
        ),
        (
            f"# imslp_stratified=+{sc['imslp_stratified_added']} "
            f"(romantic={sc.get('imslp_romantic_added', 0)}, "
            f"early_20th_century={sc.get('imslp_early_20th_century_added', 0)}, "
            f"modern={sc.get('imslp_modern_added', 0)}, "
            f"other_or_tie={sc.get('imslp_other_or_tie_added', 0)})"
        ),
        (
            f"# tail_stratified=+{sc['tail_stratified_added']} "
            f"(pd={sc.get('tail_pd_added', 0)}, "
            f"not_pd={sc.get('tail_not_pd_added', 0)}, "
            f"unknown_death={sc.get('tail_unknown_death_added', 0)})"
        ),
        (
            f"# coverage: imslp_period={summary['total_with_imslp_period']} "
            f"no_imslp_period={summary['total_without_imslp_period']} "
            f"excluded_qa_flags={','.join(EXCLUDE_FLAGS)}"
        ),
        *ids,
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")


def run(args: argparse.Namespace) -> int:
    composers = pd.read_csv(dump_tsv_path("composers", args.dump), sep="\t", low_memory=False)
    works = pd.read_csv(dump_tsv_path("works", args.dump), sep="\t", low_memory=False)
    gold_df = pd.read_csv(Path(args.gold_design), sep="\t", low_memory=False)
    gold_ids = gold_df["composer_id"].astype(str).tolist()
    pilot_ids = load_id_file(Path(args.pilot_ids)) if args.pilot_ids else []
    eligible = None if args.no_ledger_filter else shared_three_way_ids(Path(args.ledger))

    ids, summary = build_sample(
        composers,
        works,
        gold_ids=gold_ids,
        pilot_ids=pilot_ids,
        eligible_ids=eligible,
        seed=int(args.seed),
    )
    out = Path(args.out) if args.out else OUT_PATH
    write_ids(out, ids, summary=summary, dump=args.dump)
    print(
        f"Wrote {summary['total']} ids → {out} (seed={summary['seed']}, "
        f"imslp_period={summary['total_with_imslp_period']}, "
        f"tail={summary['total_without_imslp_period']}, "
        f"pd_status={summary['by_eu_pd_status']})"
    )
    return 0


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dump", required=True)
    p.add_argument("--gold-design", default=str(DEFAULT_GOLD_DESIGN))
    p.add_argument("--pilot-ids", default=str(DEFAULT_PILOT_IDS))
    p.add_argument("--ledger", default=str(LEDGER_PATH))
    p.add_argument("--no-ledger-filter", action="store_true")
    p.add_argument("--seed", type=int, default=SEED)
    p.add_argument("--out", default=None, help="Output path (default: data/llm_ledger/sensitivity_ids.txt)")
    raise SystemExit(run(p.parse_args()))


if __name__ == "__main__":
    main()
