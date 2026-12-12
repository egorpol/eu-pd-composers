"""Offline unit and CLI tests for scripts/remap_geninfo.py."""

from __future__ import annotations

import argparse
import json

import pandas as pd
import pytest

import common
import imslp
import remap_geninfo


def _composers() -> pd.DataFrame:
    return pd.DataFrame([
        {
            "composer_id": "Q1",
            "name_display": "Composer One",
            "work_categories_present": "",
            "works_count_by_category": "",
            "works_count_total": "0",
            "imslp_works_count": "0",
            "dump_date": "r021",
        }
    ])


def _work(
    pageid: str,
    title: str,
    *,
    cats: str = "",
    force: str = "unclassified",
    src: str = "empty",
    instr: str = "",
    style: str = "",
    year: str = "",
) -> dict[str, str]:
    return {
        "work_id": f"{title} (One)",
        "composer_id": "Q1",
        "imslp_pageid": pageid,
        "title": title,
        "imslp_genre_categories": cats,
        "force_family": force,
        "force_family_src": src,
        "genre_form": "",
        "instrumentation_raw": instr,
        "piece_style_raw": style,
        "composition_year": year,
        "imslp_style": "Modern",
        "dump_date": "r021",
    }


def _cache_page(pageid: str, *, wikitext: str = "", missing: bool = False, redirect: bool = False) -> None:
    common.cache_set(
        imslp.PAGE_WIKITEXT_NAMESPACE,
        pageid,
        {"pageid": int(pageid), "title": f"Work {pageid}", "wikitext": wikitext, "missing": missing, "redirect": redirect},
    )


def test_remap_geninfo_mines_fields_upgrades_llm_and_preserves_guards(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "CACHE_DIR", tmp_path)
    # 1: LLM row upgraded by clear instrumentation + LilyPond <score> before fields
    _cache_page("1", wikitext=(
        "{{#fte:imslppage"
        "|Movements/Sections=<score>\\markup{\\line{\\dynamic\"f\"}{\\italic\" x\"}}</score>"
        "|Instrumentation=clarinet (B{{flat}}), piano"
        "|Piece Style=Romantic"
        "|Year/Date of Composition=1899{{EN}}1901"
        "|Opus/Catalogue Number=Op.14}}"
    ))
    # 2: LLM row with unmapped instrumentation ("unknown for the original") preserved, not clobbered to other
    _cache_page("2", wikitext="{{#fte:imslppage|Instrumentation=unknown for the original|Piece Style=Modern}}")
    # 3: Strong imslp_tags row gets GenInfo fields but NEVER changes force_family/src
    _cache_page("3", wikitext="{{#fte:imslppage|Instrumentation=orchestra|Piece Style=Classical|Opus/Catalogue Number=Op.1}}")
    # 4: Redirect page clears GenInfo fields but keeps prior LLM force label
    _cache_page("4", redirect=True)
    # 5: Uncached page keeps prior GenInfo cells AND prior force label

    works = pd.DataFrame([
        _work("1", "Duo", force="piano_solo", src="llm"),
        _work("2", "Mystery", force="solo_voice", src="llm_grok"),
        _work("3", "Piano Piece", cats="For piano", force="piano_solo", src="imslp_tags"),
        _work("4", "Merged Work", force="chamber", src="llm", instr="old", year="1910"),
        _work("5", "Uncached Work", force="organ", src="title", instr="kept organ", year="1920"),
        _work("", "No Page ID", force="guitar", src="llm", instr="old"),
    ])
    out_c, out_w, report = remap_geninfo.remap_geninfo(_composers(), works)

    assert list(out_w.columns).index("catalogue_number") == list(out_w.columns).index("composition_year") + 1
    by_id = out_w.set_index("imslp_pageid")
    assert by_id.loc["1", "force_family"] == "solo_instrument"
    assert by_id.loc["1", "force_family_src"] == "imslp_geninfo"
    assert by_id.loc["1", "instrumentation_raw"] == "clarinet (B♭), piano"
    assert by_id.loc["1", "composition_year"] == "1899–1901"
    assert by_id.loc["1", "catalogue_number"] == "Op.14"

    assert by_id.loc["2", "force_family"] == "solo_voice"
    assert by_id.loc["2", "force_family_src"] == "llm_grok"
    assert by_id.loc["2", "instrumentation_raw"] == "unknown for the original"

    assert by_id.loc["3", "force_family"] == "piano_solo"
    assert by_id.loc["3", "force_family_src"] == "imslp_tags"
    assert by_id.loc["3", "catalogue_number"] == "Op.1"

    assert by_id.loc["4", "force_family"] == "chamber"
    assert by_id.loc["4", "force_family_src"] == "llm"
    assert by_id.loc["4", "instrumentation_raw"] == ""
    assert by_id.loc["4", "composition_year"] == ""

    assert by_id.loc["5", "instrumentation_raw"] == "kept organ"
    assert by_id.loc["5", "composition_year"] == "1920"
    assert by_id.loc["5", "force_family"] == "organ"

    assert by_id.loc["", "force_family"] == "guitar"
    assert by_id.loc["", "instrumentation_raw"] == ""

    assert report["llm_before"] == 4
    assert report["llm_after"] == 3
    assert report["llm_preserved_over_other"] == 1
    assert report["strong_imslp_tags_preserved_on_parsed_pages"] == 1
    assert report["kept_prior"] == 1
    assert report["page_state"] == {"parsed": 3, "redirect_or_missing": 1, "not_cached": 1, "no_pageid": 1}

    by_cat = json.loads(out_c.loc[0, "works_count_by_category"])
    assert by_cat == {
        "piano_solo": 1,
        "organ": 1,
        "solo_instrument": 1,
        "guitar": 1,
        "chamber": 1,
        "solo_voice": 1,
    }


