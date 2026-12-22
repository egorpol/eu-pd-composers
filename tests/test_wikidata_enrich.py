import pytest

import common
import wikidata_enrich
from wikidata_enrich import apply_year_fallbacks, enrich_from_entity, infer_scope_class


def time_claim(year, *, rank="normal", precision=9, snaktype="value"):
    return {
        "rank": rank,
        "mainsnak": {
            "snaktype": snaktype,
            "datavalue": {
                "value": {
                    "time": f"+{year:04d}-01-01T00:00:00Z",
                    "precision": precision,
                }
            },
        },
    }


def time_snak(year, *, precision=9):
    return time_claim(year, precision=precision)["mainsnak"]


def id_claim(qid):
    return {"mainsnak": {"snaktype": "value", "datavalue": {"value": {"id": qid}}}}


def entity(*, births=(), deaths=(), instances=("Q5",), occupations=("Q36834",)):
    return {
        "id": "Q123",
        "claims": {
            "P569": list(births),
            "P570": list(deaths),
            "P31": [id_claim(qid) for qid in instances],
            "P106": [id_claim(qid) for qid in occupations],
        },
    }


@pytest.mark.parametrize("pid, field", [("P569", "birth_year"), ("P570", "death_year")])
def test_deprecated_first_is_never_used(pid, field):
    ent = entity()
    ent["claims"][pid] = [
        time_claim(1986, rank="deprecated"),
        time_claim(1987, rank="preferred"),
    ]
    result = enrich_from_entity(ent)
    assert result[field] == 1987
    assert "rank_conflict" not in result["qa_flags"]


def test_preferred_not_first_wins_and_ignores_normal_conflict():
    result = enrich_from_entity(entity(deaths=[
        time_claim(1918), time_claim(1919), time_claim(1916, rank="preferred"),
    ]))
    assert result["death_year"] == 1916
    assert result["qa_flags"] == ""


@pytest.mark.parametrize("rank", ["normal", "preferred"])
def test_best_rank_conflicts_keep_first_value(rank):
    result = enrich_from_entity(entity(
        births=[time_claim(1900, rank=rank), time_claim(1901, rank=rank)],
        deaths=[time_claim(1970, rank=rank), time_claim(1971, rank=rank)],
    ))
    assert result["birth_year"] == 1900
    assert result["death_year"] == 1970
    assert result["qa_flags"] == "birth_rank_conflict|death_rank_conflict"


def test_same_year_dates_do_not_conflict():
    claims = [time_claim(1970, precision=11), time_claim(1970, precision=11)]
    claims[1]["mainsnak"]["datavalue"]["value"]["time"] = "+1970-12-31T00:00:00Z"
    result = enrich_from_entity(entity(deaths=claims))
    assert result["death_date"] == "1970-01-01"
    assert result["qa_flags"] == ""


@pytest.mark.parametrize("snaktype", ["novalue", "somevalue"])
def test_nonvalue_snaks_are_ignored_even_with_datavalue(snaktype):
    result = enrich_from_entity(entity(deaths=[
        time_claim(1986, rank="preferred", snaktype=snaktype), time_claim(1987),
    ]))
    assert result["death_year"] == 1987
    assert result["qa_flags"] == ""


def test_no_usable_time_values():
    result = enrich_from_entity(entity(deaths=[
        time_claim(1986, rank="deprecated"),
        {"rank": "preferred", "mainsnak": {"snaktype": "novalue"}},
        {"rank": "preferred", "mainsnak": {"snaktype": "somevalue"}},
        {"rank": "normal", "mainsnak": {"snaktype": "value"}},
    ]))
    assert result["death_year"] is None
    assert result["death_date"] is None
    assert result["date_precision"] == "unknown"
    assert result["qa_flags"] == ""


def test_malformed_preferred_value_falls_back_to_normal():
    malformed = time_claim(1900, rank="preferred")
    malformed["mainsnak"]["datavalue"]["value"]["time"] = "bad time"
    result = enrich_from_entity(entity(deaths=[malformed, time_claim(1970)]))
    assert result["death_year"] == 1970


