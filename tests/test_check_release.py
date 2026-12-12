"""Regression gate thresholds and schema drift."""

import json
import sys

import pandas as pd
import pytest

import check_release
import common


def frames(composers=100, works=100):
    return (pd.DataFrame({"composer_id": [f"Q{i}" for i in range(composers)], "eu_pd_status": ["pd"] * composers}),
            pd.DataFrame({"composer_id": ["Q0"] * works, "imslp_pageid": [str(i) for i in range(works)]}))


@pytest.mark.parametrize("composer_n,work_n,failed", [(103, 95, False), (97, 95, False),
                                                       (104, 100, True), (96, 100, True), (100, 94, True), (100, 200, False)])
def test_thresholds(composer_n, work_n, failed):
    c, w = frames(composer_n, work_n)
    pc, pw = frames()
    errors, warnings = check_release.check_regressions(c, w, pc, pw)
    assert bool(errors) == failed
    assert "composers added:" in warnings[1]


def test_schema_and_pd_warnings():
    pc, pw = frames()
    pc["old_column"] = ""
    pw["work_column"] = ""
    c, w = frames()
    c.loc[0, "eu_pd_status"] = "not_pd"
    errors, warnings = check_release.check_regressions(c, w, pc, pw)
    assert len(errors) == 2
    assert "old_column" in errors[0] and "work_column" in errors[1]
    assert warnings[0] == "EU PD status flips: 1"


def test_empty_pageids_do_not_count_as_a_shared_imslp_page():
    c, w = frames(2, 2)
    w["composer_id"] = ["Q0", "Q1"]
    w["imslp_pageid"] = ""
    _, warnings = check_release.check_data_quality(c, w, {})
    assert not any("more than one composer" in warning for warning in warnings)


def test_llm_style_sanity_and_legacy_revision_compatibility():
    c, w = frames(2, 2)
    c["style_tags_src"] = ["llm_luna_xhigh", "wikidata"]
    assert not check_release.check_data_quality(c, w, {})[0]
    c["llm_style_tags"] = ["modern|invented", "impressionism"]
    c["llm_style_period"] = ["unknown", "romantic"]
    errors, _ = check_release.check_data_quality(c, w, {})
    assert len(errors) == 3
    assert any("invented" in error for error in errors)
    assert any("unknown" in error for error in errors)
    assert any("legacy LLM" in error for error in errors)
    c["style_tags_src"] = ["", "wikidata"]
    c["llm_style_tags"] = ["modern", "impressionism"]
    c["llm_style_period"] = ["", "romantic"]
    assert not check_release.check_data_quality(c, w, {})[0]


def test_work_evidence_vocabularies():
    c, w = frames(1, 4)
    w["imslp_copyright_flags"] = ["nonpd_eu|wima", "pd_us_only", "", "made_up"]
    w["has_files"] = ["true", "false", "", "maybe"]
    w["imslp_file_hosts"] = ["ca|us", "asia", "", "eu"]
    errors, warnings = check_release.check_data_quality(c, w, {})
    assert errors == ["unknown imslp_copyright_flags tokens: made_up", "invalid has_files values: maybe",
                      "works with file hosts but has_files != true: 2"]
    assert any("new IMSLP file hosts" in warning and "eu" in warning for warning in warnings)


@pytest.mark.parametrize("filled_after,failed", [(95, False), (94, True)])
def test_has_files_coverage_cannot_collapse(filled_after, failed):
    c, w = frames()
    pc, pw = frames()
    pw["has_files"] = "true"
    w["has_files"] = ["true"] * filled_after + [""] * (100 - filled_after)
    errors, _ = check_release.check_regressions(c, w, pc, pw)
    assert bool(errors) == failed


