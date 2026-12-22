"""Offline and mocked-network coverage for the librettist audit."""

import csv
import json
import re
from collections import Counter

import pytest
import requests

import authorities
import common
import imslp
import librettist_audit as audit


@pytest.fixture(autouse=True)
def cache(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(common, "DATA_DIR", tmp_path / "data")

    def unexpected_http(*args, **kwargs):
        pytest.fail(f"Unexpected HTTP request: {args[1:]}")

    monkeypatch.setattr(requests.Session, "request", unexpected_http)


def time_value(year, precision=9):
    return {"time": f"{year:+05d}-00-00T00:00:00Z", "precision": precision}


def claim(value, rank="normal"):
    return {"rank": rank, "mainsnak": {"snaktype": "value", "datavalue": {"value": value}}}


def person_entity(qid, name="", *, born=None, died=None, occupation="Q36180", gnd="", human=True):
    claims = {"P31": [claim({"id": "Q5" if human else "Q4167410"})]}
    for pid, year in (("P569", born), ("P570", died)):
        if year is not None:
            claims[pid] = [claim(time_value(year))]
    if occupation:
        claims["P106"] = [claim({"id": occupation})]
    if gnd:
        claims["P227"] = [claim(gnd)]
    return {"id": qid, "labels": {"en": {"value": name}} if name else {}, "claims": claims}


def put_entity(*args, **kwargs):
    entity = person_entity(*args, **kwargs)
    common.cache_set(audit.ENTITY_NAMESPACE, entity["id"], entity)


def page(token, fields="", template="#fte:person"):
    return {
        "title": audit.category_title(token),
        "resolved_title": audit.category_title(token),
        "wikitext": "{{" + template + "\n" + fields + "\n}}",
        "missing": False,
    }


def put_page(token, fields):
    common.cache_set(imslp.CAT_PAGE_NAMESPACE, audit.category_title(token), page(token, fields))


def gnd_record(identifier, born=None, died=None, *, person=True):
    return {
        "gndIdentifier": identifier, "preferredName": "A Person",
        "type": ["DifferentiatedPerson" if person else "CorporateBody"],
        "dateOfBirth": [str(born)] if born is not None else [],
        "dateOfDeath": [str(died)] if died is not None else [],
    }


@pytest.mark.parametrize("template,kind,years", [
    ("#fte:person", "person", (-260, -17)),
    ("#fte:composer", "composer", (-300, -43)),
    ("#fte:performer", "performer", (1870, 1954)),
    ("#imslpcomposer:", "imslpcomposer", (1840, 1920)),
])
def test_person_parser_templates_and_signed_years(template, kind, years):
    token = "Test, Person"
    result = audit.parse_person_page(token, page(token, f"""
|Born Year={years[0]}
|Died Year={years[1]}
|Time Period=Ancient
|Biography Link=[[wikipedia:{{{{#iflang:en=en:English Title|de=de:German_Title|dk=dk:Danish_Title}}}}|Wikipedia]]
|List Pages={{{{wikidata|Q123}}}} {{{{viaf|12345}}}} {{{{gnd|118540238}}}} {{{{pnd|1000000-1}}}}
|Extra Information=[https://d-nb.info/gnd/118540239 DNB] [https://www.wikidata.org/wiki/Q456 Wikidata]
* Frequently confused with {{{{wikidata|Q777}}}} {{{{viaf|987654}}}} {{{{dnb|118540240}}}}
* Independent reference {{{{dnb|118540241}}}}
""", template))
    assert result.template_kind == kind
    assert result.dates == years
    assert (result.born_raw, result.died_raw) == tuple(map(str, years))
    assert result.time_period == "Ancient"
    assert result.wiki_links == (("da", "Danish Title"), ("de", "German Title"), ("en", "English Title"))
    assert result.qids == ("Q123", "Q456")
    assert result.viaf_ids == ("12345",)
    assert result.gnd_ids == ("1000000-1", "118540238", "118540239", "118540241")


@pytest.mark.parametrize("link,target", [
    ("[[Wikipedia:de:Jean_Bonnerot|Wikipedia (German)]]", ("de", "Jean Bonnerot")),
    ("[[wikipedia:Heinrich Heine|Wikipedia]]", ("en", "Heinrich Heine")),
    ("[[w:Title]]", ("en", "Title")),
    ("{{wp|Richard Aldington}}", ("en", "Richard Aldington")),
    ("{{wp|de:Julius Altmann|German}}", ("de", "Julius Altmann")),
    ("{{wp|dk:Emil Aarestrup}}", ("da", "Emil Aarestrup")),
    ("{{wp|cz:Title}}", ("cs", "Title")),
    ("{{wp|jp:Title}}", ("ja", "Title")),
    ("{{wp|se:Title}}", ("sv", "Title")),
    ("{{wp|gr:Title}}", ("el", "Title")),
    ("{{wp|ua:Title}}", ("uk", "Title")),
    ("https://en.wikipedia.org/wiki/Category:Some_Title", ("en", "Category:Some Title")),
    ("https://de.wikipedia.org/wiki/Sch%C3%B6n#Life", ("de", "Schön")),
    ("[//fr.wikipedia.org/wiki/Un_titre French]", ("fr", "Un titre")),
    ("[[wikipedia:{{#iflang:en=Ira Gershwin}}|Wikipedia]]", ("en", "Ira Gershwin")),
])
def test_wikipedia_link_formats(link, target):
    assert audit.wikipedia_links(link) == (target,)


@pytest.mark.parametrize("raw", ["?", "-", "ca.1931", "after 1918", "1799 or 1800", "18??", "1545 ca."])
def test_noninteger_dates_preserved_as_text(raw):
    token = "A Person"
    person = audit.parse_person_page(token, page(token, f"|Born Year={raw}\n|Died Year={raw}"))
    assert (person.born_raw, person.died_raw) == (raw, raw)
    assert person.dates == (None, None)
    date = audit.reconcile(audit.Evidence(person), 2026)
    assert (date.risk_status, date.unknown_reason) == (audit.UNKNOWN, "imslp_non_int_died")


def test_parser_drops_invalid_links_and_confused_person_continuations():
    token = "Writer, A"
    person = audit.parse_person_page(token, page(token, """
|Biography Link=[[Wikipedia:Valid Title]] {{wp|toolonglanguagetag:Bad}}
Not to be confused with [[wikipedia:Wrong Person]]
([https://fr.wikipedia.org/wiki/Wrong Another person])
|List Pages={{viaf|00}} {{gnd|no-id}} {{pnd|118540238}} {{wikidata|not-qid}}
|Extra Information=Do not be CONFUSED
with [https://www.wikidata.org/wiki/Q123 the other person]
* [https://www.wikidata.org/wiki/Q456 This person]
"""))
    assert person.wiki_links == (("en", "Valid Title"),)
    assert person.qids == ("Q456",)
    assert person.gnd_ids == ("118540238",)
    assert not person.viaf_ids


@pytest.mark.parametrize("token", ["Psalms", "Traditional"])
def test_nonperson_categories(token):
    person = audit.parse_person_page(token, {"wikitext": "{{catintro|Collective text}}"})
    assert person.non_person
    assert not person.template_kind
    item = audit.resolve_token(token, person, {})
    assert item.match_tier == "non_person"
    assert audit.reconcile(item, 2026).risk_status == audit.TRADITIONAL


@pytest.mark.parametrize("token,fields", [
    ("Folk Songs, Czech", "|Type=other"),
    ("Folk Songs, Swedish", ""),
    ("Homeric Hymns", ""),
    ("A collective credit", "|Type= OtHeR"),
])
def test_collective_categories_can_use_person_templates(token, fields):
    person = audit.parse_person_page(token, page(token, fields))
    assert person.template_kind == "person"
    assert person.non_person
    item = audit.resolve_token(token, person, {})
    assert item.match_tier == "non_person"
    assert audit.reconcile(item, 2026).risk_status == audit.TRADITIONAL


@pytest.mark.parametrize("born,died,expected", [
    ("30 May 1892", "1965", (1892, 1965)),
    ("Sept. 1800", "28 October 1886", (1800, 1886)),
    ("551 BCE", "479 BCE", (-551, -479)),
    ("", "406 bc", (None, -406)),
    ("-260", "-17", (-260, -17)),
])
def test_imslp_birth_death_date_fallback_exact_years(born, died, expected):
    token = "Writer, A"
    person = audit.parse_person_page(token, page(token, f"""
|Born Year=
|Died Year=
|Birth Date={born}
|Death Date={died}
"""))
    assert (person.born_raw, person.died_raw) == (born, died)
    assert person.dates == expected


@pytest.mark.parametrize("raw", [
    "ca.1900", "By 1943", "7 or 8 May 1910", "c.456/455 BCE", "{{fl|white}}1900",
    "708?", "after 1606", "before 1880", "fl.1903", "1418 or 1419", "late 1529 or early 1530",
    "n/a", "Unknown", "-",
])
def test_imslp_birth_death_date_fallback_preserves_inexact_values(raw):
    token = "Writer, A"
    person = audit.parse_person_page(token, page(token, f"|Birth Date={raw}\n|Death Date={raw}"))
    assert (person.born_raw, person.died_raw) == (raw, raw)
    assert person.dates == (None, None)


def test_imslp_date_fallback_only_fills_empty_year_fields():
    token = "Writer, A"
    person = audit.parse_person_page(token, page(token, """
|Born Year=1892
|Died Year=ca.1960
|Birth Date=1888
|Death Date=1965
"""))
    assert (person.born_raw, person.died_raw) == ("1892", "ca.1960")
    assert person.dates == (1892, None)


def test_disambiguator_is_kept_for_category_but_stripped_for_search():
    token = "Keller, Gottfried @writer^"
    put_page(token, "|Died Year=1890")
    put_page("Keller, Gottfried", "|Died Year=1704")
    assert audit.category_title(token) == "Category:Keller,_Gottfried_@writer^"
    assert audit.display_name(token) == "Gottfried Keller"
    assert audit.load_people({token})[token].dates == (None, 1890)


@pytest.mark.parametrize("raw,precision,expected", [
    ("+1955-06-05T00:00:00Z", 11, (1955, 1955, 1955)),
    ("+1955-06-00", 10, (1955, 1955, 1955)),
    ("+1955-00-00", 9, (1955, 1955, 1955)),
    ("-0406-00-00", 9, (-406, -406, -406)),
    ("-0019-00-00", 9, (-19, -19, -19)),
    ("+1855-00-00", 8, (None, 1850, 1859)),
    ("+1900-00-00", 7, (None, 1801, 1900)),
    ("+1901-00-00", 7, (None, 1901, 2000)),
    ("+1000-00-00", 6, (None, 1, 1000)),
    ("-0452-00-00", 8, (None, -459, -450)),
    ("-0406-00-00", 7, (None, -500, -401)),
    ("-0500-00-00", 7, (None, -500, -401)),
    ("-1000-00-00", 6, (None, -1000, -1)),
])
def test_signed_wikidata_times(raw, precision, expected):
    date = audit.parse_time_value({"time": raw, "precision": precision})
    assert (date.exact_year, date.min_year, date.max_year) == expected
    assert date.precision == precision


def test_wikidata_time_claim_rank_and_conflict():
    claims = {"P570": [claim(time_value(1999), "deprecated"), claim(time_value(1955)),
                       claim(time_value(-406), "preferred")]}
    assert audit.parse_time_claim(claims, "P570") == audit.Date(-406, -406, -406, 9)
    claims["P570"].append(claim(time_value(-407), "preferred"))
    expected = audit.Date(None, -407, -406, 9, rank_conflict=True)
    assert audit.parse_time_claim(claims, "P570") == expected
    assert audit.parse_time_claim({"P570": list(reversed(claims["P570"]))}, "P570") == expected
    assert audit.parse_time_claim({"P570": [claim(time_value(1999), "deprecated")]}, "P570") is None
    assert audit.parse_time_value({"time": "+1955-00-00", "precision": "year"}) is None


def evidence(*, ms_born="", ms_died="", wd_born=None, wd_died=None, gnd_died=None, period=""):
    return audit.Evidence(
        audit.PersonPage(template_kind="person", born_raw=ms_born, died_raw=ms_died, time_period=period),
        wd_born=audit.Date(wd_born, wd_born, wd_born, 9) if wd_born is not None else None,
        wd_died=audit.Date(wd_died, wd_died, wd_died, 9) if wd_died is not None else None,
        gnd_died=gnd_died,
    )


def test_authority_consensus_overrides_imslp_and_reports_conflict():
    result = audit.reconcile(evidence(wd_died=1955, gnd_died=1954, ms_died="1980"), 2026)
    assert result.risk_status == audit.PD
    assert result.died_year == 1955
    assert result.death_source == "wikidata+gnd+imslp"
    assert result.reconciled_death_source == "wikidata+gnd"
    assert result.flags == {"source_death_conflict", "pd_boundary_conflict", "imslp_vs_authority_conflict"}


def test_authority_coverage_and_boundary_conflicts_are_per_token():
    item = evidence(wd_died=1955, gnd_died=1956, ms_died="1956")
    item.match_method = "imslp_wikidata_link"
    item.wikidata_qid = "Q120"
    item.gnd_id = "118540238"
    token = "Test, Librettist"
    result = audit.reconcile(item, 2026)
    assert result.risk_status == audit.NOT_PD
    assert result.reconciled_death_source == "gnd"
    assert result.flags == {"pd_boundary_conflict"}
    summary = audit.authority_summary([token], {token: item}, {token: result}, Counter({token: 3}), 1955)
    assert summary["pd_now_tokens_corroborated_2plus"] == 1
    assert summary["pairwise_agreement"]["wikidata_vs_gnd"] == {
        "both_exact": 1, "agree_1yr": 1, "conflict_gt1yr": 0, "boundary_conflict": 1,
    }
    assert summary["pairwise_agreement"]["gnd_vs_imslp"]["agree_1yr"] == 1
    assert summary["pd_boundary_conflicts"] == [{
        "token": token, "pd_now_works": 3, "wd_died": 1955, "gnd_died": 1956,
        "imslp_died": 1956, "reconciled_died": 1956, "match_method": "imslp_wikidata_link",
    }]


@pytest.mark.parametrize("wd,gnd,imslp_died,expected,flags", [
    (1950, 1960, "1951", 1960,
     {"source_death_conflict", "authority_death_conflict", "imslp_vs_authority_conflict", "pd_boundary_conflict"}),
    (1955, None, "1956", 1956, {"pd_boundary_conflict"}),
    (1955, 1956, "", 1956, {"pd_boundary_conflict"}),
    (1960, 1980, "", 1960, {"source_death_conflict", "authority_death_conflict"}),
])
def test_reconciliation_boundary_without_consensus(wd, gnd, imslp_died, expected, flags):
    result = audit.reconcile(evidence(wd_died=wd, gnd_died=gnd, ms_died=imslp_died), 2026)
    assert result.risk_status == audit.NOT_PD
    assert result.died_year == expected
    assert result.flags == flags


@pytest.mark.parametrize("wd,precision,expected,basis,reason", [
    (1900, 7, audit.PD, "coarse_pd", ""),
    (2000, 7, audit.UNKNOWN, "", "imprecise_straddles_cutoff"),
    (1960, 8, audit.NOT_PD, "coarse_not_pd", ""),
    (-406, 7, audit.PD, "coarse_pd", ""),
])
def test_reconciliation_coarse_dates(wd, precision, expected, basis, reason):
    item = evidence(ms_born="1760")
    item.wd_died = audit.parse_time_value(time_value(wd, precision))
    result = audit.reconcile(item, 2026)
    assert (result.risk_status, result.basis, result.unknown_reason) == (expected, basis, reason)
    assert result.death_source == "coarse_wikidata"
    assert result.died_year is None


@pytest.mark.parametrize("years,imslp_year,expected,reason,conflict", [
    ((1950, 1960), "1950", audit.UNKNOWN, "authority_death_straddles_cutoff", True),
    ((1950, 1960), "1960", audit.NOT_PD, "", True),
    ((1940, 1945), "1940", audit.PD, "", False),
    ((1950, 1960), "", audit.UNKNOWN, "authority_death_straddles_cutoff", True),
])
def test_wikidata_rank_conflict_retains_death_interval(years, imslp_year, expected, reason, conflict):
    item = evidence(ms_died=imslp_year)
    claims = {"P570": [claim(time_value(year), "preferred") for year in years]}
    item.wd_died = audit.parse_time_claim(claims, "P570")
    result = audit.reconcile(item, 2026)
    assert (result.risk_status, result.unknown_reason) == (expected, reason)
    assert ("pd_boundary_conflict" in result.flags) == conflict
    if result.risk_status == audit.UNKNOWN:
        assert (result.death_min_year, result.death_max_year) == years
        assert result.died_year is None


def test_multi_valued_gnd_death_reaches_reconciliation_and_reports():
    token = "Writer, Test"
    person = audit.parse_person_page(token, page(token, "|Died Year=1950\n|List Pages={{gnd|118540238}}"))
    record = gnd_record("118540238")
    record["dateOfDeath"] = ["1960-05-01", "1950"]
    common.cache_set(authorities.RECORD_NAMESPACE, record["gndIdentifier"], record)
    item = audit.resolve_token(token, person, {})
    result = audit.reconcile(item, 2026)
    assert (result.risk_status, result.unknown_reason) == (audit.UNKNOWN, "authority_death_straddles_cutoff")
    assert result.flags == {"pd_boundary_conflict", "gnd_death_date_conflict"}
    assert result.death_source == "gnd+imslp"
    assert item.gnd_death_bounds == (1950, 1960)
    row = audit.token_row(token, item, result, 1, 1)
    assert (row["gnd_died_year"], row["gnd_died_min_year"], row["gnd_died_max_year"]) == (None, 1950, 1960)
    summary = audit.authority_summary([token], {token: item}, {token: result}, Counter({token: 1}), 1955)
    assert summary["pd_boundary_conflicts"][0]["authority_death_intervals"] == {"gnd": [1950, 1960]}


@pytest.mark.parametrize("year,precision,imslp_year,gnd_year,status,exact,bounds,reason", [
    (1965, 8, "1950", None, audit.NOT_PD, None, (1960, 1969), ""),
    (2000, 7, "1950", None, audit.UNKNOWN, None, (1901, 2000), "authority_death_straddles_cutoff"),
    (2000, 7, "1950", 1961, audit.NOT_PD, 1961, (1961, 1961), ""),
])
def test_coarse_wikidata_death_with_exact_evidence(year, precision, imslp_year, gnd_year, status, exact, bounds, reason):
    item = evidence(ms_died=imslp_year, gnd_died=gnd_year)
    item.wd_died = audit.parse_time_value(time_value(year, precision))
    result = audit.reconcile(item, 2026)
    assert (result.risk_status, result.died_year, result.unknown_reason) == (status, exact, reason)
    assert (result.death_min_year, result.death_max_year) == bounds
    assert "pd_boundary_conflict" in result.flags


@pytest.mark.parametrize("born,raw,period,status,basis,reason", [
    ("1931", "", "", audit.LIVING, "recent_birth", ""),
    ("1931", "?", "", audit.UNKNOWN, "", "imslp_non_int_died"),
    ("1958", "?", "", audit.LIVING, "born_after_cutoff", ""),
    ("1940", "-", "", audit.LIVING, "recent_birth", ""),
    ("1930", "", "", audit.UNKNOWN, "", "imslp_undated"),
    ("1840", "ca.1900", "", audit.HISTORICAL, "historical_lifespan", ""),
    ("1841", "", "Baroque", audit.UNKNOWN, "", "imslp_undated"),
    ("", "after 1600", "Renaissance", audit.HISTORICAL, "historical_lifespan", ""),
    ("-40", "", "Ancient", audit.HISTORICAL, "historical_lifespan", ""),
])
def test_risk_without_death_year(born, raw, period, status, basis, reason):
    result = audit.reconcile(evidence(ms_born=born, ms_died=raw, period=period), 2026)
    assert (result.risk_status, result.basis, result.unknown_reason) == (status, basis, reason)


def test_wikipedia_rejects_strong_conflict_and_nonhuman_but_keeps_corroborated_link():
    token = "Example, Writer"
    person = audit.parse_person_page(token, page(token, """
|Born Year=1880
|Died Year=1950
|Biography Link=[[wikipedia:Example]]
"""))
    audit.write_lookup(audit.WIKI_QID_NAMESPACE, "en:Example", {"qid": "Q101"})
    put_entity("Q101", born=1900, died=1970)
    item = audit.resolve_token(token, person, {})
    assert item.match_method == "imslp_page_only"
    assert "wiki_link_date_conflict" in item.flags

    put_entity("Q101", born=1900, died=1950, human=False)
    assert audit.resolve_token(token, person, {}).match_method == "imslp_page_only"

    put_entity("Q101", born=1900, died=1950)
    item = audit.resolve_token(token, person, {})
    assert item.wikidata_qid == "Q101"
    assert item.match_method == "imslp_wikipedia_link"
    assert "wiki_link_date_conflict" not in item.flags


def test_multiple_explicit_qids_require_unique_date_agreement():
    token = "Example, Person"
    person = audit.parse_person_page(token, page(token, """
|Died Year=-17
|List Pages={{wikidata|Q120}} {{wikidata|Q121}}
"""))
    put_entity("Q120", died=-17)
    assert audit.resolve_token(token, person, {}).wikidata_qid == ""
    put_entity("Q121", died=1980)
    assert audit.resolve_token(token, person, {}).wikidata_qid == "Q120"
    put_entity("Q121", died=-18)
    item = audit.resolve_token(token, person, {})
    assert item.wikidata_qid == ""
    assert "multiple_imslp_qids" in item.flags


@pytest.mark.parametrize("pid,field,method", [
    ("p839", "", "wikidata_p839"),
    ("p214", "|List Pages={{viaf|12345}}", "imslp_viaf_sparql"),
    ("p227", "|List Pages={{gnd|118540238}}", "imslp_gnd_sparql"),
])
def test_sparql_requires_unique_human_or_date_verification(pid, field, method):
    token = "Test, Anchor"
    person = audit.parse_person_page(token, page(token, f"|Died Year=1956\n{field}"))
    for key in audit.sparql_keys(pid, token, person):
        audit.write_lookup(audit.SPARQL_NAMESPACE, key, {"qids": ["Q121", "Q122"]})
    put_entity("Q121", died=1956)
    put_entity("Q122", died=1970, human=False)
    assert audit.resolve_token(token, person, {}).match_method == method
    put_entity("Q122", died=1970)
    item = audit.resolve_token(token, person, {})
    assert item.wikidata_qid == ("" if pid == "p839" else "Q121")


def test_wikidata_search_date_verified_and_ambiguous():
    token = "Čapek, Karel"
    person = audit.PersonPage(template_kind="person", born_raw="1890", died_raw="1938")
    audit.write_lookup(audit.WD_SEARCH_NAMESPACE, "Karel Čapek", {"qids": ["Q101", "Q102"]})
    put_entity("Q101", "Karel Capek", born=1891, died=1937)
    put_entity("Q102", "Karel Capek", born=1890, died=1980)
    item = audit.resolve_token(token, person, {})
    assert item.wikidata_qid == "Q101"
    assert item.match_method == "wikidata_search_date_verified"
    put_entity("Q102", "Capek, Karel", born=1890, died=1938)
    item = audit.resolve_token(token, person, {})
    assert not item.wikidata_qid
    assert item.match_method == "imslp_page_only"


def test_unique_literary_match_requires_human_name_occupation_and_full_forename():
    token = "Čapek, Karel"
    audit.write_lookup(audit.WD_SEARCH_NAMESPACE, "Karel Čapek", {"qids": ["Q101", "Q102", "Q103"]})
    writer = person_entity("Q101", "A different name", died=1938)
    writer["aliases"] = {"cs": [{"value": "Čapek, Karel"}]}
    common.cache_set(audit.ENTITY_NAMESPACE, "Q101", writer)
    put_entity("Q102", "Karel Capek", occupation="Q937857")
    put_entity("Q103", "Karel Capek", human=False)
    item = audit.resolve_token(token, audit.PersonPage(), {})
    assert (item.wikidata_qid, item.match_tier, item.match_method) == (
        "Q101", "name_unique_literary", "name_unique_literary",
    )
    put_entity("Q102", "Karel Capek", occupation="Q12770348")
    assert audit.resolve_token(token, audit.PersonPage(), {}).match_tier == "unresolved"

    for token in ("M. Volkhonsky", "Volkhonsky, M.", "Volkhonsky, A. A."):
        query = audit.display_name(token)
        put_entity("Q110", query)
        audit.write_lookup(audit.WD_SEARCH_NAMESPACE, query, {"qids": ["Q110"]})
        assert not audit.full_name(token)
        assert not audit.resolve_token(token, audit.PersonPage(), {}).wikidata_qid


def test_lobid_verified_without_wikidata_and_with_ambiguous_hits():
    token = "Poet, Paul"
    person = audit.PersonPage(template_kind="person", born_raw="1885")
    first = gnd_record("118540238", born=1886, died=1957)
    corp = gnd_record("118540239", born=1885, died=1930, person=False)
    audit.write_lookup(audit.LOBID_SEARCH_NAMESPACE, "Paul Poet", {"candidates": [first, corp]})
    item = audit.resolve_token(token, person, {})
    assert (item.match_tier, item.match_method) == ("anchored", "lobid_search_date_verified")
    assert (item.wikidata_qid, item.gnd_id, item.gnd_died) == ("", "118540238", 1957)
    second = gnd_record("118540240", born=1885, died=1930)
    audit.write_lookup(audit.LOBID_SEARCH_NAMESPACE, "Paul Poet", {"candidates": [first, second]})
    assert audit.resolve_token(token, person, {}).match_method == "imslp_page_only"
    assert audit.gnd_date(["-0019-09-21", "-19"]) == (-19, False)
    assert audit.gnd_date(["1955-09-21", "1956"]) == (None, True)
    assert audit.gnd_date(["ca. 1955", "1955/1956", "195X"]) == (None, False)


def test_date_verified_lobid_corroborates_wikidata_search_without_p227():
    token = "Poet, Paul"
    person = audit.PersonPage(template_kind="person", born_raw="1885")
    audit.write_lookup(audit.WD_SEARCH_NAMESPACE, "Paul Poet", {"qids": ["Q101"]})
    audit.write_lookup(audit.LOBID_SEARCH_NAMESPACE, "Paul Poet", {
        "candidates": [gnd_record("118540238", born=1885, died=1957)],
    })
    put_entity("Q101", "Paul Poet", born=1885, died=1957)
    resolved = audit.resolve_token(token, person, {})
    assert resolved.match_method == "wikidata_search_date_verified"
    assert resolved.gnd_id == "118540238"
    assert audit.reconcile(resolved, 2026).death_source == "wikidata+gnd"


def test_composer_table_matches_only_active_unambiguous_normalized_categories():
    token = "Writer, Good Name @author^"
    rows = [
        {"imslp_category": "Category:writer,_Good_Name_@author^", "wikidata_qid": "Q444",
         "imslp_match_status": "matched", "birth_year": "1920", "death_year": "1980"},
        {"imslp_category": "Category:Writer, Good Name @author^", "wikidata_qid": "Q555",
         "imslp_match_status": "rejected_heuristic", "birth_year": "1880", "death_year": "1950"},
        {"imslp_category": "Category:Writer, Good Name", "wikidata_qid": "Q666",
         "imslp_match_status": "matched", "birth_year": "1890", "death_year": "1960"},
    ]
    person = audit.PersonPage()
    composer = audit.choose_composer(token, person, audit.composer_index(rows))
    item = audit.resolve_token(token, person, composer)
    assert (item.wikidata_qid, item.match_method) == ("Q444", "composer_table")
    assert audit.reconcile(item, 2026).died_year == 1980
    rows[1]["imslp_match_status"] = "matched"
    index = audit.composer_index(rows)
    assert not audit.choose_composer(token, person, index)
    assert audit.choose_composer(token, audit.PersonPage(born_raw="1880"), index) == rows[1]


def test_cache_keys_do_not_collide_or_truncate_hashes():
    keys = ["da:Æ!", "da:Æ?", "da:æ!", "da:AE?", "da:E\u0301", "da:É",
            "x" * 250 + "!", "x" * 250 + "?"]
    for i, key in enumerate(keys):
        audit.write_lookup(audit.WIKI_QID_NAMESPACE, key, {"value": i})
    assert [audit.lookup(audit.WIKI_QID_NAMESPACE, key)["value"] for key in keys] == list(range(len(keys)))


def work(work_id, credits, *, composer_id="C-PD", flags="", licences="", hosts=""):
    row = {
        "work_id": work_id, "composer_id": composer_id, "title": "Title " + work_id,
        "imslp_librettists": credits, "imslp_copyright_flags": flags,
        "has_files": "true", "imslp_file_hosts": hosts, "imslp_open_licences": licences,
    }
    return audit.Work(row, tuple(dict.fromkeys(common.pipe_split(credits))), frozenset(common.pipe_split(flags)))


@pytest.mark.parametrize("flags,expected", [
    ("pd_eu_rost|nonpd_eu|nonpd_ca_text", "nonpd_eu"),
    ("pd_eu_rost|nonpd_ca_text|permission_granted", "nonpd_ca_text"),
    ("permission_granted|pd_eu_rost", "nonpd_licensed"),
    ("pro_licensed", "nonpd_licensed"),
    ("pd_eu_rost|nonpd_us", "pd_eu_rost"),
    ("pd_us_notrenewed|wima", "us_only_or_nonpd_us"),
    ("wima", "wima_or_other"),
    ("", "none"),
])
def test_copyright_flag_first_match(flags, expected):
    assert audit.copyright_flag_bucket(frozenset(common.pipe_split(flags))) == expected


def test_work_worst_case_sensitivity_rollover_and_band_breakdowns():
    composers = [
        {"composer_id": "C-PD", "eu_pd_status": "pd", "death_year": "1940"},
        {"composer_id": "C-next", "eu_pd_status": "not_yet", "death_year": "1956"},
        {"composer_id": "C-next-without-works", "eu_pd_status": "not_yet", "death_year": "1956"},
    ]
    token_evidence = {
        "Traditional": audit.Evidence(audit.PersonPage(non_person=True)),
        "Old": evidence(ms_born="1800"),
        "Unknown": audit.Evidence(audit.PersonPage()),
        "Living": evidence(wd_born=1950),
        "Roll": evidence(ms_died="1956"),
        "Later": evidence(wd_died=1978),
        "Literary": evidence(wd_died=1999),
    }
    token_evidence["Literary"].match_tier = "name_unique_literary"
    works = [
        work("a", "Roll|Traditional", flags="pd_eu_rost", hosts="ca"),
        work("b", "Roll|Old", licences="CC0-1.0|PD-dedicated", hosts="us"),
        work("c", "Roll|Unknown", flags="nonpd_ca_text"),
        work("d", "Roll|Later", flags="wima"),
        work("e", "Literary", flags="pd_us_only"),
        work("f", "Traditional|Old|Unknown|Living"),
        work("g", "Old|Unknown"),
        work("h", "Traditional|Old"),
        work("i", "Traditional"),
        work("j", "Roll|Old", composer_id="C-next"),
        work("k", "Later|Traditional", composer_id="C-next"),
    ]
    report, rows = audit.analyse("r021", 2026, composers, works, token_evidence, (set(), set()))
    summary = report["work_summary_pd_now"]
    assert summary["full"]["by_status"] == {
        audit.NOT_PD: 5, audit.LIVING: 1, audit.UNKNOWN: 1, audit.HISTORICAL: 1, audit.WORK_PD: 1,
    }
    assert summary["anchored_only"]["by_status"][audit.NOT_PD] == 4
    assert summary["external_authority_only"]["by_status"][audit.NOT_PD] == 2
    assert summary["full"]["unwarned_not_pd_confirmed"] == 4
    assert summary["full"]["unwarned_not_pd_excl_rost"] == 3
    assert summary["full"]["by_copyright_flag_bucket"]["pd_eu_rost"][audit.NOT_PD] == 1
    assert summary["full"]["single_vs_multi_librettist"]["multi"][audit.NOT_PD] == 4
    assert summary["full"]["by_not_pd_band"] == {"cutoff+1": 3, "cutoff+2..1971": 0, "1972+": 2}
    assert summary["full"]["by_file_host"]["us (US-only server)"][audit.NOT_PD] == 1
    assert summary["full"]["by_open_licence"]["CC0-1.0"][audit.NOT_PD] == 1
    assert report["pd_rollover_next_year"] == {
        "pd_now_works_clearing_next_year": 2,
        "next_year_composer_cohort": {
            "composers": 2, "works": 2,
            "by_status": {audit.NOT_PD: 1, audit.LIVING: 0, audit.UNKNOWN: 0, audit.HISTORICAL: 1, audit.WORK_PD: 0},
        },
    }
    assert [(row["token"], row["pd_now_works"]) for row in rows[:3]] == [
        ("Old", 4), ("Roll", 4), ("Traditional", 4),
    ]
    assert report["top_not_pd_librettists"][0]["pd_now_works"] == 4


def test_anchored_only_reuses_imslp_for_literary_name_matches():
    medieval = "Test, Medieval"
    missing = "Test, Modern"
    undated = "Test, Undated"
    items = {}
    for token, person, qid in (
        (medieval, audit.PersonPage(template_kind="person", time_period="Medieval"), "Q101"),
        (missing, audit.PersonPage(), "Q102"),
        (undated, audit.PersonPage(template_kind="person"), "Q103"),
    ):
        name = audit.display_name(token)
        put_entity(qid, name, died=1960)
        audit.write_lookup(audit.WD_SEARCH_NAMESPACE, name, {"qids": [qid]})
        items[token] = audit.resolve_token(token, person, {})
        assert items[token].match_tier == "name_unique_literary"
    composers = [{"composer_id": "C-PD", "eu_pd_status": "pd", "death_year": "1920"}]
    works = [work(str(i), token) for i, token in enumerate(items)]
    report, _ = audit.analyse("r021", 2026, composers, works, items, (set(), set()))
    assert report["work_summary_pd_now"]["full"]["by_status"][audit.NOT_PD] == 3
    anchored = report["work_summary_pd_now"]["anchored_only"]["by_status"]
    assert (anchored[audit.HISTORICAL], anchored[audit.UNKNOWN]) == (1, 2)
    token_summary = report["token_summary_pd_now"]["by_risk_status"]["anchored_only"]
    assert (token_summary[audit.HISTORICAL], token_summary[audit.UNKNOWN]) == (1, 2)
    for token, reason in ((missing, "missing_imslp_unresolved"), (undated, "imslp_undated")):
        assert audit.reconcile(audit.Evidence(items[token].person), 2026).unknown_reason == reason


def write_tsv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)


