#!/usr/bin/env python3
"""Audit the dump's EU public-domain boundary using independent, cached evidence."""

from __future__ import annotations

import argparse
import csv
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from html import unescape
from itertools import combinations
import json
from pathlib import Path
import re
from statistics import NormalDist
import sys
import time
from typing import Any
import unicodedata
from urllib.parse import quote, unquote, urlsplit
import xml.etree.ElementTree as ET

import requests
from requests.structures import CaseInsensitiveDict

sys.path.insert(0, str(Path(__file__).resolve().parent))

import authorities
import common
from wikidata_enrich import _parse_time_value

Row = dict[str, str]
EXTERNAL = ("gnd", "lcnaf", "bnf", "idref", "musicbrainz", "imslp")
SOURCES = ("wikidata", *EXTERNAL)
OTHER_DEATH_QA = frozenset({
    "imslp_dates_conflict", "death_from_list", "death_rank_conflict",
    "implausible_lifespan", "death_imprecise",
})
NEW_GND = re.compile(r"1[0-4]?\d{7}[0-9X]\Z", re.ASCII)
GND_12_13 = re.compile(r"1[23]\d{7}[0-9X]\Z", re.ASCII)
ROLES = ("librettist", "translator", "editor", "arranger")
LINK_ROLES = {
    "linklib": "librettist", "linktr": "translator", "linktran": "translator",
    "linked": "editor", "linkarr": "arranger",
}
WORK_CAUSES = (
    "composer_death_error", "french_mort_pour_la_france",
    "protected_librettist_or_translator", "protected_editor_or_arranger",
    "posthumous_editio_princeps_25yr", "urtext_or_critical_edition_cat",
    "unresolved_contributor_or_edition", "stale_nonpd_eu_tag",
)
GND_CAUSES = (
    "gnd_error_confirmed", "dump_error_confirmed", "calendar_os_ns_split",
    "imprecise_century_conservative_bound", "historical_uncertainty_or_split",
)


def rows(path: Path) -> list[Row]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def counts(values: Iterable[Any]) -> dict:
    return dict(sorted(Counter(values).items()))


def read_cache(namespace: str, key: str) -> Any:
    # common.cache_get creates missing directories. Keep even empty offline
    # runs read-only, including when a new audit cache has never been seeded.
    if key and (common.CACHE_DIR / namespace).is_dir():
        return common.cache_get(namespace, key)
    return None


def usable(record: Any) -> bool:
    return (
        isinstance(record, dict) and bool(record)
        and not record.get("missing") and not record.get("error")
        and str(record.get("http_status", 200)).startswith("2")
    )


def identity_text(value: str, *, underscores_as_spaces: bool = True) -> str:
    text = unicodedata.normalize("NFC", unescape(unquote(value))).casefold()
    return " ".join((text.replace("_", " ") if underscores_as_spaces else text).split())


def bounded_terms(terms: Iterable[str], token_chars: str) -> re.Pattern | None:
    alternatives = "|".join(re.escape(term) for term in sorted(set(terms) - {""}))
    if not alternatives:
        return None
    return re.compile(rf"(?<![{token_chars}])(?:{alternatives})(?![{token_chars}])")


