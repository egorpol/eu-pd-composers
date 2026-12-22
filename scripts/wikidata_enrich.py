"""Wikidata / Wikipedia enrichment helpers (schema v3)."""

from __future__ import annotations

import logging
import re
from typing import Any, Optional

import requests

from common import (
    WIKI_API,
    WIKIDATA_API,
    cache_get,
    cache_set,
    pipe_join,
    qa_flags_join,
    request_json,
)

log = logging.getLogger("eu_pd.wikidata")

# Wikidata precision: 11=day, 10=month, 9=year, 8=decade, 7=century…
_PRECISION_MAP = {
    14: "second",
    13: "minute",
    12: "hour",
    11: "day",
    10: "month",
    9: "year",
    8: "decade",
    7: "century",
    6: "millennium",
    5: "ten_thousand_years",
    4: "hundred_thousand_years",
    3: "million_years",
    2: "ten_million_years",
    1: "hundred_million_years",
    0: "billion_years",
}

# P135 / P136 → controlled style_tags (verified Wikidata labels 2026-09-25).
# Only music-genre / technique items — never form QIDs (symphony, chamber music, …).
STYLE_QID_TO_TAG: dict[str, str] = {
    "Q837182": "impressionism",  # impressionism in music
    "Q613707": "expressionism",  # expressionist music
    "Q535611": "neoclassicism",  # 20th-c neoclassicism in music
    "Q106576145": "neoclassicism",  # neoclassical music
    "Q507246": "serialism",
    "Q221686": "serialism",  # twelve-tone technique
    "Q572901": "minimalism",  # minimalist music
    "Q2394116": "postminimalism",
    "Q98528143": "postminimalism",  # post-minimalism (music genre)
    "Q1245902": "spectralism",  # spectral music
    "Q1326777": "electroacoustic",
    "Q823560": "electroacoustic",  # musique concrète
    "Q2332751": "avant_garde",  # avant-garde music
    "Q1640319": "avant_garde",  # experimental music
    "Q102932": "avant_garde",
    "Q108908": "avant_garde",  # Fluxus
    "Q1196170": "national_folk",  # musical nationalism
    "Q235858": "national_folk",  # traditional folk music
    "Q1413570": "national_folk",  # sardana
    "Q148163": "national_folk",  # zarzuela
    "Q207591": "late_romantic",  # Romantic music
    "Q136774417": "late_romantic",  # late romantic music
    "Q1125039": "late_romantic",  # Post-romanticism
    "Q37068": "late_romantic",  # Romanticism (broad)
    "Q211745": "atonal_modernism",  # atonality
    "Q3269212": "polystylism",
}

# P106 → occupation slug
OCCUPATION_QID_TO_SLUG: dict[str, str] = {
    "Q36834": "composer",
    "Q158852": "conductor",
    "Q486748": "pianist",
    "Q765778": "organist",
    "Q1259917": "violinist",
    "Q1415090": "film_composer",
    "Q753110": "songwriter",
    "Q14915627": "musicologist",
    "Q16145150": "music_teacher",
    "Q21680663": "classical_composer",
    "Q15981151": "jazz_musician",
}

FILM_MEDIA_OCC = {"film_composer"}
POPULAR_OCC = {"songwriter", "jazz_musician"}
QA_FLAGS = (
    "birth_rank_conflict",
    "death_rank_conflict",
    "birth_imprecise",
    "death_imprecise",
    "implausible_lifespan",
    "death_before_birth",
    "not_human",
    "no_composer_occupation",
    "birth_from_list",
    "death_from_list",
)
# Any of these makes a Wikidata item plausibly "a composer" for identity checks.
COMPOSING_OCC = {"composer", "classical_composer", "film_composer", "songwriter"}