def write_dump(composers, works, year=2026):
    write_tsv(common.dump_tsv_path("composers", "r021"), composers)
    write_tsv(common.dump_tsv_path("works", "r021"), [item.row for item in works])
    common.dump_meta_path("r021").write_text(json.dumps({"pd_reference_year": year}), encoding="utf-8")


def run_cli(tmp_path, *options):
    md, js, tsv = (tmp_path / f"report.{extension}" for extension in ("md", "json", "tsv"))
    audit.main(["--dump", "r021", "--out", str(md), "--json", str(js), "--tsv", str(tsv), *options])
    return md.read_text(), js.read_text(), tsv


def test_offline_cli_gold_blindness_no_network_or_cache_writes(tmp_path, monkeypatch):
    blind_composer = "Q987654321"
    blind_work = "GOLD-WORK-ID"
    blind = common.DATA_DIR / "gold" / "r020"
    write_tsv(blind / "one.tsv", [{"composer_id": blind_composer}])
    write_tsv(blind / "two.tsv", [{"work_id": blind_work}])
    composers = [{"composer_id": cid, "eu_pd_status": "pd", "death_year": "1940"}
                 for cid in ("C-PD", blind_composer)]
    token = "Writer, Lea"
    write_dump(composers, [work("blind-by-composer", token, composer_id=blind_composer),
                           work(blind_work, token), work("public", token)], year=2027)
    put_page(token, f"|Died Year=1962\n|List Pages={{{{wikidata|{blind_composer}}}}}")
    before = sorted(path.relative_to(common.CACHE_DIR) for path in common.CACHE_DIR.rglob("*"))

    def unexpected_session():
        pytest.fail("Offline CLI created an HTTP session")

    monkeypatch.setattr(common, "make_session", unexpected_session)
    markdown, output, tsv = run_cli(tmp_path)
    report = json.loads(output)
    assert report["counts"]["pd_now_works"] == 3
    assert report["reference_year"] == 2027
    assert report["cutoff_year"] == 1956
    assert report["work_summary_pd_now"]["full"]["by_status"][audit.NOT_PD] == 3
    assert report["sample_nonblind_unwarned_works"] == [{
        "work_id": "public", "composer_id": "C-PD", "title": "Title public",
        "librettists": [token], "copyright_flag_bucket": "none",
    }]
    assert "Title public" in markdown
    assert all(value not in markdown and value not in output and value not in tsv.read_text()
               for value in (blind_composer, blind_work, "blind-by-composer"))
    assert sorted(path.relative_to(common.CACHE_DIR) for path in common.CACHE_DIR.rglob("*")) == before

    _, output2, _ = run_cli(tmp_path, "--reference-year", "2033")
    assert json.loads(output2)["work_summary_pd_now"]["full"]["by_status"][audit.WORK_PD] == 3