@dataclass
class BlindFilter:
    composers: set[str]
    works: set[str]
    composer_tokens: re.Pattern | None
    work_keys: frozenset[str]
    composer_names: re.Pattern | None
    redacted_blind_fields: int = 0

    @classmethod
    def load(cls, directory: Path, composers: dict[str, Row], works: list[Row]) -> BlindFilter:
        if not directory.is_dir():
            raise FileNotFoundError(f"Gold directory does not exist: {directory}")
        blind_composers, blind_works = set(), set()
        for path in sorted(directory.glob("*.tsv")):
            for row in rows(path):
                if row.get("composer_id"):
                    blind_composers.add(row["composer_id"])
                if row.get("work_id"):
                    blind_works.add(row["work_id"])
        blind_composers.update(w["composer_id"] for w in works if w["work_id"] in blind_works and w["composer_id"])
        names = {
            name for cid in blind_composers & composers.keys()
            for name in (
                identity_text(composers[cid].get("name_display", "")),
                identity_text(composers[cid].get("imslp_category", "")).removeprefix("category:").strip(),
            )
        }
        return cls(
            blind_composers,
            blind_works,
            bounded_terms((identity_text(cid, underscores_as_spaces=False) for cid in blind_composers), "a-z0-9_"),
            frozenset(identity_text(wid) for wid in blind_works),
            bounded_terms(names, "a-z"),
        )

    def publish_text(self, value: str) -> str:
        # Nonblind records can identify a blind composer in a contributor
        # credit, while independent work titles can share generic wording.
        normalized = identity_text(value)
        tokens = identity_text(value, underscores_as_spaces=False)
        if (normalized in self.work_keys
                or self.composer_tokens and self.composer_tokens.search(tokens)
                or self.composer_names and self.composer_names.search(normalized)):
            self.redacted_blind_fields += 1
            return ""
        return value

    def publish(self, value: Any) -> Any:
        if isinstance(value, dict):
            return {key: self.publish(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.publish(item) for item in value]
        return self.publish_text(value) if isinstance(value, str) else value

    def visible(self, items: Iterable[dict], *, limit: int | None = None) -> tuple[list[dict], int]:
        published, redacted = [], 0
        for item in items:
            if item.get("composer_id") in self.composers or item.get("work_id") in self.works:
                redacted += 1
            elif limit is None or len(published) < limit:
                published.append(self.publish(item))
        return published, redacted


# MediaWiki keeps parameter separators inside nested templates, template
# arguments, links, comments and literal blocks out of the parent template.
WIKI_TOKEN = re.compile(
    r"<!--.*?(?:-->|\Z)|<nowiki\b[^>]*?/>|<nowiki\b[^>]*>.*?(?:</nowiki\s*>|\Z)"
    r"|\{\{\{|\{\{|\}{2,}|\[\[|\]\]|[|=]",
    re.DOTALL | re.IGNORECASE,
)


@dataclass
class Template:
    name: str
    positional: list[str]
    fields: list[tuple[str, str]]
    start: int
    end: int


@dataclass
class WikiFrame:
    kind: str
    start: int
    part_start: int
    equals: int | None = None
    parts: list[tuple[str, str | None]] = field(default_factory=list)

    def finish_part(self, text: str, end: int) -> None:
        if self.equals is None:
            self.parts.append((text[self.part_start:end].strip(), None))
        else:
            self.parts.append((
                text[self.part_start:self.equals].strip(),
                text[self.equals + 1:end].strip(),
            ))


def templates(text: str) -> list[Template]:
    stack: list[WikiFrame] = []
    found: list[Template] = []
    for token in WIKI_TOKEN.finditer(text):
        value = token.group()
        start, end = token.span()
        if value in ("{{", "{{{", "[["):
            stack.append(WikiFrame(value, start, end))
        elif value.startswith("}}") or value == "]]":
            # A run of closing braces can close two nested frames of
            # different sizes, so consume only what the top frame requires.
            while stack and start < end:
                frame = stack[-1]
                closing = {"{{": "}}", "{{{": "}}}", "[[": "]]"}[frame.kind]
                if not text.startswith(closing, start, end):
                    break
                stack.pop()
                if frame.kind == "{{":
                    frame.finish_part(text, start)
                    found.append(Template(
                        frame.parts[0][0].casefold(),
                        [key for key, item in frame.parts[1:] if item is None],
                        [(key.casefold(), item) for key, item in frame.parts[1:] if item is not None],
                        frame.start, start + len(closing),
                    ))
                start += len(closing)
        elif stack and stack[-1].kind == "{{":
            frame = stack[-1]
            if value == "|":
                frame.finish_part(text, start)
                frame.part_start, frame.equals = end, None
            elif value == "=" and frame.parts and frame.equals is None:
                frame.equals = start
    return sorted(found, key=lambda template: template.start)


DATE = re.compile(r"([1-9]\d{3})(?:-(0?[1-9]|1[0-2])(?:-(0?[1-9]|[12]\d|3[01]))?)?")
YEAR_TOKEN = re.compile(r"(?<!\d)([1-9]\d{3})(?!\d)")
APPROXIMATE = re.compile(r"(?:[?~%]|[\d-]X|\bc(?:a|irca)?\.|\bnach\b|\bafter\b|\bbefore\b|\bvers\b)", re.I)


@dataclass(frozen=True)
class Date:
    year: int | None = None
    kind: str = "missing"
    date: str | None = None

    @property
    def exact(self) -> int | None:
        return self.year if self.kind == "exact" else None


def date_evidence(value: Any) -> Date:
    if not isinstance(value, (str, int)) or not str(value).strip():
        return Date()
    text = str(value).strip()
    match = DATE.fullmatch(text)
    if match:
        year, month, day = match.groups()
        normalized = year + (f"-{int(month):02}" if month else "") + (f"-{int(day):02}" if day else "")
        return Date(int(year), "exact", normalized)
    years = YEAR_TOKEN.findall(text)
    if APPROXIMATE.search(text) or len(years) > 1:
        year = int(years[0]) if len(years) == 1 else None
        return Date(year, "approx_or_post_quem")
    return Date(kind="unparsed")


def combined_dates(values: Iterable[Any]) -> Date:
    evidence = [date_evidence(value) for value in values]
    exact = [date for date in evidence if date.exact is not None]
    if len({date.year for date in exact}) > 1:
        return Date(kind="conflicting")
    if exact:
        return max(exact, key=lambda item: len(item.date or ""))
    return next((date for date in evidence if date.kind != "missing"), Date())


def items(value: Any) -> list:
    return value if isinstance(value, list) else [value] if value is not None else []


@dataclass(frozen=True)
class LifeDates:
    born: Date = Date()
    died: Date = Date()
    method: str = ""


def parse_gnd(record: dict) -> LifeDates:
    return LifeDates(
        combined_dates(items(record.get("dateOfBirth"))),
        combined_dates(items(record.get("dateOfDeath"))),
    )


def parse_lcnaf(record: dict) -> LifeDates:
    nodes = record.get("madsrdf")
    if isinstance(nodes, dict) and "@graph" in nodes:
        nodes = nodes["@graph"]

    def values(property_name: str) -> list[str]:
        return [
            item.get("@value") if isinstance(item, dict) else item
            for node in items(nodes) if isinstance(node, dict)
            for key, value in node.items() if re.split(r"[#/:]", key)[-1] == property_name
            for item in items(value)
        ]

    births, deaths = values("birthDate"), values("deathDate")
    if any(value for value in deaths):
        return LifeDates(combined_dates(births), combined_dates(deaths), "structured")
    label_year = r"(?:[0-9X]{4})(?:[?~%])?"
    ranges = re.compile(rf"\b({label_year})\s*[-–—]\s*({label_year})\s*\.?$", re.I)
    died = re.compile(rf"\b(?:d\.|died)\s*({label_year})\s*\.?$", re.I)
    for label in values("authoritativeLabel") + values("marcKey"):
        if not isinstance(label, str):
            continue
        label = label.split("$d")[-1].split("$")[0].strip()
        match = ranges.search(label)
        if match:
            return LifeDates(combined_dates(births) if births else date_evidence(match[1]),
                             date_evidence(match[2]), "label")
        match = died.search(label)
        if match:
            return LifeDates(combined_dates(births), date_evidence(match[1]), "label")
    return LifeDates(combined_dates(births))


def parse_bnf(record: dict) -> LifeDates:
    data = [item for item in items(record.get("data")) if isinstance(item, dict)]
    return LifeDates(
        combined_dates(entry.get("birthdate") for entry in data),
        combined_dates(entry.get("deathdate") for entry in data),
    )


def parse_idref(record: dict) -> LifeDates:
    xml = record.get("rdf_xml")
    if not isinstance(xml, str) or not xml.strip():
        return LifeDates()
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return LifeDates(died=Date(kind="unparsed"))

    def event_dates(event: str) -> Date:
        return combined_dates(
            node.text for node in root.findall(f".//{{*}}{event}/{{*}}date")
        )

    return LifeDates(event_dates("Birth"), event_dates("Death"))


def parse_musicbrainz(record: dict) -> LifeDates:
    lifespan = record.get("life-span") if usable(record) else None
    if not isinstance(lifespan, dict):
        return LifeDates()
    return LifeDates(date_evidence(lifespan.get("begin")), date_evidence(lifespan.get("end")))


def wikitext(record: Any) -> str | None:
    if isinstance(record, str):
        return record
    if usable(record):
        return next((record[key] for key in ("wikitext", "text") if isinstance(record.get(key), str)), None)
    return None


def parse_imslp(record: Any) -> LifeDates:
    dates = defaultdict(list)
    content = (wikitext(record) or "").strip()
    if content.startswith("|"):
        content = "{{person" + content + "}}"
    for template in templates(content):
        for key, value in template.fields:
            if key in ("born year", "died year"):
                dates[key].append(value)
    return LifeDates(combined_dates(dates["born year"]), combined_dates(dates["died year"]))


def mediawiki_page(payload: dict) -> dict:
    pages = payload.get("query", {}).get("pages", [])
    if isinstance(pages, dict):
        pages = pages.values()
    return next((page for page in pages if "missing" not in page and "invalid" not in page), {})


def revision_text(page: dict) -> str | None:
    revisions = page.get("revisions") or []
    if not revisions:
        return None
    revision = revisions[0]
    main = revision.get("slots", {}).get("main", {})
    return main.get("content", main.get("*", revision.get("*")))


class AuditCache:
    """Read pipeline snapshots and optionally fetch missing or failed audit entries."""

    def __init__(self, fetch: bool = False):
        self.session = common.make_session() if fetch else None
        self.next_request: dict[str, float] = {}

    def get(
        self, namespace: str, key: str, url: str, *,
        params: dict | None = None, decode: Callable | None = None,
        accept: str = "application/json",
    ) -> Any:
        namespace = f"legal_tail_{namespace}"
        cached = read_cache(namespace, key)
        if not key or self.session is None:
            return cached
        if cached is not None:
            if not isinstance(cached, dict):
                return cached
            status = str(cached.get("http_status"))
            permanent_miss = status in {"404", "410"} and cached.get("missing") is True
            transient = "error" in cached or status in {"429", "500", "502", "503", "504"}
            if permanent_miss or not transient:
                return cached

        host = urlsplit(url).hostname or ""
        interval = 0.2
        if host == "musicbrainz.org":
            interval = 1.15
        elif host == "imslp.org" or host.endswith(".imslp.org"):
            interval = 1.05
        wait = self.next_request.get(host, 0) - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self.next_request[host] = time.monotonic() + interval
        try:
            response = self.session.get(url, params=params, headers={"Accept": accept}, timeout=30)
        except requests.RequestException:
            payload = {"error": "request_failed"}
        else:
            status = response.status_code
            if 200 <= status < 300:
                try:
                    body = response.text if accept == "application/rdf+xml" else response.json()
                    payload = decode(body) if decode else body
                except (ValueError, TypeError, AttributeError, KeyError):
                    payload = {"error": "invalid_response"}
            else:
                payload = {"http_status": status}
                if status in (404, 410):
                    payload["missing"] = True
                if status in (429, 503):
                    retry = CaseInsensitiveDict(response.headers).get("Retry-After")
                    if retry and retry.isdecimal():
                        self.next_request[host] = max(
                            self.next_request[host], time.monotonic() + int(retry),
                        )
        common.cache_set(namespace, key, payload)
        return payload

    def live_wikidata(self, qid: str) -> dict:
        return self.get(
            "wikidata_live", qid, common.WIKIDATA_API,
            params={"action": "wbgetentities", "ids": qid, "format": "json"},
            decode=lambda body: body.get("entities", {}).get(qid, {"missing": True}),
        ) or {}

    def gnd(self, key: str) -> Any:
        return self.get("lobid_gnd", key, f"https://lobid.org/gnd/{quote(key, safe='')}.json")

    def gnd_search(self, composer: Row) -> Any:
        name = composer["name_display"]
        return self.get(
            "lobid_search", composer["composer_id"], authorities.LOBID_SEARCH_URL,
            params={"q": name, "filter": "type:DifferentiatedPerson", "format": "json", "size": 20},
            decode=lambda body: {"name": name, "candidates": body.get("member", [])},
        )

    def lcnaf(self, key: str) -> Any:
        return self.get(
            "lcnaf", key, f"https://id.loc.gov/authorities/names/{quote(key, safe='')}.madsrdf.json",
            decode=lambda body: {"lcnaf_id": key, "madsrdf": body},
        )

    def bnf(self, key: str) -> Any:
        return self.get(
            "bnf", key, f"https://data.bnf.fr/ark:/12148/cb{quote(key, safe='')}.json",
            decode=lambda body: {"bnf_id": key, "data": body},
        )

    def idref(self, key: str) -> Any:
        return self.get(
            "idref", key, f"https://www.idref.fr/{quote(key, safe='')}.rdf",
            decode=lambda body: {"idref_id": key, "rdf_xml": body}, accept="application/rdf+xml",
        )

    def musicbrainz(self, key: str) -> Any:
        return self.get(
            "musicbrainz", key, f"https://musicbrainz.org/ws/2/artist/{quote(key, safe='')}",
            params={"fmt": "json"},
        )

    def imslp_category(self, name: str) -> Any:
        if not name:
            return None
        bare = re.sub(r"^category:\s*", "", unescape(name).strip(), flags=re.I)
        canonical = "Category:" + bare.replace(" ", "_")
        keys = dict.fromkeys((canonical, "Category:" + bare.replace("_", " "),
                              name, bare.replace(" ", "_"), bare.replace("_", " ")))
        fallback = None
        for namespace in ("imslp_cat_page", "legal_tail_imslp_cat"):
            for key in keys:
                cached = read_cache(namespace, key)
                if wikitext(cached):
                    parsed = parse_imslp(cached)
                    if parsed.died.year is not None:
                        return cached
                    if fallback is None or parsed.born.year is not None:
                        fallback = cached
        if fallback is not None:
            return fallback
        return self.get(
            "imslp_cat", canonical, common.IMSLP_API,
            params={
                "action": "query", "titles": canonical, "prop": "revisions", "rvprop": "content",
                "rvslots": "main", "redirects": 1, "format": "json",
            },
            decode=lambda body: self.imslp_payload(body, canonical),
        )

    @staticmethod
    def imslp_payload(body: dict, title: str = "") -> dict:
        page = mediawiki_page(body)
        return {
            "title": title, "resolved_title": page.get("title"), "missing": not page,
            "wikitext": revision_text(page),
            "categories": [c["title"] for c in page.get("categories", [])],
        }

    def imslp_work(self, pageid: str) -> tuple[list[str] | None, str | None]:
        categories = category_list(read_cache("imslp_page_cats", pageid))
        content = wikitext(read_cache("imslp_page_wikitext", pageid))
        if categories is None or content is None:
            payload = self.get(
                "imslp_work", pageid, common.IMSLP_API,
                params={
                    "action": "query", "pageids": pageid, "prop": "categories|revisions",
                    "rvprop": "content", "rvslots": "main", "cllimit": "max", "format": "json",
                },
                decode=self.imslp_payload,
            )
            if categories is None:
                categories = category_list(payload)
            if content is None:
                content = wikitext(payload)
        return categories, content

    def wikipedia(self, composer: Row) -> Any:
        url = composer.get("wikipedia_url", "")
        host = urlsplit(url).hostname or ""
        verified_host = host == "wikipedia.org" or host.endswith(".wikipedia.org")
        title = common.wikipedia_title_from_url(url) if verified_host else None
        key = composer["composer_id"]
        if not title:
            return read_cache("legal_tail_wiki_extract", key)

        def decode(body: dict) -> dict:
            page = mediawiki_page(body)
            return {
                "title": page.get("title"), "missing": not page, "extract": page.get("extract"),
                "wikibase_item": page.get("pageprops", {}).get("wikibase_item"),
            }

        return self.get(
            "wiki_extract", key, f"https://{host}/w/api.php",
            params={
                "action": "query", "titles": title, "prop": "extracts|pageprops",
                "exintro": 1, "explaintext": 1, "redirects": 1, "format": "json",
            },
            decode=decode,
        )


def category_list(record: Any) -> list[str] | None:
    if usable(record):
        record = record.get("categories")
    return [item for item in record if isinstance(item, str)] if isinstance(record, list) else None


# A range in a lead paragraph is evidence only when its first year agrees
# with the known birth year. Strip lead asides like "[O.S. 29 December 1900]".
LIFE_RANGE = re.compile(
    r"(?P<birth>[1-9]\d{3})\b[^()\d–—;\n]{0,40}[–—−-]\s*"
    r"(?P<death>[^()–—;\n]{0,60}?[1-9]\d{3})(?!\d)"
)
MONTHS = r"january|february|march|april|may|june|july|august|september|october|november|december"


def wikipedia_death(record: Any, qid: str, birth_year: int | None) -> Date:
    if not usable(record):
        return Date()
    if qid and record.get("wikibase_item") and record["wikibase_item"] != qid:
        return Date(kind="identity_mismatch")
    extract = record.get("extract")
    if not isinstance(extract, str):
        return Date()
    lead = re.sub(r"\[[^\]]*\]", "", extract.split("\n", 1)[0][:650])
    if birth_year is not None:
        for match in LIFE_RANGE.finditer(lead):
            if int(match["birth"]) != birth_year:
                continue
            death = match["death"]
            year = int(death[-4:])
            if APPROXIMATE.search(death) or re.match(r"\s*[?~]", lead[match.end():]):
                return Date(year, "approx_or_post_quem")
            return date_evidence(year)
    explicit = re.search(
        rf"\b(?:died|d\.)\s+(?:on\s+|in\s+)?(?:\d{{1,2}}\s+(?:{MONTHS})\s+"
        rf"|(?:{MONTHS})\s+\d{{1,2}},?\s+)?([1-9]\d{{3}})\b",
        lead, re.I,
    )
    if explicit and not re.match(r"\s*[?~]", lead[explicit.end():]):
        return date_evidence(explicit[1])
    return Date()


def entity_claims(entity: Any) -> dict:
    return entity.get("claims", {}) if usable(entity) else {}


def wikidata_dates(entity: Any) -> list[dict]:
    summaries = []
    for claim in entity_claims(entity).get("P570", []):
        snak = claim.get("mainsnak", {})
        value = snak.get("datavalue", {}).get("value")
        parsed = _parse_time_value(value)
        qualifiers = {}
        for prop, qual_snaks in sorted(claim.get("qualifiers", {}).items()):
            if not re.fullmatch(r"P\d+", prop):
                continue
            values = []
            for qual in qual_snaks:
                qual_value = qual.get("datavalue", {}).get("value")
                if isinstance(qual_value, dict):
                    date = _parse_time_value(qual_value)
                    if date:
                        values.append({"date": date[0], "precision": qual_value.get("precision")})
                    elif re.fullmatch(r"Q\d+", str(qual_value.get("id", ""))):
                        values.append(qual_value["id"])
            qualifiers[prop] = values
        summaries.append({
            "rank": claim.get("rank", "normal"), "snaktype": snak.get("snaktype", "value"),
            "date": parsed[0] if parsed else None,
            "year": parsed[1] if parsed else None,
            "precision": int(value.get("precision", 9)) if parsed else None,
            "calendar": value.get("calendarmodel", "").rsplit("/", 1)[-1] if parsed else None,
            "qualifiers": qualifiers,
        })
    return summaries


def chosen_wikidata(claims: list[dict]) -> dict:
    # Follow the dump pipeline's first usable preferred/normal date. Keep
    # somevalue and deprecated claims alongside it for qualifier inspection.
    return next((
        claim for rank in ("preferred", "normal") for claim in claims
        if claim["rank"] == rank and claim["snaktype"] == "value" and claim["year"] is not None
    ), {})


def wikidata_exact(claims: list[dict]) -> int | None:
    chosen = chosen_wikidata(claims)
    if not chosen or chosen["precision"] < 9 or "P1319" in chosen["qualifiers"]:
        return None
    years = {
        claim["year"] for claim in claims if claim["rank"] == chosen["rank"]
        and claim["precision"] is not None and claim["precision"] >= 9
        and claim["snaktype"] == "value"
    }
    return chosen["year"] if len(years) == 1 else None


def mort_pour_la_france(entity: Any) -> bool:
    for claims in entity_claims(entity).values():
        for claim in claims:
            snak = claim.get("mainsnak", {})
            value = snak.get("datavalue", {}).get("value")
            if claim.get("rank") != "deprecated" and snak.get("snaktype") == "value":
                if value == "Q3324507" or isinstance(value, dict) and value.get("id") == "Q3324507":
                    return True
    return False


def person_key(name: str) -> str:
    name = re.sub(r"^category:\s*", "", unescape(name).replace("_", " "), flags=re.I)
    last, comma, first = name.partition(",")
    return identity_text(f"{first} {last}" if comma else name)


def gnd_gap_ids(composer: Row, entity: dict) -> list[str]:
    if composer.get("gnd_id"):
        return []
    return [
        key for key in authorities.claim_strings(entity_claims(entity), "P227")
        if GND_12_13.fullmatch(key)
    ]


def search_gnd(cache: AuditCache, composer: Row, birth: int | None) -> dict:
    record = cache.gnd_search(composer)
    if not usable(record):
        return {}
    name_key = person_key(composer["name_display"])
    matches = [
        candidate for candidate in record.get("candidates", [])
        if birth is not None and parse_gnd(candidate).born.exact == birth
        and person_key(candidate.get("preferredName") or "") == name_key
        and (authorities.GND_ID_RE.fullmatch(str(candidate.get("gndIdentifier"))) or
             NEW_GND.fullmatch(str(candidate.get("gndIdentifier"))))
    ]
    return matches[0] if len(matches) == 1 else {}


@dataclass
class ComposerAudit:
    dates: dict[str, LifeDates]
    records: set[str]
    cached_claims: list[dict]
    live_claims: list[dict]
    cached_entity_present: bool
    live_entity_present: bool
    wikipedia: Date
    mort_pour_la_france: bool
    verdict: str
    adjudicated_year: int | None
    cause: str | None
    change: str | None
    pd_status_flip: bool
    gnd_boundary_error: bool
    wikidata_changed: bool

    def external_years(self) -> dict[str, int]:
        return {source: date.died.exact for source, date in self.dates.items() if date.died.exact is not None}

    def pairwise_years(self) -> dict[str, int]:
        claims = self.cached_claims if self.cached_entity_present else self.live_claims
        wikidata = wikidata_exact(claims)
        years = self.external_years()
        if wikidata is not None:
            years["wikidata"] = wikidata
        return years


def calendar_split(dump: int | None, alternative: int | None, *snapshots: list[dict]) -> bool:
    if dump is None or alternative is None or abs(dump - alternative) != 1:
        return False
    old, new = sorted((dump, alternative))
    for snapshot in snapshots:
        months = {
            claim["date"][:7] for claim in snapshot if claim["date"]
            and claim["precision"] >= 10 and claim["rank"] != "deprecated"
        }
        if {f"{old:04d}-12", f"{new:04d}-01"} <= months:
            return True
    return False


def adjudicate(
    dump: int | None, status: str, cutoff: int, external: dict[str, int],
    cached: list[dict], live: list[dict], wikipedia: Date, gnd_conflict: bool,
) -> tuple[str, int | None, str | None, str | None, bool, bool]:
    votes = Counter(external.values())
    ranked = votes.most_common()
    winner, support = ranked[0] if ranked else (None, 0)
    majority = support * 2 > len(external)
    chosen = None
    cause = None
    gnd = external.get("gnd")

    if not ranked:
        verdict = "no_external_authority"
        if wikipedia.exact is not None and wikipedia.exact in (dump, wikidata_exact(cached), wikidata_exact(live)):
            chosen = wikipedia.exact
    elif len(votes) == 1:
        verdict = "unanimous"
        if support >= 2 or winner == dump:
            chosen = winner
    elif majority:
        verdict = "majority"
        if support >= 2:
            chosen = winner
    else:
        verdict = "split"

    if gnd_conflict:
        alternative_years = [year for year, count in ranked if year != dump and count >= 2]
        alternative = alternative_years[0] if len(alternative_years) == 1 else None
        wd_chosen = chosen_wikidata(cached) or chosen_wikidata(live)
        non_gnd_support = sum(year == dump for source, year in external.items() if source != "gnd")
        if gnd != dump and votes[gnd] >= 2 and non_gnd_support >= 2:
            cause, chosen = "historical_uncertainty_or_split", None
        elif calendar_split(dump, alternative, cached, live):
            cause, chosen = "calendar_os_ns_split", alternative
        elif wd_chosen and wd_chosen["precision"] < 9:
            cause, chosen = "imprecise_century_conservative_bound", None
        elif gnd is not None and gnd != dump and votes[gnd] == 1 and non_gnd_support >= 2:
            cause, chosen = "gnd_error_confirmed", dump
        elif alternative is not None and votes[dump] <= 1:
            cause, chosen = "dump_error_confirmed", alternative
        else:
            cause, chosen = "historical_uncertainty_or_split", None

    flip = chosen is not None and ((chosen <= cutoff) != (status == "pd"))
    gnd_boundary = (
        cause == "gnd_error_confirmed" and dump is not None and gnd is not None
        and ((gnd <= cutoff) != (dump <= cutoff))
    )
    change = None
    if flip:
        change = "pd_status_flip"
    elif chosen is not None and chosen != dump:
        change = "same_pd_status_year_shift"
    return verdict, chosen, cause, change, flip, gnd_boundary


def audit_composer(composer: Row, cached: dict, cache: AuditCache, cutoff: int) -> ComposerAudit:
    qid = composer.get("wikidata_qid", "")
    live = cache.live_wikidata(qid)
    cached_claims, live_claims = wikidata_dates(cached), wikidata_dates(live)
    dump_year = date_evidence(composer.get("death_year")).exact
    birth_year = date_evidence(composer.get("birth_year")).exact

    def ids(prop: str) -> list[str]:
        return list(dict.fromkeys(
            authorities.claim_strings(entity_claims(cached), prop) +
            authorities.claim_strings(entity_claims(live), prop)
        ))

    gnd_keys = list(dict.fromkeys([
        composer.get("gnd_id", ""),
        *(key for key in ids("P227") if authorities.GND_ID_RE.fullmatch(key) or NEW_GND.fullmatch(key)),
    ]))
    gnd_keys = [key for key in gnd_keys if key]
    if not gnd_keys:
        gnd_candidate = search_gnd(cache, composer, birth_year)
        if gnd_candidate:
            gnd_keys.append(gnd_candidate["gndIdentifier"])
    else:
        gnd_candidate = {}

    def fetch_gnd(key: str) -> Any:
        audit = cache.gnd(key)
        pipeline = read_cache("lobid_gnd", key)
        return next((record for record in (audit, pipeline, gnd_candidate) if usable(record)), None)

    dates: dict[str, LifeDates] = {}
    records: set[str] = set()
    for source, keys, getter, parser in (
        ("gnd", gnd_keys, fetch_gnd, parse_gnd),
        ("lcnaf", ids("P244"), cache.lcnaf, parse_lcnaf),
        ("bnf", ids("P268"), cache.bnf, parse_bnf),
        ("idref", ids("P269"), cache.idref, parse_idref),
        ("musicbrainz", ids("P434"), cache.musicbrainz, parse_musicbrainz),
        ("imslp", [composer.get("imslp_category", "")], cache.imslp_category, parse_imslp),
    ):
        for key in filter(None, keys):
            record = getter(key)
            if usable(record) or source == "imslp" and isinstance(record, str):
                records.add(source)
                parsed = parser(record)
                if source not in dates or dates[source].died.kind == "missing" or parsed.died.exact is not None:
                    dates[source] = parsed
                if parsed.died.exact is not None:
                    break
    wikipedia = wikipedia_death(cache.wikipedia(composer), qid, birth_year)
    exact = {source: date.died.exact for source, date in dates.items() if date.died.exact is not None}
    verdict, year, cause, change, flip, boundary = adjudicate(
        dump_year, composer.get("eu_pd_status", ""), cutoff, exact,
        cached_claims, live_claims, wikipedia,
        "gnd_death_conflict" in common.pipe_split(composer.get("qa_flags")),
    )
    return ComposerAudit(
        dates, records, cached_claims, live_claims, usable(cached), usable(live), wikipedia,
        mort_pour_la_france(cached) or mort_pour_la_france(live),
        verdict, year, cause, change, flip, boundary,
        usable(cached) and usable(live) and cached_claims != live_claims,
    )


@dataclass
class Contributor:
    name: str
    role: str
    category: str = ""
    life_dates: list[LifeDates] = field(default_factory=list)

    def date(self, kind: str) -> Date:
        dates = [getattr(lifespan, kind) for lifespan in self.life_dates]
        exact = combined_dates(date.date for date in dates if date.exact is not None)
        if exact.kind != "missing":
            return exact
        approximate = {date.year for date in dates if date.year is not None}
        if len(approximate) > 1:
            return Date(kind="conflicting")
        return next((date for date in dates if date.year is not None),
                    next((date for date in dates if date.kind != "missing"), Date()))


LIFE_DATE_RANGE = re.compile(r"\s*\(\s*([1-9]\d{3})\s*[-–—]\s*([1-9]\d{3}[?~]?)?\s*\)")
FIELD_PLACEHOLDER = re.compile(r"(?:none identified|revised version|composer|unknown|n\s*/\s*a)\s*[.?]?", re.I)
PLAIN_CREDIT_BREAK = re.compile(r"<br\s*/?\s*>|[\r\n;]+|\s+(?:and|&)\s+", re.I)
TRACK_PREFIX = re.compile(r"^[*#\s]*(?:(?:nos?\.?\s*)?\d[\d,\s–—-]*?(?:[:.]|[-–—]\s+))?\s*", re.I)


def contributors(categories: list[str], text: str, parsed: list[Template], cache: AuditCache) -> list[Contributor]:
    people: dict[tuple[str, str], Contributor] = {}
    for label in categories:
        name, sep, role = label.rpartition("/")
        role = role.strip().casefold()
        if sep and role in ROLES and person_key(name):
            person = Contributor(name, role, name)
            people[(role, person_key(name))] = person
    for template in parsed:
        role = LINK_ROLES.get(template.name)
        if not role or not template.positional:
            continue
        first, last, born, died = (template.positional + [""] * 4)[:4]
        if not (first or last):
            continue
        name = f"{last}, {first}" if last else first
        person = people.setdefault((role, person_key(name)), Contributor(name, role))
        person.life_dates.append(LifeDates(date_evidence(born), date_evidence(died), "inline"))
        trailing = LIFE_DATE_RANGE.match(text, template.end)
        if trailing:
            person.life_dates.append(
                LifeDates(date_evidence(trailing[1]), date_evidence(trailing[2]), "inline_range"),
            )
    for person in people.values():
        cached = cache.imslp_category(person.category or person.name)
        if wikitext(cached) is not None:
            parsed_dates = parse_imslp(cached)
            person.life_dates.append(LifeDates(parsed_dates.born, parsed_dates.died, "category"))
    return [people[key] for key in sorted(people)]


def plain_contributor_fields(parsed: list[Template]) -> list[tuple[str, str]]:
    plain = set()
    for template in parsed:
        for role, value in template.fields:
            if role not in ROLES:
                continue
            nested = templates(value)
            if nested and not value[:nested[0].start].strip():
                if nested[0].name.startswith("fe") or nested[0].name.startswith("link"):
                    continue
            for item in reversed(nested):
                if not any(other.start < item.start < other.end for other in nested):
                    value = value[:item.start] + value[item.end:]
            value = re.sub(r"<!--.*?-->", "", value, flags=re.DOTALL).strip()
            if value and not FIELD_PLACEHOLDER.fullmatch(value):
                plain.add((role, value))
    return sorted(plain)


def plain_life_dates(value: str) -> tuple[list[LifeDates], bool]:
    """Extract life ranges and retain separate, undated name credits."""
    dates = []
    unresolved = False
    for credit in PLAIN_CREDIT_BREAK.split(unescape(value)):
        ranges = list(LIFE_DATE_RANGE.finditer(credit))
        dates.extend(LifeDates(date_evidence(match[1]), date_evidence(match[2]), "plain_range") for match in ranges)
        remainder = credit[ranges[-1].end():] if ranges else credit
        remainder = TRACK_PREFIX.sub("", remainder.strip(" ,:()–—-")).strip()
        if (
            any(char.isalpha() for char in remainder)
            and not FIELD_PLACEHOLDER.fullmatch(remainder)
            and remainder.rstrip(".").casefold() != "traditional"
            and not re.fullmatch(r"nos?\.?\s*[\d,\s–—-]+", remainder, re.I)
        ):
            unresolved = True
    return dates, unresolved


def publication_year(work: Row, parsed: list[Template]) -> int | None:
    values = [work.get("imslp_first_published", "")] + [
        value for template in parsed for key, value in template.fields
        if key in ("year of first publication", "first publication", "first published")
    ]
    for value in values:
        match = YEAR_TOKEN.search(value)
        if match:
            return int(match[1])
    return None


def audit_work(work: Row, audit: ComposerAudit, cache: AuditCache, reference: int) -> dict:
    cutoff = reference - 71
    categories, content = cache.imslp_work(work.get("imslp_pageid", ""))
    parsed = templates(content or "")
    people = contributors(categories or [], content or "", parsed, cache)
    named = [
        {
            "name": person.name, "role": person.role,
            "born": asdict(person.date("born")), "died": asdict(person.date("died")),
            "sources": sorted({source.method for source in person.life_dates}),
        }
        for person in people
    ]
    protected = set()
    unresolved = []
    for person in people:
        born, died = person.date("born"), person.date("died")
        if died.exact is not None:
            if died.exact > cutoff:
                protected.add(person.role)
        elif born.year is not None and born.year >= reference - 101:
            protected.add(person.role)
        elif born.year is None or born.year > 1840:
            unresolved.append(person.role)
    plain = []
    for role, value in plain_contributor_fields(parsed):
        ranges, has_unresolved = plain_life_dates(value)
        for lifespan in ranges:
            if lifespan.died.exact is not None:
                if lifespan.died.exact > cutoff:
                    protected.add(role)
            elif lifespan.died.kind == "missing" and lifespan.born.year >= reference - 101:
                protected.add(role)
            else:
                has_unresolved = True
        if has_unresolved:
            unresolved.append(role)
        plain.append({
            "role": role, "text": value, "life_dates": [asdict(lifespan) for lifespan in ranges],
            "unresolved": has_unresolved,
        })
    published = publication_year(work, parsed)
    death = audit.adjudicated_year
    cat_keys = {identity_text(re.sub(r"^category:\s*", "", cat, flags=re.I)) for cat in categories or []}
    if death is not None and death > cutoff:
        cause = WORK_CAUSES[0]
    elif audit.mort_pour_la_france:
        cause = WORK_CAUSES[1]
    elif protected.intersection(ROLES[:2]):
        cause = WORK_CAUSES[2]
    elif protected.intersection(ROLES[2:]):
        cause = WORK_CAUSES[3]
    elif published is not None and death is not None and published >= reference - 25 and published > death:
        cause = WORK_CAUSES[4]
    elif "urtext" in cat_keys:
        cause = WORK_CAUSES[5]
    elif death is None or unresolved or categories is None or content is None:
        cause = WORK_CAUSES[6]
    else:
        cause = WORK_CAUSES[7]
    return {
        "work_id": work["work_id"], "composer_id": work["composer_id"], "title": work.get("title", ""),
        "cause": cause, "first_publication_year": published,
        "no_auto_tag": any(template.name == "noautotag" for template in parsed),
        "contributors": named,
        "unresolved_contributor_roles": sorted(set(unresolved)),
        "plain_contributor_fields": plain,
        "has_categories": categories is not None,
        "has_wikitext": content is not None,
    }


def wilson(errors: int, n: int) -> dict:
    if not n:
        return {"errors": errors, "n": n, "rate": None, "ci_low": None, "ci_high": None}
    rate = errors / n
    z = NormalDist().inv_cdf(0.975)
    scale = 1 + z * z / n
    midpoint = (rate + z * z / (2 * n)) / scale
    radius = z * (rate * (1 - rate) / n + z * z / (4 * n * n)) ** 0.5 / scale
    return {
        "errors": errors, "n": n, "rate": rate,
        "ci_low": midpoint - radius if errors else 0.0,
        "ci_high": midpoint + radius if errors < n else 1.0,
    }


def coverage(audits: Iterable[ComposerAudit]) -> dict:
    population = list(audits)
    exact = [audit.external_years() for audit in population]
    return {
        "n": len(population),
        "n_external_authorities": counts(len(years) for years in exact),
        "by_source": {source: sum(source in years for years in exact) for source in EXTERNAL},
        "records_by_source": {source: sum(source in audit.records for audit in population) for source in EXTERNAL},
    }


def agreement(audits: Iterable[ComposerAudit], cutoff: int) -> dict:
    all_years = [audit.pairwise_years() for audit in audits]
    result = {}
    for first, second in combinations(SOURCES, 2):
        pairs = [(years[first], years[second]) for years in all_years if first in years and second in years]
        result[f"{first}__{second}"] = {
            "both_exact": len(pairs),
            "agree_exact": sum(a == b for a, b in pairs),
            "agree_1yr": sum(abs(a - b) == 1 for a, b in pairs),
            "conflict_gt1yr": sum(abs(a - b) > 1 for a, b in pairs),
            "boundary_conflict": sum((a <= cutoff) != (b <= cutoff) for a, b in pairs),
        }
    return result


def composer_identity(composer: Row) -> dict:
    return {key: composer.get(key, "") for key in ("composer_id", "name_display", "imslp_category")}


def composer_details(composer: Row, audit: ComposerAudit) -> dict:
    cached = chosen_wikidata(audit.cached_claims)
    live = chosen_wikidata(audit.live_claims)
    return {
        **composer_identity(composer),
        "dump_death_year": date_evidence(composer.get("death_year")).exact,
        "dump_eu_pd_status": composer.get("eu_pd_status", ""),
        "qa_flags": common.pipe_split(composer.get("qa_flags")),
        "verdict": audit.verdict, "cause": audit.cause, "adjudicated_year": audit.adjudicated_year,
        "adjudication_change": audit.change, "pd_status_flip": audit.pd_status_flip,
        "gnd_boundary_error": audit.gnd_boundary_error,
        "external_authorities": {source: asdict(value) for source, value in audit.dates.items()},
        "n_external_authorities": len(audit.external_years()),
        "wikipedia": asdict(audit.wikipedia),
        "wikidata_cached": audit.cached_claims, "wikidata_live": audit.live_claims,
        "wikidata_cached_selected_claim_index": audit.cached_claims.index(cached) if cached else None,
        "wikidata_live_selected_claim_index": audit.live_claims.index(live) if live else None,
        "wikidata_cached_available": audit.cached_entity_present,
        "wikidata_live_available": audit.live_entity_present,
        "wikidata_death_claims_changed": audit.wikidata_changed,
        "mort_pour_la_france": audit.mort_pour_la_france,
    }


def systematic_scans(
    composers: dict[str, Row], pd_next: set[str], blind: BlindFilter,
) -> dict:
    gaps, unbounded = [], []
    bounded, somevalue, in_pd_next, in_pd_now = 0, 0, 0, 0
    for cid, composer in sorted(composers.items()):
        qid = composer.get("wikidata_qid", "")
        entity = read_cache("wikidata_entity", qid)
        rejected_ids = gnd_gap_ids(composer, entity)
        status = composer.get("eu_pd_status", "")
        if rejected_ids:
            gaps.append({**composer_identity(composer), "gnd_ids": rejected_ids, "eu_pd_status": status})
            in_pd_next += cid in pd_next
            in_pd_now += status == "pd"
        active = [claim for claim in wikidata_dates(entity) if claim["rank"] != "deprecated"]
        bounded += any({"P1319", "P1326"} <= claim["qualifiers"].keys() for claim in active)
        somevalue += any(claim["snaktype"] == "somevalue" and "P1326" in claim["qualifiers"] for claim in active)
        chosen_rank = (chosen_wikidata(active) or {}).get("rank")
        if chosen_rank is None:
            chosen_rank = "preferred" if any(c["rank"] == "preferred" for c in active) else "normal"
        qualifying = [
            claim for claim in active if claim["rank"] == chosen_rank
            and "P1319" in claim["qualifiers"] and "P1326" not in claim["qualifiers"]
        ]
        if qualifying:
            unbounded.append({
                **composer_identity(composer), "eu_pd_status": status, "claims": qualifying,
            })
    gap_rows, gap_redacted = blind.visible(gaps, limit=12)
    unbounded_rows, unbounded_redacted = blind.visible(unbounded)
    return {
        "gnd_regex_gap_12_13": {
            "total": len(gaps), "in_pd_2027": in_pd_next, "in_pd_now": in_pd_now,
            "sample_nonblind": gap_rows, "redacted_blind_rows": gap_redacted,
        },
        "wikidata_p1319_unbounded_death": {
            "total": len(unbounded), "eu_pd_status_counts": counts(row["eu_pd_status"] for row in unbounded),
            "bounded_p1319_p1326_any_claim": bounded, "somevalue_p1326": somevalue,
            "rows_nonblind": unbounded_rows, "redacted_blind_rows": unbounded_redacted,
        },
    }


def build_report(
    dump_id: str, reference: int, composers: dict[str, Row], works: list[Row],
    blind: BlindFilter, cache: AuditCache,
) -> dict:
    blind.redacted_blind_fields = 0
    cutoff = reference - 71
    pd_next = {cid for cid, row in composers.items() if row.get("eu_pd_year") == str(reference + 1)}
    flags = {cid: set(common.pipe_split(row.get("qa_flags"))) for cid, row in composers.items()}
    gnd = {cid for cid, tokens in flags.items() if "gnd_death_conflict" in tokens}
    other = {cid for cid, tokens in flags.items() if tokens & OTHER_DEATH_QA} - gnd
    flagged = sorted((work for work in works if (
        composers.get(work["composer_id"], {}).get("eu_pd_status") == "pd"
        and "nonpd_eu" in common.pipe_split(work.get("imslp_copyright_flags"))
    )), key=lambda row: row["work_id"])
    pd_now = {work["composer_id"] for work in flagged}
    core = pd_next | gnd
    primary = core | pd_now
    total = primary | other
    audits = {
        cid: audit_composer(composers[cid], read_cache("wikidata_entity", composers[cid].get("wikidata_qid", "")),
                            cache, cutoff)
        for cid in sorted(total)
    }
    details = {cid: composer_details(composers[cid], audit) for cid, audit in audits.items()}

    def visible(group: set[str]) -> tuple[list[dict], int]:
        return blind.visible(details[cid] for cid in sorted(group))

    def flips(group: set[str]) -> int:
        return sum(audits[cid].pd_status_flip for cid in group)

    def verdicts(group: set[str]) -> dict:
        return counts(audits[cid].verdict for cid in group)

    def changes(group: set[str]) -> dict:
        return counts(
            audits[cid].change or ("unresolved" if audits[cid].adjudicated_year is None else "no_change")
            for cid in group
        )

    next_rows, next_redacted = visible(pd_next)
    gnd_rows, gnd_redacted = visible(gnd)
    now_rows, now_redacted = visible(pd_now)
    other_rows, other_redacted = visible(other)
    work_details = [audit_work(work, audits[work["composer_id"]], cache, reference) for work in flagged]
    work_rows, work_redacted = blind.visible(work_details)
    stale = [row for row in work_details if row["cause"] == "stale_nonpd_eu_tag"]
    lag = []
    for row in stale:
        pd_year = date_evidence(composers[row["composer_id"]].get("eu_pd_year")).exact
        if pd_year is not None:
            lag.append(reference - pd_year)
    unlinked = [cid for cid in sorted(pd_next) if not audits[cid].external_years()]
    unlinked_rows, unlinked_redacted = blind.visible({
        **composer_identity(composers[cid]), "wikipedia": asdict(audits[cid].wikipedia),
        "verified_via_wikipedia": audits[cid].adjudicated_year is not None,
    } for cid in unlinked)
    outliers = []
    for cid in sorted(pd_next):
        audit = audits[cid]
        if audit.adjudicated_year is None:
            continue
        dissent = [(source, year) for source, year in audit.external_years().items() if year != audit.adjudicated_year]
        if len(dissent) == 1:
            source, year = dissent[0]
            outliers.append({
                **composer_identity(composers[cid]), "source": source, "year": year,
                "adjudicated_year": audit.adjudicated_year,
                "boundary_conflict": (year <= cutoff) != (audit.adjudicated_year <= cutoff),
            })
    outlier_rows, outlier_redacted = blind.visible(outliers)
    populations = {
        "pd_2027": pd_next, "gnd_death_conflict": gnd, "pd_now_nonpd_eu_composers": pd_now,
        "core_union_pd2027_gnd": core, "primary_union_3cohorts": primary, "all_4_cohorts": total,
    }
    by_cohort = {
        label: coverage(audits[cid] for cid in group)
        for label, group in {**populations, "other_death_qa_only": other}.items()
    }
    gnd_causes = Counter(audits[cid].cause for cid in gnd)
    work_causes = Counter(row["cause"] for row in work_details)
    scans = systematic_scans(composers, pd_next, blind)
    return {
        "dump_id": dump_id, "reference_year": reference, "cutoff_death_year": cutoff,
        "blind_filter": {
            "blind_composer_ids_count": len(blind.composers),
            "blind_work_ids_count": len(blind.works),
            "redacted_blind_fields": blind.redacted_blind_fields,
        },
        "cohort_counts": {
            "pd_2027": len(pd_next), "pd_2027_works": sum(w["composer_id"] in pd_next for w in works),
            "gnd_death_conflict": len(gnd), "pd_now_nonpd_eu_composers": len(pd_now),
            "pd_now_nonpd_eu_works": len(flagged), "other_death_qa_only": len(other),
            "all_death_qa_union": len(gnd | other), "core_union_pd2027_gnd": len(core),
            "primary_union_3cohorts": len(primary), "total_unique_composers": len(total),
        },
        "wilson_ci_pd_status_errors": {label: wilson(flips(group), len(group)) for label, group in populations.items()},
        "cohorts": {
            "pd_2027": {
                "n": len(pd_next), "verdict_counts": verdicts(pd_next),
                "external_authority_count_dist": by_cohort["pd_2027"]["n_external_authorities"],
                "adjudication_change_counts": changes(pd_next),
                "pd_status_flips": flips(pd_next), "single_source_outliers": len(outliers),
                "single_source_outliers_nonblind": outlier_rows,
                "unlinked_composers": len(unlinked),
                "unlinked_verified_via_wikipedia": sum(audits[cid].adjudicated_year is not None for cid in unlinked),
                "unlinked_composers_nonblind": unlinked_rows,
                "detail_redactions": {
                    "single_source_outliers_nonblind": {"redacted_blind_rows": outlier_redacted},
                    "unlinked_composers_nonblind": {"redacted_blind_rows": unlinked_redacted},
                },
                "rows_nonblind": next_rows, "redacted_blind_rows": next_redacted,
            },
            "gnd_death_conflict": {
                "n": len(gnd), "cause_counts": {cause: gnd_causes[cause] for cause in GND_CAUSES},
                "adjudication_change_counts": changes(gnd),
                "pd_status_flips": flips(gnd),
                "gnd_boundary_errors": sum(audits[cid].gnd_boundary_error for cid in gnd),
                "rows_nonblind": gnd_rows, "redacted_blind_rows": gnd_redacted,
            },
            "pd_now_nonpd_eu": {
                "n_composers": len(pd_now), "n_works": len(flagged),
                "composer_verdict_counts": verdicts(pd_now), "composer_pd_status_flips": flips(pd_now),
                "adjudication_change_counts": changes(pd_now),
                "work_cause_counts": {cause: work_causes[cause] for cause in WORK_CAUSES},
                "stale_lag_years_dist": counts(lag), "stale_lag_years_missing": len(stale) - len(lag),
                "no_auto_tag_works": sum(row["no_auto_tag"] for row in work_details),
                "no_auto_tag_stale_works": sum(row["no_auto_tag"] for row in stale),
                "composer_rows_nonblind": now_rows, "work_rows_nonblind": work_rows,
                "redacted_blind_composers": now_redacted, "redacted_blind_works": work_redacted,
                "detail_redactions": {
                    "composer_rows_nonblind": {"redacted_blind_rows": now_redacted},
                    "work_rows_nonblind": {"redacted_blind_rows": work_redacted},
                },
            },
            "other_death_qa_only": {
                "n": len(other), "verdict_counts": verdicts(other), "pd_status_flips": flips(other),
                "adjudication_change_counts": changes(other),
                "rows_nonblind": other_rows, "redacted_blind_rows": other_redacted,
            },
        },
        "authority_agreement": {
            "coverage_by_source": by_cohort["all_4_cohorts"]["by_source"],
            "coverage_by_cohort": by_cohort,
            "pairwise": agreement(audits.values(), cutoff),
            "wikidata_snapshots": {
                "cached_available": sum(audit.cached_entity_present for audit in audits.values()),
                "live_available": sum(audit.live_entity_present for audit in audits.values()),
                "both_available": sum(audit.cached_entity_present and audit.live_entity_present for audit in audits.values()),
                "death_claims_changed": sum(audit.wikidata_changed for audit in audits.values()),
            },
        },
        "systematic_scans": scans,
    }


def md_cell(value: Any) -> str:
    if value is None:
        return "—"
    text = str(value).replace("\n", " ").replace("\r", " ")
    return re.sub(r"([\\|`*_<>&\[\]])", r"\\\1", text)


def md_table(headers: Iterable[str], data: Iterable[Iterable[Any]]) -> list[str]:
    headers = list(headers)
    return [
        "| " + " | ".join(md_cell(value) for value in headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
        *("| " + " | ".join(md_cell(value) for value in row) + " |" for row in data),
        "",
    ]


def md_claims(claims: list[dict]) -> str:
    result = []
    for claim in claims:
        parts = [claim["rank"], claim["date"] or claim["snaktype"]]
        if claim["precision"] is not None:
            parts.append(f"p{claim['precision']}")
        if claim["calendar"]:
            parts.append(claim["calendar"])
        for key, values in claim["qualifiers"].items():
            dates = [value["date"] or "?" if isinstance(value, dict) else value for value in values]
            parts.append(f"{key}={','.join(dates)}" if dates else key)
        result.append(" ".join(parts))
    return "; ".join(result)


def md_composers(items: list[dict], redacted: int) -> list[str]:
    return [
        f"redacted_blind_rows = {redacted}", "",
        *md_table(
            ("Composer ID", "Composer", "Dump", "Adjudicated", "Verdict or cause", "Change", "GND boundary error",
             "External death evidence", "Cached Wikidata P570", "Live Wikidata P570", "Wikipedia death"),
            (
                (row["composer_id"], row["name_display"], row["dump_death_year"], row["adjudicated_year"],
                 row["cause"] or row["verdict"], row["adjudication_change"], "yes" if row["gnd_boundary_error"] else "",
                 "; ".join(f"{key} {value['died']['date'] or value['died']['year'] or value['died']['kind']}"
                           for key, value in row["external_authorities"].items()),
                 md_claims(row["wikidata_cached"]), md_claims(row["wikidata_live"]), row["wikipedia"]["year"])
                for row in items
            ),
        ),
    ]


def to_markdown(report: dict) -> str:
    reference = report["reference_year"]
    lines = [
        f"# Legal-tail authority audit ({md_cell(report['dump_id'])})", "",
        f"Reference year {reference}. The public-domain death-year cutoff is {report['cutoff_death_year']}.",
        f"Aggregates include the full cohorts. Named evidence excludes Gold rows and works by Gold composers "
        f"({report['blind_filter']['blind_composer_ids_count']} composer IDs and "
        f"{report['blind_filter']['blind_work_ids_count']} work IDs). "
        f"redacted_blind_fields = {report['blind_filter']['redacted_blind_fields']}", "",
        "## Cohort sizes", "",
        *md_table(("Cohort", "Rows"), report["cohort_counts"].items()),
        "## Detected public-domain status errors and Wilson 95% intervals", "",
        "Each denominator includes every composer in that cohort. Where evidence leaves a death year "
        "unresolved, that case contributes to the denominator without a confirmed error.", "",
        *md_table(("Cohort", "Errors", "n", "Rate", "95% low", "95% high"), (
            (label, stats["errors"], stats["n"], *(f"{stats[k]:.6%}" if stats[k] is not None else None
                                                   for k in ("rate", "ci_low", "ci_high")))
            for label, stats in report["wilson_ci_pd_status_errors"].items()
        )),
    ]
    cohort_titles = {
        "pd_2027": f"Incoming {reference + 1} rollover",
        "gnd_death_conflict": "GND death-year conflicts",
        "pd_now_nonpd_eu": "Public-domain composers with IMSLP EU warnings",
        "other_death_qa_only": "Other death-date QA",
    }
    for key, title in cohort_titles.items():
        cohort = report["cohorts"][key]
        lines.extend([f"## {title}", ""])
        for stats_key in ("verdict_counts", "composer_verdict_counts", "cause_counts", "work_cause_counts"):
            if stats_key in cohort:
                lines.extend(md_table(("Verdict or cause", "Count"), cohort[stats_key].items()))
        lines.extend(md_table(("Adjudication outcome", "Composers"), cohort["adjudication_change_counts"].items()))
        if key == "pd_2027":
            for label, list_key, headings, fields in (
                ("Single-authority outliers", "single_source_outliers_nonblind",
                 ("Composer ID", "Composer", "Authority", "Reported death", "Adjudicated death"),
                 ("composer_id", "name_display", "source", "year", "adjudicated_year")),
                ("Composers without an exact external date", "unlinked_composers_nonblind",
                 ("Composer ID", "Composer", "Verified via Wikipedia"),
                 ("composer_id", "name_display", "verified_via_wikipedia")),
            ):
                redacted = cohort["detail_redactions"][list_key]["redacted_blind_rows"]
                total_key = "single_source_outliers" if list_key.startswith("single") else "unlinked_composers"
                lines.extend([f"### {label}", "", f"{cohort[total_key]} total. redacted_blind_rows = {redacted}", ""])
                lines.extend(md_table(headings, (tuple(row[field] for field in fields) for row in cohort[list_key])))
            lines.extend([f"Wikipedia corroborated {cohort['unlinked_verified_via_wikipedia']} deaths in this cohort "
                          "where the audit found no exact external date.", ""])
        if key == "gnd_death_conflict":
            lines.extend([f"Confirmed GND errors crossing the PD boundary = {cohort['gnd_boundary_errors']}", ""])
            lines.extend(["Confirmed GND errors require an isolated GND year and at least two external authorities "
                          "supporting the dump year. Corroboration on both sides preserves the split.", ""])
        if key == "pd_now_nonpd_eu":
            lines.extend([
                f"Works with NoAutoTag = {cohort['no_auto_tag_works']}. "
                f"Stale works with NoAutoTag = {cohort['no_auto_tag_stale_works']}.", "",
                *md_table(("Stale tag lag in years", "Works"), cohort["stale_lag_years_dist"].items()),
            ])
        lines.extend(["### Composer evidence", ""])
        if key == "pd_now_nonpd_eu":
            lines.extend(md_composers(cohort["composer_rows_nonblind"], cohort["redacted_blind_composers"]))
            lines.extend(["### Work evidence", "", f"redacted_blind_rows = {cohort['redacted_blind_works']}", ""])
            lines.extend(md_table(
                ("Work ID", "Composer ID", "Title", "Cause", "First publication", "NoAutoTag", "Contributor evidence"),
                (
                    (row["work_id"], row["composer_id"], row["title"], row["cause"], row["first_publication_year"],
                     "yes" if row["no_auto_tag"] else "",
                     "; ".join([
                         *(f"{p['name']} ({p['role']}, {p['born']['year'] or '?'}–{p['died']['year'] or '?'})"
                           for p in row["contributors"]),
                         *(f"{p['role']}={p['text']}" for p in row["plain_contributor_fields"]),
                     ])) for row in cohort["work_rows_nonblind"]
                ),
            ))
        else:
            lines.extend(md_composers(cohort["rows_nonblind"], cohort["redacted_blind_rows"]))

    auth = report["authority_agreement"]
    lines.extend(["## Authority coverage and agreement", "",
                  "Coverage counts sources with an exact death year. Parenthesized counts include usable "
                  "records without an exact death year. Cached Wikidata claims supply the Wikidata comparison "
                  "when a cached entity exists. Live claims supply it for otherwise uncached entities.", "",
                  *md_table(("Cohort", "n", "Exact source count → composers", *EXTERNAL), (
                      (key, stats["n"], ", ".join(f"{k} → {v}" for k, v in stats["n_external_authorities"].items()),
                       *(f"{stats['by_source'][source]} ({stats['records_by_source'][source]})" for source in EXTERNAL))
                      for key, stats in auth["coverage_by_cohort"].items()
                  )),
                  *md_table(("Wikidata snapshots", "Composers"), auth["wikidata_snapshots"].items()),
                  *md_table(("Sources", "Both exact", "Same year", "One year apart", "Over one year apart", "Crosses cutoff"), (
                      (key.replace("__", " / "), *stats.values()) for key, stats in auth["pairwise"].items()
                  ))])
    scans = report["systematic_scans"]
    gap, bounds = scans["gnd_regex_gap_12_13"], scans["wikidata_p1319_unbounded_death"]
    lines.extend([
        "## Dump-wide scans", "", "### GND validation gap", "",
        f"{gap['total']} composers in the dump, {gap['in_pd_2027']} in the rollover cohort, "
        f"{gap['in_pd_now']} currently PD. redacted_blind_rows = {gap['redacted_blind_rows']}", "",
        *md_table(("Composer ID", "Composer", "Sample GND IDs"),
                  ((r["composer_id"], r["name_display"], ", ".join(r["gnd_ids"])) for r in gap["sample_nonblind"])),
        "### Wikidata unbounded earliest death dates", "",
        f"{bounds['total']} composers with an earliest date and no latest date at the selected rank. "
        f"redacted_blind_rows = {bounds['redacted_blind_rows']}", "",
        f"Composers with both qualifiers on an active claim = {bounds['bounded_p1319_p1326_any_claim']}. "
        f"Composers with an unknown exact date and a latest-date qualifier = {bounds['somevalue_p1326']}.", "",
        *md_table(("EU PD status", "Count"), bounds["eu_pd_status_counts"].items()),
        *md_table(("Composer ID", "Composer", "Status", "Wikidata P570"),
                  ((r["composer_id"], r["name_display"], r["eu_pd_status"], md_claims(r["claims"]))
                   for r in bounds["rows_nonblind"])),
    ])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dump", required=True, help="Dump revision such as r021")
    parser.add_argument("--reference-year", type=int)
    parser.add_argument("--blind-gold-dir", type=Path, default=common.DATA_DIR / "gold" / "r020")
    parser.add_argument("--fetch", action="store_true", help="Fill missing entries in the legal-tail audit caches")
    parser.add_argument("--out", type=Path, help="Write Markdown to this path instead of stdout")
    parser.add_argument("--json", type=Path, help="Write structured audit results to this path")
    args = parser.parse_args(argv)
    if not (common.is_revision_dump_id(args.dump) or common.is_calendar_dump_id(args.dump)):
        parser.error("--dump must be a dump revision or a dated dump ID")
    meta_path = common.dump_meta_path(args.dump)
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {}
    reference = args.reference_year if args.reference_year is not None else int(meta.get("pd_reference_year") or 2026)
    composers = {row["composer_id"]: row for row in rows(common.dump_tsv_path("composers", args.dump))}
    works = rows(common.dump_tsv_path("works", args.dump))
    blind = BlindFilter.load(args.blind_gold_dir, composers, works)
    report = build_report(args.dump, reference, composers, works, blind, AuditCache(args.fetch))
    markdown = to_markdown(report)
    if args.out:
        args.out.write_text(markdown, encoding="utf-8")
    else:
        sys.stdout.write(markdown)
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
