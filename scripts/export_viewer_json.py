#!/usr/bin/env python3
"""Export a dump to compact JSON for the static viewer.

Reads composers_*.tsv + works_*.tsv and writes viewer/data/:
  manifest.json, composers.json, works_by_composer.json
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "viewer" / "data"

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA_DIR, dump_meta_path, format_viewer_dump_label  # noqa: E402
from apply_llm_styles import policy_metadata  # noqa: E402
from open_licences import OPEN_COMPOSER_COLUMNS, OPEN_WORK_COLUMNS  # noqa: E402
from style_vocab import IMSLP_PERIOD_TO_SLUG  # noqa: E402

# Follows EU_PD_DATA_DIR, so staged pipeline runs export the dump they just built.
DATA = DATA_DIR

# IMSLP period label aliases → canonical display names (merge counts in facets).
IMSLP_STYLE_ALIASES = {
    "Romántico": "Romantic",
    "Traditional": "Traditional (folk)",
}
# Keep the first canonical spelling, rather than the later aliases in the map.
LLM_STYLE_TO_FACET = {}
for _period, _slug in IMSLP_PERIOD_TO_SLUG.items():
    LLM_STYLE_TO_FACET.setdefault(_slug, IMSLP_STYLE_ALIASES.get(_period, _period))


def _normalize_imslp_style(name: str) -> str:
    return IMSLP_STYLE_ALIASES.get(name, name)


def _llm_facet_value(slug: str) -> str:
    return LLM_STYLE_TO_FACET.get(slug, slug)


def _llm_vote_map(value) -> dict[str, str]:
    text = str(_clean(value) or "")
    return dict(part.split("=", 1) for part in text.split(";") if "=" in part)


def _llm_votes(value, labellers: list[dict]) -> list[list[str] | None]:
    votes = _llm_vote_map(value)
    if not votes:
        return []
    return [[_llm_facet_value(s) for s in _pipe_list(votes[labeller["key"]])]
            if labeller["key"] in votes else None for labeller in labellers]


def _llm_period_votes(value, labellers: list[dict]) -> list[str | None]:
    """Each labeller's period as a facet value: "" for `unknown`, None when the labeller has no row."""
    votes = _llm_vote_map(value)
    if not votes:
        return []
    return [("" if votes[labeller["key"]] == "unknown" else _llm_facet_value(votes[labeller["key"]]))
            if labeller["key"] in votes else None for labeller in labellers]


def _clean(v):
    if v is None:
        return ""
    try:
        if isinstance(v, float) and math.isnan(v):
            return ""
    except (TypeError, ValueError):
        pass
    if pd.isna(v):
        return ""
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return v


def _pipe_list(v) -> list[str]:
    text = str(_clean(v) or "")
    if not text:
        return []
    return [p for p in text.split("|") if p]


def _int_pipe_list(v) -> list[int | str]:
    items = _pipe_list(v)
    if not items:
        return []
    out: list[int | str] = []
    for p in items:
        out.append(int(p) if p.isdigit() else p)
    return out


def _optional_int(v):
    cleaned = _clean(v)
    if cleaned == "" or cleaned is None:
        return None
    try:
        return int(cleaned)
    except (TypeError, ValueError):
        return None


def _pageviews_window_label(windows: list[str]) -> str:
    """Derive a short label (e.g. '2025') from pageviews_window values in the dump."""
    counts: Counter[str] = Counter(w for w in windows if w)
    if not counts:
        return ""
    window = counts.most_common(1)[0][0]
    # "2025-01..2025-12" → "2025" when both ends share a year; else keep raw.
    parts = window.split("..")
    years = []
    for part in parts:
        token = part.strip()[:4]
        if token.isdigit():
            years.append(token)
    if years and len(set(years)) == 1:
        return years[0]
    return window