def reply(payload, status=200, **headers):
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(payload).encode()
    response.headers.update(headers)
    return response


def sparql_values(query):
    values = re.search(r"VALUES \?id \{ (.*?) \}", query)[1]
    return [json.loads(value) for value in re.findall(r'"(?:\\.|[^"\\])*"', values)]


def test_sparql_retries_throttling_batch_limits_and_negative_caching(monkeypatch):
    class FakeClock:
        now = 0.0

        def monotonic(self):
            return self.now

        def sleep(self, seconds):
            self.now += seconds

    clock = FakeClock()
    monkeypatch.setattr(audit, "time", clock)
    requests_seen = []

    def request(session, method, url, **kwargs):
        assert (method, url) == ("POST", audit.SPARQL_URL)
        assert kwargs["headers"]["Accept"] == "application/sparql-results+json"
        query = kwargs["data"]["query"]
        assert "wdt:P839" in query
        values = sparql_values(query)
        requests_seen.append((clock.now, values))
        if len(requests_seen) <= 3:
            return reply({}, [429, 503, 504][len(requests_seen) - 1], **{"Retry-After": "0"})
        binding = {"id": {"value": values[0]}, "item": {"value": "http://www.wikidata.org/entity/Q42"}}
        return reply({"results": {"bindings": [binding, binding]}})

    monkeypatch.setattr(requests.Session, "request", request)
    keys = [f'p839:Category:Person_{i:02} "Test"' for i in range(81)]
    with common.make_session() as session:
        fetch = audit.Sparql(session)
        fetch.fetch("p839", keys)
        fetch.fetch("p839", reversed(keys))
    assert [len(values) for _, values in requests_seen] == [80, 80, 80, 80, 1]
    assert [timestamp for timestamp, _ in requests_seen] == [0, 0.5, 1, 1.5, 2]
    assert audit.lookup(audit.SPARQL_NAMESPACE, keys[0]) == {"qids": ["Q42"]}
    assert audit.lookup(audit.SPARQL_NAMESPACE, keys[1]) == {"qids": []}
    assert audit.lookup(audit.SPARQL_NAMESPACE, keys[-1]) == {"qids": ["Q42"]}


