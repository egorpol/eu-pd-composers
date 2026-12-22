import csv
import json
from pathlib import Path
import re
import sys
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import common
import legal_tail_audit as audit


@pytest.fixture
def cache_dir(tmp_path, monkeypatch):
    folder = tmp_path / "cache"
    monkeypatch.setattr(common, "CACHE_DIR", folder)
    return folder


def claim(value=None, *, rank="normal", snaktype="value", qualifiers=None):
    snak = {"snaktype": snaktype}
    if value is not None:
        snak["datavalue"] = {"value": value}
    return {"rank": rank, "mainsnak": snak, "qualifiers": qualifiers or {}}


def wd_time(date, precision=11):
    return {"time": f"+{date}T00:00:00Z", "precision": precision,
            "calendarmodel": "http://www.wikidata.org/entity/Q1985727"}


def death(date, *, precision=11, rank="normal", qualifiers=None):
    return claim(wd_time(date, precision), rank=rank, qualifiers=qualifiers)


def time_qualifier(date):
    return [{"snaktype": "value", "datavalue": {"value": wd_time(date)}}]


def composer(cid, **fields):
    return {
        "composer_id": cid, "wikidata_qid": cid, "name_display": "Composer " + cid,
        "birth_year": "1885", "death_year": "1950", "eu_pd_year": "2021",
        "eu_pd_status": "pd", "qa_flags": "", "gnd_id": "",
        "imslp_category": "", "wikipedia_url": "", **fields,
    }


def work(wid, cid, **fields):
    return {
        "work_id": wid, "composer_id": cid, "imslp_pageid": wid, "title": "Title " + wid,
        "imslp_first_published": "", "imslp_copyright_flags": "nonpd_eu", **fields,
    }


def write_tsv(path, records):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(records[0]), delimiter="\t")
        writer.writeheader()
        writer.writerows(records)


def test_mediawiki_nested_parameters_blank_values_and_adjacent_templates():
    text = (
        "{{#fte:imslppage|files={{#fte:imslpfile|Editor=|Image Type=Normal Scan"
        "|Publisher Information={{P|Schirmer|G. Schirmer|New York|1951}}"
        "|Publisher Link=[[Muzgiz|State Music Publishers]]"
        "|Editor={{LinkEd|First|Last|1900|1971}}"
        "|Nested={{Wrapper|{{{argument|{{Inner|one|two}}}}}}}"
        "|Comment=<!-- |Editor=ignored -->|Literal=<nowiki>|Editor=literal</nowiki>"
        "|Librettist=}}|Editor=Composer}}{{NoAutoTag}}{{WorkNonPD-EU}}"
    )
    parsed = audit.templates(text)
    assert [t.name for t in parsed] == [
        "#fte:imslppage", "#fte:imslpfile", "p", "linked", "wrapper", "inner",
        "noautotag", "worknonpd-eu",
    ]
    fields = parsed[1].fields
    assert fields[:2] == [("editor", ""), ("image type", "Normal Scan")]
    assert dict(fields)["publisher information"] == "{{P|Schirmer|G. Schirmer|New York|1951}}"
    assert dict(fields)["publisher link"] == "[[Muzgiz|State Music Publishers]]"
    assert [value for key, value in fields if key == "editor"] == ["", "{{LinkEd|First|Last|1900|1971}}"]
    assert fields[-1] == ("librettist", "")
    assert not audit.plain_contributor_fields(parsed)


@pytest.mark.parametrize("value,year,kind,normalized", [
    ("1956-10-09", 1956, "exact", "1956-10-09"),
    ("1956-10", 1956, "exact", "1956-10"),
    ("1956", 1956, "exact", "1956"),
    ("1956?", 1956, "approx_or_post_quem", None),
    ("1956-10~", 1956, "approx_or_post_quem", None),
    ("1956-XX", 1956, "approx_or_post_quem", None),
    ("19XX", None, "approx_or_post_quem", None),
    ("[nach 1927]", 1927, "approx_or_post_quem", None),
    ("ca.1935", 1935, "approx_or_post_quem", None),
    ("1943?", 1943, "approx_or_post_quem", None),
])
def test_date_evidence(value, year, kind, normalized):
    assert audit.date_evidence(value) == audit.Date(year, kind, normalized)


@pytest.mark.parametrize("label,expected", [
    ("Surname, Given, 1880-1956", audit.Date(1956, "exact", "1956")),
    ("Name, d. 1956", audit.Date(1956, "exact", "1956")),
    ("Name, 1880–1956?", audit.Date(1956, "approx_or_post_quem")),
    ("Name, 1880-", audit.Date()),
    ("Name, b. 1956", audit.Date()),
])
def test_lcnaf_authoritative_label_dates(label, expected):
    record = {"madsrdf": [{"http://www.loc.gov/mads/rdf/v1#authoritativeLabel": [{"@value": label}]}]}
    assert audit.parse_lcnaf(record).died == expected


