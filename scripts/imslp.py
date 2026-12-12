"""IMSLP matching and work-list extraction (schema v3)."""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from hashlib import sha256
from typing import Any, Optional
from urllib.parse import quote

import requests

from common import (
    IMSLP_API,
    cache_get,
    cache_set,
    imslp_category_to_url,
    pipe_join,
    request_json,
    strip_imslp_composer_suffix,
)

log = logging.getLogger("eu_pd.imslp")

CAT_EXISTS_NAMESPACE = "imslp_cat_exists"


def heuristic_category_title(display_name: str) -> str:
    parts = str(display_name).split()
    if len(parts) > 1:
        body = f"{parts[-1]},_{'_'.join(parts[:-1])}"
    else:
        body = parts[0]
    return f"Category:{body}"


def candidate_imslp_category(display_name: str, p839_category: Optional[str]) -> str:
    if not p839_category:
        return heuristic_category_title(display_name) if display_name.strip() else ""
    cat = p839_category if p839_category.startswith("Category:") else f"Category:{p839_category}"
    return cat.replace(" ", "_")


def check_categories_exist(
    categories: list[str],
    session: requests.Session,
    *,
    use_cache: bool = True,
    batch_size: int = 50,
    sleep_s: float = 0.0,
) -> dict[str, bool]:
    """Verify composer categories in title batches, preserving the original cache keys."""
    out = dict.fromkeys(categories, False)
    pending: dict[str, list[str]] = {}
    for category in out:
        if not category.strip():
            continue
        if "|" in category:
            if use_cache:
                # The cache filename sanitizer maps pipes and underscores alike.
                # Keep invalid titles from poisoning valid titles' existing keys.
                key = f".invalid-pipe-{sha256(category.encode()).hexdigest()}"
                if cache_get(CAT_EXISTS_NAMESPACE, key) is None:
                    cache_set(CAT_EXISTS_NAMESPACE, key, {"exists": False})
            continue
        if use_cache:
            cached = cache_get(CAT_EXISTS_NAMESPACE, category)
            if cached is not None:
                out[category] = bool(cached.get("exists"))
                continue
        title = category if category.startswith("Category:") else f"Category:{category}"
        pending.setdefault(title.replace("_", " "), []).append(category)

    titles = list(pending)
    for i in range(0, len(titles), batch_size):
        batch = titles[i : i + batch_size]
        data = request_json(
            session,
            IMSLP_API,
            params={"action": "query", "titles": "|".join(batch), "format": "json"},
            sleep_s=sleep_s,
        )
        if data.get("error"):
            raise RuntimeError(f"IMSLP API error for titles batch: {data['error']}")
        query = data.get("query") or {}
        normalized = {row["from"]: row["to"] for row in query.get("normalized") or []}
        pages = list((query.get("pages") or {}).values())
        by_title = {page["title"]: page for page in pages if "title" in page}
        if len(batch) == 1 and len(pages) == 1 and "title" not in pages[0]:
            by_title[normalized.get(batch[0], batch[0])] = pages[0]
        for title in batch:
            page = by_title.get(normalized.get(title, title), {})
            exists = (
                "missing" not in page and "invalid" not in page
                and int(page.get("pageid", -1)) > 0
            )
            for category in pending[title]:
                out[category] = exists
                if use_cache:
                    cache_set(CAT_EXISTS_NAMESPACE, category, {"exists": exists})
    return out


def category_exists(category: str, session: requests.Session, *, use_cache: bool = True) -> bool:
    return check_categories_exist([category], session, use_cache=use_cache)[category]


