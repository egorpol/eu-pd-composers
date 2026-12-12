#!/usr/bin/env python3
"""Refresh IMSLP General Information from cached work-page wikitext, offline."""

from __future__ import annotations

import argparse
import json
import logging
from collections import Counter
from datetime import datetime, timezone
from typing import Any

import pandas as pd

import common
from force_family import force_family_from_instrumentation, map_force_family_with_geninfo
from imslp import GENINFO_COLUMNS, GENINFO_FIELDS, PAGE_WIKITEXT_NAMESPACE, parse_imslppage_geninfo
from remap_force import rollup_composers

log = logging.getLogger("remap_geninfo")


def remap_geninfo(
    composers: pd.DataFrame, works: pd.DataFrame, *, preserve_schema: bool = False,
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    """Refresh cached rows, preserving force decisions for unavailable work pages."""
    works_out = works.copy()
    if not preserve_schema:
        for col in GENINFO_COLUMNS[:-1]:
            if col not in works_out:
                works_out[col] = ""
        cat_values = works_out.pop("catalogue_number") if "catalogue_number" in works_out else ""
        works_out.insert(works_out.columns.get_loc("composition_year") + 1, "catalogue_number", cat_values)
    columns = [col for col in GENINFO_COLUMNS if col in works_out]
    page_state: Counter[str] = Counter()
    transitions: Counter[str] = Counter()
    changed_force = kept_prior = llm_preserved_over_other = tags_preserved = 0
    no_geninfo_fields = 0

    for idx, row in works.iterrows():
        pageid = str(row.get("imslp_pageid") or "").strip().split(".")[0]
        if not pageid:
            state = "no_pageid"
        elif (cached := common.cache_get(PAGE_WIKITEXT_NAMESPACE, pageid)) is None:
            page_state["not_cached"] += 1
            kept_prior += int(any(row.get(col, "") for col in columns))
            continue
        elif cached.get("missing") or cached.get("redirect"):
            state = "redirect_or_missing"
        else:
            state = "parsed"

        page_state[state] += 1
        fields = parse_imslppage_geninfo(cached.get("wikitext") or "") if state == "parsed" else {}
        for col in columns:
            works_out.at[idx, col] = fields.get(GENINFO_FIELDS[col], "")
        if state != "parsed":
            continue
        no_geninfo_fields += int(not fields)

        old_f = row.get("force_family", "")
        old_s = row.get("force_family_src", "")
        if old_s == "imslp_tags" and old_f not in {"", "unclassified", "other"}:
            tags_preserved += 1
            continue
        instrumentation = fields.get("Instrumentation", "")
        family, source = map_force_family_with_geninfo(
            row.get("imslp_genre_categories", ""), row.get("title", ""), instrumentation,
            current_family=old_f, current_src=old_s, recompute=True,
        )
        if (family, source) != (old_f, old_s):
            works_out.at[idx, "force_family"] = family
            works_out.at[idx, "force_family_src"] = source
            changed_force += 1
            transitions[f"{old_s or '(blank)'} -> {source}"] += 1
        elif old_s.startswith("llm") and old_f not in {"", "unclassified"}:
            if force_family_from_instrumentation(instrumentation)[0] == "other":
                llm_preserved_over_other += 1

    composers_out = rollup_composers(composers, works_out)
    if preserve_schema:
        composers_out = composers_out.reindex(columns=composers.columns)
    report = {
        "coverage": {col: int(works_out[col].ne("").sum()) for col in columns},
        "page_state": dict(page_state),
        "no_geninfo_fields": no_geninfo_fields,
        "kept_prior": kept_prior,
        "force_changed": changed_force,
        "force_source_transitions": dict(sorted(transitions.items())),
        "llm_before": int(works["force_family_src"].str.startswith("llm").sum()),
        "llm_after": int(works_out["force_family_src"].str.startswith("llm").sum()),
        "llm_preserved_over_other": llm_preserved_over_other,
        "strong_imslp_tags_preserved_on_parsed_pages": tags_preserved,
    }
    return composers_out, works_out, report


def run(args: argparse.Namespace) -> None:
    src, out_id = args.from_dump, args.to or common.next_revision_id()
    c_path = common.dump_tsv_path("composers", out_id)
    w_path = common.dump_tsv_path("works", out_id)
    meta_path = common.dump_meta_path(out_id)
    if not args.dry_run:
        for path in (c_path, w_path, meta_path):
            if path.exists():
                raise FileExistsError(f"Refusing to overwrite existing dump: {path}")

    composers, works = (
        pd.read_csv(common.dump_tsv_path(stem, src), sep="\t", dtype=str, keep_default_na=False)
        for stem in ("composers", "works")
    )
    composers_out, works_out, report = remap_geninfo(
        composers, works, preserve_schema=args.preserve_schema,
    )
    print(f"GenInfo {src} -> {out_id} ({len(works_out)} works)")
    for key, value in report.items():
        print(f"  {key}: {value}")
    if args.dry_run:
        return

    source_meta = common.dump_meta_path(src)
    meta = json.loads(source_meta.read_text(encoding="utf-8")) if source_meta.exists() else {}
    meta.update({
        "dump_id": out_id,
        "tool_version": common.TOOL_VERSION,
        "schema_version": common.SCHEMA_VERSION,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "derived_from_dump_id": src,
        "enrichment": "remap_geninfo",
        "output_files": {"composers": c_path.name, "works": w_path.name},
        "row_counts": {"composers": len(composers_out), "works": len(works_out)},
        "composer_columns": list(composers_out.columns),
        "work_columns": list(works_out.columns),
        "geninfo": report,
    })
    for frame, path in ((composers_out, c_path), (works_out, w_path)):
        if "dump_date" in frame:
            frame["dump_date"] = out_id
        frame.to_csv(path, sep="\t", index=False, mode="x")
    with meta_path.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(meta, indent=2) + "\n")
    log.info("Wrote %s → %s, %s", out_id, c_path.name, w_path.name)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from-dump", required=True)
    parser.add_argument("--to", help="Output revision id (default: next rNNN)")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--preserve-schema", action="store_true", help="Refresh only existing GenInfo columns")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    run(parser.parse_args())


if __name__ == "__main__":
    main()