@pytest.mark.parametrize("failure", ["http", "api", "missing_results"])
def test_wikipedia_only_caches_valid_pageprops_results(monkeypatch, failure):
    monkeypatch.setattr(common.time, "sleep", lambda _: None)
    calls = Counter()
    failed_attempts = 2 if failure == "http" else 1

    def request(session, method, url, **kwargs):
        assert method == "GET"
        params = kwargs["params"]
        assert params["action"] == "query"
        assert params["prop"] == "pageprops"
        assert params["redirects"] == 1
        titles = params["titles"]
        calls[titles] += 1
        if "da.wikipedia.org" in url:
            assert titles == "Retry title"
            if calls[titles] <= failed_attempts:
                if failure == "http":
                    return reply({}, 503)
                if failure == "api":
                    return reply({"error": {"code": "maxlag"}})
                return reply({"batchcomplete": ""})
            return reply({"query": {"pages": {"1": {
                "title": titles, "pageprops": {"wikibase_item": "Q43"},
            }}}})
        assert set(titles.split("|")) == {"page title", "Missing", "Unlinked"}
        return reply({"query": {
            "normalized": [{"from": "page title", "to": "Page title"}],
            "redirects": [{"from": "Page title", "to": "Other title"},
                          {"from": "Other title", "to": "Final title"}],
            "pages": {
                "1": {"title": "Final title", "pageprops": {"wikibase_item": "Q42"}},
                "-1": {"title": "Missing", "missing": ""},
                "2": {"title": "Unlinked", "pageprops": {}},
            },
        }})

    monkeypatch.setattr(requests.Session, "request", request)
    links = [("en", "page title"), ("en", "Missing"), ("en", "Unlinked"),
             ("da", "Retry title"), ("INVALID", "Skip")]
    with common.make_session() as session:
        audit.wikipedia_fetch(links, session)
        assert not audit.lookup(audit.WIKI_QID_NAMESPACE, "da:Retry title")
        audit.wikipedia_fetch(links, session)
    assert calls == {"Retry title": failed_attempts + 1, "Missing|Unlinked|page title": 1}
    assert audit.lookup(audit.WIKI_QID_NAMESPACE, "en:page title") == {
        "lang": "en", "title": "page title", "resolved": "Final title", "qid": "Q42",
    }
    assert audit.lookup(audit.WIKI_QID_NAMESPACE, "da:Retry title")["qid"] == "Q43"
    assert audit.lookup(audit.WIKI_QID_NAMESPACE, "en:Missing")["qid"] is None
    assert audit.lookup(audit.WIKI_QID_NAMESPACE, "en:Unlinked")["qid"] is None
    assert not audit.lookup(audit.WIKI_QID_NAMESPACE, "INVALID:Skip")