def test_lcnaf_structured_death_precedes_label_and_marc_fallback():
    record = {"madsrdf": {"@graph": [
        {"madsrdf:deathDate": [{"@value": "1956-10?"}]},
        {"madsrdf:authoritativeLabel": [{"@value": "Name, 1870-1965"}]},
    ]}}
    assert audit.parse_lcnaf(record).died == audit.Date(1956, "approx_or_post_quem")
    marc = {"madsrdf": [{"http://id.loc.gov/ontologies/bflc/marcKey": [{"@value": "1001 $aName$d1870-1956"}]}]}
    assert audit.parse_lcnaf(marc) == audit.LifeDates(audit.date_evidence("1870"), audit.date_evidence("1956"), "label")


@pytest.mark.parametrize("wrap", [lambda x: x, lambda x: [x]])
def test_bnf_nested_payload_shapes(wrap):
    result = audit.parse_bnf({"data": wrap({"birthdate": "1870-08", "deathdate": "1956-05-04"})})
    assert result.born.date == "1870-08"
    assert result.died.date == "1956-05-04"


def test_idref_namespaces_and_bad_xml():
    xml = """
        <rdf:RDF xmlns:rdf="urn:rdf" xmlns:events="http://purl.org/vocab/bio/0.1/">
            <events:event><events:Birth><events:date>1885-02-02</events:date></events:Birth></events:event>
            <events:event><events:Death><events:date>1956-10</events:date></events:Death></events:event>
        </rdf:RDF>
    """
    dates = audit.parse_idref({"rdf_xml": xml})
    assert (dates.born.date, dates.died.date) == ("1885-02-02", "1956-10")
    assert audit.parse_idref({"rdf_xml": "<unbalanced"}).died.kind == "unparsed"


def test_gnd_terminus_and_conflicting_exact_dates():
    assert audit.parse_gnd({"dateOfDeath": ["[nach 1927]"]}).died == audit.Date(1927, "approx_or_post_quem")
    assert audit.parse_gnd({"dateOfDeath": ["1956", "1956-04-04"]}).died.date == "1956-04-04"
    assert audit.parse_gnd({"dateOfDeath": ["1956", "1965"]}).died.kind == "conflicting"


@pytest.mark.parametrize("stub", [{"missing": True}, {"error": "failed"}, {"http_status": 503}])
def test_musicbrainz_does_not_vote_with_error_stub(stub):
    record = {"life-span": {"begin": "1870", "end": "1956"}, **stub}
    assert audit.parse_musicbrainz(record).died.exact is None
    assert audit.parse_musicbrainz({"life-span": {"end": "1956"}}).died.exact == 1956


def test_imslp_cache_alias_and_audit_fallback(cache_dir):
    common.cache_set("imslp_cat_page", "Category:Smith,_Jane", {"text": "|Born Year=ca.1935|Died Year="})
    common.cache_set("legal_tail_imslp_cat", "Smith, Jane",
                     {"wikitext": "{{#fte:person|Born Year=ca.1935|Died Year=1994?}}"})
    cache = audit.AuditCache()
    for title in ("Category:Smith,_Jane", "Smith, Jane"):
        dates = audit.parse_imslp(cache.imslp_category(title))
        assert dates.born == audit.Date(1935, "approx_or_post_quem")
        assert dates.died == audit.Date(1994, "approx_or_post_quem")


def test_wikipedia_range_requires_matching_identity_and_birth():
    record = {"wikibase_item": "Q123", "extract": "A. Person (1885 in Vienna – 1956 in Linz) was a composer."}
    assert audit.wikipedia_death(record, "Q123", 1885).exact == 1956
    assert audit.wikipedia_death(record, "Q124", 1885).kind == "identity_mismatch"
    assert audit.wikipedia_death(record, "Q123", 1886).exact is None
    assert audit.wikipedia_death({"extract": "A. Person (1885 – after 1956)"}, "Q123", 1885).exact is None


def test_wikidata_summaries_keep_rank_precision_qualifiers_and_no_timestamps():
    records = audit.wikidata_dates({"claims": {"P570": [
        death("1950-03-04", rank="deprecated"),
        death("1918-00-00", precision=7, rank="preferred", qualifiers={"P1319": time_qualifier("1914-01-01")}),
        death("1967-09-10"),
        claim(snaktype="somevalue", qualifiers={"P1326": time_qualifier("1956-01-01")}),
    ]}})
    assert [q["rank"] for q in records] == ["deprecated", "preferred", "normal", "normal"]
    assert audit.chosen_wikidata(records)["year"] == 2000
    assert audit.chosen_wikidata(records)["qualifiers"]["P1319"] == [{"date": "1914-01-01", "precision": 11}]
    assert records[3]["snaktype"] == "somevalue"
    assert audit.wikidata_exact(records) is None
    assert "T00:" not in json.dumps(records)
    assert audit.wikidata_exact(records[2:]) == 1967