def resolve_qids_for_titles(
    titles: list[str],
    session: requests.Session,
    *,
    use_cache: bool = True,
) -> dict[str, Optional[str]]:
    """Map Wikipedia article titles → Wikidata QIDs."""
    out: dict[str, Optional[str]] = {}
    pending: list[str] = []
    for title in titles:
        if not title:
            out[title] = None
            continue
        if use_cache:
            cached = cache_get("wiki_qid", title)
            if cached is not None:
                out[title] = cached.get("qid")
                continue
        pending.append(title)

    for i in range(0, len(pending), 40):
        batch = pending[i : i + 40]
        data = request_json(
            session,
            WIKI_API,
            params={
                "action": "query",
                "titles": "|".join(batch),
                "prop": "pageprops",
                "format": "json",
                "redirects": 1,
            },
        )
        # Map normalized / redirected titles back.
        redirects = {
            r["from"]: r["to"] for r in data.get("query", {}).get("redirects", [])
        }
        normalized = {
            n["from"]: n["to"] for n in data.get("query", {}).get("normalized", [])
        }
        pages = data.get("query", {}).get("pages", {})
        title_to_page: dict[str, dict] = {}
        for page in pages.values():
            if "title" in page:
                title_to_page[page["title"]] = page

        for original in batch:
            resolved = original
            if resolved in normalized:
                resolved = normalized[resolved]
            if resolved in redirects:
                resolved = redirects[resolved]
            page = title_to_page.get(resolved)
            qid = None
            if page and "pageprops" in page:
                qid = page["pageprops"].get("wikibase_item")
            out[original] = qid
            if use_cache:
                cache_set("wiki_qid", original, {"qid": qid, "resolved": resolved})

    return out


_CLAIM_RANK_ORDER = {"preferred": 0, "normal": 1, "deprecated": 2}


def _ranked_claims(claims: dict, pid: str) -> list[dict]:
    return sorted(claims.get(pid, []), key=lambda claim: _CLAIM_RANK_ORDER.get(claim.get("rank"), 1))


def _claim_entity_ids(claims: dict, pid: str) -> list[str]:
    ids: list[str] = []
    for claim in _ranked_claims(claims, pid):
        if claim.get("rank") == "deprecated":
            continue
        snak = claim.get("mainsnak", {})
        if snak.get("snaktype") != "value":
            continue
        value = snak.get("datavalue", {}).get("value")
        if isinstance(value, dict) and "id" in value:
            ids.append(value["id"])
        elif isinstance(value, str):
            ids.append(value)
    return ids


_TimeValue = tuple[Optional[str], Optional[int], str, bool]
_UNBOUNDED_DEATH: _TimeValue = (None, None, "unknown", True)


def _parse_time_value(value: Any, *, interval_start: bool = False) -> Optional[_TimeValue]:
    if not isinstance(value, dict) or not isinstance(value.get("time"), str):
        return None
    try:
        precision = int(value.get("precision", 9))
    except (TypeError, ValueError, OverflowError):
        return None
    if precision not in _PRECISION_MAP:
        return None
    m = re.match(r"^([+-])(\d+)-(\d{2})-(\d{2})", value["time"])
    if not m:
        return None
    sign, year_s, month, day = m.groups()
    year = int(year_s) * (1 if sign == "+" else -1)
    if precision < 9:
        # Decades span years ending 0–9. Centuries and larger units start at year 1.
        span = 10 ** (9 - precision)
        start = year // span * span if precision == 8 else (year - 1) // span * span + 1
        year = start if interval_start else start + span - 1
    if precision >= 11:
        iso = f"{year:04d}-{month}-{day}" if year >= 0 else None
    elif precision == 10:
        iso = f"{year:04d}-{month}" if year >= 0 else None
    else:
        iso = f"{year:04d}" if year >= 0 else None
    return iso, year if year > 0 else None, _PRECISION_MAP[precision], precision < 9


def _parse_time_snak(snak: Any, *, interval_start: bool = False) -> Optional[_TimeValue]:
    if not isinstance(snak, dict) or snak.get("snaktype") != "value":
        return None
    datavalue = snak.get("datavalue")
    if not isinstance(datavalue, dict):
        return None
    return _parse_time_value(datavalue.get("value"), interval_start=interval_start)


