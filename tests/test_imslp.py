"""Offline tests for IMSLP category fetching (mocked HTTP)."""

import pytest

import common
import imslp


class FakeResponse:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append(dict(params or {}))
        return FakeResponse(self.payloads.pop(0))


@pytest.fixture(autouse=True)
def tmp_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "CACHE_DIR", tmp_path)
    return tmp_path


def _cats(*names):
    return [{"ns": 14, "title": f"Category:{n}"} for n in names]


def _found(titles):
    return {"query": {"pages": {
        str(i): {"pageid": i, "title": title} for i, title in enumerate(titles, 1)
    }}}


@pytest.mark.parametrize("size,batches", [(60, [50, 10]), (120, [50, 50, 20])])
def test_category_existence_batches_and_legacy_cache_keys(size, batches):
    titles = [f"Category:Composer {i}" for i in range(size)]
    categories = [title.replace(" ", "_") for title in titles]
    session = FakeSession([_found(titles[i : i + 50]) for i in range(0, size, 50)])
    result = imslp.check_categories_exist(categories + categories[:2], session)
    assert list(result) == categories
    assert all(result.values())
    assert [len(call["titles"].split("|")) for call in session.calls] == batches
    assert all("redirects" not in call for call in session.calls)
    assert common.cache_get("imslp_cat_exists", categories[0]) == {"exists": True}
    assert imslp.check_categories_exist(categories, FakeSession([])) == result


def test_category_existence_normalized_missing_invalid_and_pipe_safety():
    valid = [f"Category:Composer {i}" for i in range(46)]
    titles = ["Category:lower case", "Category:Missing", "Category:Invalid", "Category:Zero", *valid]
    payload = _found(["Category:Lower case", *valid])
    payload["query"]["normalized"] = [{"from": titles[0], "to": "Category:Lower case"}]
    payload["query"]["pages"].update({
        "-1": {"title": titles[1], "pageid": -1, "missing": ""},
        "-2": {"title": titles[2], "pageid": 999, "invalid": ""},
        "0": {"title": titles[3], "pageid": "0"},
    })
    session = FakeSession([payload])
    unsafe = valid[0].replace(" ", "|")
    # This title shares a sanitized cache filename with a valid one.
    assert not imslp.category_exists(unsafe, session)
    assert session.calls == []
    assert imslp.check_categories_exist(
        ["lower_case", "Category:lower_case", unsafe, " ", *titles[1:]], session,
    ) == {
        "lower_case": True, "Category:lower_case": True, unsafe: False, " ": False,
        **dict.fromkeys(titles[1:4], False), **dict.fromkeys(valid, True),
    }
    assert session.calls == [{"action": "query", "titles": "|".join(titles), "format": "json"}]
    cached = FakeSession([])
    assert imslp.check_categories_exist([unsafe, valid[0]], cached) == {unsafe: False, valid[0]: True}
    assert common.cache_get(imslp.CAT_EXISTS_NAMESPACE, "Category:Missing") == {"exists": False}


def test_category_existence_error_does_not_cache_batch():
    session = FakeSession([_found(["Category:A"]), {"error": {"code": "internal"}}])
    with pytest.raises(RuntimeError, match="IMSLP API error"):
        imslp.check_categories_exist(["A", "B"], session, batch_size=1)
    assert common.cache_get(imslp.CAT_EXISTS_NAMESPACE, "A") == {"exists": True}
    assert common.cache_get(imslp.CAT_EXISTS_NAMESPACE, "B") is None


def test_single_title_mock_and_match_with_prechecked_results():
    session = FakeSession([{"query": {"pages": {"1": {"pageid": "1"}}}}])
    category = "Category:Last,_First"
    common.cache_set(imslp.CAT_EXISTS_NAMESPACE, category, {"exists": False})
    assert imslp.category_exists(category, session, use_cache=False)
    assert not imslp.category_exists(category, session)
    assert imslp.candidate_imslp_category("First Last", "Linked, Name") == "Category:Linked,_Name"
    match = imslp.match_imslp(display_name="First Last", p839_category=None, session=session,
                              exists_map={category: True})
    assert match["imslp_category"] == category
    assert match["imslp_match_status"] == "unverified_heuristic"
    missing = imslp.match_imslp(display_name="First Last", p839_category="Linked, Name", session=session,
                                exists_map={"Category:Linked,_Name": False})
    assert missing == {"imslp_category": "Category:Linked,_Name", "imslp_url": "",
                       "imslp_match_status": "not_found", "imslp_match_method": "wikidata_p839"}
    assert len(session.calls) == 1


@pytest.mark.parametrize("script", ["composer_pages", "work_categories", "work_files", "work_wikitext"])
@pytest.mark.parametrize("sleep_args,expected", [([], 0.0), (["--sleep", "0.5"], 0.5)])
def test_refetch_sleep_argument(script, sleep_args, expected, monkeypatch):
    import importlib
    import sys

    module = importlib.import_module(f"refetch_{script}")
    args = []
    monkeypatch.setattr(module, "run", args.append)
    monkeypatch.setattr(sys, "argv", [script, "--dump", "test", *sleep_args])
    module.main()
    assert args[0].sleep == expected