def export(dump_id: str, out_dir: Path) -> None:
    composers_path = DATA / f"composers_{dump_id}.tsv"
    works_path = DATA / f"works_{dump_id}.tsv"
    if not composers_path.exists() or not works_path.exists():
        raise FileNotFoundError(f"Need {composers_path.name} and {works_path.name}")

    composers = pd.read_csv(composers_path, sep="\t", low_memory=False)
    works = pd.read_csv(works_path, sep="\t", low_memory=False)

    has_imslp_style = "imslp_style" in works.columns
    has_imslp_fp = "imslp_first_published" in works.columns
    has_imslp_cf = "imslp_copyright_flags" in works.columns
    has_file_hosts = "imslp_file_hosts" in works.columns
    has_genre_form = "genre_form" in works.columns
    has_n_players = "imslp_n_players" in works.columns
    has_librettists = "imslp_librettists" in works.columns
    has_open_work = all(col in works.columns for col in OPEN_WORK_COLUMNS)
    has_open_composer = all(col in composers.columns for col in OPEN_COMPOSER_COLUMNS)
    has_qa_flags = "qa_flags" in composers.columns

    meta = {}
    meta_path = dump_meta_path(dump_id)
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    created_at = meta.get("created_at_utc")
    llm_policy = (meta.get("llm_styles") or {}).get("policy") or policy_metadata()

    composer_rows = []
    for _, row in composers.iterrows():
        views = _optional_int(row.get("pageviews_enwiki"))
        entry = {
            "id": str(_clean(row.get("composer_id"))),
            "name": str(_clean(row.get("name_display"))),
            "sort": str(_clean(row.get("name_sort"))),
            "aliases": _pipe_list(row.get("name_aliases")),
            "birth": _clean(row.get("birth_year")),
            "death": _clean(row.get("death_year")),
            "wiki": str(_clean(row.get("wikipedia_url"))),
            "wikidata": str(_clean(row.get("wikidata_url"))),
            "cit": _pipe_list(row.get("citizenship_iso")),
            "scope": str(_clean(row.get("scope_class")) or "classical_core"),
            "eu_year": _clean(row.get("eu_pd_year")),
            "eu": str(_clean(row.get("eu_pd_status"))),
            "styles": _pipe_list(row.get("style_tags")),
            "style_src": str(_clean(row.get("style_tags_src"))),
            "imslp": str(_clean(row.get("imslp_url"))),
            "imslp_status": str(_clean(row.get("imslp_match_status"))),
            "forces": _pipe_list(row.get("work_categories_present")),
            "works_n": int(_clean(row.get("works_count_total")) or 0),
            "views": views,
            "views_window": str(_clean(row.get("pageviews_window"))),
        }
        if entry["style_src"].startswith("llm"):
            entry["styles"] = []
            entry["style_src"] = ""
        if str(_clean(row.get("is_film_composer"))).lower() == "true":
            entry["film"] = True
        # One authority record per composer: GND, else VIAF.
        gnd, viaf = str(_clean(row.get("gnd_id"))), str(_clean(row.get("viaf_id")))
        if gnd:
            entry["gnd"] = gnd
        elif viaf:
            entry["viaf"] = viaf
        llm_styles = [_llm_facet_value(s) for s in _pipe_list(row.get("llm_style_tags"))]
        llm_period = _llm_facet_value(str(_clean(row.get("llm_style_period")) or ""))
        llm_votes = _llm_votes(row.get("llm_style_votes"), llm_policy["labellers"])
        llm_period_votes = _llm_period_votes(row.get("llm_period_votes"), llm_policy["labellers"])
        if llm_styles:
            entry["ls"] = llm_styles
        if llm_period:
            entry["lp"] = llm_period
        if llm_votes:
            entry["lv"] = llm_votes
        if llm_period_votes:
            entry["lpv"] = llm_period_votes
        if has_open_composer:
            ocu = str(_clean(row.get("open_catalogue_url")))
            ocl = str(_clean(row.get("open_catalogue_licence")))
            if ocu:
                entry["ocu"] = ocu
            if ocl:
                entry["ocl"] = ocl
        if has_qa_flags:
            qa = _pipe_list(row.get("qa_flags"))
            if qa:
                entry["qa"] = qa
        composer_rows.append(entry)

    by_composer: dict[str, list] = defaultdict(list)
    imslp_style_counts: Counter[str] = Counter()
    genre_form_counts: Counter[str] = Counter()
    force_src_tiers: set[str] = set()

    for _, row in works.iterrows():
        cid = str(_clean(row.get("composer_id")))
        src = str(_clean(row.get("force_family_src")))
        if src:
            force_src_tiers.add(src)
        work_entry: dict = {
            "t": str(_clean(row.get("title"))),
            "u": str(_clean(row.get("imslp_work_url"))),
            "f": str(_clean(row.get("force_family"))),
            "s": src,
        }
        if has_imslp_style:
            styles = [_normalize_imslp_style(s) for s in _pipe_list(row.get("imslp_style"))]
            # Deduplicate after alias merge (e.g. Traditional|Traditional (folk)).
            styles = list(dict.fromkeys(styles))
            if styles:
                work_entry["st"] = styles
                imslp_style_counts.update(styles)
        if has_imslp_fp:
            fp = _optional_int(row.get("imslp_first_published"))
            if fp is not None:
                work_entry["fp"] = fp
        if has_imslp_cf:
            flags = _pipe_list(row.get("imslp_copyright_flags"))
            if flags:
                work_entry["cf"] = flags
        # Only the exceptions: pages without scores, and files off IMSLP's main server.
        if str(_clean(row.get("has_files"))).lower() == "false":
            work_entry["hf"] = False
        if has_file_hosts:
            hosts = _pipe_list(row.get("imslp_file_hosts"))
            if any(host != "ca" for host in hosts):
                work_entry["fh"] = hosts
        if has_open_work:
            ol = _pipe_list(row.get("imslp_open_licences"))
            oscope = str(_clean(row.get("imslp_open_scope")))
            ofmts = _pipe_list(row.get("imslp_open_formats"))
            if ol:
                work_entry["ol"] = ol
            if oscope:
                work_entry["os"] = oscope
            if ofmts:
                work_entry["of"] = ofmts
        if has_genre_form:
            gf = str(_clean(row.get("genre_form")))
            if gf:
                work_entry["gf"] = gf
                genre_form_counts[gf] += 1
        if has_n_players:
            np_vals = _int_pipe_list(row.get("imslp_n_players"))
            if np_vals:
                work_entry["np"] = np_vals
        if has_librettists:
            lb = _pipe_list(row.get("imslp_librettists"))
            if lb:
                work_entry["lb"] = lb
        by_composer[cid].append(work_entry)

    out_dir.mkdir(parents=True, exist_ok=True)
    composers_out = out_dir / "composers.json"
    works_out = out_dir / "works_by_composer.json"
    manifest_out = out_dir / "manifest.json"

    composers_out.write_text(
        json.dumps(composer_rows, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    works_out.write_text(
        json.dumps(by_composer, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )

    scopes = sorted({c["scope"] for c in composer_rows if c["scope"]})
    eu_statuses = sorted({c["eu"] for c in composer_rows if c["eu"]})
    forces = sorted({f for c in composer_rows for f in c["forces"]})
    genre_forms = sorted(genre_form_counts)
    styles = sorted({s for c in composer_rows for s in c["styles"]})
    countries = sorted({x for c in composer_rows for x in c["cit"]})
    qa_flags = sorted({q for c in composer_rows for q in c.get("qa", [])})
    imslp_styles = dict(
        sorted(imslp_style_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    )

    tagged_composers = [c for c in composer_rows if c["styles"] or c.get("ls")]
    wikidata_tagged = sum(1 for c in composer_rows if c["styles"] and c["style_src"] == "wikidata")
    llm_tagged = sum(1 for c in composer_rows if c.get("ls"))
    style_tags_coverage = {
        "tagged": len(tagged_composers),
        "total": len(composer_rows),
        "wikidata": wikidata_tagged,
        "llm": llm_tagged,
    }

    label = format_viewer_dump_label(dump_id, created_at)
    manifest = {
        "dump_id": dump_id,
        "dump_label": label,
        "created_at_utc": created_at,
        "schema_version": 3,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "counts": {
            "composers": len(composer_rows),
            "works": int(len(works)),
            "composers_with_works": sum(1 for c in composer_rows if c["works_n"] > 0),
        },
        "files": {
            "composers": "composers.json",
            "works_by_composer": "works_by_composer.json",
        },
        "facets": {
            "eu_pd_status": eu_statuses,
            "scope_class": scopes,
            "force_family": forces,
            "genre_form": genre_forms,
            "style_tags": styles,
            "citizenship_iso": countries,
            "imslp_style": imslp_styles,
            "force_family_src": sorted(force_src_tiers),
            "qa_flags": qa_flags,
        },
        "style_tags_coverage": style_tags_coverage,
        "llm_style_policy": llm_policy,
        "disclaimer": (
            "EU public-domain status here is an estimate from the composer's death "
            "year only: 70 years after death, counted from 1 January of the "
            "following year. It ignores lyricists and librettists, editions, "
            "arrangements, posthumous publication rights and national exceptions, "
            "such as Spain's longer term for authors who died before 7 December "
            "1987. Not legal advice: check the work itself before you copy, perform "
            "or publish it. Composers with no death date on record are marked "
            "“death unknown”. Linked IMSLP entries are work pages, not a checked "
            "list of score files. Force and style tags are research aids and often "
            "wrong (incomplete IMSLP or Wikidata data, rules of thumb, or "
            "language-model guesses); verify before relying on them."
        ),
        "pageviews_window_label": _pageviews_window_label(
            [c["views_window"] for c in composer_rows]
        ),
    }
    pd_reference_year = meta.get("pd_reference_year")
    if type(pd_reference_year) is not int:
        year = re.match(r"[0-9]{4}", str(created_at or ""))
        pd_reference_year = int(year[0]) if year else None
    if pd_reference_year is not None:
        manifest["pd_reference_year"] = pd_reference_year
    manifest_out.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    def _rel(path: Path) -> str:
        try:
            return str(path.relative_to(REPO))
        except ValueError:
            return str(path)

    print(
        f"Wrote {_rel(composers_out)} "
        f"({composers_out.stat().st_size // 1024} KB), "
        f"{_rel(works_out)} ({works_out.stat().st_size // 1024} KB), "
        f"{_rel(manifest_out)}"
    )


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dump", default="r008", help="dump_id to export")
    p.add_argument(
        "--out",
        default=str(OUT),
        help="Output directory (default: viewer/data)",
    )
    args = p.parse_args()
    export(args.dump, Path(args.out))


if __name__ == "__main__":
    main()