@pytest.mark.parametrize("stem,field,value,error", [
    ("works", "imslp_open_licences", "CC-BY-4.0|unparsed", "invalid imslp_open_licences"),
    ("works", "imslp_open_scope", "score", "invalid imslp_open_scope"),
    ("works", "imslp_open_scope", "", "imslp_open_scope and imslp_open_licences disagree"),
    ("works", "imslp_open_licences", "", "imslp_open_scope and imslp_open_licences disagree"),
    ("works", "imslp_open_licences", "", "imslp_open_formats without imslp_open_licences"),
    ("works", "imslp_open_scope", "composition", "imslp_open_scope=composition"),
    ("composers", "open_catalogue_url", "", "open_catalogue_licence without open_catalogue_url"),
    ("composers", "open_catalogue_url", "ftp://example.org", "open_catalogue_url must start with"),
    ("composers", "open_catalogue_licence", "CC-BY-4.0|unparsed", "invalid open_catalogue_licence"),
])
def test_open_licence_gates(stem, field, value, error):
    c, w = frames(1, 1)
    c["open_catalogue_url"] = "https://example.org"
    c["open_catalogue_licence"] = "CC-BY-NC-3.0"
    w["imslp_open_scope"] = "edition"
    w["imslp_open_licences"] = "CC-BY-4.0"
    w["imslp_open_formats"] = "pdf"
    assert check_release.check_data_quality(c, w, {})[0] == []
    {"composers": c, "works": w}[stem][field] = value
    errors, _ = check_release.check_data_quality(c, w, {})
    assert any(error in given for given in errors)


@pytest.mark.parametrize("index,wrong", [(0, "0"), (1, "1"), (1, "0.5"), (2, ""), (2, "-1")])
def test_years_until_pd_arithmetic(index, wrong):
    c, w = frames(3, 0)
    c["death_year"] = ["", "1955", "1958"]
    c["eu_pd_year"] = ["", "2026", "2029"]
    c["eu_pd_status"] = ["unknown_death", "pd", "not_pd"]
    c["years_until_eu_pd"] = ["", "0", "2"]
    meta = {"pd_reference_year": 2027, "created_at_utc": "2028-01-02"}
    assert check_release.check_data_quality(c, w, meta)[0] == []
    c.loc[index, "years_until_eu_pd"] = wrong
    assert check_release.check_data_quality(c, w, meta)[0] == [
        "years_until_eu_pd inconsistent with death_year and dump year: 1",
    ]


@pytest.mark.parametrize("cohort_size,stale,expected", [(9, 3, False), (10, 2, False), (10, 3, True)])
def test_pd_day_lag_is_a_warning(cohort_size, stale, expected):
    c, w = frames(2, cohort_size + 1)
    c["eu_pd_year"] = ["2027", "2026"]
    w.loc[cohort_size, "composer_id"] = "Q1"
    w["imslp_copyright_flags"] = ["wima|nonpd_eu"] * stale + [""] * (cohort_size - stale) + ["nonpd_eu"]
    errors, warnings = check_release.check_data_quality(c, w, {"created_at_utc": "2027-01-02"})
    assert not errors
    assert bool(warnings) == expected
    if expected:
        assert "newly-PD cohort (eu_pd_year=2027): 3/10 works (30.0%)" in warnings[0]


@pytest.mark.parametrize("stem,column", [("works", "imslp_open_licences"), ("works", "imslp_style"),
                                         ("composers", "llm_style_tags")])
@pytest.mark.parametrize("filled_after,failed", [(95, False), (94, True)])
def test_licence_and_style_coverage_cannot_collapse(stem, column, filled_after, failed):
    c, w = frames()
    pc, pw = frames()
    {"composers": pc, "works": pw}[stem][column] = "present"
    {"composers": c, "works": w}[stem][column] = ["present"] * filled_after + [""] * (100 - filled_after)
    errors, _ = check_release.check_regressions(c, w, pc, pw)
    assert bool(errors) == failed
    if failed:
        assert errors == [f"{stem} with {column} fell from 100.0% to 94.0%"]


def test_viewer_manifest_gates(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "DATA_DIR", tmp_path)
    monkeypatch.setattr(common, "CACHE_DIR", tmp_path / "cache")
    c, w = frames(2, 1)
    c["works_count_total"] = ["1", "0"]
    common.write_tsv_dump(c, "composers", "test")
    common.write_tsv_dump(w, "works", "test")
    counts = {"composers": 2, "works": 1}
    common.write_dump_meta("test", {"row_counts": counts, "pd_reference_year": 2027})
    (tmp_path / "works_by_composer.json").write_text(json.dumps({"Q0": [{}]}))
    (tmp_path / "composers.json").write_text(json.dumps([{"id": "Q0"}, {"id": "Q1"}]))

    manifest = {"dump_id": "test", "counts": counts}
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest))
    assert check_release.check("test", tmp_path)[0] == []
    counts["composers_with_works"] = 1
    manifest["pd_reference_year"] = 2027
    manifest_path.write_text(json.dumps(manifest))
    assert check_release.check("test", tmp_path)[0] == []

    counts["composers_with_works"] = 2
    manifest["pd_reference_year"] = 2026
    manifest_path.write_text(json.dumps(manifest))
    (tmp_path / "composers.json").write_text(json.dumps([{"id": "Q0"}, {"id": "Q2"}]))
    assert check_release.check("test", tmp_path)[0] == [
        "viewer composers.json composer IDs mismatch",
        "manifest counts.composers_with_works mismatch",
        "manifest pd_reference_year mismatch",
    ]


