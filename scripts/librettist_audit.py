#!/usr/bin/env python3
"""Audit the life+70 risk of IMSLP librettist credits in a dataset dump.

Offline by default. Use --fetch to populate the shared authority caches and
the audit's own lookup caches, then rerun offline to reproduce the report.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import logging
import re
import sys
import tempfile
import time
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Iterable
from urllib.parse import unquote

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))

import authorities  # noqa: E402
import common  # noqa: E402
import imslp  # noqa: E402
import imslp_identity  # noqa: E402
import rights_basis  # noqa: E402
import wikidata_enrich  # noqa: E402

log = logging.getLogger(__name__)

WIKI_QID_NAMESPACE = "librettist_wiki_qid"
SPARQL_NAMESPACE = "librettist_sparql"
WD_SEARCH_NAMESPACE = "librettist_wd_search"
LOBID_SEARCH_NAMESPACE = "librettist_lobid_search"
ENTITY_NAMESPACE = "wikidata_entity"
SPARQL_URL = "https://query.wikidata.org/sparql"

QID_RE = re.compile(r"Q[1-9][0-9]*")
SIGNED_YEAR_RE = re.compile(r"-?\d{1,4}")
BCE_YEAR_RE = re.compile(r"(\d{1,4})\s*(?:BCE|BC)", re.I)
MONTH_YEAR_RE = re.compile(
    r"(?:\d{1,2}\s+)?(?:January|February|March|April|May|June|July|August|September|October|"
    r"November|December|Jan\.?|Feb\.?|Mar\.?|Apr\.?|Jun\.?|Jul\.?|Aug\.?|Sep\.?|Sept\.?|"
    r"Oct\.?|Nov\.?|Dec\.?)\s+(\d{1,4})", re.I,
)
LANG_RE = re.compile(r"[a-z][a-z0-9-]{1,14}")
LANG_ALIASES = dict(dk="da", cz="cs", jp="ja", se="sv", gr="el", ua="uk")
HISTORICAL_PERIODS = {"ancient", "medieval", "renaissance", "baroque"}
COLLECTIVE_TITLES = {"psalms", "traditional", "canticles", "bible", "the bible",
                     "old testament", "new testament", "gregorian chant", "homeric hymns"}
# P106 items from Wikidata's performing arts typology and occupation lists.
LITERARY_OCCUPATIONS = {
    "Q49757", "Q36180", "Q12770348", "Q8178443", "Q822146",  # poet/writer/librettist/lyricist
    "Q214917", "Q487596", "Q6625963", "Q482980", "Q333634",  # playwright/novelist/author/translator
    "Q36834", "Q21680663", "Q1415090", "Q753110", "Q488205", "Q14915627",  # musical
    "Q28389", "Q1930187", "Q4853732", "Q11774202", "Q201788",  # screenwriter to historian
    "Q4263842", "Q13424456", "Q1350157", "Q13570226", "Q13418253",  # criticism/hymns/philology
    "Q42603", "Q250867", "Q1423891", "Q1234713", "Q98833883", "Q98833890",
    "Q33999", "Q3387717",  # actor/theatre director
}

NOT_PD = "not_pd_confirmed"
LIVING = "likely_living_not_pd"
UNKNOWN = "unknown_risk"
HISTORICAL = "inferred_pd_historical"
PD = "pd_confirmed"
TRADITIONAL = "non_person_traditional"
WORK_PD = "pd_confirmed_or_traditional"
WORK_ORDER = (NOT_PD, LIVING, UNKNOWN, HISTORICAL, WORK_PD)
TOKEN_STATUSES = (NOT_PD, LIVING, UNKNOWN, HISTORICAL, PD, TRADITIONAL)

LICENSED_FLAGS = {"nonpd_licensed", "permission_granted", "pro_licensed"}
WARNING_FLAGS = {"nonpd_eu", "nonpd_ca_text"} | LICENSED_FLAGS
ROST = "pd_eu_rost"
FLAG_BUCKETS = (
    ("nonpd_eu", {"nonpd_eu"}), ("nonpd_ca_text", {"nonpd_ca_text"}),
    ("nonpd_licensed", LICENSED_FLAGS), (ROST, {ROST}),
    ("us_only_or_nonpd_us", {"nonpd_us", "pd_us_only", "pd_us_notrenewed", "pd_us_no_notice"}),
)


def read_tsv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def exact_year(value: str) -> int | None:
    return int(value) if SIGNED_YEAR_RE.fullmatch(value) else None


def imslp_year(value: str) -> int | None:
    if match := BCE_YEAR_RE.fullmatch(value):
        return -int(match[1])
    if match := MONTH_YEAR_RE.fullmatch(value):
        return int(match[1])
    return exact_year(value)


def category_title(token: str) -> str:
    return "Category:" + token.replace(" ", "_")


def normalized_category(title: str) -> str:
    return unicodedata.normalize("NFC", " ".join(title.replace("_", " ").split())).casefold()


def name_parts(token: str) -> tuple[str, str]:
    name = re.sub(r"\s*@[^\^]+\^\s*$", "", token).replace("_", " ").strip()
    if "," in name:
        surname, forenames = name.split(",", 1)
    else:
        forenames, _, surname = name.rpartition(" ")
    return surname.strip(), forenames.strip()


def display_name(token: str) -> str:
    surname, forenames = name_parts(token)
    return " ".join(f"{forenames} {surname}".split())


def full_name(token: str) -> bool:
    surname, forenames = name_parts(token)
    return any(c.isalpha() for c in surname) and any(
        sum(c.isalpha() for c in part) >= 2 for part in re.split(r"[\s.\-]+", forenames)
    )


def normalized_name(name: str) -> str:
    text = unicodedata.normalize("NFKD", name.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(re.findall(r"[^\W_]+", text))


def wiki_target(raw: str, lang: str = "en", *, interwiki: bool = True) -> tuple[str, str] | None:
    raw = raw.strip()
    prefix = re.match(r"^([a-z0-9-]+):\s*", raw, re.I) if interwiki else None
    if prefix:
        lang, raw = prefix[1], raw[prefix.end():]
    lang = lang.lower()
    lang = LANG_ALIASES.get(lang, lang)
    title = unquote(html.unescape(raw)).split("#", 1)[0].replace("_", " ").strip()
    if title and not re.search(r"[{}\[\]|\r\n]", title) and LANG_RE.fullmatch(lang):
        return lang, title
    return None


def wikipedia_links(text: str) -> tuple[tuple[str, str], ...]:
    targets = []
    for branches in re.findall(
        r"\[\[\s*:?(?:wikipedia|w)\s*:\s*\{\{\s*#iflang\s*:\s*([^{}]+)\}\}",
        text, re.I,
    ):
        for branch in branches.split("|"):
            lang, sep, title = branch.partition("=")
            if sep and LANG_RE.fullmatch(lang.strip().lower()):
                targets.append(wiki_target(title, lang.strip()))
    for pattern in (
        r"\[\[\s*:?(?:wikipedia|w)\s*:\s*([^\]|{}]+)",
        r"\{\{\s*wp\s*\|\s*([^|{}]+)",
    ):
        targets.extend(wiki_target(raw) for raw in re.findall(pattern, text, re.I))
    for lang, title in re.findall(
        r"(?:https?:)?//([a-z0-9-]+)\.wikipedia\.org/wiki/([^\s\[\]{}<>|]+)", text, re.I,
    ):
        targets.append(wiki_target(title.split("?", 1)[0], lang, interwiki=False))
    return tuple(sorted({target for target in targets if target}))


def authority_links(text: str, templates: str, url: str, valid: re.Pattern) -> tuple[str, ...]:
    raw_ids = re.findall(r"\{\{\s*(?:" + templates + r")\s*\|\s*([^|{}]+)", text, re.I)
    if url:
        raw_ids.extend(re.findall(r"//" + url + r"([a-z0-9-]+)(?=$|[^\w-])", text, re.I))
    return tuple(sorted({value.strip() for value in raw_ids if valid.fullmatch(value.strip())}))


def without_disambiguation_notes(text: str) -> str:
    clean = []
    for block in re.split(r"<br\s*/?>", text, flags=re.I):
        lines = block.splitlines()
        in_note = False
        for i, line in enumerate(lines):
            if not line.strip() or re.match(r"\s*[*#:;]", line):
                in_note = False
            split_phrase = re.search(r"\bconfused\s*$", line, re.I) and (
                i + 1 < len(lines) and re.match(r"\s*with\b", lines[i + 1], re.I)
            )
            if split_phrase or re.search(r"\bconfused\s+with\b", line, re.I):
                in_note = True
            if not in_note:
                clean.append(line)
    return "\n".join(clean)


@dataclass(frozen=True)
class PersonPage:
    state: str = "uncached"
    resolved_title: str = ""
    template_kind: str = ""
    born_raw: str = ""
    died_raw: str = ""
    time_period: str = ""
    wiki_links: tuple[tuple[str, str], ...] = ()
    qids: tuple[str, ...] = ()
    viaf_ids: tuple[str, ...] = ()
    gnd_ids: tuple[str, ...] = ()
    non_person: bool = False

    @cached_property
    def dates(self) -> tuple[int | None, int | None]:
        return imslp_year(self.born_raw), imslp_year(self.died_raw)


def parse_person_page(token: str, page: dict | None) -> PersonPage:
    page = page or {}
    text = re.sub(r"<!--.*?-->", "", page.get("wikitext") or "", flags=re.S)
    state = "present" if page and not page.get("missing") else "missing" if page else "uncached"
    resolved = page.get("resolved_title") or ""
    category = normalized_category(token)
    collective = category in COLLECTIVE_TITLES or bool(re.match(r"^folk songs\b", category))
    template = imslp_identity._PERSON_TEMPLATE.search(text) if state == "present" else None
    if not template:
        return PersonPage(state=state, resolved_title=resolved, non_person=collective)
    fields = {}
    for parameter in imslp_identity._template_parameters(text, template.end()):
        name, sep, value = parameter.partition("=")
        if sep:
            fields[name.strip().casefold()] = value.strip()
    clean_links = {key: without_disambiguation_notes(fields.get(key, ""))
                   for key in ("biography link", "list pages", "extra information")}
    linked_text = "\n".join(clean_links.values())
    return PersonPage(
        state, resolved, (template[1] or "imslpcomposer").lower(),
        fields.get("born year") or fields.get("birth date", ""),
        fields.get("died year") or fields.get("death date", ""),
        fields.get("time period", ""),
        wikipedia_links(clean_links["biography link"]),
        authority_links(linked_text, "wikidata", r"(?:www\.)?wikidata\.org/wiki/", QID_RE),
        authority_links(linked_text, "viaf", "", authorities.VIAF_ID_RE),
        authority_links(linked_text, "gnd|dnb|pnd", r"d-nb\.info/gnd/", authorities.GND_ID_RE),
        non_person=collective or fields.get("type", "").casefold() == "other",
    )


@dataclass(frozen=True)
class Date:
    exact_year: int | None
    min_year: int
    max_year: int
    precision: int
    rank_conflict: bool = False


def parse_time_value(value: object) -> Date | None:
    """Parse Wikidata precision intervals in historical signed-year notation."""
    if not isinstance(value, dict):
        return None
    match = re.fullmatch(r"([+-]\d+)-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}Z)?", str(value.get("time")))
    try:
        precision = int(value.get("precision", 9))
    except (ValueError, TypeError):
        return None
    if not match or not 0 <= precision <= 14:
        return None
    year = int(match[1])
    if precision >= 9:
        return Date(year, year, year, precision)
    span = 10 ** (9 - precision)
    if precision == 8:
        lower = abs(year) // span * span
        upper = lower + span - 1
    else:
        upper = ((max(abs(year), 1) - 1) // span + 1) * span
        lower = upper - span + 1
    if match[1].startswith("-"):
        lower, upper = -upper, -lower
    return Date(None, lower, upper, precision)


def parse_time_claim(claims: dict, pid: str) -> Date | None:
    ranked: dict[str, list[Date]] = {"preferred": [], "normal": []}
    for claim in claims.get(pid, []):
        rank = claim.get("rank", "normal")
        snak = claim.get("mainsnak", {})
        if rank in ranked and snak.get("snaktype") == "value":
            date = parse_time_value(snak.get("datavalue", {}).get("value"))
            if date:
                ranked[rank].append(date)
    dates = ranked["preferred"] or ranked["normal"]
    if not dates:
        return None
    if len({(date.min_year, date.max_year) for date in dates}) > 1:
        # Keep the whole range of competing best-rank statements.
        return Date(None, min(d.min_year for d in dates), max(d.max_year for d in dates),
                    min(d.precision for d in dates), rank_conflict=True)
    return max(dates, key=lambda date: date.precision)


def exact(date: Date | None) -> int | None:
    return date.exact_year if date else None


def gnd_values(values: list[str] | str | None) -> list[str]:
    return [values] if isinstance(values, str) else values or []


def gnd_date_bounds(values: list[str] | str | None) -> tuple[int, int] | None:
    years = set()
    for value in gnd_values(values):
        match = re.fullmatch(r"(-?\d{1,4})(?:-\d{2}(?:-\d{2})?)?", value.strip())
        if match:
            years.add(int(match[1]))
    return (min(years), max(years)) if years else None


def gnd_date(values: list[str] | str | None) -> tuple[int | None, bool]:
    bounds = gnd_date_bounds(values)
    if bounds is None:
        return None, False
    low, high = bounds
    return (low, False) if low == high else (None, True)


def cache_key(value: str) -> str:
    # common.cache_path sanitizes punctuation and truncates. Hash before either
    # operation and use a bounded ASCII prefix to stay within filesystem limits.
    prefix = re.sub(r"[^A-Za-z0-9_.-]", "_", value)[:80]
    return f"{prefix}-{hashlib.sha256(value.encode('utf-8')).hexdigest()[:16]}"


def read_cache(namespace: str, key: str) -> dict:
    # common.cache_get creates a namespace directory if absent.
    if not (common.CACHE_DIR / namespace).is_dir():
        return {}
    return common.cache_get(namespace, key) or {}


def lookup(namespace: str, value: str) -> dict:
    return read_cache(namespace, cache_key(value))


def write_cache(namespace: str, key: str, payload: dict) -> None:
    path = common.cache_path(namespace, key)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as out:
        temporary = Path(out.name)
        try:
            json.dump(payload, out, ensure_ascii=False, sort_keys=True)
            out.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def write_lookup(namespace: str, value: str, payload: dict) -> None:
    write_cache(namespace, cache_key(value), payload)


def load_people(tokens: Iterable[str]) -> dict[str, PersonPage]:
    return {
        token: parse_person_page(token, read_cache(imslp.CAT_PAGE_NAMESPACE, category_title(token)))
        for token in sorted(tokens)
    }


def qids(values: Iterable[str | None]) -> list[str]:
    return sorted({value for value in values if value and QID_RE.fullmatch(value)})


def composer_index(rows: Iterable[dict]) -> dict[str, list[dict]]:
    index = defaultdict(list)
    for row in rows:
        status = row.get("imslp_match_status")
        category = row.get("imslp_category")
        if category and (not status or status in imslp_identity.ACTIVE_STATUSES):
            index[normalized_category(category)].append(row)
    return index


def composer_dates(row: dict) -> tuple[int | None, int | None]:
    return exact_year(row.get("birth_year", "").strip()), exact_year(row.get("death_year", "").strip())


def date_comparison(
    first: tuple[int | None, int | None], second: tuple[int | None, int | None],
) -> str:
    differences = [abs(a - b) for a, b in zip(first, second) if a is not None and b is not None]
    if not differences:
        return "unknown"
    if max(differences) <= 1:
        return "agree"
    if min(differences) > 1 and max(differences) > 10:
        return "strong_conflict"
    return "conflict"


def choose_composer(token: str, person: PersonPage, index: dict[str, list[dict]]) -> dict:
    rows = index.get(normalized_category(category_title(token)), [])
    if len(rows) > 1:
        rows = [row for row in rows if date_comparison(person.dates, composer_dates(row)) == "agree"]
    return rows[0] if len(rows) == 1 else {}


@dataclass(frozen=True)
class Entity:
    claims: dict = field(default_factory=dict)
    names: frozenset[str] = frozenset()
    present: bool = False

    @cached_property
    def human(self) -> bool:
        return "Q5" in wikidata_enrich._claim_entity_ids(self.claims, "P31")

    @cached_property
    def dates(self) -> tuple[Date | None, Date | None]:
        return parse_time_claim(self.claims, "P569"), parse_time_claim(self.claims, "P570")

    @cached_property
    def exact_dates(self) -> tuple[int | None, int | None]:
        born, died = self.dates
        return exact(born), exact(died)


def entity_from_cache(qid: str) -> Entity:
    entry = read_cache(ENTITY_NAMESPACE, qid)
    variants = [label.get("value", "") for label in entry.get("labels", {}).values()]
    variants.extend(alias.get("value", "")
                    for aliases in entry.get("aliases", {}).values() for alias in aliases)
    return Entity(entry.get("claims", {}), frozenset(normalized_name(name) for name in variants if name),
                  bool(entry) and "missing" not in entry)


def wiki_qids(person: PersonPage) -> list[str]:
    return qids(lookup(WIKI_QID_NAMESPACE, f"{lang}:{title}").get("qid")
                for lang, title in person.wiki_links)


def sparql_keys(pid: str, token: str, person: PersonPage) -> list[str]:
    values = {"p839": (category_title(token), f"Category:{token}"),
              "p214": person.viaf_ids, "p227": person.gnd_ids}
    return sorted({f"{pid}:{value}" for value in values[pid]})


SPARQL_METHODS = {
    "p839": "wikidata_p839", "p214": "imslp_viaf_sparql", "p227": "imslp_gnd_sparql",
}


def sparql_qids(pid: str, token: str, person: PersonPage) -> list[str]:
    return qids(qid for key in sparql_keys(pid, token, person)
                for qid in lookup(SPARQL_NAMESPACE, key).get("qids", []))


@dataclass(frozen=True)
class Identity:
    qid: str = ""
    method: str = ""
    flags: tuple[str, ...] = ()


def unique_agreement(candidates: dict[str, Entity], person: PersonPage) -> str:
    matches = []
    for qid, entity in candidates.items():
        if date_comparison(person.dates, entity.exact_dates) != "agree":
            continue
        if all(year is None or date is None or (
            date.min_year <= year + 1 and date.max_year >= year - 1
            and (not date.rank_conflict or year - 1 <= date.min_year <= date.max_year <= year + 1)
        ) for year, date in zip(person.dates, entity.dates)):
            matches.append(qid)
    return matches[0] if len(matches) == 1 else ""


def anchored_identity(token: str, person: PersonPage, composer: dict) -> Identity:
    table_qids = qids([composer.get("wikidata_qid")])
    if table_qids:
        return Identity(table_qids[0], "composer_table")

    flags = []
    if len(person.qids) == 1:
        qid = person.qids[0]
        entity = entity_from_cache(qid)
        if not entity.claims.get("P31") or entity.human:
            return Identity(qid, "imslp_wikidata_link")
    elif person.qids:
        candidates = {qid: entity_from_cache(qid) for qid in person.qids}
        if all(entity.present for entity in candidates.values()):
            qid = unique_agreement({qid: e for qid, e in candidates.items() if e.human}, person)
            if qid:
                return Identity(qid, "imslp_wikidata_link")
        flags.append("multiple_imslp_qids")

    linked = {}
    for qid in wiki_qids(person):
        entity = entity_from_cache(qid)
        if entity.human:
            if date_comparison(person.dates, entity.exact_dates) == "strong_conflict":
                flags.append("wiki_link_date_conflict")
            else:
                linked[qid] = entity
    if linked:
        qid = next(iter(linked)) if len(linked) == 1 else unique_agreement(linked, person)
        if qid:
            return Identity(qid, "imslp_wikipedia_link", tuple(sorted(set(flags))))

    for pid, method in SPARQL_METHODS.items():
        candidates = {qid: entity_from_cache(qid) for qid in sparql_qids(pid, token, person)}
        if any(not entity.present for entity in candidates.values()):
            continue
        humans = {qid: entity for qid, entity in candidates.items() if entity.human}
        if len(humans) == 1:
            return Identity(next(iter(humans)), method, tuple(sorted(set(flags))))
        if pid != "p839":
            qid = unique_agreement(humans, person)
            if qid:
                return Identity(qid, method, tuple(sorted(set(flags))))
    return Identity(flags=tuple(sorted(set(flags))))


def search_identity(
    token: str, person: PersonPage, *, max_work_year: int | None = None,
) -> Identity:
    if person.dates == (None, None) and not full_name(token):
        return Identity()
    names = matching_names(token)
    candidates = {}
    for qid in qids(lookup(WD_SEARCH_NAMESPACE, display_name(token)).get("qids", [])):
        entity = entity_from_cache(qid)
        if not entity.present:
            return Identity()
        if entity.human and names & entity.names:
            candidates[qid] = entity
    if person.dates != (None, None):
        qid = unique_agreement(candidates, person)
        return Identity(qid, "wikidata_search_date_verified") if qid else Identity()
    literary = [qid for qid, entity in candidates.items()
                if LITERARY_OCCUPATIONS.intersection(wikidata_enrich._claim_entity_ids(entity.claims, "P106"))]
    if len(literary) == 1:
        qid = literary[0]
        born = candidates[qid].dates[0]
        if max_work_year is not None and born is not None and born.min_year > max_work_year - 12:
            return Identity()
        return Identity(qid, "name_unique_literary")
    return Identity()


def matching_names(token: str) -> frozenset[str]:
    surname, forenames = name_parts(token)
    return frozenset((normalized_name(display_name(token)), normalized_name(f"{surname}, {forenames}")))


def gnd_ids(claims: dict) -> list[str]:
    return [value for value in authorities.claim_strings(claims, "P227")
            if authorities.GND_ID_RE.fullmatch(value)]


def valid_gnd(value: str | None) -> bool:
    return bool(value and authorities.GND_ID_RE.fullmatch(value))


def gnd_record(identifier: str) -> dict:
    record = read_cache(authorities.RECORD_NAMESPACE, identifier) if identifier else {}
    if record.get("missing") or (record.get("type") and "DifferentiatedPerson" not in record["type"]):
        return {}
    return record


def verified_gnd(records: Iterable[dict], person: PersonPage) -> dict:
    matches = {}
    for record in records:
        identifier = record.get("gndIdentifier")
        if not valid_gnd(identifier) or "DifferentiatedPerson" not in (record.get("type") or []):
            continue
        born, birth_conflict = gnd_date(record.get("dateOfBirth"))
        died, death_conflict = gnd_date(record.get("dateOfDeath"))
        if not (birth_conflict or death_conflict) and date_comparison(person.dates, (born, died)) == "agree":
            matches[identifier] = record
    return next(iter(matches.values())) if len(matches) == 1 else {}


@dataclass
class Evidence:
    person: PersonPage
    match_tier: str = "unresolved"
    match_method: str = "unresolved"
    wikidata_qid: str = ""
    gnd_id: str = ""
    viaf_id: str = ""
    wd_born: Date | None = None
    wd_died: Date | None = None
    gnd: dict = field(default_factory=dict)
    gnd_born: int | None = None
    gnd_died: int | None = None
    table_born: int | None = None
    table_died: int | None = None
    flags: set[str] = field(default_factory=set)
    wikidata: Entity = field(default_factory=Entity)

    @cached_property
    def gnd_death_bounds(self) -> tuple[int, int] | None:
        if self.gnd_died is not None:
            return self.gnd_died, self.gnd_died
        return gnd_date_bounds(self.gnd.get("dateOfDeath"))

    @cached_property
    def authority_death_intervals(self) -> dict[str, tuple[int, int]]:
        intervals = {}
        if self.wd_died and self.wd_died.exact_year is None:
            intervals["wikidata"] = self.wd_died.min_year, self.wd_died.max_year
        if self.gnd_death_bounds and self.gnd_death_bounds[0] != self.gnd_death_bounds[1]:
            intervals["gnd"] = self.gnd_death_bounds
        return intervals


def resolve_token(
    token: str, person: PersonPage, composer: dict, *, max_work_year: int | None = None,
) -> Evidence:
    if person.non_person:
        return Evidence(person, "non_person", "non_person")

    identity = anchored_identity(token, person, composer)
    flags = set(identity.flags)
    search = Identity()
    if not identity.qid:
        search = search_identity(token, person, max_work_year=max_work_year)
        if search.method != "name_unique_literary":
            identity = search
    entity = entity_from_cache(identity.qid) if identity.qid else Entity()
    table_match = bool(composer)
    table_gnd = composer.get("gnd_id") if table_match else None
    ids = list(dict.fromkeys([*gnd_ids(entity.claims), *([table_gnd] if valid_gnd(table_gnd) else []),
                              *person.gnd_ids]))
    identifier = ids[0] if len(ids) == 1 else ""
    if len(ids) > 1:
        flags.add("multiple_gnd_ids")
        if identity.qid and gnd_ids(entity.claims):
            wd_ids = gnd_ids(entity.claims)
            # P227 belongs to the selected identity. Multiple P227s still
            # require a unique corroborating record.
            if len(wd_ids) == 1:
                identifier = wd_ids[0]
        if not identifier:
            identifier = verified_gnd((gnd_record(i) for i in ids), person).get("gndIdentifier", "")
    record = gnd_record(identifier)
    method = "composer_table" if table_match else identity.method
    can_verify_lobid = not identity.qid or (identity.method == "wikidata_search_date_verified" and not identifier)
    if can_verify_lobid and not record and person.dates != (None, None):
        matches = lookup(LOBID_SEARCH_NAMESPACE, display_name(token)).get("candidates", [])
        record = verified_gnd(matches, person)
        if record:
            identifier = record["gndIdentifier"]
            if not method:
                method = "lobid_search_date_verified"
    if not method and record:
        method = "imslp_gnd_link"
    if not method and person.dates == (None, None):
        identity = search
        if identity.qid:
            method = identity.method
            entity = entity_from_cache(identity.qid)
            wd_ids = gnd_ids(entity.claims)
            if len(wd_ids) > 1:
                flags.add("multiple_gnd_ids")
            if len(wd_ids) == 1:
                identifier = wd_ids[0]
                record = gnd_record(identifier)

    tier = "anchored"
    if method == "name_unique_literary":
        tier = method
    elif not method:
        tier = "anchored" if person.template_kind else "unresolved"
        method = "imslp_page_only" if person.template_kind else "unresolved"
    wd_born, wd_died = entity.dates
    gnd_born, birth_conflict = gnd_date(record.get("dateOfBirth", []))
    gnd_died, death_conflict = gnd_date(record.get("dateOfDeath", []))
    table_born, table_died = composer_dates(composer) if table_match else (None, None)
    if composer.get("date_precision") in {"decade", "century", "millennium"}:
        table_born, table_died = None, None
    viaf = authorities.wikidata_authority_ids({"claims": entity.claims})["viaf_id"]
    table_viaf = composer.get("viaf_id") if table_match else None
    if not viaf and table_viaf and authorities.VIAF_ID_RE.fullmatch(table_viaf):
        viaf = table_viaf
    if not viaf and len(person.viaf_ids) == 1:
        viaf = person.viaf_ids[0]

    for conflict, label in (
        (wd_born and wd_born.rank_conflict, "wikidata_birth_rank_conflict"),
        (wd_died and wd_died.rank_conflict, "wikidata_death_rank_conflict"),
        (birth_conflict, "gnd_birth_date_conflict"),
        (death_conflict, "gnd_death_date_conflict"),
    ):
        if conflict:
            flags.add(label)
    return Evidence(person, tier, method, identity.qid, identifier, viaf, wd_born, wd_died,
                    record, gnd_born, gnd_died, table_born, table_died, flags, entity)


def wikipedia_fetch(links: Iterable[tuple[str, str]], session: requests.Session) -> None:
    pending = defaultdict(list)
    for lang, title in sorted(set(links)):
        if LANG_RE.fullmatch(lang) and not lookup(WIKI_QID_NAMESPACE, f"{lang}:{title}"):
            pending[lang].append(title)
    for lang, titles in pending.items():
        url = f"https://{lang}.wikipedia.org/w/api.php"
        for start in range(0, len(titles), 40):
            batch = titles[start:start + 40]
            try:
                payload = common.request_json(session, url, params={
                    "action": "query", "titles": "|".join(batch), "prop": "pageprops",
                    "redirects": 1, "format": "json",
                }, max_retries=2)
                if not isinstance(payload, dict) or "error" in payload:
                    raise RuntimeError(f"Invalid pageprops response: {payload}")
                query = payload.get("query")
                if not isinstance(query, dict) or not isinstance(query.get("pages"), dict):
                    raise RuntimeError("Pageprops response has no page results")
            except (RuntimeError, requests.RequestException) as exc:
                log.warning("Wikipedia pageprops failed for %s (%d titles): %s", lang, len(batch), exc)
                continue
            transformations = {item["from"]: item["to"]
                               for kind in ("normalized", "converted", "redirects")
                               for item in query.get(kind, [])}
            by_title = {page.get("title"): page.get("pageprops", {}).get("wikibase_item")
                        for page in query["pages"].values()}
            for title in batch:
                resolved, seen = title, {title}
                while resolved in transformations and transformations[resolved] not in seen:
                    resolved = transformations[resolved]
                    seen.add(resolved)
                if resolved not in by_title:
                    continue
                qid = by_title.get(resolved)
                write_lookup(WIKI_QID_NAMESPACE, f"{lang}:{title}", {
                    "lang": lang, "title": title, "resolved": resolved,
                    "qid": qid if qid and QID_RE.fullmatch(qid) else None,
                })


class Sparql:
    def __init__(self, session: requests.Session):
        self.session = session
        self.last_request = float("-inf")

    def query(self, query: str) -> list[dict] | None:
        for attempt in range(4):
            wait = self.last_request + 0.5 - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self.last_request = time.monotonic()
            try:
                response = self.session.post(
                    SPARQL_URL, data={"query": query},
                    headers={"Accept": "application/sparql-results+json"}, timeout=60,
                )
                if response.status_code in {429, 503, 504} and attempt < 3:
                    retry_after = common._retry_after(response)
                    time.sleep(retry_after if retry_after is not None else 2 ** attempt)
                    continue
                response.raise_for_status()
                return response.json()["results"]["bindings"]
            except (requests.RequestException, ValueError, KeyError) as exc:
                log.warning("Wikidata SPARQL lookup failed: %s", exc)
                return None
        return None

    def fetch(self, pid: str, keys: Iterable[str]) -> None:
        pending = sorted({key for key in keys if not lookup(SPARQL_NAMESPACE, key)})
        for start in range(0, len(pending), 80):
            batch = pending[start:start + 80]
            values = {key.split(":", 1)[1]: key for key in batch}
            literals = " ".join(json.dumps(value, ensure_ascii=False) for value in values)
            query = (
                "SELECT DISTINCT ?id ?item WHERE { "
                f"VALUES ?id {{ {literals} }} ?item wdt:{pid.upper()} ?id . }}"
            )
            bindings = self.query(query)
            if bindings is None:
                continue
            found = defaultdict(list)
            for binding in bindings:
                value = binding["id"]["value"]
                found[value].append(binding["item"]["value"].rsplit("/", 1)[-1])
            for value, key in values.items():
                write_lookup(SPARQL_NAMESPACE, key, {"qids": qids(found[value])})


def fetch_searches(people: dict[str, PersonPage], session: requests.Session) -> dict[str, set[frozenset[str]]]:
    wd_names = defaultdict(set)
    for token, person in people.items():
        name = display_name(token)
        dated = person.dates != (None, None)
        if dated and not lookup(LOBID_SEARCH_NAMESPACE, name):
            try:
                payload = common.request_json(session, authorities.LOBID_SEARCH_URL, params={
                    "q": name, "filter": "type:DifferentiatedPerson", "size": "20", "format": "json",
                })
                if "error" in payload:
                    raise RuntimeError(str(payload["error"]))
                write_lookup(LOBID_SEARCH_NAMESPACE, name, {
                    "query": name,
                    "candidates": [authorities.trim_record(member) for member in payload.get("member") or []],
                })
            except RuntimeError as exc:
                log.warning("lobid name search failed for %r: %s", name, exc)
        if dated or full_name(token):
            hit = lookup(WD_SEARCH_NAMESPACE, name)
            if not hit:
                try:
                    payload = common.request_json(session, common.WIKIDATA_API, params={
                        "action": "wbsearchentities", "search": name, "language": "en",
                        "type": "item", "limit": 10, "format": "json",
                    }, sleep_s=0.25)
                    if "error" in payload:
                        raise RuntimeError(str(payload["error"]))
                    hit = {"query": name, "qids": qids(item.get("id") for item in payload.get("search", []))}
                    write_lookup(WD_SEARCH_NAMESPACE, name, hit)
                except RuntimeError as exc:
                    log.warning("Wikidata name search failed for %r: %s", name, exc)
            for qid in hit.get("qids", []):
                wd_names[qid].add(matching_names(token))
    return wd_names


def fetch_multilingual_names(candidates: dict[str, set[frozenset[str]]], session: requests.Session) -> None:
    # The shared entity fetch requests English only. Load the other labels
    # and aliases when the English data cannot settle an exact-name check.
    pending = {}
    for qid, names in sorted(candidates.items()):
        entry = read_cache(ENTITY_NAMESPACE, qid)
        if not entry or entry.get("librettist_all_names"):
            continue
        entity = entity_from_cache(qid)
        if entity.human and any(not (forms & entity.names) for forms in names):
            pending[qid] = entry
    ids = list(pending)
    for start in range(0, len(ids), 40):
        batch = ids[start:start + 40]
        try:
            response = common.request_json(session, common.WIKIDATA_API, params={
                "action": "wbgetentities", "ids": "|".join(batch), "props": "labels|aliases", "format": "json",
            })
            if "error" in response:
                raise RuntimeError(str(response["error"]))
        except RuntimeError as exc:
            log.warning("Wikidata multilingual name lookup failed: %s", exc)
            continue
        for qid, names in response.get("entities", {}).items():
            if qid in pending and "missing" not in names:
                # Read again to retain any claim update made by another fetch.
                entry = read_cache(ENTITY_NAMESPACE, qid)
                for key in ("labels", "aliases"):
                    entry[key] = {**entry.get(key, {}), **names.get(key, {})}
                entry["librettist_all_names"] = True
                write_cache(ENTITY_NAMESPACE, qid, entry)


def fetch_evidence(
    tokens: set[str], index: dict[str, list[dict]], session: requests.Session,
) -> dict[str, PersonPage]:
    categories = sorted({category_title(token) for token in tokens})
    missing = [cat for cat in categories if not read_cache(imslp.CAT_PAGE_NAMESPACE, cat)]
    log.info("IMSLP categories in fetch scope: %d (%d uncached)", len(categories), len(missing))
    if missing:
        imslp.fetch_category_pages(missing, session)
    people = load_people(tokens)
    individuals = {token: person for token, person in people.items() if not person.non_person}
    composers = {token: choose_composer(token, person, index) for token, person in individuals.items()}
    wikipedia_fetch((link for person in individuals.values() for link in person.wiki_links), session)

    checked_entities: set[str] = set()

    def fetch_entities(candidates: Iterable[str | None]) -> None:
        pending = set(qids(candidates)) - checked_entities
        if pending:
            wikidata_enrich.fetch_entities(sorted(pending), session)
            checked_entities.update(pending)

    fetch_entities(qid for token, person in individuals.items()
                   for qid in [composers[token].get("wikidata_qid"), *person.qids, *wiki_qids(person)])
    sparql = Sparql(session)
    for pid in SPARQL_METHODS:
        pending = {t: p for t, p in individuals.items() if not anchored_identity(t, p, composers[t]).qid}
        sparql.fetch(pid, (key for token, person in pending.items() for key in sparql_keys(pid, token, person)))
        fetch_entities(qid for token, person in pending.items() for qid in sparql_qids(pid, token, person))

    primary_gnd = {identifier for person in individuals.values() for identifier in person.gnd_ids}
    primary_gnd.update(identifier for row in composers.values()
                       if valid_gnd(identifier := row.get("gnd_id")))
    primary_gnd.update(identifier for qid in sorted(checked_entities)
                       for identifier in gnd_ids(entity_from_cache(qid).claims))
    if primary_gnd:
        authorities.fetch_records(primary_gnd, session, batch_size=50)

    unresolved = {t: p for t, p in individuals.items() if not anchored_identity(t, p, composers[t]).qid}
    log.info("Librettist credits without an anchored Wikidata ID: %d", len(unresolved))
    candidates = fetch_searches(unresolved, session)
    fetch_entities(candidates)
    fetch_multilingual_names(candidates, session)
    search_gnd = set()
    for token, person in unresolved.items():
        identity = search_identity(token, person)
        if identity.qid:
            search_gnd.update(gnd_ids(entity_from_cache(identity.qid).claims))
    if search_gnd - primary_gnd:
        authorities.fetch_records(search_gnd - primary_gnd, session, batch_size=50)
    return people


@dataclass
class Assessment:
    risk_status: str
    born_year: int | None = None
    died_year: int | None = None
    death_source: str = "none"
    reconciled_death_source: str = ""
    death_min_year: int | None = None
    death_max_year: int | None = None
    basis: str = ""
    unknown_reason: str = ""
    flags: set[str] = field(default_factory=set)


def first_year(*years: int | None) -> int | None:
    return next((year for year in years if year is not None), None)


def reconcile(evidence: Evidence, reference_year: int, *, external_only: bool = False) -> Assessment:
    cutoff = reference_year - 71
    if evidence.person.non_person:
        return Assessment(TRADITIONAL, basis="non_person")
    imslp_born, imslp_died = (None, None) if external_only else evidence.person.dates
    wd_died = exact(evidence.wd_died)
    gnd_died = evidence.gnd_died
    death_years = {"wikidata": wd_died, "gnd": gnd_died, "imslp": imslp_died}
    known = {source: year for source, year in death_years.items() if year is not None}
    intervals = dict(evidence.authority_death_intervals)
    if (
        "wikidata" in intervals
        and evidence.wd_died is not None
        and not evidence.wd_died.rank_conflict
        and known
    ):
        wd_low, wd_high = intervals["wikidata"]
        if all(wd_low <= year <= wd_high for year in known.values()) and (
            "gnd" in known or all(year > cutoff for year in known.values())
        ):
            intervals.pop("wikidata")
    bounds = {source: (year, year) for source, year in known.items()}
    bounds.update(intervals)
    born = first_year(exact(evidence.wd_born), evidence.gnd_born, imslp_born,
                      None if external_only else evidence.table_born)
    result = Assessment(UNKNOWN, born_year=born, flags=set(evidence.flags))

    if bounds:
        low = min(start for start, _ in bounds.values())
        high = max(end for _, end in bounds.values())
        boundary = low <= cutoff < high
        coarse_only = (not known and set(intervals) == {"wikidata"}
                       and not evidence.wd_died.rank_conflict)
        if known and max(known.values()) - min(known.values()) > 1:
            result.flags.add("source_death_conflict")
        if boundary and not coarse_only:
            result.flags.add("pd_boundary_conflict")
        wd_gnd = wd_died is not None and gnd_died is not None
        if wd_gnd and abs(wd_died - gnd_died) > 1:
            result.flags.add("authority_death_conflict")
        if imslp_died is not None and any(
            abs(imslp_died - year) > 1 for source, year in known.items() if source != "imslp"
        ):
            result.flags.add("imslp_vs_authority_conflict")

        sources = "+".join(source for source in death_years if source in bounds)
        result.death_source = {"imslp": "imslp_only"}.get(sources, sources)
        if sources == "wikidata" and intervals:
            result.death_source = "coarse_wikidata"
        if wd_gnd and abs(wd_died - gnd_died) <= 1 and (wd_died <= cutoff) == (gnd_died <= cutoff):
            source, (start, end) = "wikidata+gnd", (wd_died, wd_died)
        elif boundary:
            # Only a date or interval entirely after the cutoff confirms risk.
            protected = [(source, years) for source, years in bounds.items() if years[0] > cutoff]
            if not protected:
                result.death_min_year, result.death_max_year = low, high
                result.reconciled_death_source = "coarse_wikidata" if coarse_only else ""
                result.unknown_reason = ("imprecise_straddles_cutoff" if coarse_only
                                         else "authority_death_straddles_cutoff")
                return result
            source, (start, end) = max(protected, key=lambda entry: (entry[1][0], entry[1][0] == entry[1][1]))
        else:
            source = next(iter(known)) if known else max(intervals, key=intervals.get)
            start, end = bounds[source]
        if source == "wikidata" and start != end:
            source = "coarse_wikidata"
        result.reconciled_death_source = source
        result.death_min_year, result.death_max_year = start, end
        result.risk_status = PD if end <= cutoff else NOT_PD
        if start == end:
            result.died_year, result.basis = start, "exact_death_year"
        else:
            result.basis = "coarse_pd" if result.risk_status == PD else "coarse_not_pd"
        return result

    if external_only and evidence.person.dates[1] is not None:
        result.unknown_reason = "imslp_only"
        return result

    if not external_only and evidence.table_died is not None:
        year = evidence.table_died
        result.death_source = result.reconciled_death_source = "composer_table"
        result.died_year = result.death_min_year = result.death_max_year = year
        result.risk_status = PD if year <= cutoff else NOT_PD
        result.basis = "exact_death_year"
        return result

    historical_limit = cutoff - 115
    old_period = not external_only and evidence.person.time_period.casefold() in HISTORICAL_PERIODS
    known_births = (imslp_born, evidence.gnd_born, born,
                    evidence.wd_born.max_year if evidence.wd_born else None)
    if (born is not None and born <= historical_limit) or (
        old_period and all(year is None or year <= historical_limit for year in known_births)
    ):
        result.risk_status, result.basis = HISTORICAL, "historical_lifespan"
    elif born is not None and born > cutoff:
        result.risk_status, result.basis = LIVING, "born_after_cutoff"
    elif born is not None and born >= reference_year - 95 and (
        external_only or evidence.person.died_raw.strip() in {"", "-"}
    ):
        result.risk_status, result.basis = LIVING, "recent_birth"
    elif not external_only and evidence.person.died_raw:
        result.unknown_reason = "imslp_non_int_died"
    else:
        result.unknown_reason = "imslp_undated" if evidence.person.template_kind else "missing_imslp_unresolved"
    return result


@dataclass
class Work:
    row: dict[str, str]
    tokens: tuple[str, ...]
    flags: frozenset[str]

    @property
    def unwarned(self) -> bool:
        return not self.flags & WARNING_FLAGS


def governing_status(assessments: Iterable[Assessment]) -> str:
    statuses = {assessment.risk_status for assessment in assessments}
    return next((status for status in WORK_ORDER if status in statuses), WORK_PD)


def copyright_flag_bucket(flags: frozenset[str]) -> str:
    return next((label for label, group in FLAG_BUCKETS if flags & group),
                "wima_or_other" if flags else "none")


def not_pd_band(year: int, cutoff: int) -> str:
    if year == cutoff + 1:
        return "cutoff+1"
    if year <= rights_basis.CANADA_LAST_PD_DEATH:
        return "cutoff+2..1971"
    return "1972+"


def count_values(values: Iterable[str], keys: Iterable[str] = ()) -> dict[str, int]:
    counts = dict.fromkeys(keys, 0)
    counts.update(Counter(values))
    return counts


def summarize_works(works: list[Work], assessments: dict[str, Assessment], *, cutoff: int) -> dict:
    by_status = dict.fromkeys(WORK_ORDER, 0)
    summary = {
        "by_status": by_status,
        "unwarned_not_pd_confirmed": 0, "unwarned_not_pd_excl_rost": 0,
        "single_vs_multi_librettist": {},
        "by_not_pd_band": dict.fromkeys(("cutoff+1", "cutoff+2..1971", "1972+"), 0),
        "by_rights_basis": {}, "by_copyright_flag_bucket": {}, "by_file_host": {}, "by_open_licence": {},
    }
    for work in works:
        dates = [assessments[token] for token in work.tokens]
        status = governing_status(dates)
        by_status[status] += 1
        if status == NOT_PD:
            # The latest exact death or guaranteed minimum of a coarse date
            # determines the known risk band for a work with several credits.
            latest = max(date.death_min_year for date in dates if date.risk_status == NOT_PD)
            summary["by_not_pd_band"][not_pd_band(latest, cutoff)] += 1
            if work.unwarned:
                summary["unwarned_not_pd_confirmed"] += 1
                if ROST not in work.flags:
                    summary["unwarned_not_pd_excl_rost"] += 1
        groups = [
            ("single_vs_multi_librettist", "single" if len(work.tokens) == 1 else "multi"),
            ("by_rights_basis", rights_basis.rights_basis(work.row.get("imslp_copyright_flags", ""))),
            ("by_copyright_flag_bucket", copyright_flag_bucket(work.flags)),
            ("by_file_host", rights_basis.host_group(work.row.get("has_files", ""),
                                                     work.row.get("imslp_file_hosts", ""))),
        ]
        groups.extend(("by_open_licence", licence) for licence in set(
            common.pipe_split(work.row.get("imslp_open_licences")) or ["none"]
        ))
        for group, category in groups:
            summary[group].setdefault(category, dict.fromkeys(WORK_ORDER, 0))[status] += 1
    return summary


def load_blind_ids(directory: Path) -> tuple[set[str], set[str]]:
    composers, works = set(), set()
    for path in sorted(directory.glob("*.tsv")):
        for row in read_tsv(path):
            if row.get("composer_id"):
                composers.add(row["composer_id"])
            if row.get("work_id"):
                works.add(row["work_id"])
    return composers, works


def authority_summary(
    tokens: Iterable[str], evidence: dict[str, Evidence], assessments: dict[str, Assessment],
    work_counts: Counter, cutoff: int,
) -> dict:
    pairs = (("wikidata", "gnd"), ("wikidata", "imslp"), ("gnd", "imslp"))
    agreement = {f"{a}_vs_{b}": dict.fromkeys(
        ("both_exact", "agree_1yr", "conflict_gt1yr", "boundary_conflict"), 0,
    ) for a, b in pairs}
    summary = dict.fromkeys((
        "pd_now_tokens_with_wikidata", "pd_now_tokens_with_gnd", "pd_now_tokens_with_imslp_person",
        "pd_now_tokens_corroborated_2plus", "pd_now_tokens_with_wikidata_entity", "pd_now_tokens_with_gnd_record",
    ), 0)
    conflicts = []
    for token in tokens:
        item, assessment = evidence[token], assessments[token]
        dates = {"wikidata": exact(item.wd_died), "gnd": item.gnd_died, "imslp": item.person.dates[1]}
        summary["pd_now_tokens_with_wikidata"] += bool(item.wikidata_qid)
        summary["pd_now_tokens_with_gnd"] += bool(item.gnd_id)
        summary["pd_now_tokens_with_wikidata_entity"] += item.wikidata.present
        summary["pd_now_tokens_with_gnd_record"] += bool(item.gnd)
        summary["pd_now_tokens_with_imslp_person"] += bool(item.person.template_kind)
        corroborated = False
        for a, b in pairs:
            first, second = dates[a], dates[b]
            if first is None or second is None:
                continue
            counts = agreement[f"{a}_vs_{b}"]
            agrees = abs(first - second) <= 1
            counts["both_exact"] += 1
            counts["agree_1yr"] += agrees
            counts["conflict_gt1yr"] += not agrees
            counts["boundary_conflict"] += min(first, second) <= cutoff < max(first, second)
            corroborated |= agrees
        summary["pd_now_tokens_corroborated_2plus"] += corroborated
        if "pd_boundary_conflict" in assessment.flags:
            conflict = {
                "token": token, "pd_now_works": work_counts[token], "wd_died": dates["wikidata"],
                "gnd_died": dates["gnd"], "imslp_died": dates["imslp"],
                "reconciled_died": assessment.died_year, "match_method": item.match_method,
            }
            if item.authority_death_intervals:
                conflict["authority_death_intervals"] = {
                    source: list(bounds) for source, bounds in item.authority_death_intervals.items()
                }
            conflicts.append(conflict)
    return {**summary, "pairwise_agreement": agreement, "pd_boundary_conflicts": conflicts}


def analyse(
    dump_id: str, reference_year: int, composers: list[dict], works: list[Work],
    evidence: dict[str, Evidence], blind_ids: tuple[set[str], set[str]],
) -> tuple[dict, list[dict]]:
    cutoff = reference_year - 71
    composers_by_id = {row["composer_id"]: row for row in composers}
    pd_ids = {cid for cid, row in composers_by_id.items() if row["eu_pd_status"] == "pd"}
    next_ids = {cid for cid, row in composers_by_id.items() if row["death_year"] == str(cutoff + 1)}
    pd_works = [work for work in works if work.row["composer_id"] in pd_ids]
    next_works = [work for work in works if work.row["composer_id"] in next_ids]
    pd_counts = Counter(token for work in pd_works for token in work.tokens)
    all_counts = Counter(token for work in works for token in work.tokens)
    pd_tokens = sorted(pd_counts)

    full = {token: reconcile(item, reference_year) for token, item in evidence.items()}
    next_year = {token: reconcile(item, reference_year + 1) for token, item in evidence.items()}
    anchored = {token: reconcile(Evidence(evidence[token].person), reference_year)
                if evidence[token].match_tier == "name_unique_literary" else result
                for token, result in full.items()}
    external = {token: reconcile(item, reference_year, external_only=True) for token, item in evidence.items()}
    full_summary = summarize_works(pd_works, full, cutoff=cutoff)
    anchored_summary = summarize_works(pd_works, anchored, cutoff=cutoff)
    rollover = sum(
        governing_status(full[t] for t in work.tokens) == NOT_PD
        and governing_status(next_year[t] for t in work.tokens) in {WORK_PD, HISTORICAL}
        for work in pd_works
    )

    blind_composers, blind_works = blind_ids
    excluded = blind_composers | blind_works
    token_works = defaultdict(list)
    for work in pd_works:
        for token in work.tokens:
            token_works[token].append(work)

    top = []
    for token in sorted(pd_tokens, key=lambda t: (-pd_counts[t], t)):
        item, date = evidence[token], full[token]
        if date.risk_status != NOT_PD:
            continue
        affected = token_works[token]
        top.append({
            "token": token, "wikidata_qid": "" if item.wikidata_qid in excluded else item.wikidata_qid,
            "gnd_id": item.gnd_id, "born_year": date.born_year, "died_year": date.died_year,
            "death_source": date.death_source, "match_method": item.match_method, "pd_now_works": len(affected),
            "flagged_nonpd_eu": sum("nonpd_eu" in work.flags for work in affected),
            "flagged_nonpd_ca_text": sum("nonpd_ca_text" in work.flags for work in affected),
            "flagged_pd_eu_rost": sum(ROST in work.flags for work in affected),
            "unwarned_works": sum(work.unwarned for work in affected),
        })
        if len(top) == 25:
            break

    samples = []
    for work in sorted(pd_works, key=lambda w: (w.row["work_id"], w.row["composer_id"])):
        row = work.row
        if not work.unwarned or row["work_id"] in blind_works or row["composer_id"] in blind_composers:
            continue
        protected = [token for token in work.tokens if full[token].risk_status == NOT_PD]
        if protected:
            samples.append({
                "work_id": row["work_id"], "composer_id": row["composer_id"], "title": row.get("title", ""),
                "librettists": protected, "copyright_flag_bucket": copyright_flag_bucket(work.flags),
            })
        if len(samples) == 15:
            break

    report = {
        "dump_id": dump_id, "reference_year": reference_year, "cutoff_year": cutoff,
        "next_year": reference_year + 1, "next_cutoff_year": cutoff + 1,
        "counts": {
            "all_works_with_librettist": len(works), "all_unique_tokens": len(all_counts),
            "pd_now_works": len(pd_works),
            "pd_now_unique_raw_strings": len({work.row["imslp_librettists"] for work in pd_works}),
            "pd_now_unique_tokens": len(pd_counts), "pd_next_year_works": len(next_works),
            "pd_next_year_unique_tokens": len({token for work in next_works for token in work.tokens}),
        },
        "token_summary_pd_now": {
            "by_match_tier": count_values((evidence[t].match_tier for t in pd_tokens),
                                          ("anchored", "name_unique_literary", "non_person", "unresolved")),
            "by_match_method": count_values(evidence[t].match_method for t in pd_tokens),
            "by_risk_status": {
                "full": count_values((full[t].risk_status for t in pd_tokens), TOKEN_STATUSES),
                "anchored_only": count_values((anchored[t].risk_status for t in pd_tokens), TOKEN_STATUSES),
            },
            "by_death_source": count_values((full[t].death_source for t in pd_tokens), (
                "wikidata+gnd+imslp", "wikidata+gnd", "wikidata+imslp", "gnd+imslp", "wikidata",
                "gnd", "imslp_only", "coarse_wikidata", "none",
            )),
            "by_not_pd_band": count_values(
                (not_pd_band(full[t].death_min_year, cutoff) for t in pd_tokens if full[t].risk_status == NOT_PD),
                ("cutoff+1", "cutoff+2..1971", "1972+"),
            ),
            "unknown_reasons": count_values(full[t].unknown_reason for t in pd_tokens if full[t].unknown_reason),
        },
        "authority_verification": authority_summary(pd_tokens, evidence, full, pd_counts, cutoff),
        "work_summary_pd_now": {
            "full": full_summary,
            "anchored_only": {key: anchored_summary[key] for key in (
                "by_status", "unwarned_not_pd_confirmed", "unwarned_not_pd_excl_rost",
            )},
            "external_authority_only": {
                "by_status": count_values((governing_status(external[t] for t in work.tokens)
                                            for work in pd_works), WORK_ORDER),
            },
        },
        "pd_rollover_next_year": {
            "pd_now_works_clearing_next_year": rollover,
            "next_year_composer_cohort": {
                "composers": len(next_ids), "works": len(next_works),
                "by_status": count_values((governing_status(next_year[t] for t in work.tokens)
                                            for work in next_works), WORK_ORDER),
            },
        },
        "top_not_pd_librettists": top,
        "sample_nonblind_unwarned_works": samples,
    }
    rows = [token_row(token, evidence[token], full[token], pd_counts[token], all_counts[token])
            for token in sorted(all_counts, key=lambda t: (-pd_counts[t], t))]
    for row in rows:
        if row["wikidata_qid"] in excluded:
            row["wikidata_qid"] = ""
        row["imslp_wikidata_qids"] = common.pipe_join(
            qid for qid in common.pipe_split(row["imslp_wikidata_qids"]) if qid not in excluded
        )
    return report, rows


def token_row(token: str, item: Evidence, date: Assessment, pd_count: int, all_count: int) -> dict:
    person = item.person
    row = {
        "token": token, "pd_now_works": pd_count, "all_works": all_count,
        "match_tier": item.match_tier, "match_method": item.match_method,
        "risk_status": date.risk_status, "risk_basis": date.basis, "unknown_reason": date.unknown_reason,
        "born_year": date.born_year, "died_year": date.died_year,
        "death_min_year": date.death_min_year, "death_max_year": date.death_max_year,
        "death_source": date.death_source, "reconciled_death_source": date.reconciled_death_source,
        "wikidata_qid": item.wikidata_qid, "gnd_id": item.gnd_id, "viaf_id": item.viaf_id,
        "imslp_page_state": person.state, "imslp_resolved_title": person.resolved_title,
        "imslp_template_kind": person.template_kind, "imslp_time_period": person.time_period,
        "imslp_born_raw": person.born_raw, "imslp_died_raw": person.died_raw,
        "imslp_born_year": person.dates[0], "imslp_died_year": person.dates[1],
        "imslp_wikipedia_links": common.pipe_join(f"{lang}:{title}" for lang, title in person.wiki_links),
        "imslp_wikidata_qids": common.pipe_join(person.qids),
        "imslp_gnd_ids": common.pipe_join(person.gnd_ids), "imslp_viaf_ids": common.pipe_join(person.viaf_ids),
        "composer_table_born_year": item.table_born, "composer_table_died_year": item.table_died,
        "gnd_born_year": item.gnd_born, "gnd_died_year": item.gnd_died,
        "gnd_died_min_year": item.gnd_death_bounds[0] if item.gnd_death_bounds else None,
        "gnd_died_max_year": item.gnd_death_bounds[1] if item.gnd_death_bounds else None,
        "gnd_preferred_name": item.gnd.get("preferredName"), "gnd_types": common.pipe_join(item.gnd.get("type", [])),
        "gnd_born_raw": common.pipe_join(gnd_values(item.gnd.get("dateOfBirth"))),
        "gnd_died_raw": common.pipe_join(gnd_values(item.gnd.get("dateOfDeath"))),
        "gnd_professions": common.pipe_join(item.gnd.get("professions", [])),
        "gnd_profession_labels": common.pipe_join(item.gnd.get("profession_labels", [])),
        "wd_normalized_names": common.pipe_join(sorted(item.wikidata.names)),
        "wd_gnd_ids": common.pipe_join(gnd_ids(item.wikidata.claims)),
        "wd_p31": common.pipe_join(wikidata_enrich._claim_entity_ids(item.wikidata.claims, "P31")),
        "wd_p106": common.pipe_join(wikidata_enrich._claim_entity_ids(item.wikidata.claims, "P106")),
        "wd_viaf_ids": common.pipe_join(value for value in authorities.claim_strings(item.wikidata.claims, "P214")
                                       if authorities.VIAF_ID_RE.fullmatch(value)),
        "conflict_flags": common.pipe_join(sorted(date.flags)),
    }
    for kind, wd_date in (("born", item.wd_born), ("died", item.wd_died)):
        row[f"wd_{kind}_year"] = exact(wd_date)
        for key in ("min_year", "max_year", "precision"):
            row[f"wd_{kind}_{key}"] = getattr(wd_date, key, None)
    for flag in (
        "source_death_conflict", "pd_boundary_conflict", "authority_death_conflict",
        "imslp_vs_authority_conflict", "wiki_link_date_conflict",
    ):
        row[flag] = str(flag in date.flags).lower()
    return row


def markdown_table(headers: Iterable[str], rows: Iterable[Iterable[object]]) -> list[str]:
    def cell(value: object) -> str:
        return "" if value is None else html.escape(str(value)).replace("|", "&#124;").replace("\n", " ")

    headers = list(headers)
    return [
        "| " + " | ".join(map(cell, headers)) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
        *("| " + " | ".join(map(cell, row)) + " |" for row in rows),
        "",
    ]


def to_markdown(report: dict) -> str:
    lines = [
        f"# Libretti EU public domain risk audit ({report['dump_id']})",
        "",
        f"Reference year {report['reference_year']}. The last PD death year is {report['cutoff_year']}.",
        "The PD-now cohort follows the composer statuses in the dump.",
        "",
        "This life+70 screen uses the highest-risk IMSLP librettist credit on each work. "
        "Article 1(7) applies the joint term to words and music specifically created for the composition. "
        "[Directive 2011/77/EU](https://eur-lex.europa.eu/eli/dir/2011/77/oj/eng).",
        "",
        "## Coverage",
        "",
        *markdown_table(("Cohort measure", "Count"), sorted(report["counts"].items())),
        "## Works by governing status",
        "",
    ]
    works = report["work_summary_pd_now"]
    lines += markdown_table(
        ("Status", "Full", "Anchored only", "External authority only"),
        ((status, *(works[mode]["by_status"][status]
                    for mode in ("full", "anchored_only", "external_authority_only"))) for status in WORK_ORDER),
    )
    lines += [
        "Anchored only falls back to IMSLP evidence for literary name-only matches. External authority only uses "
        "Wikidata and GND life dates. The traditional category remains eligible in both views.",
        "",
        "## IMSLP rights evidence",
        "",
        "Unwarned works have none of the EU, Canadian text, permission or licence warning flags. "
        "The second count also excludes works with an EU Rule of the Shorter Term flag.",
        "",
        *markdown_table(("Mode", "Unwarned confirmed", "Unwarned excluding RoST"), (
            (mode, works[mode]["unwarned_not_pd_confirmed"], works[mode]["unwarned_not_pd_excl_rost"])
            for mode in ("full", "anchored_only")
        )),
        "Flag buckets use the first applicable group in this order: EU, Canadian text, licence or permission, "
        "EU Rule of the Shorter Term, US flags, WIMA or other, and no flags.",
        "",
    ]
    for key, label in (
        ("single_vs_multi_librettist", "Credit count"), ("by_rights_basis", "IMSLP rights basis"),
        ("by_copyright_flag_bucket", "Copyright flag bucket"), ("by_file_host", "File host"),
        ("by_open_licence", "Open licence label"),
    ):
        lines += markdown_table(
            (label, *WORK_ORDER),
            ((group, *(counts[status] for status in WORK_ORDER))
             for group, counts in sorted(works["full"][key].items())),
        )
    lines += [
        "Works with several open licence labels appear under each of those labels.",
        "",
        *markdown_table(("Protected work death band", "Works"), works["full"]["by_not_pd_band"].items()),
        "## Libretti and authority verification",
        "",
    ]
    tokens = report["token_summary_pd_now"]
    lines += markdown_table(("Token risk status", "Full", "Anchored only"), (
        (status, tokens["by_risk_status"]["full"][status], tokens["by_risk_status"]["anchored_only"][status])
        for status in TOKEN_STATUSES
    ))
    for key in ("by_match_tier", "by_match_method", "by_death_source", "by_not_pd_band", "unknown_reasons"):
        lines += markdown_table((key.replace("_", " ").capitalize(), "Tokens"), sorted(tokens[key].items()))

    verification = report["authority_verification"]
    lines += markdown_table(("Authority coverage", "Tokens"), (
        (key, value) for key, value in sorted(verification.items()) if key.startswith("pd_now_tokens")
    ))
    lines += markdown_table(
        ("Source pair", "Both exact", "Within a year", "More than a year apart", "Boundary conflict"),
        ((pair, counts["both_exact"], counts["agree_1yr"], counts["conflict_gt1yr"], counts["boundary_conflict"])
         for pair, counts in sorted(verification["pairwise_agreement"].items())),
    )
    if verification["pd_boundary_conflicts"]:
        keys = ("token", "pd_now_works", "wd_died", "gnd_died", "imslp_died", "reconciled_died", "match_method")
        lines += markdown_table((*keys, "Authority intervals"), (
            [*(row[k] for k in keys), ", ".join(
                f"{source} {low}–{high}" for source, (low, high) in row.get("authority_death_intervals", {}).items()
            )] for row in verification["pd_boundary_conflicts"]
        ))

    rollover = report["pd_rollover_next_year"]
    cohort = rollover["next_year_composer_cohort"]
    lines += [
        f"## {report['next_year']} rollover",
        "",
        f"{rollover['pd_now_works_clearing_next_year']:,} confirmed-risk works clear the librettist "
        f"risk screen. The incoming cohort has {cohort['composers']:,} composers and {cohort['works']:,} "
        "works with librettist credits.",
        "",
        *markdown_table(("Incoming works by status", "Count"), cohort["by_status"].items()),
        "## Most frequently credited protected librettists",
        "",
    ]
    keys = ("token", "wikidata_qid", "gnd_id", "born_year", "died_year", "death_source", "match_method",
            "pd_now_works", "flagged_nonpd_eu", "flagged_nonpd_ca_text", "flagged_pd_eu_rost", "unwarned_works")
    lines += markdown_table(keys, ([row[k] for k in keys] for row in report["top_not_pd_librettists"]))
    lines += [
        "## Sample unwarned works outside the blind Gold set",
        "",
        *markdown_table(("Work", "Librettist credits with confirmed risk", "Copyright flag bucket"), (
            (row["title"] or row["work_id"], ", ".join(row["librettists"]), row["copyright_flag_bucket"])
            for row in report["sample_nonblind_unwarned_works"]
        )),
    ]
    return "\n".join(lines)


def token_max_work_years(composers: Iterable[dict], works: Iterable[Work]) -> dict[str, int]:
    """Latest earliest-known work year per token for chronological vetting of unanchored matches."""
    composers_by_id = {row["composer_id"]: row for row in composers}
    max_years: dict[str, int] = {}
    for work in works:
        row = work.row
        comp = composers_by_id.get(row.get("composer_id", ""), {})
        years = [
            year for year in (
                exact_year((row.get("composition_year") or "").strip()),
                exact_year((row.get("imslp_first_published") or "").strip()),
                exact_year((comp.get("death_year") or "").strip()),
            )
            if year is not None
        ]
        if not years:
            continue
        work_year = min(years)
        for token in work.tokens:
            if token not in max_years or work_year > max_years[token]:
                max_years[token] = work_year
    return max_years


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dump", required=True, help="dataset dump ID, for example r021")
    parser.add_argument("--fetch", action="store_true", help="populate caches over the network")
    parser.add_argument("--scope", choices=("all", "pd"), default="all", help="which credits to fetch")
    parser.add_argument("--reference-year", type=int)
    parser.add_argument("--blind-gold-dir", type=Path, default=common.DATA_DIR / "gold" / "r020")
    parser.add_argument("--out", type=Path, help="Markdown path (defaults to stdout)")
    parser.add_argument("--json", type=Path, help="JSON path")
    parser.add_argument("--tsv", type=Path, help="per-librettist TSV path")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    meta_path = common.dump_meta_path(args.dump)
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    reference_year = args.reference_year if args.reference_year is not None else int(meta.get("pd_reference_year") or 2026)
    composers = read_tsv(common.dump_tsv_path("composers", args.dump))
    works = []
    for row in read_tsv(common.dump_tsv_path("works", args.dump)):
        tokens = tuple(dict.fromkeys(common.pipe_split(row.get("imslp_librettists"))))
        if tokens:
            works.append(Work(row, tokens, frozenset(common.pipe_split(row.get("imslp_copyright_flags")))))
    all_tokens = {token for work in works for token in work.tokens}
    index = composer_index(composers)
    people = {}
    if args.fetch:
        fetch_tokens = all_tokens
        if args.scope == "pd":
            pd_ids = {row["composer_id"] for row in composers if row["eu_pd_status"] == "pd"}
            fetch_tokens = {token for work in works if work.row["composer_id"] in pd_ids for token in work.tokens}
        with common.make_session() as session:
            people = fetch_evidence(fetch_tokens, index, session)
    people.update(load_people(all_tokens - people.keys()))
    max_work_years = token_max_work_years(composers, works)
    evidence = {
        token: resolve_token(
            token, person, choose_composer(token, person, index),
            max_work_year=max_work_years.get(token),
        )
        for token, person in people.items()
    }
    report, rows = analyse(args.dump, reference_year, composers, works, evidence,
                           load_blind_ids(args.blind_gold_dir))
    markdown = to_markdown(report)
    if args.out:
        args.out.write_text(markdown, encoding="utf-8")
    else:
        print(markdown)
    if args.json:
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.tsv:
        with args.tsv.open("w", encoding="utf-8", newline="") as stream:
            columns = list(rows[0] if rows else token_row("", Evidence(PersonPage()), Assessment(UNKNOWN), 0, 0))
            writer = csv.DictWriter(stream, fieldnames=columns, delimiter="\t", lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


if __name__ == "__main__":
    main()