@pytest.mark.parametrize("external,status,dump,expected", [
    ({"gnd": 1950, "lcnaf": 1960, "bnf": 1960}, "not_pd", 1960,
     ("gnd_error_confirmed", 1960, None, False, True)),
    ({"gnd": 1964, "lcnaf": 1964}, "not_pd", 1960,
     ("dump_error_confirmed", 1964, "same_pd_status_year_shift", False, False)),
    ({"gnd": 1964, "lcnaf": 1964}, "pd", 1950,
     ("dump_error_confirmed", 1964, "pd_status_flip", True, False)),
    ({"gnd": 1943, "lcnaf": 1944}, "pd", 1944,
     ("historical_uncertainty_or_split", None, None, False, False)),
    ({"gnd": 1943, "bnf": 1943, "lcnaf": 1944, "imslp": 1944}, "pd", 1944,
     ("historical_uncertainty_or_split", None, None, False, False)),
    ({"gnd": 1920, "lcnaf": 1920, "bnf": 1930, "idref": 1930}, "pd", 1940,
     ("historical_uncertainty_or_split", None, None, False, False)),
    ({"gnd": 1950}, "unknown_death", None,
     ("historical_uncertainty_or_split", None, None, False, False)),
    ({"lcnaf": 1960, "bnf": 1960}, "not_pd", 1960,
     ("historical_uncertainty_or_split", None, None, False, False)),
])
def test_gnd_adjudication(external, status, dump, expected):
    result = audit.adjudicate(dump, status, 1955, external, [], [], audit.Date(), True)
    _, year, cause, change, flip, boundary = result
    assert (cause, year, change, flip, boundary) == expected


def test_gnd_calendar_imprecision_and_historical_split_with_wikidata():
    cached = audit.wikidata_dates({"claims": {"P570": [
        death("1900-12-29", rank="preferred"), death("1901-01-11"),
    ]}})
    external = {"gnd": 1901, "lcnaf": 1901, "idref": 1900}
    assert audit.adjudicate(1900, "pd", 1955, external, cached, [], audit.Date(), True)[1:3] == (
        1901, "calendar_os_ns_split",
    )
    assert not audit.calendar_split(1900, 1901, cached[:1], cached[1:])
    coarse = audit.wikidata_dates({"claims": {"P570": [death("1900-00-00", precision=7)]}})
    assert audit.adjudicate(1900, "pd", 1955, external, coarse, [], audit.Date(), True)[2] == (
        "imprecise_century_conservative_bound"
    )
    unknown = audit.wikidata_dates({"claims": {"P570": [
        claim(snaktype="somevalue", qualifiers={"P1326": time_qualifier("1944-12-31")}),
    ]}})
    split = {"gnd": 1943, "bnf": 1943, "lcnaf": 1944, "musicbrainz": 1944, "imslp": 1944}
    assert audit.adjudicate(1944, "pd", 1955, split, unknown, [], audit.Date(), True)[2] == (
        "historical_uncertainty_or_split"
    )


@pytest.mark.parametrize("error,n,low,high", [
    (0, 21, 0, 0.15463901892484688),
    (0, 14, 0, 0.21531080273763575),
    (0, 36, 0, 0.09641862859446362),
    (0, 35, 0, 0.098900992324404),
    (0, 71, 0, 0.05132795219689032),
    (0, 94, 0, 0.03926207629154471),
    (5, 10, 0.236593090512564, 0.763406909487436),
    (10, 10, 0.7224672001371107, 1),
])
def test_wilson(error, n, low, high):
    interval = audit.wilson(error, n)
    assert (interval["errors"], interval["n"], interval["rate"]) == (error, n, error / n)
    assert (interval["ci_low"], interval["ci_high"]) == pytest.approx((low, high))
    assert audit.wilson(0, 0)["ci_high"] is None


def sample_audit(year=1950, mort=False):
    return audit.ComposerAudit({}, set(), [], [], False, False, audit.Date(), mort,
                               "unanimous", year, None, None, False, False, False)


