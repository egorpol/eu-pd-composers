"""Verify the cold IMSLP crawl with synthetic composer and work pages."""

import json
import sys

import pandas as pd

import build_dump
import common
from test_imslp import FakeResponse


def test_build_batches_imslp_and_folds_composers(tmp_path, monkeypatch):
    class Session:
        def __init__(self):
            self.checked = []
            self.listed = []
            self.fetched = []

        def get(self, url, params, timeout):
            assert url == common.IMSLP_API
            if "titles" in params:
                titles = params["titles"].split("|")
                self.checked.append(titles)
                return FakeResponse({"query": {"pages": {
                    str(i): {"title": title, "pageid": i} for i, title in enumerate(titles, 1)
                }}})
            if "cmtitle" in params:
                self.listed.append(params["cmtitle"])
                first = len(self.listed) * 2 - 1
                return FakeResponse({"query": {"categorymembers": [
                    {"pageid": p, "title": f"Work {p} (Sample)", "ns": 0}
                    for p in (first, first + 1)
                ]}})
            pageids = [int(p) for p in params["pageids"].split("|")]
            self.fetched.append(pageids)
            return FakeResponse({"query": {"pages": {
                str(p): {"pageid": p, "categories": [{"title": "Category:For piano"}]}
                for p in pageids
            }}})

    def composer(name, slug, birth=1880, death=1956):
        return {"Name": name, "URL": f"https://en.wikipedia.org/wiki/{slug}",
                "Year of birth": birth, "Year of death": death}

    raw = [composer(f"First Name{i}", f"First_Name{i}") for i in range(60)]
    raw.insert(2, composer("First and Second", "First_and_Second", 1879, 1957))
    qids = {f"First Name{i}": f"Q{i + 1}" for i in range(60)}
    qids["First and Second"] = "Q1"
    entities = {qid: {"qid": qid} for qid in qids.values()}

    def enrich(entity):
        if entity["qid"] == "Q2":
            return {"imslp_category_p839": "Linked, Name"}
        return {"name_aliases": "Other Name"} if entity["qid"] == "Q1" else {}

    apply_year_fallbacks = build_dump.apply_year_fallbacks

    def enrich_years(wd, claims, **kwargs):
        result = apply_year_fallbacks(wd, claims, **kwargs)
        if kwargs["fallback_birth"] == 1879:
            result.update(imslp_category_p839="Unexpected, Category", name_aliases="Alternate Name")
        return result

    session = Session()
    monkeypatch.setattr(build_dump, "DATA_DIR", tmp_path)
    monkeypatch.setattr(common, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(build_dump, "make_session", lambda: session)
    monkeypatch.setattr(build_dump, "get_soup", lambda *_: None)
    monkeypatch.setattr(build_dump, "parse_composer_table", lambda _: raw)
    monkeypatch.setattr(build_dump, "resolve_qids_for_titles", lambda *_, **kw: qids)
    monkeypatch.setattr(build_dump, "fetch_entities", lambda *_, **kw: entities)
    monkeypatch.setattr(build_dump, "enrich_from_entity", enrich)
    monkeypatch.setattr(build_dump, "apply_year_fallbacks", enrich_years)
    monkeypatch.setattr(build_dump, "iso_codes_for_countries", lambda *_, **kw: {})
    monkeypatch.setattr(build_dump, "fetch_pageviews",
                        lambda url, *_: 200 if url.endswith("First_and_Second") else 100)
    monkeypatch.setattr(sys, "argv", ["build_dump.py", "--date", "2027-01-02", "--no-cache"])
    build_dump.build(build_dump.parse_args())

    cats = ["Category:Name0, First", "Category:Linked, Name"]
    cats += [f"Category:Name{i}, First" for i in range(2, 60)]
    assert session.checked == [cats[:50], cats[50:]]
    assert session.listed == cats
    assert session.fetched == [list(range(1, 51)), list(range(51, 101)), list(range(101, 121))]
    assert not (tmp_path / "cache").exists()

    c = pd.read_csv(tmp_path / "composers_2027-01-02.tsv", sep="\t")
    w = pd.read_csv(tmp_path / "works_2027-01-02.tsv", sep="\t")
    assert list(c) == build_dump.COMPOSER_COLUMNS
    assert list(w) == build_dump.WORK_COLUMNS
    assert len(c) == 60 and c["imslp_works_count"].tolist() == [2] * 60
    assert w["composer_id"].tolist() == [f"Q{i}" for i in range(1, 61) for _ in range(2)]
    assert w["imslp_pageid"].tolist() == list(range(1, 121))
    assert w["force_family"].eq("piano_solo").all()
    first = c.iloc[0]
    assert first["composer_id"] == "Q1"
    assert first["name_display"] == "First and Second"
    assert first["wikipedia_url"].endswith("/First_and_Second")
    assert first["name_aliases"] == "Alternate Name|First and Second|Other Name"
    assert first["name_sort"] == "Name0, First"
    assert first["imslp_category"] == "Category:Name0,_First"
    assert first["imslp_match_status"] == "unverified_heuristic"
    assert first["birth_year"] == 1879 and first["death_year"] == 1957
    assert first["eu_pd_year"] == 2028 and first["eu_pd_status"] == "not_pd"
    assert first["years_until_eu_pd"] == 1 and first["pageviews_enwiki"] == 200
    meta = json.loads((tmp_path / "dump_meta_2027-01-02.json").read_text())
    assert meta["pd_reference_year"] == 2027
    assert meta["row_counts"] == {
        "composers": 60, "works": 120, "imslp_matched_p839": 1, "imslp_unverified_heuristic": 59,
    }