def test_fetch_evidence_wikipedia_entity_and_lobid_batches(monkeypatch):
    monkeypatch.setattr(common.time, "sleep", lambda _: None)
    tokens = {f"Writer, Author{i}" for i in range(81)}
    entities = {}
    records = {}
    for i in range(81):
        put_page(f"Writer, Author{i}", f"|Biography Link=[[wikipedia:Author{i} Writer]]")
        qid, identifier = f"Q{1000 + i}", str(118000000 + i)
        entities[qid] = person_entity(qid, f"Author{i} Writer", died=1960, gnd=identifier)
        records[identifier] = gnd_record(identifier, died=1960)
    sizes = {service: [] for service in ("wikipedia", "entities", "lobid")}

    def request(session, method, url, **kwargs):
        assert method == "GET"
        params = kwargs["params"]
        if "wikipedia" in url:
            titles = params["titles"].split("|")
            sizes["wikipedia"].append(len(titles))
            return reply({"query": {"pages": {
                str(j): {"title": title, "pageprops": {"wikibase_item": f"Q{int(title[6:-7]) + 1000}"}}
                for j, title in enumerate(titles)
            }}})
        if url == common.WIKIDATA_API:
            assert params["action"] == "wbgetentities"
            ids = params["ids"].split("|")
            sizes["entities"].append(len(ids))
            return reply({"entities": {qid: entities[qid] for qid in ids}})
        assert url == authorities.LOBID_SEARCH_URL
        ids = re.findall(r'gndIdentifier:"([^"]+)"', params["q"])
        sizes["lobid"].append(len(ids))
        return reply({"member": [records[identifier] for identifier in ids]})

    monkeypatch.setattr(requests.Session, "request", request)
    with common.make_session() as session:
        people = audit.fetch_evidence(tokens, {}, session)
        audit.fetch_evidence(tokens, {}, session)
    assert sizes == {"wikipedia": [40, 40, 1], "entities": [40, 40, 1], "lobid": [50, 31]}
    item = audit.resolve_token("Writer, Author80", people["Writer, Author80"], {})
    assert (item.match_method, item.wikidata_qid, item.gnd_id, item.gnd_died) == (
        "imslp_wikipedia_link", "Q1080", "118000080", 1960,
    )
    assert audit.reconcile(item, 2026).death_source == "wikidata+gnd"