@pytest.mark.parametrize("year,mort,categories,fields,expected", [
    (1956, True, ["Urtext"], "|Editor={{LinkEd|A|B|1930|1970}}", "composer_death_error"),
    (1955, True, ["Urtext"], "|Editor={{LinkEd|A|B|1930|1970}}", "french_mort_pour_la_france"),
    (1955, False, ["Urtext"], "|Translator={{LinkTran|A|B|1930|1956}}|Editor={{LinkEd|C|D|1926|}}",
     "protected_librettist_or_translator"),
    (1955, False, [], "|Editor={{LinkEd|C|D|1925|}}|First Publication=2012",
     "protected_editor_or_arranger"),
    (1955, False, ["Urtext"], "|First Publication=2001", "posthumous_editio_princeps_25yr"),
    (1955, False, ["Category:Urtext"], "|First Publication=2000", "urtext_or_critical_edition_cat"),
    (1955, False, [], "|Editor=Tomás Arango Velásquez", "unresolved_contributor_or_edition"),
    (1955, False, ["Unknown, Person/Editor"], "", "unresolved_contributor_or_edition"),
    (1955, False, ["Category:Early, Person/Librettist"], "", "stale_nonpd_eu_tag"),
    (1955, False, ["Category:Late, Person/Librettist"], "", "protected_librettist_or_translator"),
    (1955, False, [], "|Editor=|Image Type=Normal Scan|Translator=None identified|Arranger={{FE|foo}}",
     "stale_nonpd_eu_tag"),
    (1955, False, [], "|Editor={{LinkEd|First|Last|1885|1955}}|Librettist=Composer", "stale_nonpd_eu_tag"),
    (None, False, [], "|Editor=", "unresolved_contributor_or_edition"),
])
def test_work_taxonomy(year, mort, categories, fields, expected, cache_dir):
    common.cache_set("imslp_page_cats", "123", {"categories": categories})
    common.cache_set("imslp_page_wikitext", "123", "{{#fte:imslppage" + fields + "}}{{NoAutoTag}}{{WorkNonPD-EU}}")
    common.cache_set("imslp_cat_page", "Category:Early,_Person", "{{person|Born Year=1840|Died Year=}}")
    common.cache_set("legal_tail_imslp_cat", "Category:Late,_Person", "{{person|Born Year=1840|Died Year=1956}}")
    result = audit.audit_work(work("123", "Q123"), sample_audit(year, mort), audit.AuditCache(), 2026)
    assert result["cause"] == expected
    assert result["no_auto_tag"] is True


def test_publication_has_to_postdate_death_and_missing_evidence_is_unresolved(cache_dir):
    cache = audit.AuditCache()
    record = work("123", "Q123")
    common.cache_set("imslp_page_cats", "123", [])
    common.cache_set("imslp_page_wikitext", "123", {"text": "{{page|First Publication=2001}}"})
    result = audit.audit_work(record, sample_audit(2001), cache, 2072)
    assert result["cause"] == "stale_nonpd_eu_tag"
    assert audit.audit_work(work("456", "Q123"), sample_audit(), cache, 2026)["cause"] == (
        "unresolved_contributor_or_edition"
    )


@pytest.mark.parametrize("year,expected", [
    (2010, "posthumous_editio_princeps_25yr"),
    (1950, "stale_nonpd_eu_tag"),
])
def test_year_of_first_publication_from_imslp_wikitext(year, expected, cache_dir):
    common.cache_set("imslp_page_cats", "123", [])
    common.cache_set("imslp_page_wikitext", "123", f"{{{{page|Year of First Publication={year}}}}}")
    cache = audit.AuditCache()
    result = audit.audit_work(work("123", "Q123"), sample_audit(1950), cache, 2026)
    assert result["first_publication_year"] == year
    assert result["cause"] == expected


@pytest.mark.parametrize("role,value,expected,dates,unresolved", [
    ("Arranger", "Saradzhev, Konstantin (1877-1954)", "stale_nonpd_eu_tag", [(1877, 1954)], False),
    ("Librettist", "Collected by Beregovsky (1892-1961)<br>No.9 - unknown",
     "protected_librettist_or_translator", [(1892, 1961)], False),
    ("Librettist", "No.1 - First Person (1892-1940)\nNo.2 - Second Person (1895–1947)<br>No.9 - unknown",
     "stale_nonpd_eu_tag", [(1892, 1940), (1895, 1947)], False),
    ("Editor", "Modern Editor", "unresolved_contributor_or_edition", [], True),
    ("Editor", "Known Editor (1877-1954)<br />Modern Editor",
     "unresolved_contributor_or_edition", [(1877, 1954)], True),
    ("Editor", "Modern Editor and Known Editor (1877-1954)",
     "unresolved_contributor_or_edition", [(1877, 1954)], True),
    ("Editor", "Known Editor (1877-1954), Modern Editor",
     "unresolved_contributor_or_edition", [(1877, 1954)], True),
    ("Arranger", "Active Arranger (1925-)", "protected_editor_or_arranger", [(1925, None)], False),
    ("Translator", "Undated Translator (1924–)", "unresolved_contributor_or_edition", [(1924, None)], True),
])
def test_plain_contributor_life_date_ranges(role, value, expected, dates, unresolved, cache_dir):
    common.cache_set("imslp_page_cats", "123", [])
    common.cache_set("imslp_page_wikitext", "123", "{{page|" + role + "=" + value + "}}")
    result = audit.audit_work(work("123", "Q123"), sample_audit(), audit.AuditCache(), 2026)
    assert result["cause"] == expected
    credit, = result["plain_contributor_fields"]
    assert [(lifespan["born"]["year"], lifespan["died"]["year"]) for lifespan in credit["life_dates"]] == dates
    assert credit["unresolved"] is unresolved