@pytest.mark.parametrize("year, precision, latest, label", [
    (1850, 8, 1859, "decade"),
    (1855, 8, 1859, "decade"),
    (1859, 8, 1859, "decade"),
    (1801, 7, 1900, "century"),
    (1900, 7, 1900, "century"),
    (1901, 7, 2000, "century"),
    (1950, 7, 2000, "century"),
    (2000, 7, 2000, "century"),
    (1001, 6, 2000, "millennium"),
    (2000, 6, 2000, "millennium"),
    (2000, 0, 1_000_000_000, "billion_years"),
])
def test_coarse_time_uses_wikidata_interval_end(year, precision, latest, label):
    result = enrich_from_entity(entity(deaths=[time_claim(year, precision=precision)]))
    assert result["death_year"] == latest
    assert result["death_date"] == str(latest)
    assert result["date_precision"] == label
    assert result["qa_flags"] == "death_imprecise"


def test_birth_imprecision_and_death_precision_priority():
    result = enrich_from_entity(entity(
        births=[time_claim(1801, precision=7)], deaths=[time_claim(1962, precision=11)],
    ))
    assert result["birth_year"] == 1900
    assert result["date_precision"] == "day"
    assert result["qa_flags"] == "birth_imprecise"


@pytest.mark.parametrize("instances, expected", [
    (("Q4167410",), "not_human"),
    (("Q16334295",), "not_human"),
    ((), "not_human"),
    (("Q4167410", "Q5"), ""),
])
def test_instance_of_requires_human(instances, expected):
    assert enrich_from_entity(entity(instances=instances))["qa_flags"] == expected


@pytest.mark.parametrize("lifespan, expected", [
    (14, "implausible_lifespan"), (15, ""), (110, ""),
    (111, "implausible_lifespan"), (161, "implausible_lifespan"),
    (-1, "implausible_lifespan|death_before_birth"),
])
def test_lifespan_flags_are_informational(lifespan, expected):
    result = enrich_from_entity(entity(
        births=[time_claim(1801)], deaths=[time_claim(1801 + lifespan)],
    ))
    assert result["birth_year"] == 1801
    assert result["death_year"] == 1801 + lifespan
    assert result["qa_flags"] == expected


@pytest.mark.parametrize("occupation_qids, scope, film", [
    (("Q36834", "Q1415090"), "classical_core", "true"),
    (("Q21680663", "Q1415090"), "classical_core", "true"),
    (("Q1415090",), "film_media", "true"),
    (("Q753110",), "popular", "false"),
    (("Q15981151",), "popular", "false"),
    (("Q158852",), "crossover", "false"),
    ((), "classical_core", "false"),
])
def test_scope_and_film_flag(occupation_qids, scope, film):
    result = enrich_from_entity(entity(occupations=occupation_qids))
    assert result["scope_class"] == scope
    assert result["is_film_composer"] == film


def test_crossover_tag_keeps_precedence_over_composer():
    assert infer_scope_class(["composer"], ["crossover_popular"]) == (
        "crossover", "style_tags",
    )
    assert infer_scope_class([], ["crossover_popular"]) == ("crossover", "style_tags")
    assert infer_scope_class(["conductor"], ["crossover_popular"]) == (
        "crossover", "style_tags",
    )


def test_politician_item_is_flagged_as_no_composer():
    # Michael Howard (composer) resolved to the politician's QID in r008.
    result = enrich_from_entity(entity(occupations=("Q82955",)))
    assert "no_composer_occupation" in result["qa_flags"]


def test_list_fallback_fills_missing_wikidata_year():
    # Józef Koffler: P570 is "unknown value"; the Wikipedia list gives 1944.
    ent = entity(
        births=[time_claim(1896, precision=11)],
        deaths=[time_claim(1944, snaktype="somevalue")],
    )
    years = apply_year_fallbacks(
        enrich_from_entity(ent), ent["claims"], fallback_birth=1896, fallback_death=1944
    )
    assert years["death_year"] == 1944
    assert years["date_precision"] == "year"
    assert years["qa_flags"] == "death_from_list"


def test_fallback_equal_to_deprecated_year_is_rejected():
    # Tania León: only a deprecated 1996 death claim; she is alive.
    ent = entity(
        births=[time_claim(1943, precision=11)],
        deaths=[time_claim(1996, rank="deprecated")],
    )
    years = apply_year_fallbacks(
        enrich_from_entity(ent), ent["claims"], fallback_birth=1943, fallback_death=1996
    )
    assert years["death_year"] is None
    assert years["qa_flags"] == ""