def test_mocked_fetch_cli_all_stages_scoping_and_offline_reuse(tmp_path, monkeypatch):
    monkeypatch.setattr(common.time, "sleep", lambda _: None)
    fields = {
        "Author, First": "|Biography Link={{wp|de:First Author}}",
        "P839, Writer @author^": "",
        "VIAF, Writer": "|List Pages={{viaf|12345}}",
        "GND, Writer": "|List Pages={{gnd|118540238}}",
        "Fallback, Félix": "|Born Year=1900",
        "Lobid, Laura": "|Died Year=1957",
        "Traditional": "",
        "Outside, Persona": "|Died Year=1956",
    }
    composers = [
        {"composer_id": "C-PD", "eu_pd_status": "pd", "death_year": "1920"},
        {"composer_id": "C-next", "eu_pd_status": "not_yet", "death_year": "1956"},
    ]
    works = [work(f"work-{i}", token) for i, token in enumerate(fields) if not token.startswith("Outside")]
    works.append(work("incoming", "Outside, Persona", composer_id="C-next"))
    write_dump(composers, works)
    entities = {
        "Q100": person_entity("Q100", "First Author", died=1956, gnd="118540239"),
        "Q200": person_entity("Q200", died=1956),
        "Q300": person_entity("Q300", died=1958),
        "Q400": person_entity("Q400", died=1958, gnd="118540238"),
        "Q500": person_entity("Q500", "A different name", born=1900, died=1980, gnd="118540240"),
    }
    calls = Counter()
    exact = {"Category:P839,_Writer_@author^": "Q200", "12345": "Q300", "118540238": "Q400"}

    def request(session, method, url, **kwargs):
        if url == common.IMSLP_API:
            params = kwargs["params"]
            assert params["prop"] == "revisions"
            tokens = [title.removeprefix("Category:") for title in params["titles"].split("|")]
            calls.update("imslp:" + token for token in tokens)
            return reply({"query": {"pages": {
                str(i): {"title": f"Category:{token}", "revisions": [
                    {"*": page(token, fields[token])["wikitext"] if token != "Traditional" else "{{catintro|Folk text}}"},
                ]}
                for i, token in enumerate(tokens)
            }}})
        if url == "https://de.wikipedia.org/w/api.php":
            calls["wikipedia"] += 1
            assert kwargs["params"]["titles"] == "First Author"
            return reply({"query": {"pages": {"1": {
                "title": "First Author", "pageprops": {"wikibase_item": "Q100"},
            }}}})
        if url == audit.SPARQL_URL:
            assert method == "POST"
            values = sparql_values(kwargs["data"]["query"])
            calls.update("sparql:" + value for value in values)
            return reply({"results": {"bindings": [
                {"id": {"value": value}, "item": {"value": f"http://www.wikidata.org/entity/{exact[value]}"}}
                for value in values if value in exact
            ]}})
        params = kwargs["params"]
        if url == common.WIKIDATA_API:
            calls[params["action"]] += 1
            if params["action"] == "wbgetentities":
                ids = params["ids"].split("|")
                if params["props"] == "labels|aliases":
                    assert ids == ["Q500"]
                    return reply({"entities": {"Q500": {"aliases": {"fr": [{"value": "Félix Fallback"}]}}}})
                return reply({"entities": {qid: entities[qid] for qid in ids}})
            assert (params["action"], params["language"], params["type"], params["limit"]) == (
                "wbsearchentities", "en", "item", 10,
            )
            assert params["search"] != "Traditional"
            return reply({"search": [{"id": "Q500"}] if params["search"] == "Félix Fallback" else []})
        assert url == authorities.LOBID_SEARCH_URL
        if params.get("filter"):
            assert params["filter"] == "type:DifferentiatedPerson"
            assert params["size"] == "20"
            calls["lobid-search:" + params["q"]] += 1
            return reply({"member": [gnd_record("118540241", died=1957)] if params["q"] == "Laura Lobid" else []})
        identifiers = re.findall(r'gndIdentifier:"([^"]+)"', params["q"])
        calls.update("lobid-id:" + identifier for identifier in identifiers)
        return reply({"member": [gnd_record(identifier, died=1960) for identifier in identifiers]})

    monkeypatch.setattr(requests.Session, "request", request)
    _, output, tsv = run_cli(tmp_path, "--fetch", "--scope", "pd")
    report = json.loads(output)
    rows = {row["token"]: row for row in audit.read_tsv(tsv)}
    assert {token: row["match_method"] for token, row in rows.items()} == {
        "Author, First": "imslp_wikipedia_link",
        "P839, Writer @author^": "wikidata_p839",
        "VIAF, Writer": "imslp_viaf_sparql",
        "GND, Writer": "imslp_gnd_sparql",
        "Fallback, Félix": "wikidata_search_date_verified",
        "Lobid, Laura": "lobid_search_date_verified",
        "Traditional": "non_person",
        "Outside, Persona": "unresolved",
    }
    assert report["counts"]["all_unique_tokens"] == len(fields)
    assert report["counts"]["pd_next_year_works"] == 1
    assert calls["sparql:Category:P839, Writer @author^"] == calls["sparql:Category:P839,_Writer_@author^"] == 1
    assert calls["sparql:Category:Traditional"] == 0
    assert calls["lobid-id:118540240"] == 1
    assert calls["lobid-search:Félix Fallback"] == 1
    assert calls["imslp:Outside, Persona"] == 0

    before = calls.copy()
    assert run_cli(tmp_path)[1] == output
    assert run_cli(tmp_path, "--fetch", "--scope", "pd")[1] == output
    assert calls == before

    _, output, _ = run_cli(tmp_path, "--fetch")
    assert calls["imslp:Outside, Persona"] == 1
    cohort = json.loads(output)["pd_rollover_next_year"]["next_year_composer_cohort"]
    assert cohort["by_status"][audit.WORK_PD] == 1