def test_pairwise_bins_use_full_population_and_wikidata_snapshot():
    audits = []
    for wd, gnd in ((1955, 1955), (1955, 1956), (1956, 1965), (None, 1956)):
        record = sample_audit()
        record.dates["gnd"] = audit.LifeDates(died=audit.date_evidence(gnd))
        record.cached_entity_present = True
        record.cached_claims = audit.wikidata_dates(
            {"claims": {"P570": [death(f"{wd}-01-01")]}} if wd else {},
        )
        record.live_claims = audit.wikidata_dates({"claims": {"P570": [death("1970-01-01")]}})
        audits.append(record)
    matrix = audit.agreement(audits, 1955)
    assert len(matrix) == 21
    assert matrix["wikidata__gnd"] == {
        "both_exact": 3, "agree_exact": 1, "agree_1yr": 1,
        "conflict_gt1yr": 1, "boundary_conflict": 1,
    }


class FakeResponse:
    def __init__(self, status=200, payload=None, *, headers=None, text=""):
        self.status_code = status
        self.payload = payload
        self.headers = headers or {"cOnTeNt-TyPe": "application/json"}
        self.text = text

    def json(self):
        return self.payload


def test_http_adapter_throttles_and_replays_without_network(cache_dir, monkeypatch):
    stamp = [100.0]
    requests = []

    def advance(seconds):
        stamp[0] += seconds

    class FakeSession:
        def __init__(self):
            self.headers = {}

        def get(self, url, *, params, headers, timeout):
            host = urlsplit(url).hostname
            requests.append((host, stamp[0]))
            assert headers["Accept"] and timeout == 30
            if host == "imslp.org":
                if params.get("pageids") == "55":
                    page = {"title": "Work", "revisions": [{"slots": {"main": {"content": "{{NoAutoTag}}"}}}],
                            "categories": [{"title": "Category:Urtext"}]}
                elif params["titles"] == "Category:First,_Person":
                    page = {"title": "Category:First, Person", "revisions": [{"*": "{{person|Died Year=1950}}"}]}
                else:
                    page = {"title": "Category:Second, Person", "revisions": [
                        {"slots": {"main": {"content": "{{person|Died Year=1960}}"}}},
                    ]}
                return FakeResponse(payload={"query": {"pages": {"-1": {"missing": ""}, "1": page}}})
            if host == "id.loc.gov":
                return FakeResponse(404)
            if host == "data.bnf.fr":
                assert url == "https://data.bnf.fr/ark:/12148/cb123a.json"
                assert params is None and headers["Accept"] == "application/json"
                return FakeResponse(payload=[{"birthdate": "1870", "deathdate": "1950-06-03"}])
            if host == "musicbrainz.org":
                if url.endswith("/first"):
                    return FakeResponse(503, headers={"rEtRy-AfTeR": "2"})
                return FakeResponse(payload={"life-span": {"end": "1960"}})
            if host == "lobid.org":
                return FakeResponse(payload={"dateOfDeath": ["1950"]})
            if host == "www.idref.fr":
                assert headers["Accept"] == "application/rdf+xml"
                return FakeResponse(text="<root><Death><date>1950</date></Death></root>",
                                    headers={"CoNtEnT-TyPe": "application/rdf+xml"})
            pytest.fail(f"Unexpected host {host}")

    monkeypatch.setattr(audit.requests, "Session", FakeSession)
    monkeypatch.setattr(audit, "time", SimpleNamespace(monotonic=lambda: stamp[0], sleep=advance))
    cache = audit.AuditCache(fetch=True)
    assert cache.session.headers["User-Agent"] == common.USER_AGENT
    assert cache.session.trust_env is False

    def exercise(adapter):
        assert audit.parse_imslp(adapter.imslp_category("First, Person")).died.exact == 1950
        assert audit.parse_imslp(adapter.imslp_category("Category:Second,_Person")).died.exact == 1960
        assert adapter.imslp_work("55") == (["Category:Urtext"], "{{NoAutoTag}}")
        assert adapter.lcnaf("n404") == {"http_status": 404, "missing": True}
        bnf = adapter.bnf("123a")
        assert bnf == {"bnf_id": "123a", "data": [{"birthdate": "1870", "deathdate": "1950-06-03"}]}
        assert audit.parse_bnf(bnf).died.exact == 1950
        assert adapter.musicbrainz("first") == {"http_status": 503}
        assert audit.parse_musicbrainz(adapter.musicbrainz("second")).died.exact == 1960
        assert audit.parse_idref(adapter.idref("123")).died.exact == 1950
        assert audit.parse_gnd(adapter.gnd("123")).died.exact == 1950
        assert audit.parse_gnd(adapter.gnd("456")).died.exact == 1950

    exercise(cache)
    assert len(requests) == 10
    for host, interval in (("imslp.org", 1.05), ("musicbrainz.org", 2.0), ("lobid.org", 0.2)):
        starts = [when for requested, when in requests if requested == host]
        assert all(end - start >= interval - 1e-10 for start, end in zip(starts, starts[1:]))
    assert all(path.name.startswith("legal_tail_") for path in cache_dir.iterdir())
    before = {path: path.read_bytes() for path in cache_dir.rglob("*.json")}
    assert common.cache_get("legal_tail_bnf", "123a") == {
        "bnf_id": "123a", "data": [{"birthdate": "1870", "deathdate": "1950-06-03"}],
    }
    monkeypatch.setattr(audit.requests, "Session", lambda: pytest.fail("Offline mode constructed an HTTP session"))
    exercise(audit.AuditCache())
    assert audit.AuditCache().imslp_work("uncached") == (None, None)
    assert len(requests) == 10
    assert {path: path.read_bytes() for path in cache_dir.rglob("*.json")} == before