def test_authority_id_formats():
    c, w = frames(1, 1)
    c = pd.concat([c] * 4, ignore_index=True)
    c["gnd_id"] = ["118551027", "4032009-1", "", "Q123"]
    c["viaf_id"] = ["30939465", "", "", "0123"]
    errors, _ = check_release.check_data_quality(c, w, {})
    assert errors == ["invalid gnd_id values: Q123", "invalid viaf_id values: 0123"]


@pytest.mark.parametrize("filled_after,failed", [(85, False), (84, True)])
def test_authority_coverage_cannot_collapse(filled_after, failed):
    c, w = frames()
    pc, pw = frames()
    pc["gnd_id"] = ["118551027"] * 90 + [""] * 10
    c["gnd_id"] = ["118551027"] * filled_after + [""] * (100 - filled_after)
    errors, _ = check_release.check_regressions(c, w, pc, pw)
    assert bool(errors) == failed


def test_cli_against_loads_baseline(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(common, "DATA_DIR", tmp_path)
    monkeypatch.setattr(common, "CACHE_DIR", tmp_path / "cache")
    for dump_id, n in (("r001", 100), ("r002", 104)):
        c, w = frames(n, 100)
        w["work_id"] = w.imslp_pageid
        common.write_tsv_dump(c, "composers", dump_id)
        common.write_tsv_dump(w, "works", dump_id)
        common.write_dump_meta(dump_id, {"row_counts": {"composers": len(c), "works": len(w)}})
    monkeypatch.setattr(sys, "argv", ["check_release.py", "--dump", "r002", "--against", "r001"])
    with pytest.raises(SystemExit) as exc:
        check_release.main()
    assert exc.value.code == 1
    assert "composers changed by more than 3%" in capsys.readouterr().out
    errors, _ = check_release.check("r002", None, "missing")
    assert any("missing baseline" in err for err in errors)


@pytest.mark.parametrize("stem,column", [("composers", "composer_id"), ("works", "composer_id"),
                                         ("works", "force_family"), ("works", "work_id")])
def test_schema_drift_is_reported_even_for_required_columns(tmp_path, monkeypatch, stem, column):
    monkeypatch.setattr(common, "DATA_DIR", tmp_path)
    monkeypatch.setattr(common, "CACHE_DIR", tmp_path / "cache")
    c, w = frames()
    w["work_id"] = w.imslp_pageid
    w["force_family"] = "piano_solo"
    w["force_family_src"] = "imslp_tags"
    w["imslp_genre_categories"] = "For piano"
    for dump_id in ("r001", "r002"):
        for name, df in (("composers", c), ("works", w)):
            frame = df.drop(columns=column) if dump_id == "r002" and name == stem else df
            common.write_tsv_dump(frame, name, dump_id)
        common.write_dump_meta(dump_id, {"row_counts": {"composers": len(c), "works": len(w)}})
    errors, _ = check_release.check("r002", None, "r001")
    assert any("schema drift" in err and column in err for err in errors)


def test_n_players_and_lc_crosswalk_coverage():
    c, w = frames(1, 4)
    w["force_family"] = ["piano_solo", "unclassified", "", "kazoo_band"]
    w["genre_form"] = ["sonata", "", "song", "polka"]
    w["imslp_n_players"] = ["1", "1|2", "", "0|x"]
    errors, _ = check_release.check_data_quality(c, w, {})
    assert errors == ["invalid imslp_n_players values: 0|x",
                      "force_family values missing from data/vocab/lc_crosswalk.tsv: kazoo_band",
                      "genre_form values missing from data/vocab/lc_crosswalk.tsv: polka"]


def test_qa_flags_known_and_in_canonical_order():
    c, w = frames(1, 1)
    c = pd.concat([c] * 4, ignore_index=True)
    c["qa_flags"] = ["", "birth_rank_conflict|manual_override", "manual_override|gnd_death_conflict", "made_up"]
    errors, _ = check_release.check_data_quality(c, w, {})
    assert errors == ["unknown qa_flags tokens: made_up", "qa_flags cells not in canonical order: 1"]