def test_lifespan_flags_use_final_years():
    ent = entity(births=[time_claim(1801)])
    years = apply_year_fallbacks(
        enrich_from_entity(ent), ent["claims"], fallback_birth=None, fallback_death=1962
    )
    assert years["qa_flags"] == "implausible_lifespan|death_from_list"


@pytest.mark.parametrize("birth, precision, fallback, expected, flags", [
    # Edgar Bara: P569 "19th century" (stored as 1900); the list gives 1876.
    (1850, 7, 1876, 1876, "birth_imprecise|birth_from_list"),
    # A list year outside the century interval (1801–1900) is not a refinement.
    (1850, 7, 1901, 1900, "birth_imprecise|implausible_lifespan"),
    # Decade 1850s is stored as 1859; the list's 1850 lies inside (C. A. Bracco).
    (1855, 8, 1850, 1850, "birth_imprecise|birth_from_list"),
    # A precise Wikidata year is never replaced by the list.
    (1859, 9, 1850, 1859, ""),
])
def test_list_year_refines_a_coarse_wikidata_birth(birth, precision, fallback, expected, flags):
    ent = entity(births=[time_claim(birth, precision=precision)], deaths=[time_claim(1903, precision=11)])
    years = apply_year_fallbacks(
        enrich_from_entity(ent), ent["claims"], fallback_birth=fallback, fallback_death=1903, refine_birth=True
    )
    assert years["birth_year"] == expected
    assert years["qa_flags"] == flags


def test_coarse_death_year_is_never_refined():
    # Margherita Galeotti: P570 "20th century" (stored as 2000). Her article says
    # "after 1912"; the list's 1912 is a floruit, and would make her PD too early.
    death = time_claim(2000, precision=7)
    death["qualifiers"] = {"P1319": [time_snak(1912)]}
    ent = entity(births=[time_claim(1867, precision=9)], deaths=[death])
    years = apply_year_fallbacks(
        enrich_from_entity(ent), ent["claims"], fallback_birth=1867, fallback_death=1912, refine_birth=True
    )
    assert (years["death_year"], years["qa_flags"]) == (2000, "death_imprecise|implausible_lifespan")


@pytest.mark.parametrize("snaktype, upper", [
    ("value", []),
    ("somevalue", []),
    ("value", [{"snaktype": "somevalue"}]),
    ("somevalue", [{"snaktype": "novalue"}]),
    ("value", [{"snaktype": "value", "datavalue": None}]),
    ("somevalue", [{"snaktype": "value", "datavalue": {"value": {"time": "invalid"}}}]),
    ("value", [time_snak(0)]),
])
def test_unbounded_death_withholds_date_and_blocks_fallback(snaktype, upper):
    death = time_claim(1940, snaktype=snaktype)
    death["qualifiers"] = {"P1319": [time_snak(1940)], "P1326": upper}
    ent = entity(births=[time_claim(1880, precision=11)], deaths=[death])
    result = enrich_from_entity(ent)
    assert result["death_year"] is None
    assert result["death_date"] is None
    assert apply_year_fallbacks(result, ent["claims"], fallback_birth=None, fallback_death=1941) == {
        "birth_year": 1880, "death_year": None, "date_precision": "day", "qa_flags": "death_imprecise",
    }


@pytest.mark.parametrize("snaktype, expected_year, expected_flag", [
    ("somevalue", None, "death_imprecise"),
    ("novalue", 1940, ""),
])
def test_only_value_and_somevalue_earliest_qualifiers_assert_a_lower_bound(
    snaktype, expected_year, expected_flag,
):
    death = time_claim(1940)
    death["qualifiers"] = {"P1319": [{"snaktype": snaktype}]}
    ent = entity(deaths=[death])
    result = enrich_from_entity(ent)
    assert result["death_year"] == expected_year
    assert result["date_precision"] == ("unknown" if expected_year is None else "year")
    assert result["qa_flags"] == expected_flag


@pytest.mark.parametrize("year, precision, earliest, latest, expected", [
    (1940, 11, [], [time_snak(1949), time_snak(1945)], ("1949", 1949, "year")),
    (1940, 11, [time_snak(1940)], [time_snak(1939)], ("1940-01-01", 1940, "day")),
    (1940, 9, [time_snak(1955, precision=8)], [time_snak(1951)], ("1951", 1951, "year")),
    (1940, 9, [time_snak(2000, precision=7)], [time_snak(1955, precision=8)], ("1959", 1959, "year")),
    (1940, 7, [time_snak(1940)], [time_snak(2001)], ("2001", 2001, "century")),
    (0, 9, [time_snak(1910)], [time_snak(1940)], ("1940", 1940, "year")),
])
def test_death_uses_conservative_upper_bound(year, precision, earliest, latest, expected):
    death = time_claim(year, precision=precision)
    death["qualifiers"] = {"P1319": earliest, "P1326": latest}
    result = enrich_from_entity(entity(deaths=[death]))
    assert (result["death_date"], result["death_year"], result["date_precision"]) == expected
    assert result["qa_flags"] == "death_imprecise"