def test_fetch_retries_transient_cache_stubs_only(cache_dir, monkeypatch):
    transient = {
        "network-error": {"error": "request_failed"},
        **{f"status-{status}": {"id": f"status-{status}", "http_status": status}
           for status in (429, 500, 502, 503, 504)},
    }
    permanent = {
        "status-404": {"http_status": 404, "missing": True},
        "status-410": {"http_status": 410, "missing": True},
        "record": {"id": "record", "life-span": {"end": "1960"}, "http_status": 200},
    }
    before = {**transient, **permanent}
    for key, record in before.items():
        common.cache_set("legal_tail_musicbrainz", key, record)
    network_calls = []
    stamp = [0.0]

    def advance(seconds):
        stamp[0] += seconds

    class FakeSession:
        def __init__(self):
            self.headers = {}

        def get(self, url, *, params, headers, timeout):
            key = url.rsplit("/", 1)[-1]
            network_calls.append(key)
            return FakeResponse(payload={"id": key, "life-span": {"end": "1950"}})

    monkeypatch.setattr(audit.requests, "Session", FakeSession)
    monkeypatch.setattr(audit, "time", SimpleNamespace(monotonic=lambda: stamp[0], sleep=advance))
    cache = audit.AuditCache()
    assert {key: cache.musicbrainz(key) for key in before} == before
    assert [common.cache_get("legal_tail_musicbrainz", key) for key in before] == list(before.values())
    assert network_calls == []

    cache = audit.AuditCache(fetch=True)
    after = {key: cache.musicbrainz(key) for key in before}
    assert network_calls == list(transient)
    for key in transient:
        assert after[key] == {"id": key, "life-span": {"end": "1950"}}
    for key in permanent:
        assert after[key] == before[key]
    assert {key: common.cache_get("legal_tail_musicbrainz", key) for key in before} == after
    assert {key: cache.musicbrainz(key) for key in before} == after
    assert network_calls == list(transient)


def test_empty_cache_offline_stays_read_only(cache_dir):
    assert audit.AuditCache().live_wikidata("Q5") == {}
    assert audit.AuditCache().imslp_category("Some, Name") is None
    assert not cache_dir.exists()


def test_fetch_reuses_pipeline_imslp_evidence(cache_dir, monkeypatch):
    common.cache_set("imslp_page_cats", "55", ["Urtext"])
    common.cache_set("imslp_page_wikitext", "55", {"wikitext": "{{NoAutoTag}}"})
    common.cache_set("imslp_cat_page", "Category:First,_Person", "{{person|Died Year=1950}}")
    cache = audit.AuditCache()
    cache.session = SimpleNamespace(get=lambda *args, **kwargs: pytest.fail("Hit network for cached evidence"))
    assert cache.imslp_work("55") == (["Urtext"], "{{NoAutoTag}}")
    assert audit.parse_imslp(cache.imslp_category("First, Person")).died.exact == 1950
    assert not list(cache_dir.glob("legal_tail_*"))