def _parse_death_claim(claim: dict, snak: dict) -> Optional[_TimeValue]:
    parsed = _parse_time_snak(snak)
    if parsed is None and snak.get("snaktype") != "somevalue":
        return None
    qualifiers = claim.get("qualifiers") or {}
    earliest = [
        item for item in qualifiers.get("P1319") or ()
        if isinstance(item, dict) and item.get("snaktype") in {"value", "somevalue"}
    ]
    latest = [
        upper[1] for item in qualifiers.get("P1326") or ()
        if (upper := _parse_time_snak(item)) and upper[1] is not None
    ]
    latest_bound = max(latest, default=None)
    if parsed is None:
        return _UNBOUNDED_DEATH if earliest and latest_bound is None else None
    if not earliest and latest_bound is None:
        return parsed

    iso, year, label, coarse = parsed
    if latest_bound is not None:
        bound = max(year or latest_bound, latest_bound)
    elif coarse and year is not None:
        bound = year
    else:
        return _UNBOUNDED_DEATH
    if any(
        lower[1] > bound for item in earliest
        if (lower := _parse_time_snak(item, interval_start=True)) and lower[1] is not None
    ):
        return _UNBOUNDED_DEATH
    if bound != year:
        iso = f"{bound:04d}"
        if not coarse:
            label = "year"
    return iso, bound, label, True


def _best_time_candidates(claims: dict, pid: str) -> list[_TimeValue]:
    by_rank: dict[str, list[_TimeValue]] = {"preferred": [], "normal": []}
    for claim in claims.get(pid, []):
        rank = claim.get("rank", "normal")
        if rank not in by_rank:
            continue
        snak = claim.get("mainsnak", {})
        parsed = _parse_death_claim(claim, snak) if pid == "P570" else _parse_time_snak(snak)
        if parsed is not None:
            by_rank[rank].append(parsed)
    return by_rank["preferred"] or by_rank["normal"]


def _parse_time_claim(
    claims: dict, pid: str,
) -> tuple[Optional[str], Optional[int], str, bool, bool]:
    """Return (iso_date_or_year, year, precision_label, conflict, imprecise).

    Use the first usable preferred value, otherwise the first usable normal
    value. Compare years within that rank. An unbounded death claim at that
    rank withholds the year even if there is another claim with a year.
    """
    candidates = _best_time_candidates(claims, pid)
    if not candidates:
        return None, None, "unknown", False, False
    if _UNBOUNDED_DEATH in candidates:
        conflict = any(candidate != _UNBOUNDED_DEATH for candidate in candidates)
        return None, None, "unknown", conflict, True
    iso, year, prec_label, imprecise = candidates[0]
    conflict = len({c[1] for c in candidates}) > 1
    return iso, year, prec_label, conflict, imprecise


def lifespan_flags(birth_year: Optional[int], death_year: Optional[int]) -> list[str]:
    if birth_year is None or death_year is None:
        return []
    lifespan = death_year - birth_year
    flags = []
    if lifespan < 15 or lifespan > 110:
        flags.append("implausible_lifespan")
    if lifespan < 0:
        flags.append("death_before_birth")
    return flags


def deprecated_years(claims: dict, pid: str) -> set[int]:
    """Years asserted only by deprecated claims — never valid fallbacks."""
    years: set[int] = set()
    for claim in claims.get(pid, []):
        if claim.get("rank") != "deprecated":
            continue
        snak = claim.get("mainsnak", {})
        parsed = _parse_time_snak(snak)
        if parsed and parsed[1] is not None:
            years.add(parsed[1])
    return years


_COARSE_SPAN = {"decade": 10, "century": 100, "millennium": 1000}


def imprecise_interval(claims: dict, pid: str) -> Optional[tuple[int, int]]:
    """First and last year of a decade / century / millennium date, else None."""
    _, year, label, _, imprecise = _parse_time_claim(claims, pid)
    span = _COARSE_SPAN.get(label)
    if not imprecise or year is None or span is None:
        return None
    return year - span + 1, year


def _usable_fallback(
    claims: dict, pid: str, year: Optional[int], fallback: Optional[int], refine: bool,
) -> bool:
    """A fallback fills a missing, unasserted year or refines a coarse one."""
    if fallback is None or fallback in deprecated_years(claims, pid):
        return False
    if year is None:
        return pid != "P570" or _UNBOUNDED_DEATH not in _best_time_candidates(claims, pid)
    interval = imprecise_interval(claims, pid) if refine else None
    return fallback != year and interval is not None and interval[0] <= fallback <= interval[1]