def test_follows_legacy_query_continue_and_merges_pages():
    session = FakeSession(
        [
            {
                "query": {
                    "pages": {
                        "1": {"pageid": 1, "title": "A", "categories": _cats("For piano", "Sonatas")},
                        "2": {"pageid": 2, "title": "B", "categories": _cats("For flute")},
                        "3": {"pageid": 3, "title": "C"},
                    }
                },
                "query-continue": {"categories": {"clcontinue": "2|Romantic style"}},
            },
            {
                "query": {
                    "pages": {
                        "1": {"pageid": 1, "title": "A"},
                        "2": {"pageid": 2, "title": "B", "categories": _cats("Romantic style")},
                        "3": {"pageid": 3, "title": "C", "categories": _cats("For organ")},
                    }
                }
            },
        ]
    )
    out = imslp.fetch_page_categories([1, 2, 3], session, sleep_s=0)

    assert len(session.calls) == 2
    assert session.calls[1]["clcontinue"] == "2|Romantic style"
    assert out[1]["categories"] == ["For piano", "Sonatas"]
    assert out[2]["categories"] == ["For flute", "Romantic style"]
    assert out[3]["categories"] == ["For organ"]
    assert common.cache_get(imslp.PAGE_CATS_NAMESPACE, "2")["categories"] == [
        "For flute",
        "Romantic style",
    ]


def test_follows_modern_continue():
    session = FakeSession(
        [
            {
                "query": {"pages": {"5": {"pageid": 5, "title": "E", "categories": _cats("X")}}},
                "continue": {"clcontinue": "5|Y", "continue": "||"},
            },
            {"query": {"pages": {"5": {"pageid": 5, "title": "E", "categories": _cats("Y")}}}},
        ]
    )
    out = imslp.fetch_page_categories([5], session, sleep_s=0)
    assert out[5]["categories"] == ["X", "Y"]


def test_missing_page_is_flagged_not_silently_empty():
    session = FakeSession([{"query": {"pages": {"9": {"pageid": 9, "missing": ""}}}}])
    out = imslp.fetch_page_categories([9], session, sleep_s=0)
    assert out[9]["missing"] is True
    assert out[9]["categories"] == []


def test_api_error_raises_and_caches_nothing():
    session = FakeSession([{"error": {"code": "internal", "info": "boom"}}])
    with pytest.raises(RuntimeError, match="IMSLP API error"):
        imslp.fetch_page_categories([7], session, sleep_s=0)
    assert common.cache_get(imslp.PAGE_CATS_NAMESPACE, "7") is None


def test_cached_pages_are_not_refetched():
    common.cache_set(imslp.PAGE_CATS_NAMESPACE, "4", {"pageid": 4, "categories": ["For piano"]})
    session = FakeSession([])
    out = imslp.fetch_page_categories([4], session, sleep_s=0)
    assert out[4]["categories"] == ["For piano"]
    assert session.calls == []


def test_redirect_pages_are_flagged():
    session = FakeSession([{"query": {"pages": {"8": {"pageid": 8, "title": "Old", "redirect": ""}}}}])
    out = imslp.fetch_page_categories([8], session, sleep_s=0)
    assert out[8]["redirect"] is True
    assert out[8]["categories"] == []
    assert session.calls[0]["prop"] == "categories|info"


def _files(*names):
    return [{"ns": 6, "title": f"File:{n}"} for n in names]


def test_page_files_follow_continuation_and_cache_without_prefix():
    session = FakeSession(
        [
            {
                "query": {
                    "pages": {
                        "1": {"pageid": 1, "title": "A", "images": _files("PMLP1-a.pdf")},
                        "2": {"pageid": 2, "title": "B", "images": _files("PMLP2-PMLUS01-placeholder-b.pdf")},
                    }
                },
                "query-continue": {"images": {"imcontinue": "1|PMLP1-b.mp3"}},
            },
            {"query": {"pages": {"1": {"pageid": 1, "title": "A", "images": _files("PMLP1-b.mp3")}, "2": {"pageid": 2}}}},
        ]
    )
    out = imslp.fetch_page_files([1, 2], session, sleep_s=0)

    assert session.calls[0]["prop"] == "images|info" and session.calls[0]["imlimit"] == "max"
    assert session.calls[1]["imcontinue"] == "1|PMLP1-b.mp3"
    assert out[1]["images"] == ["PMLP1-a.pdf", "PMLP1-b.mp3"]
    assert common.cache_get(imslp.PAGE_FILES_NAMESPACE, "2")["images"] == ["PMLP2-PMLUS01-placeholder-b.pdf"]
    assert common.cache_get(imslp.PAGE_CATS_NAMESPACE, "1") is None


def test_page_without_files_is_cached_empty_not_missing():
    session = FakeSession([{"query": {"pages": {"3": {"pageid": 3, "title": "C"}}}}])
    out = imslp.fetch_page_files([3], session, sleep_s=0)
    assert out[3]["images"] == [] and out[3]["missing"] is False


def _rev(text, revid=7):
    return [{"revid": revid, "timestamp": "2026-01-01T00:00:00Z", "*": text}]