def match_imslp(
    *,
    display_name: str,
    p839_category: Optional[str],
    session: requests.Session,
    exists_map: Optional[dict[str, bool]] = None,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Resolve IMSLP composer category with provenance."""
    cat = candidate_imslp_category(display_name, p839_category)
    if exists_map is not None and cat in exists_map:
        exists = exists_map[cat]
    else:
        exists = category_exists(cat, session, use_cache=use_cache)
    if p839_category:
        # Trust Wikidata P839; still verify the page exists.
        if exists:
            return {
                "imslp_category": cat,
                "imslp_url": imslp_category_to_url(cat),
                "imslp_match_status": "matched",
                "imslp_match_method": "wikidata_p839",
            }
        return {
            "imslp_category": cat,
            "imslp_url": "",
            "imslp_match_status": "not_found",
            "imslp_match_method": "wikidata_p839",
        }

    if exists:
        return {
            "imslp_category": cat,
            "imslp_url": imslp_category_to_url(cat),
            "imslp_match_status": "unverified_heuristic",
            "imslp_match_method": "exact_name",
        }

    return {
        "imslp_category": "",
        "imslp_url": "",
        "imslp_match_status": "not_found",
        "imslp_match_method": "exact_name",
    }


def list_category_works(
    category: str,
    session: requests.Session,
    *,
    use_cache: bool = True,
    sleep_s: float = 0.0,
) -> list[dict[str, Any]]:
    """Return IMSLP work pages in a composer category (paginated)."""
    cat = category if category.startswith("Category:") else f"Category:{category}"
    cat_api = cat.replace("_", " ")
    if use_cache:
        cached = cache_get("imslp_works", cat)
        if cached is not None:
            return cached.get("works", [])

    works: list[dict[str, Any]] = []
    cont: Optional[str] = None
    while True:
        params: dict[str, Any] = {
            "action": "query",
            "list": "categorymembers",
            "cmtitle": cat_api,
            "cmlimit": 500,
            "cmtype": "page",
            "format": "json",
        }
        if cont:
            params["cmcontinue"] = cont
        data = request_json(session, IMSLP_API, params=params, timeout=60, sleep_s=sleep_s)
        for member in data.get("query", {}).get("categorymembers", []):
            title = member.get("title") or ""
            # Skip talk / non-main if any slip through
            if member.get("ns", 0) != 0:
                continue
            works.append(
                {
                    "pageid": member.get("pageid"),
                    "title": title,
                }
            )
        cont = (data.get("continue") or {}).get("cmcontinue")
        if not cont:
            # older MW
            cont = (
                (data.get("query-continue") or {})
                .get("categorymembers", {})
                .get("cmcontinue")
            )
        if not cont:
            break

    if use_cache:
        cache_set("imslp_works", cat, {"works": works})
    return works


# Raw, complete category lists keyed by page id. Replaces the old title-keyed
# `imslp_work_cats` cache, which was filled by a truncated query (cllimit
# applied to the whole batch, continuation ignored → ~60% falsely empty).
PAGE_CATS_NAMESPACE = "imslp_page_cats"


def _continuation(data: dict, prop: str, token: str) -> Optional[dict[str, str]]:
    """Continuation params for a prop list (MW 1.18 `query-continue` or modern `continue`)."""
    legacy = (data.get("query-continue") or {}).get(prop)
    if legacy:
        return legacy
    modern = data.get("continue")
    if modern and token in modern:
        return modern
    return None


def _fetch_page_lists(
    pageids: list[int],
    session: requests.Session,
    *,
    namespace: str,
    prop: str,
    prefix: str,
    use_cache: bool,
    batch_size: int,
    sleep_s: float,
) -> dict[int, dict[str, Any]]:
    """Page ids → {title, <prop>, missing, redirect, fetched_at} for one MediaWiki prop list.

    Follows continuation until every page in a batch is complete, and only then
    caches. API-level errors raise instead of becoming empty lists. List items
    are returned without `prefix` (e.g. `Category:`), unfiltered.
    """
    limit_param, token = {"categories": ("cllimit", "clcontinue"), "images": ("imlimit", "imcontinue")}[prop]
    out: dict[int, dict[str, Any]] = {}
    pending: list[int] = []
    for pid in dict.fromkeys(int(p) for p in pageids):
        if use_cache:
            cached = cache_get(namespace, str(pid))
            if cached is not None:
                out[pid] = cached
                continue
        pending.append(pid)

    for i in range(0, len(pending), batch_size):
        batch = pending[i : i + batch_size]
        params: dict[str, Any] = {
            "action": "query",
            "pageids": "|".join(str(p) for p in batch),
            "prop": f"{prop}|info",
            limit_param: "max",
            "format": "json",
        }
        pages: dict[int, dict[str, Any]] = {}
        while True:
            data = request_json(session, IMSLP_API, params=params, timeout=60, sleep_s=sleep_s)
            if data.get("error"):
                raise RuntimeError(f"IMSLP API error for pageids batch: {data['error']}")
            for key, page in (data.get("query", {}).get("pages") or {}).items():
                pid = int(page.get("pageid") or key)
                entry = pages.setdefault(
                    pid,
                    {
                        "title": page.get("title", ""),
                        prop: [],
                        "missing": False,
                        "redirect": False,
                    },
                )
                if "missing" in page or "invalid" in page:
                    entry["missing"] = True
                if "redirect" in page:
                    entry["redirect"] = True
                for item in page.get(prop, []):
                    title = item.get("title", "")
                    if title.startswith(prefix):
                        title = title[len(prefix) :]
                    if title not in entry[prop]:
                        entry[prop].append(title)
            cont = _continuation(data, prop, token)
            if not cont:
                break
            params.update(cont)

        now = datetime.now(timezone.utc).isoformat()
        for pid in batch:
            entry = pages.get(
                pid, {"title": "", prop: [], "missing": True, "redirect": False}
            )
            entry = {"pageid": pid, **entry, "fetched_at": now}
            out[pid] = entry
            if use_cache:
                cache_set(namespace, str(pid), entry)
    return out


def fetch_page_categories(
    pageids: list[int],
    session: requests.Session,
    *,
    use_cache: bool = True,
    batch_size: int = 50,
    sleep_s: float = 0.0,
) -> dict[int, dict[str, Any]]:
    """Map IMSLP page ids → {title, categories, missing, redirect, fetched_at}.

    Complete category lists (continuation followed), without the `Category:`
    prefix. `redirect` marks pages IMSLP has since merged into another page;
    those carry no categories of their own.
    """
    return _fetch_page_lists(
        pageids, session, namespace=PAGE_CATS_NAMESPACE, prop="categories", prefix="Category:",
        use_cache=use_cache, batch_size=batch_size, sleep_s=sleep_s,
    )


# Files linked from each work page (scores, audio, and placeholders for files
# hosted on IMSLP's other servers), keyed by page id. File names carry the
# hosting server (PMLP… Canada, PMLUS… US-only server, PMLASIA…), which is the
# evidence for has_files and file hosts.
PAGE_FILES_NAMESPACE = "imslp_page_files"


def fetch_page_files(
    pageids: list[int],
    session: requests.Session,
    *,
    use_cache: bool = True,
    batch_size: int = 50,
    sleep_s: float = 0.0,
) -> dict[int, dict[str, Any]]:
    """Map IMSLP page ids → {title, images, missing, redirect, fetched_at}.

    `images` holds every linked file title without the `File:` prefix, not only
    scores; classify by extension and name prefix downstream.
    """
    return _fetch_page_lists(
        pageids, session, namespace=PAGE_FILES_NAMESPACE, prop="images", prefix="File:",
        use_cache=use_cache, batch_size=batch_size, sleep_s=sleep_s,
    )


# Current wikitext of each work page, keyed by page id. The per-file licence
# (`|Copyright=` inside each {{#fte:imslpfile}} / {{#fte:imslpaudio}} block)
# lives only here; IMSLP has no per-licence categories.
PAGE_WIKITEXT_NAMESPACE = "imslp_page_wikitext"


def fetch_page_wikitext(
    pageids: list[int],
    session: requests.Session,
    *,
    use_cache: bool = True,
    batch_size: int = 50,
    sleep_s: float = 0.0,
) -> dict[int, dict[str, Any]]:
    """Map IMSLP page ids → {title, wikitext, revid, timestamp, missing, redirect, fetched_at}.

    A page that comes back from a batch without content (an oversized batch
    response) is re-requested alone, so an empty wikitext means an empty page.
    API-level errors raise instead of becoming empty observations.
    """
    out: dict[int, dict[str, Any]] = {}
    pending: list[int] = []
    for pid in dict.fromkeys(int(p) for p in pageids):
        if use_cache:
            cached = cache_get(PAGE_WIKITEXT_NAMESPACE, str(pid))
            if cached is not None:
                out[pid] = cached
                continue
        pending.append(pid)

    def query(batch: list[int]) -> dict[int, dict[str, Any]]:
        data = request_json(
            session,
            IMSLP_API,
            params={
                "action": "query",
                "pageids": "|".join(str(p) for p in batch),
                "prop": "revisions|info",
                "rvprop": "content|ids|timestamp",
                "format": "json",
            },
            timeout=120,
            sleep_s=sleep_s,
        )
        if data.get("error"):
            raise RuntimeError(f"IMSLP API error for pageids batch: {data['error']}")
        pages: dict[int, dict[str, Any]] = {}
        for key, page in (data.get("query", {}).get("pages") or {}).items():
            pid = int(page.get("pageid") or key)
            rev = (page.get("revisions") or [None])[0]
            pages[pid] = {
                "title": page.get("title", ""),
                "wikitext": (rev or {}).get("*", ""),
                "revid": (rev or {}).get("revid"),
                "timestamp": (rev or {}).get("timestamp", ""),
                "missing": "missing" in page or "invalid" in page,
                "redirect": "redirect" in page,
                "_no_revision": rev is None,
            }
        return pages

    for i in range(0, len(pending), batch_size):
        batch = pending[i : i + batch_size]
        pages = query(batch)
        retry = [p for p in batch if p not in pages or (pages[p]["_no_revision"] and not pages[p]["missing"])]
        if len(batch) > 1:
            for pid in retry:
                pages.update(query([pid]))
        now = datetime.now(timezone.utc).isoformat()
        for pid in batch:
            page = pages.get(pid)
            if page is None:
                page = {"title": "", "wikitext": "", "revid": None, "timestamp": "", "missing": True, "redirect": False}
            page.pop("_no_revision", None)
            entry = {"pageid": pid, **page, "fetched_at": now}
            out[pid] = entry
            if use_cache:
                cache_set(PAGE_WIKITEXT_NAMESPACE, str(pid), entry)
    return out


# Raw wikitext of composer category pages ({{#fte:person |Born Year=… }}),
# keyed by the category title as stored in composers.imslp_category.
CAT_PAGE_NAMESPACE = "imslp_cat_page"


def fetch_category_pages(
    categories: list[str],
    session: requests.Session,
    *,
    use_cache: bool = True,
    batch_size: int = 50,
    sleep_s: float = 0.0,
) -> dict[str, dict[str, Any]]:
    """Map composer category titles → {title, resolved_title, wikitext, missing, redirect, fetched_at}.

    Redirects are followed; `resolved_title` is the page the wikitext came from.
    API-level errors raise instead of becoming empty observations.
    """
    out: dict[str, dict[str, Any]] = {}
    pending: list[str] = []
    for cat in dict.fromkeys(categories):
        if not cat:
            continue
        if use_cache:
            cached = cache_get(CAT_PAGE_NAMESPACE, cat)
            if cached is not None:
                out[cat] = cached
                continue
        pending.append(cat)

    for i in range(0, len(pending), batch_size):
        batch = pending[i : i + batch_size]
        api_titles = {c: (c if c.startswith("Category:") else f"Category:{c}").replace("_", " ") for c in batch}
        data = request_json(
            session,
            IMSLP_API,
            params={
                "action": "query",
                "titles": "|".join(api_titles.values()),
                "prop": "revisions",
                "rvprop": "content",
                "redirects": 1,
                "format": "json",
            },
            timeout=60,
            sleep_s=sleep_s,
        )
        if data.get("error"):
            raise RuntimeError(f"IMSLP API error for category batch: {data['error']}")
        query = data.get("query", {})
        normalized = {n["from"]: n["to"] for n in query.get("normalized", [])}
        redirects = {r["from"]: r["to"] for r in query.get("redirects", [])}
        by_title = {p.get("title"): p for p in (query.get("pages") or {}).values()}
        now = datetime.now(timezone.utc).isoformat()
        for cat, api_title in api_titles.items():
            title = normalized.get(api_title, api_title)
            resolved = redirects.get(title, title)
            page = by_title.get(resolved, {})
            missing = not page or "missing" in page or "invalid" in page
            wikitext = "" if missing else ((page.get("revisions") or [{}])[0].get("*", ""))
            entry = {
                "title": cat,
                "resolved_title": resolved,
                "wikitext": wikitext,
                "missing": missing,
                "redirect": resolved != title,
                "fetched_at": now,
            }
            out[cat] = entry
            if use_cache:
                cache_set(CAT_PAGE_NAMESPACE, cat, entry)
    return out


def work_has_files(
    title: str,
    session: requests.Session,
    *,
    use_cache: bool = True,
    sleep_s: float = 0.0,
) -> Optional[bool]:
    """Best-effort: parse work page HTML for File: links / pdf mentions."""
    if use_cache:
        cached = cache_get("imslp_has_files", title)
        if cached is not None:
            return cached.get("has_files")

    try:
        data = request_json(
            session,
            IMSLP_API,
            params={
                "action": "parse",
                "page": title,
                "prop": "text",
                "format": "json",
            },
            timeout=60,
            sleep_s=sleep_s,
        )
        html = (data.get("parse") or {}).get("text", {}).get("*", "")
        has = bool(re.search(r"/wiki/File:", html, re.I)) or (
            ".pdf" in html.lower() and "file" in html.lower()
        )
    except Exception as exc:  # noqa: BLE001 — keep dump moving
        log.warning("has_files failed for %s: %s", title, exc)
        has = None

    if use_cache and has is not None:
        cache_set("imslp_has_files", title, {"has_files": has})
    return has


GENINFO_FIELDS = {
    "instrumentation_raw": "Instrumentation",
    "piece_style_raw": "Piece Style",
    "composition_year": "Year/Date of Composition",
    "catalogue_number": "Opus/Catalogue Number",
}
GENINFO_COLUMNS = tuple(GENINFO_FIELDS)
_GENINFO_FIELDS = {"Work Title", *GENINFO_FIELDS.values()}
_OPAQUE_WIKITEXT = re.compile(
    r"<(?:score|nowiki)\b[^>]*/>|<(score|nowiki)\b[^>]*>.*?</\1\s*>|<!--.*?-->", re.I | re.S,
)
_WORK_TEMPLATE = re.compile(r"\{\{\s*#fte:imslppage(?=\s|\||\}\})", re.I)
_TEMPLATE_DELIMITERS = re.compile(r"\{\{|\}\}|\[\[|\]\]|\|")
_INNER_TEMPLATE = re.compile(r"\{\{([^{}]*)\}\}")
_GENINFO_SYMBOLS = {"en": "–", "em": "—", "flat": "♭", "sharp": "♯", "natural": "♮"}


def _geninfo_template_text(match: re.Match[str]) -> str:
    name, *args = (part.strip() for part in match[1].split("|"))
    name = name.lower()
    if name in _GENINFO_SYMBOLS:
        return _GENINFO_SYMBOLS[name]
    if name == "version" and args and args[0]:
        return f"Version {args[0]}"
    if name in {"k", "key"} and args:
        return args[0]
    if name in {"linkcomps", "linkcomp"} and len(args) >= 3 and args[2]:
        return args[2]
    if name in {"linkname", "linkcomps", "linkcomp"}:
        return " ".join(args[:2])
    return ""


def _clean_geninfo(raw: str) -> str:
    while _INNER_TEMPLATE.search(raw):
        raw = _INNER_TEMPLATE.sub(_geninfo_template_text, raw)
    raw = re.sub(r"\[\[([^|\]]*\|)?([^\]]+)\]\]", r"\2", raw)
    raw = re.sub(r"<br\s*/?\s*>", " ", raw, flags=re.I)
    raw = re.sub(r"<[^>]+>", "", raw)
    return " ".join(raw.split())


def parse_imslppage_geninfo(wikitext: str) -> dict[str, str]:
    """Extract General Information fields from {{#fte:imslppage …}} wikitext."""
    if not wikitext:
        return {}
    # Incipits, literal text and comments may contain unmatched braces or pipes.
    masked = _OPAQUE_WIKITEXT.sub(" ", wikitext)
    start = _WORK_TEMPLATE.search(masked)
    if start is None:
        return {}

    fields: dict[str, str] = {}

    def record(segment: str) -> None:
        field, sep, value = segment.partition("=")
        field = field.strip()
        if sep and field in _GENINFO_FIELDS and field not in fields:
            # Duplicate blank parameters should not erase a populated field.
            if cleaned := _clean_geninfo(value):
                fields[field] = cleaned

    template_depth, link_depth = 0, 0
    param_start = start.end()
    for match in _TEMPLATE_DELIMITERS.finditer(masked, param_start):
        token = match[0]
        if template_depth == 0 and link_depth == 0 and token in {"|", "}}"}:
            record(masked[param_start:match.start()])
            if token == "}}":
                return fields
            param_start = match.end()
        elif token == "{{":
            template_depth += 1
        elif token == "}}" and template_depth:
            template_depth -= 1
        elif token == "[[":
            link_depth += 1
        elif token == "]]" and link_depth:
            link_depth -= 1
    if template_depth == 0 and link_depth == 0:
        record(masked[param_start:])
    return fields


def fetch_work_geninfo(
    title: str,
    session: requests.Session,
    *,
    use_cache: bool = True,
    sleep_s: float = 0.0,
) -> dict[str, Any]:
    """Fetch IMSLP work-page General Information (cached)."""
    if use_cache:
        cached = cache_get("imslp_geninfo", title)
        if cached is not None:
            return cached

    payload: dict[str, Any] = {
        "title": title,
        "ok": False,
        **dict.fromkeys(GENINFO_COLUMNS, ""),
        "error": "",
    }
    try:
        data = request_json(
            session,
            IMSLP_API,
            params={
                "action": "parse",
                "page": title,
                "prop": "wikitext",
                "format": "json",
            },
            timeout=60,
            sleep_s=sleep_s,
        )
        if data.get("error"):
            payload["error"] = str(data["error"].get("info") or data["error"])
        else:
            wikitext = (data.get("parse") or {}).get("wikitext", {}).get("*", "")
            fields = parse_imslppage_geninfo(wikitext)
            payload["ok"] = True
            payload.update({col: fields.get(field, "") for col, field in GENINFO_FIELDS.items()})
            payload["fields"] = fields
    except Exception as exc:  # noqa: BLE001
        payload["error"] = str(exc)
        log.warning("geninfo failed for %s: %s", title, exc)

    if use_cache:
        cache_set("imslp_geninfo", title, payload)
    return payload


# Keep force / form signal; drop publisher / score-hosting noise from IMSLP cats.
_FORM_ALLOW = {
    "Sonatas",
    "Symphonies",
    "Quartets",
    "Quintets",
    "Sextets",
    "Septets",
    "Octets",
    "Trios",
    "Duets",
    "Concertos",
    "Overtures",
    "Symphonic poems",
    "Suites",
    "Variations",
    "Preludes",
    "Fugues",
    "Etudes",
    "Studies",
    "Methods",
    "Exercises",
    "Songs",
    "Lieder",
    "Mélodies",
    "Chansons",
    "Arias",
    "Masses",
    "Requiems",
    "Motets",
    "Operas",
    "Operettas",
    "Musicals",
    "Ballets",
    "Film scores",
    "Incidental music",
    "Cantatas",
    "Oratorios",
    "Pieces",
    "Waltzes",
    "Marches",
    "Mazurkas",
    "Polonaises",
    "Dances",
    "Nocturnes",
    "Rondos",
}


def filter_imslp_genre_categories(categories: list[str], composer_category: str) -> list[str]:
    self_name = composer_category.replace("Category:", "").replace("_", " ")
    keep: list[str] = []
    for g in categories:
        if g == self_name or g.replace(" ", "_") == self_name.replace(" ", "_"):
            continue
        if g.endswith("/Editor") or g.endswith("/Arranger"):
            continue
        if g.startswith(
            (
                "Scores",
                "Works first",
                "Pages with",
                "Submission",
                "Pieces based",
                "Intermediate ",
                "Pages using",
                "Wikipedia links",
            )
        ):
            continue
        if g.startswith("For ") or g in _FORM_ALLOW:
            keep.append(g)
    return keep


def works_rows_for_composer(
    *,
    composer_id: str,
    category: str,
    session: requests.Session,
    fetch_categories: bool = True,
    fetch_has_files: bool = False,
    members: Optional[list[dict[str, Any]]] = None,
    cats_map: Optional[dict[int, dict[str, Any]]] = None,
    use_cache: bool = True,
) -> list[dict[str, Any]]:
    if members is None:
        members = list_category_works(category, session, use_cache=use_cache)
    if fetch_categories and cats_map is None:
        pageids = [int(m["pageid"]) for m in members if m.get("pageid") is not None]
        cats_map = fetch_page_categories(pageids, session, use_cache=use_cache) if pageids else {}
    if not fetch_categories or cats_map is None:
        cats_map = {}

    now = datetime.now(timezone.utc).isoformat()
    rows: list[dict[str, Any]] = []
    for member in members:
        title = member["title"]
        pageid = member.get("pageid")
        page = cats_map.get(int(pageid)) if pageid is not None else None
        genres = filter_imslp_genre_categories((page or {}).get("categories", []), category)
        has_files = ""
        if fetch_has_files:
            hf = work_has_files(title, session, use_cache=use_cache)
            has_files = "" if hf is None else ("true" if hf else "false")

        rows.append(
            {
                "work_id": title,
                "composer_id": composer_id,
                "imslp_pageid": pageid if pageid is not None else "",
                "imslp_work_url": f"https://imslp.org/wiki/{quote(title.replace(' ', '_'))}",
                "title": strip_imslp_composer_suffix(title),
                "imslp_genre_categories": pipe_join(genres),
                "has_files": has_files,
                "fetched_at": (page or {}).get("fetched_at") or now,
            }
        )
    return rows