def apply_year_fallbacks(
    wd: dict[str, Any],
    claims: dict,
    *,
    fallback_birth: Optional[int],
    fallback_death: Optional[int],
    refine_birth: bool = False,
) -> dict[str, Any]:
    """Fill years Wikidata lacks from the Wikipedia list (or a prior dump).

    With `refine_birth`, a birth fallback also replaces a coarse Wikidata birth
    year (decade, century) that it lies inside: "19th century" is stored as
    1900, and the list's 1876 states the same claim precisely. Only list years
    refine; a prior dump's year may be an older coarse reading. Death years are
    never refined. An active best-rank death claim with only a lower bound
    also blocks fallbacks, since the list may give the last year the composer
    was known alive.
    A fallback equal to a deprecated Wikidata year is rejected: that value was
    explicitly marked wrong. Returns birth_year, death_year, date_precision and
    qa_flags with `*_from_list` and lifespan flags recomputed on final years.
    """
    birth, death = wd.get("birth_year"), wd.get("death_year")
    flags = [f for f in str(wd.get("qa_flags") or "").split("|") if f]
    flags = [f for f in flags if f not in {"implausible_lifespan", "death_before_birth"}]
    precision = wd.get("date_precision") or "unknown"
    if _usable_fallback(claims, "P569", birth, fallback_birth, refine_birth):
        birth = fallback_birth
        flags.append("birth_from_list")
        if death is None and precision in {"unknown", "decade", "century", "millennium"}:
            precision = "year"
    if _usable_fallback(claims, "P570", death, fallback_death, False):
        death = fallback_death
        flags.append("death_from_list")
        precision = "year"
    flags.extend(lifespan_flags(birth, death))
    ordered = [f for f in QA_FLAGS if f in flags]
    return {
        "birth_year": birth,
        "death_year": death,
        "date_precision": precision,
        "qa_flags": pipe_join(ordered),
    }


def fetch_entities(
    qids: list[str],
    session: requests.Session,
    *,
    use_cache: bool = True,
) -> dict[str, dict]:
    """Fetch wbgetentities payloads keyed by QID."""
    out: dict[str, dict] = {}
    pending: list[str] = []
    for qid in qids:
        if not qid:
            continue
        if use_cache:
            cached = cache_get("wikidata_entity", qid)
            if cached is not None:
                out[qid] = cached
                continue
        pending.append(qid)

    for i in range(0, len(pending), 40):
        batch = pending[i : i + 40]
        data = request_json(
            session,
            WIKIDATA_API,
            params={
                "action": "wbgetentities",
                "ids": "|".join(batch),
                "props": "claims|labels|aliases",
                "languages": "en",
                "format": "json",
            },
            timeout=60,
        )
        for qid, ent in data.get("entities", {}).items():
            if "missing" in ent:
                continue
            out[qid] = ent
            if use_cache:
                cache_set("wikidata_entity", qid, ent)
    return out


def iso_code_from_entity(ent: dict) -> Optional[str]:
    """Pick a P297 code by rank, including deprecated codes for historical states."""
    for claim in _ranked_claims(ent.get("claims", {}), "P297"):
        snak = claim.get("mainsnak", {})
        if snak.get("snaktype") != "value":
            continue
        value = snak.get("datavalue", {}).get("value")
        if isinstance(value, str) and re.fullmatch(r"[a-zA-Z]{2}", value):
            return value.upper()
    return None


def iso_codes_for_countries(
    country_qids: list[str],
    session: requests.Session,
    *,
    use_cache: bool = True,
) -> dict[str, Optional[str]]:
    """Map country QIDs → ISO 3166-1 alpha-2 via P297 (None if unavailable)."""
    entities = fetch_entities(country_qids, session, use_cache=use_cache)
    return {qid: iso_code_from_entity(entities.get(qid, {})) for qid in country_qids}