def test_nonconflicting_coarse_wikidata_refined_by_gnd_or_postcutoff():
    # Non-conflicting Wikidata "20th century" (1901-2000) is refined by exact GND inside it.
    item = evidence(gnd_died=1950, ms_died="1950")
    item.wd_died = audit.parse_time_value(time_value(2000, 7))
    result = audit.reconcile(item, 2026)
    assert result.risk_status == audit.PD
    assert result.died_year == 1950
    assert result.death_source == "gnd+imslp"
    assert "pd_boundary_conflict" not in result.flags

    # Post-cutoff exact IMSLP inside coarse WD (e.g. 1968 in 1901-2000) confirms NOT_PD cleanly without conflict.
    item_post = evidence(ms_died="1968")
    item_post.wd_died = audit.parse_time_value(time_value(2000, 7))
    post_res = audit.reconcile(item_post, 2026)
    assert post_res.risk_status == audit.NOT_PD and post_res.died_year == 1968
    assert "pd_boundary_conflict" not in post_res.flags

    # Coarse WD NOT containing the exact year (19th c. vs 1960) remains a boundary conflict.
    item_conflict = evidence(ms_died="1960")
    item_conflict.wd_died = audit.parse_time_value(time_value(1900, 7))
    conflict_res = audit.reconcile(item_conflict, 2026)
    assert conflict_res.risk_status == audit.NOT_PD
    assert "pd_boundary_conflict" in conflict_res.flags


def test_name_unique_literary_rejects_chronologically_implausible_namesake():
    token = "Smith, James"
    person = audit.PersonPage(state="missing")
    audit.write_lookup(audit.WD_SEARCH_NAMESPACE, "James Smith", {"qids": ["Q901"]})
    put_entity("Q901", name="James Smith", born=1948, occupation="Q49757")
    # Without chronological context, unique literary human matches.
    assert audit.resolve_token(token, person, {}).match_method == "name_unique_literary"
    # With composer death / work publication in 1924 (born 1948 > 1924 - 12), rejected.
    rejected = audit.resolve_token(token, person, {}, max_work_year=1924)
    assert rejected.match_method == "unresolved"
    assert rejected.wikidata_qid == ""
    # Plausible 1870 poet against 1924 work still matches.
    put_entity("Q901", name="James Smith", born=1870, died=1960, occupation="Q49757")
    accepted = audit.resolve_token(token, person, {}, max_work_year=1924)
    assert accepted.match_method == "name_unique_literary"
    assert accepted.wikidata_qid == "Q901"