def test_remap_geninfo_preserve_schema_and_reposition_catalogue_number(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "CACHE_DIR", tmp_path)
    _cache_page("1", wikitext="{{#fte:imslppage|Instrumentation=piano|Opus/Catalogue Number=Op.5}}")
    works = pd.DataFrame([_work("1", "Prelude", force="unclassified", src="empty")])

    _, out_ps, _ = remap_geninfo.remap_geninfo(_composers(), works, preserve_schema=True)
    assert list(out_ps.columns) == list(works.columns)
    assert "catalogue_number" not in out_ps.columns
    assert out_ps.loc[0, "instrumentation_raw"] == "piano"

    # If catalogue_number drifted to the end, default mode moves it back after composition_year
    # while preserving prior values on uncached rows.
    drifted = pd.DataFrame([
        _work("1", "Prelude", force="unclassified", src="empty"),
        _work("2", "Uncached", force="piano_solo", src="imslp_tags"),
    ])
    drifted["catalogue_number"] = ["old", "Op.99"]
    _, out_reordered, _ = remap_geninfo.remap_geninfo(_composers(), drifted, preserve_schema=False)
    assert list(out_reordered.columns).index("catalogue_number") == list(out_reordered.columns).index("composition_year") + 1
    assert out_reordered["catalogue_number"].tolist() == ["Op.5", "Op.99"]


def test_remap_geninfo_cli_dry_run_write_and_refuse_overwrite(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    cache_dir = tmp_path / "cache"
    data_dir.mkdir()
    cache_dir.mkdir()
    monkeypatch.setattr(common, "DATA_DIR", data_dir)
    monkeypatch.setattr(common, "CACHE_DIR", cache_dir)

    _cache_page("1", wikitext="{{#fte:imslppage|Instrumentation=cello, piano|Year/Date of Composition=1931|Opus/Catalogue Number=Op.9}}")
    common.write_tsv_dump(_composers(), "composers", "r021")
    common.write_tsv_dump(pd.DataFrame([_work("1", "Piece", force="piano_solo", src="llm")]), "works", "r021")
    common.write_dump_meta("r021", {"created_at_utc": "2026-10-09T00:00:00+00:00", "row_counts": {"composers": 1, "works": 1}})

    before = {p.name: p.read_bytes() for p in data_dir.iterdir()}
    remap_geninfo.run(argparse.Namespace(from_dump="r021", to="r999", dry_run=True, preserve_schema=False))
    assert {p.name: p.read_bytes() for p in data_dir.iterdir()} == before

    remap_geninfo.run(argparse.Namespace(from_dump="r021", to="r999", dry_run=False, preserve_schema=False))
    out_w = pd.read_csv(data_dir / "works_r999.tsv", sep="\t", dtype=str, keep_default_na=False)
    out_c = pd.read_csv(data_dir / "composers_r999.tsv", sep="\t", dtype=str, keep_default_na=False)
    meta = json.loads((data_dir / "dump_meta_r999.json").read_text(encoding="utf-8"))
    assert out_w.loc[0, "force_family"] == "solo_instrument"
    assert out_w.loc[0, "catalogue_number"] == "Op.9"
    assert out_w.loc[0, "dump_date"] == "r999"
    assert out_c.loc[0, "dump_date"] == "r999"
    assert meta["enrichment"] == "remap_geninfo"
    assert meta["geninfo"]["coverage"]["catalogue_number"] == 1

    with pytest.raises(FileExistsError, match="Refusing to overwrite"):
        remap_geninfo.run(argparse.Namespace(from_dump="r021", to="r999", dry_run=False, preserve_schema=False))