def test_blind_field_matching_uses_id_boundaries_and_full_work_identity(tmp_path):
    private = composer("Q7298", name_display="Private Person", imslp_category="Category:Person,_Private")
    blind_works = [
        work("Viola Sonata (Person, Private)", "Q7298", title="Viola Sonata"),
        work("Etude (Person, Private)", "Q7298", title="Etude"),
    ]
    write_tsv(tmp_path / "works_design.tsv", [{"work_id": row["work_id"]} for row in blind_works])
    blind = audit.BlindFilter.load(tmp_path, {"Q7298": private}, blind_works)

    public = [
        work("Viola Sonata, Op.22 (Another, Composer)", "Q7298835", title="Viola Sonata, Op.22"),
        work("Etude de concert (Another, Composer)", "Q7298835", title="Etude de concert"),
        work("Violin Sonata No.2, Op.10 (Another, Composer)", "Q7298835", title="Violin Sonata No.2, Op.10"),
    ]
    visible, redacted_rows = blind.visible([*blind_works, *public])
    assert visible == public
    assert redacted_rows == 2
    assert blind.redacted_blind_fields == 0
    assert blind.publish_text("wiki_Q7298") == "wiki_Q7298"
    assert blind.publish_text("Private Personality") == "Private Personality"
    assert blind.publish_text("source (Q7298)") == ""
    assert blind.publish_text("Credited to Private Person (1878-1940)") == ""
    assert blind.publish_text("Category:Person,_Private") == ""
    assert blind.publish_text(" viola sonata (person, private) ") == ""
    assert blind.redacted_blind_fields == 4