def test_page_wikitext_caches_content_and_marks_missing():
    session = FakeSession(
        [
            {
                "query": {
                    "pages": {
                        "1": {"pageid": 1, "title": "A", "revisions": _rev("{{#fte:imslppage}}")},
                        "-1": {"pageid": 9, "missing": ""},
                    }
                }
            }
        ]
    )
    out = imslp.fetch_page_wikitext([1, 9], session, sleep_s=0)

    assert session.calls[0]["prop"] == "revisions|info" and session.calls[0]["rvprop"] == "content|ids|timestamp"
    assert out[1]["wikitext"] == "{{#fte:imslppage}}" and out[1]["revid"] == 7 and not out[1]["missing"]
    assert out[9]["missing"] is True and out[9]["wikitext"] == ""
    assert common.cache_get(imslp.PAGE_WIKITEXT_NAMESPACE, "1")["title"] == "A"


def test_page_wikitext_refetches_a_page_left_without_content():
    session = FakeSession(
        [
            {"query": {"pages": {"1": {"pageid": 1, "title": "A", "revisions": _rev("a")}, "2": {"pageid": 2, "title": "B"}}}},
            {"query": {"pages": {"2": {"pageid": 2, "title": "B", "revisions": _rev("b", revid=8)}}}},
        ]
    )
    out = imslp.fetch_page_wikitext([1, 2], session, sleep_s=0)

    assert session.calls[1]["pageids"] == "2"
    assert out[2]["wikitext"] == "b" and out[2]["revid"] == 8


def test_geninfo_scopes_and_splits_work_template():
    wikitext = r"""
{{other|Instrumentation=unrelated}}
<!-- {{#fte:imslppage|Work Title=Comment}} -->
{{#fte:imslppage
|Work Title=Sonata in C{{sharp}} minor
|Movements/Sections=<score lang="lilypond">\markup{\line{\dynamic"f"}{\italic" x"}}</score>
<nowiki>}} |Instrumentation=literal</nowiki><!-- }} |Piece Style=comment -->
|Year/Date of Composition=1854{{EN}}1855
|Opus/Catalogue Number=Op.38|
 |Piece Style=Early 20th century|External Links={{CNW|0012}}
|Instrumentation=clarinet (B{{flat}}), [[Piano|piano]]<br />male chorus {{outer|{{inner}}}}|Tags=foo
}}
{{#fte:imslpfile|Instrumentation=other}}
"""
    assert imslp.parse_imslppage_geninfo(wikitext) == {
        "Work Title": "Sonata in C♯ minor",
        "Year/Date of Composition": "1854–1855",
        "Opus/Catalogue Number": "Op.38",
        "Piece Style": "Early 20th century",
        "Instrumentation": "clarinet (B♭), piano male chorus",
    }


def test_geninfo_expands_text_templates():
    wikitext = (
        "{{#fte:imslppage|Work Title={{LinkName|First|Last}} {{LinkCompS|A|B|Label}} "
        "{{LinkComp|C|D}} {{Version|II}} in {{Key|G{{Natural}}}}"
        "|Year/Date of Composition=1900{{EM}}1901|Instrumentation=voice<br/>piano<BR>harp}}"
    )
    assert imslp.parse_imslppage_geninfo(wikitext) == {
        "Work Title": "First Last Label C D Version II in G♮",
        "Year/Date of Composition": "1900—1901",
        "Instrumentation": "voice piano harp",
    }


def test_geninfo_ignores_disambiguation_pages():
    assert imslp.parse_imslppage_geninfo("{{disambig|Instrumentation=voice}}") == {}


def test_geninfo_keeps_first_nonempty_duplicate_field():
    wikitext = (
        "{{#fte:imslppage|Year/Date of Composition=|Year/Date of Composition=1929-42"
        "|Year/Date of Composition=}}"
    )
    assert imslp.parse_imslppage_geninfo(wikitext) == {"Year/Date of Composition": "1929-42"}


def test_geninfo_template_inside_wikilink_and_unclosed_template():
    wikitext = (
        "{{#fte:imslppage"
        "|Work Title=[[Sonata in C{{sharp}} minor|{{Version|A}} in C{{sharp}}]]"
        "|Notes=<nowiki/>text"
        "|Instrumentation=piano"
        "|Comments=<nowiki>end</nowiki>"
    )
    assert imslp.parse_imslppage_geninfo(wikitext) == {
        "Work Title": "Version A in C♯",
        "Instrumentation": "piano",
    }


def test_filter_genre_categories_keeps_new_forms():
    categories = [
        "Operettas", "Musicals", "Mélodies", "Chansons", "Arias", "Requiems", "Motets",
        "Sextets", "Septets", "Octets", "Studies", "Methods", "Exercises", "Mazurkas",
        "Polonaises", "Dances", "Symphonic poems", "Film scores", "Incidental music",
    ]
    assert imslp.filter_imslp_genre_categories(
        ["For piano", *categories, "Scores published by Foo", "Bach, Johann Sebastian"],
        "Category:Bach,_Johann_Sebastian",
    ) == ["For piano", *categories]