def enrich_from_entity(ent: dict) -> dict[str, Any]:
    """Flatten a Wikidata entity into schema-v3 composer fields."""
    claims = ent.get("claims", {})
    qid = ent.get("id")
    label = (ent.get("labels", {}).get("en") or {}).get("value")
    aliases = [
        a.get("value")
        for a in (ent.get("aliases", {}).get("en") or [])
        if a.get("value")
    ]

    birth_iso, birth_year, birth_prec, birth_conflict, birth_imprecise = _parse_time_claim(
        claims, "P569"
    )
    death_iso, death_year, death_prec, death_conflict, death_imprecise = _parse_time_claim(
        claims, "P570"
    )
    qa_flags: list[str] = []
    for flag, present in (
        ("birth_rank_conflict", birth_conflict),
        ("death_rank_conflict", death_conflict),
        ("birth_imprecise", birth_imprecise),
        ("death_imprecise", death_imprecise),
    ):
        if present:
            qa_flags.append(flag)
    qa_flags.extend(lifespan_flags(birth_year, death_year))
    if "Q5" not in _claim_entity_ids(claims, "P31"):
        qa_flags.append("not_human")
    # Prefer death precision for PD; if living, birth precision is secondary.
    if death_year is not None:
        date_precision = death_prec
    elif birth_year is not None:
        date_precision = birth_prec
    else:
        date_precision = "unknown"

    citizenship_qids = _claim_entity_ids(claims, "P27")
    style_qids = _claim_entity_ids(claims, "P135") + _claim_entity_ids(claims, "P136")
    occupation_qids = _claim_entity_ids(claims, "P106")
    notable_qids = _claim_entity_ids(claims, "P800")
    imslp_ids = _claim_entity_ids(claims, "P839")

    style_tags: list[str] = []
    for sq in style_qids:
        tag = STYLE_QID_TO_TAG.get(sq)
        if tag and tag not in style_tags:
            style_tags.append(tag)

    occupations: list[str] = []
    for oq in occupation_qids:
        slug = OCCUPATION_QID_TO_SLUG.get(oq)
        if slug and slug not in occupations:
            occupations.append(slug)
        elif not slug and "other" not in occupations and len(occupations) < 8:
            # Keep unknown occupation QIDs out of slug list; skip.
            pass

    scope_class, scope_src = infer_scope_class(occupations, style_tags)
    if not set(occupations) & COMPOSING_OCC:
        qa_flags.append("no_composer_occupation")

    imslp_category = None
    if imslp_ids:
        # P839 values look like "Category:Hindemith,_Paul"
        imslp_category = imslp_ids[0].replace(" ", "_")
        if not imslp_category.startswith("Category:"):
            imslp_category = f"Category:{imslp_category}"

    return {
        "wikidata_qid": qid,
        "wikidata_label": label,
        "name_aliases": pipe_join(aliases[:20]),
        "birth_date": birth_iso,
        "birth_year": birth_year,
        "death_date": death_iso,
        "death_year": death_year,
        "date_precision": date_precision,
        "citizenship_qids": pipe_join(citizenship_qids),
        "style_tags": pipe_join(style_tags),
        "style_tags_src": "wikidata" if style_tags else "",
        "style_raw_qids": pipe_join(style_qids),
        "occupations": pipe_join(occupations),
        "scope_class": scope_class,
        "scope_class_src": scope_src,
        "is_film_composer": "true" if "film_composer" in occupations else "false",
        "qa_flags": qa_flags_join(qa_flags),
        "notable_works_qids": pipe_join(notable_qids),
        "imslp_category_p839": imslp_category,
    }


def infer_scope_class(
    occupations: list[str],
    style_tags: list[str],
) -> tuple[str, str]:
    occ = set(occupations)
    is_composer = "composer" in occ or "classical_composer" in occ
    # Film work is a flag (is_film_composer), not a scope, for anyone who is
    # also a composer — otherwise Prokofiev/Gershwin vanish from classical_core.
    if occ & FILM_MEDIA_OCC and not is_composer:
        return "film_media", "occupations"
    if occ & POPULAR_OCC and not is_composer:
        return "popular", "occupations"
    if "crossover_popular" in style_tags:
        return "crossover", "style_tags"
    if is_composer or not occ:
        return "classical_core", "occupations" if occ else "default"
    return "crossover", "occupations"


def name_sort_from_display(name: str) -> str:
    parts = str(name).split()
    if len(parts) >= 2:
        return f"{parts[-1]}, {' '.join(parts[:-1])}"
    return str(name)


def name_sort_from_imslp_category(category: Optional[str]) -> Optional[str]:
    if not category:
        return None
    text = category
    if text.startswith("Category:"):
        text = text[len("Category:") :]
    return text.replace("_", " ").strip()