@pytest.mark.parametrize("year, precision, earliest, latest", [
    (1940, 9, [time_snak(1930), time_snak(1951)], [time_snak(1950)]),
    (1940, 7, [time_snak(2005, precision=7)], []),
    (0, 8, [time_snak(1910)], []),
])
def test_contradictory_lower_bound_or_coarse_date_without_a_year_blocks_fallback(
    year, precision, earliest, latest,
):
    death = time_claim(year, precision=precision)
    death["qualifiers"] = {"P1319": earliest, "P1326": latest}
    ent = entity(deaths=[death])
    result = enrich_from_entity(ent)
    assert (result["death_date"], result["death_year"]) == (None, None)
    assert apply_year_fallbacks(result, ent["claims"], fallback_birth=None, fallback_death=1941) == {
        "birth_year": None, "death_year": None, "date_precision": "unknown", "qa_flags": "death_imprecise",
    }


@pytest.mark.parametrize("latest", [[], [time_snak(1944)]])
def test_somevalue_death_without_an_unbounded_lower_bound_allows_fallback(latest):
    death = time_claim(1940, snaktype="somevalue")
    death["qualifiers"] = {"P1319": [time_snak(1940)] if latest else [], "P1326": latest}
    ent = entity(deaths=[death])
    result = enrich_from_entity(ent)
    assert (result["death_year"], result["qa_flags"]) == (None, "")
    years = apply_year_fallbacks(result, ent["claims"], fallback_birth=None, fallback_death=1944)
    assert (years["death_year"], years["qa_flags"]) == (1944, "death_from_list")


@pytest.mark.parametrize("unbounded_rank, exact_rank, expected_year, flags", [
    ("preferred", "normal", None, "death_imprecise"),
    ("normal", "preferred", 1941, ""),
    ("deprecated", "normal", 1941, ""),
    ("preferred", "preferred", None, "death_rank_conflict|death_imprecise"),
    ("normal", "normal", None, "death_rank_conflict|death_imprecise"),
])
@pytest.mark.parametrize("unbounded_first", [False, True])
@pytest.mark.parametrize("snaktype", ["value", "somevalue"])
def test_unbounded_death_participates_in_rank_selection(
    unbounded_rank, exact_rank, expected_year, flags, unbounded_first, snaktype,
):
    unbounded = time_claim(1940, rank=unbounded_rank, snaktype=snaktype)
    unbounded["qualifiers"] = {"P1319": [time_snak(1940)]}
    exact = time_claim(1941, rank=exact_rank)
    ent = entity(deaths=[unbounded, exact] if unbounded_first else [exact, unbounded])
    result = enrich_from_entity(ent)
    assert result["death_date"] == ("1941" if expected_year else None)
    years = apply_year_fallbacks(result, ent["claims"], fallback_birth=None, fallback_death=1942)
    assert (years["death_year"], years["qa_flags"]) == (expected_year, flags)


@pytest.mark.parametrize("snaktype, fallback, expected_year, expected_flags", [
    ("value", 1945, 1945, "death_from_list"),
    ("somevalue", 1945, 1945, "death_from_list"),
    # A deprecated "after 1940" value claim still rejects an equal fallback year 1940.
    ("value", 1940, None, ""),
    ("somevalue", 1940, 1940, "death_from_list"),
])
def test_deprecated_unbounded_death_does_not_block_other_fallbacks_but_still_rejects_deprecated_year(
    snaktype, fallback, expected_year, expected_flags,
):
    death = time_claim(1940, rank="deprecated", snaktype=snaktype)
    death["qualifiers"] = {"P1319": [time_snak(1940)]}
    ent = entity(deaths=[death])
    years = apply_year_fallbacks(
        enrich_from_entity(ent), ent["claims"], fallback_birth=None, fallback_death=fallback
    )
    assert (years["death_year"], years["qa_flags"]) == (expected_year, expected_flags)