def test_cli_future_dump_blind_owner_redaction_and_scan_aggregates(cache_dir, tmp_path, monkeypatch, capsys):
    data = tmp_path / "data"
    gold = data / "gold" / "r020"
    gold.mkdir(parents=True)
    monkeypatch.setattr(common, "DATA_DIR", data)
    monkeypatch.setattr(audit.requests, "Session", lambda: pytest.fail("Offline run attempted HTTP"))

    owner = composer("Q91001", name_display="Private Ówner", imslp_category="Category:Ówner,_Private")
    listed = composer("Q91002", name_display="Listed Secret", imslp_category="Category:Secret,_Listed")
    public_next = composer("Q91003", eu_pd_year="2029", death_year="1958", eu_pd_status="not_pd")
    blind_next = composer("Q91004", name_display="Hidden Rollover", eu_pd_year="2029",
                          death_year="1958", eu_pd_status="not_pd")
    public_now = composer("Q91005", qa_flags="death_from_list|death_rank_conflict")
    conflict = composer("Q91006", death_year="1955", qa_flags="gnd_death_conflict|death_imprecise")
    composers = [owner, listed, public_next, blind_next, public_now, conflict]
    works = [
        work("W-HIDDEN", "Q91001", title="Viola Sonata"),
        work("W-INHERITED", "Q91001", title="Other Owner Work"),
        work("W-COMPOSER", "Q91002", title="Listed Composer Work"),
        work("W-PUBLIC", "Q91005", title="Viola Sonata, Op.22"),
        work("W-ROLLOVER", "Q91003"),
    ]
    write_tsv(data / "composers_r022.tsv", composers)
    write_tsv(data / "works_r022.tsv", works)
    (data / "dump_meta_r022.json").write_text(json.dumps({"pd_reference_year": 2028, "created_at_utc": "do-not-export"}))
    write_tsv(gold / "composers_design.tsv", [{"composer_id": "Q91002"}])
    write_tsv(gold / "another_sheet.tsv", [{"composer_id": "Q91004"}])
    write_tsv(gold / "works_design.tsv", [{"work_id": "W-HIDDEN"}])

    earliest = {"P1319": time_qualifier("1949-01-01")}
    bounded = {**earliest, "P1326": time_qualifier("1952-01-01")}
    for row in (owner, listed, public_now):
        gnd_id = "1212345678" if row is owner else "1223456789"
        claims = {
            "P227": [claim(gnd_id), claim("1233333333", rank="deprecated")],
            "P570": [death("1950-01-01", qualifiers=earliest if row is not listed else {})],
        }
        common.cache_set("wikidata_entity", row["composer_id"], {"claims": claims})
        common.cache_set("legal_tail_lobid_gnd", gnd_id, {"dateOfDeath": ["1950"]})

    for row in (public_next, blind_next):
        claims = {
            "P227": [claim("1234567890")],
            "P244": [claim("n19580001")],
            "P268": [claim("123a")],
            "P570": [
                death("1958-01-01", qualifiers=bounded),
                death("1958-01-01", rank="preferred"),
                death("1958-01-01", rank="deprecated", qualifiers=earliest),
            ],
        }
        common.cache_set("wikidata_entity", row["composer_id"], {"claims": claims})
    common.cache_set("legal_tail_lobid_gnd", "1234567890", {"dateOfDeath": ["1958"]})
    common.cache_set("legal_tail_lcnaf", "n19580001", {"madsrdf": [{"madsrdf:deathDate": "1965"}]})
    common.cache_set("legal_tail_bnf", "123a", {"data": {"deathdate": "1958"}})

    common.cache_set("wikidata_entity", conflict["composer_id"], {"claims": {
        "P227": [claim("1123456789")], "P268": [claim("123a")],
        "P570": [claim(snaktype="somevalue", qualifiers={"P1326": time_qualifier("1960-01-01")})],
    }})
    common.cache_set("legal_tail_lobid_gnd", "1123456789", {"dateOfDeath": ["1958"]})
    for row in works:
        common.cache_set("imslp_page_cats", row["work_id"], [])
        fields = "|Editor=Private Ówner" if row["work_id"] == "W-PUBLIC" else "|Editor=|Image Type=Normal Scan"
        common.cache_set("imslp_page_wikitext", row["work_id"], {"text": "{{file" + fields + "}}{{NoAutoTag}}"})

    outputs = []
    for attempt in (1, 2):
        md, structured = tmp_path / f"audit-{attempt}.md", tmp_path / f"audit-{attempt}.json"
        audit.main(["--dump", "r022", "--out", str(md), "--json", str(structured)])
        outputs.append((md.read_bytes(), structured.read_bytes()))
    assert outputs[0] == outputs[1]
    result = json.loads(outputs[0][1])
    assert result["reference_year"] == 2028
    assert result["cutoff_death_year"] == 1957
    assert result["blind_filter"] == {
        "blind_composer_ids_count": 3, "blind_work_ids_count": 1, "redacted_blind_fields": 1,
    }
    assert result["cohort_counts"]["total_unique_composers"] == 6
    now = result["cohorts"]["pd_now_nonpd_eu"]
    assert now["n_composers"] == 3 and now["n_works"] == 4
    assert now["redacted_blind_composers"] == 2 and now["redacted_blind_works"] == 3
    assert now["stale_lag_years_dist"] == {"7": 3}
    assert now["no_auto_tag_works"] == 4 and now["no_auto_tag_stale_works"] == 3
    assert [row["work_id"] for row in now["work_rows_nonblind"]] == ["W-PUBLIC"]
    public_work, = now["work_rows_nonblind"]
    assert public_work["title"] == "Viola Sonata, Op.22"
    assert public_work["plain_contributor_fields"][0]["text"] == ""
    assert "redacted_blind_fields = 1" in outputs[0][0].decode()
    assert result["cohorts"]["pd_2027"]["single_source_outliers"] == 2
    assert len(result["cohorts"]["pd_2027"]["single_source_outliers_nonblind"]) == 1
    assert result["cohorts"]["pd_2027"]["detail_redactions"]["single_source_outliers_nonblind"] == {
        "redacted_blind_rows": 1,
    }
    assert result["wilson_ci_pd_status_errors"]["all_4_cohorts"]["errors"] == 1
    assert result["wilson_ci_pd_status_errors"]["all_4_cohorts"]["n"] == 6
    assert result["authority_agreement"]["coverage_by_source"]["gnd"] == 6
    scans = result["systematic_scans"]
    assert scans["gnd_regex_gap_12_13"]["total"] == 5
    assert scans["gnd_regex_gap_12_13"]["in_pd_2027"] == 2
    assert scans["wikidata_p1319_unbounded_death"]["total"] == 2
    assert scans["wikidata_p1319_unbounded_death"]["redacted_blind_rows"] == 1
    assert scans["wikidata_p1319_unbounded_death"]["bounded_p1319_p1326_any_claim"] == 2
    assert scans["wikidata_p1319_unbounded_death"]["somevalue_p1326"] == 1
    for output in outputs[0]:
        text = output.decode()
        for forbidden in (
            "Q91001", "Q91002", "Q91004", "W-HIDDEN", "W-INHERITED", "W-COMPOSER",
            "Private Ówner", "Listed Secret", "Hidden Rollover", "Category:Ówner,_Private",
            "Category:Secret,_Listed", "Other Owner Work",
            "Listed Composer Work", "do-not-export",
        ):
            assert forbidden not in text
    audit.main(["--dump", "r022", "--reference-year", "2029", "--blind-gold-dir", str(gold)])
    assert "Reference year 2029" in capsys.readouterr().out


def test_missing_gold_directory_fails_closed(tmp_path):
    with pytest.raises(FileNotFoundError):
        audit.BlindFilter.load(tmp_path / "missing", {}, [])


def test_gnd_gap_ids_independent_of_pipeline_regex(monkeypatch):
    monkeypatch.setattr(
        audit.authorities,
        "GND_ID_RE",
        re.compile(r"^(?:1[0-4]?\d{7}[0-9X]|[47]\d{6}-\d|[1-9]\d{0,7}-[0-9X]|3\d{7}[0-9X])\Z"),
    )
    entity = {"claims": {"P227": [
        claim("1123456789"),
        claim("1212345678"),
        claim("131234567X"),
        claim("1412345678"),
        claim("1233333333", rank="deprecated"),
    ]}}
    assert audit.gnd_gap_ids(composer("Q1"), entity) == ["1212345678", "131234567X"]
    assert audit.gnd_gap_ids(composer("Q1", gnd_id="1212345678"), entity) == []
    assert audit.NEW_GND.fullmatch("1412345678")
    assert not audit.GND_12_13.fullmatch("1212345678\n")
    assert not audit.NEW_GND.fullmatch("1412345678\n")