def test_birth_date_ignores_earliest_and_latest_qualifiers():
    birth = time_claim(1880, precision=11)
    birth["qualifiers"] = {"P1319": [time_snak(1880)], "P1326": [time_snak(1885)]}
    result = enrich_from_entity(entity(births=[birth]))
    assert (result["birth_date"], result["birth_year"], result["qa_flags"]) == ("1880-01-01", 1880, "")


def test_coarse_birth_is_refined_only_on_request():
    # A prior dump's 1854 for a 1850s birth may be an older reading: keep 1859.
    ent = entity(births=[time_claim(1855, precision=8)], deaths=[time_claim(1920, precision=11)])
    years = apply_year_fallbacks(enrich_from_entity(ent), ent["claims"], fallback_birth=1854, fallback_death=1920)
    assert (years["birth_year"], years["qa_flags"]) == (1859, "birth_imprecise")


def test_qa_flags_canonical_order():
    # Wikidata's own flags lead the canonical order; unknown flags go last in their order.
    assert common.QA_FLAG_ORDER[:len(wikidata_enrich.QA_FLAGS)] == wikidata_enrich.QA_FLAGS
    assert common.qa_flags_join(["zz", "manual_override", "gnd_from_lobid", "aa", "birth_imprecise", "gnd_from_lobid"]) \
        == "birth_imprecise|gnd_from_lobid|manual_override|zz|aa"


def _ranked_claim(value, *, rank="normal", snaktype="value"):
    return {
        "rank": rank,
        "mainsnak": {"snaktype": snaktype, "datavalue": {"value": value}},
    }


def test_deprecated_composer_claims_are_excluded_and_preferred_ordered_first():
    ent = {
        "id": "Q999",
        "claims": {
            "P31": [_ranked_claim({"id": "Q5"}, rank="deprecated")],
            "P27": [
                _ranked_claim({"id": "Q40"}, rank="deprecated"),
                _ranked_claim({"id": "Q131964"}, rank="normal"),
                _ranked_claim({"id": "Q533534"}, rank="preferred"),
            ],
            "P106": [
                _ranked_claim({"id": "Q15981151"}, rank="deprecated"),
                _ranked_claim({"id": "Q36834"}, rank="normal"),
            ],
            "P136": [
                _ranked_claim({"id": "Q1413570"}, rank="deprecated"),
                _ranked_claim({"id": "Q837182"}, rank="normal"),
            ],
            "P800": [
                _ranked_claim({"id": "Q111"}, rank="deprecated"),
                _ranked_claim({"id": "Q222"}, rank="normal"),
            ],
            "P839": [
                _ranked_claim("Category:Wrong,_Dep", rank="deprecated"),
                _ranked_claim("Category:Normal,_Comp", rank="normal"),
                _ranked_claim("Category:Preferred,_Comp", rank="preferred"),
            ],
        },
    }
    res = enrich_from_entity(ent)
    assert "not_human" in res["qa_flags"]
    assert res["citizenship_qids"] == "Q533534|Q131964"
    assert res["occupations"] == "composer"
    assert res["style_tags"] == "impressionism"
    assert res["notable_works_qids"] == "Q222"
    assert res["imslp_category_p839"] == "Category:Preferred,_Comp"


@pytest.mark.parametrize("claims, expected", [
    ([_ranked_claim("CS", rank="deprecated")], "CS"),
    ([_ranked_claim("CS", rank="deprecated"), {"rank": "preferred", "mainsnak": {"snaktype": "novalue"}}], "CS"),
    ([_ranked_claim("DK", rank="deprecated")], "DK"),
    ([_ranked_claim("SU", rank="normal"), {"rank": "preferred", "mainsnak": {"snaktype": "novalue"}}], "SU"),
    ([_ranked_claim("DD", rank="deprecated"), _ranked_claim("DE", rank="normal")], "DE"),
    ([_ranked_claim("XX", rank="normal"), _ranked_claim("yy", rank="preferred")], "YY"),
    ([_ranked_claim("123", rank="preferred"), _ranked_claim("fr", rank="normal")], "FR"),
    ([], None),
])
def test_iso_code_from_entity_prefers_active_and_keeps_historical_deprecated(claims, expected):
    assert wikidata_enrich.iso_code_from_entity({"claims": {"P297": claims}}) == expected
