# Pipeline overview

How `eu-pd-composers` builds composer + works dumps. Heuristic PD only — not legal advice.

## End-to-end flow

Nodes under `scripts/legacy/` show how older labels were made. The pipeline no longer runs them; their labels survive through `carry_forward.py`.

```mermaid
flowchart TB
  subgraph sources [Sources]
    WIKI[Wikipedia list page<br/>20th-century classical composers]
    WD[Wikidata API]
    PV[Wikimedia Pageviews API]
    IMSLP[IMSLP MediaWiki API]
    LEDGER[Committed style_labels.jsonl]
  end

  subgraph scrape [scripts/build_dump.py — network]
    PARSE[Parse wikitable → raw rows]
    QID[Resolve enwiki title → QID]
    ENRICH[wbgetentities: dates, P27, P106,<br/>P135/P136, P800, P839]
    PAGEVIEWS[Monthly pageviews]
    MATCH{IMSLP match}
    P839[P839 category]
    HEUR[Heuristic Last, First]
    WORKS[categorymembers → work pages]
    CATS[Work categories by page id<br/>complete, follows continuation]
    FF1[force_family rules on scrape]
  end

  subgraph offline [Offline enrich — no scrape]
    ENR[scripts/legacy/enrich_dump.py<br/>IMSLP tags + title → force_family]
    GI[scripts/legacy/enrich_geninfo.py<br/>IMSLP General Information → imslp_geninfo]
    STY[legacy/remap_styles.py + prepare_llm_residual.py]
    REFRESH["scripts/refetch_work_categories.py<br/>+ remap_force.py --refresh-categories"]
    WDREMAP[scripts/remap_composers.py<br/>rank-aware dates, scope, qa_flags]
    OVR[scripts/apply_overrides.py<br/>data/overrides/composers.tsv]
    AUTH[scripts/remap_authorities.py<br/>GND / VIAF ids, GND death check]
    IDENT[scripts/remap_imslp_matches.py<br/>IMSLP life dates + Wikipedia link vs. match]
    STYLEREPLAY[scripts/apply_llm_styles.py<br/>grounded consensus, no model calls]
    LLM[scripts/legacy/llm_force_family.py / llm_residual.py<br/>Codex CLI — historical residual passes]
    ROLL[Composer rollups]
  end

  subgraph out [Immutable dumps data/]
    C[composers_rNNN.tsv]
    WK[works_rNNN.tsv]
    META[dump_meta_rNNN.json]
  end

  WIKI --> PARSE --> QID
  QID --> WD --> ENRICH
  PARSE --> PAGEVIEWS
  PV --> PAGEVIEWS
  ENRICH --> MATCH
  MATCH -->|has P839| P839 --> WORKS
  MATCH -->|else| HEUR --> WORKS
  IMSLP --> P839
  IMSLP --> HEUR
  IMSLP --> WORKS --> CATS --> FF1
  PARSE --> C
  ENRICH --> C
  PAGEVIEWS --> C
  MATCH --> C
  FF1 --> WK
  C --> ENR
  WK --> ENR
  ENR --> REFRESH --> WDREMAP --> OVR --> AUTH --> IDENT --> GI --> STY
  STY -.->|approved| LLM
  LLM --> ROLL --> C
  LLM --> WK
  GI --> ROLL
  LEDGER --> STYLEREPLAY
  ROLL --> STYLEREPLAY --> C
  C --> META
  WK --> META
```

## force_family decision order

```mermaid
flowchart LR
  A[Work row] --> B{Non-arr IMSLP categories<br/>usable?}
  B -->|yes| C[Map For … / Operas / Songs / …<br/>force_family_src = imslp_tags]
  B -->|no / arr-only / weak| GI{General Information<br/>Instrumentation?}
  GI -->|hit| GIsrc[force_family_src = imslp_geninfo]
  GI -->|miss| D{Title heuristics?}
  D -->|hit| E[force_family_src = title]
  D -->|miss| F[unclassified / other]
  F --> G[Earlier LLM fill kept<br/>force_family_src = llm*]
  C --> H[Composer rollups]
  GIsrc --> H
  E --> H
  G --> H
```

Arrangement `(arr)` category tokens never set force; opera/voice beat concerto; original orchestra beats piano reductions.

`For …` categories are parsed into parts (`For 2 violins, viola, cello` → 2 violins · viola · cello) and matched by whole words, never substrings. Conventions:

| Parts | force_family |
|---|---|
| any chorus | `choral` |
| voice(s) with any accompaniment; 1–2 unaccompanied voices | `solo_voice` |
| 3+ unaccompanied voices | `choral` |
| orchestra or `strings` (string orchestra) + soloist/instrument | `concerto` |
| orchestra / `strings` alone | `orchestral` |
| band / wind or brass ensemble | `wind_band` |
| one instrument, optionally + one keyboard (violin + piano) | `solo_instrument` |
| any guitar-family part (guitar, lute, theorbo, vihuela) | `guitar` |
| piano only (1 player / 4 hands or 2+ pianos) | `piano_solo` / `piano_ensemble` |
| organ / harpsichord, harmonium, … only | `organ` / `keyboard_other` |
| 2+ instrumentalists otherwise | `chamber` |

`For N players`, `Quartets`-style ensemble labels, and non-stage form categories (`Studies`, `Methods`, `Exercises`, `Symphonic poems`, `Requiems`, `Motets`, `Mélodies`, `Chansons`, `Arias`) only decide `force_family` when no explicit instrumentation or stage/media category exists, while still populating `genre_form` (`etude`, `overture_tone_poem`, `mass_requiem`, etc.). Stage and media categories (`Operas`, `Operettas`, `Musicals`, `Ballets`, `Film scores`, `Incidental music`) take precedence over ensemble and vocal tie-breaks. The same stage copies the `For N players` counts into `imslp_n_players` (originals only; IMSLP counts instrumental soloists, not voices).

Wikidata composer enrichment (`scripts/wikidata_enrich.py`) skips `deprecated` claims on composer statements (`P31`, `P27`, `P106`, `P135`, `P136`, `P800`, `P839`, ordering `preferred` before `normal`), while `P297` country-code lookup (`iso_code_from_entity`) falls back to `deprecated` codes when no active code exists so historical states (`CS`, `DK`, etc.) keep their ISO codes.

For `P570` death dates, the latest usable `P1326` (latest date) can extend the upper bound. A `P1319` (earliest date) on a best-rank claim without a usable upper bound leaves the death year unknown, sets `death_imprecise`, and blocks list and prior-dump fallbacks. A consistent coarse date, such as a century, supplies its own interval end. A lower bound beyond the upper bound also leaves the death year unknown. Wikidata `P227` GND validation is shared with the Gold Set importer and accepts the `1[0-4]?\d{7}[0-9X]` format alongside legacy formats.

Every `force_family` and `genre_form` value maps to Library of Congress vocabularies in [`data/vocab/lc_crosswalk.tsv`](../data/vocab/lc_crosswalk.tsv): LCMPT for medium-based families (piano, orchestra, chorus, electronics), LCGFT for genre and form (Chamber music, Concertos, Sonatas, …), each with a SKOS mapping relation. `scripts/lc_crosswalk.py check` validates coverage offline (also a release gate); `verify` resolves every label against id.loc.gov.

LLM history: the bulk title-only pass (r001, `force_family_src=llm`) ran gpt-6-luna at **low** reasoning; residual passes used gpt-6-luna xhigh (`llm_luna_xhigh`) and grok-4.7-high (`llm_grok`, run outside this repo). Since r009 these survive only where categories, GenInfo and title rules all fail (~1.3% of works).

## Match statuses (IMSLP)

| `imslp_match_status` | Meaning |
|---|---|
| `matched` | P839 category, or a name guess confirmed by IMSLP's life dates / Wikipedia link (`imslp_match_method` says which) |
| `unverified_heuristic` | `Last,_First` category exists; IMSLP's page has no comparable years |
| `rejected_heuristic` | Name guess whose IMSLP page is a different person (works removed) |
| `rejected_p839` | Wikidata P839 points at a different person's page (works removed) |
| `not_found` | No category resolved |
| `not_checked` | `--no-imslp` |

Identity rule (`scripts/imslp_identity.py`): compare dump birth/death years with IMSLP's `Born Year`/`Died Year`. All known pairs within ±1 → agree. A **strong** conflict (no pair agrees and a gap > 10 years) means a different person and rejects even a P839 link; a **weak** conflict keeps the match with `imslp_dates_conflict`, and promotes a name guess only if IMSLP's Wikipedia link agrees. One category belongs to at most one composer: a P839 holder wins, else the single agreeing claimant (`check_release.py` fails otherwise).

## One command: `scripts/pipeline.py`

- `pipeline.py refresh --base rPREV`: cold crawl (`build_dump.py`) plus every stage below in a staging dir; promotes **one** new revision whose meta lists the stages; re-exports the viewer; runs `check_release.py --against rPREV`. Used by the monthly workflow ([AUTOMATION.md](AUTOMATION.md)).
- `pipeline.py derive --from-dump rX --to rY`: the offline stages only (rules or overrides changed). By default it may add work-evidence, open-licence and composer `llm_style_*` columns; `--preserve-schema` fails on any column change. Every output stamps `dump_date` with its revision id when the column exists; `derive` on an already-derived dump reproduces its TSVs modulo `dump_date` when the local cache matches the one that built it: uncached pages and entities keep their prior cells, but a stale cache entry overwrites them.
- `refresh` first runs `refetch_override_entities.py` (preflight: override re-key targets into the cache), then `build_dump.py`.
- Stage order: `remap_force` → `carry_forward` (earlier LLM force / GenInfo decisions, joined on composer + IMSLP page id; never over a category-derived label) → `remap_composers` → `apply_overrides` → (`refetch_authorities`) `remap_authorities` → (`refetch_composer_pages`) `remap_imslp_matches` → (`refetch_work_files`) `remap_work_evidence` → (`refetch_work_wikitext`) `remap_open_licences` → `remap_geninfo` (offline `{{#fte:imslppage}}` General Information parse from cached work wikitext: `instrumentation_raw`, `piece_style_raw`, `composition_year`, `catalogue_number`, upgrading non-`imslp_tags` force labels without clobbering prior fills with `"other"`) → `apply_llm_styles`. The `refetch_*` steps run on `refresh` only.
- `apply_llm_styles` reads the committed ledger after composer re-keys, selects grounded `style-v2` rows from the three pinned labellers, writes the two-model consensus, every model's style and period votes, provenance, and retires legacy `llm*` composer tags. The meta records policy, ledger SHA-256 and counts. Carry-forward retains no LLM composer styles; replay is their only source. See [ledger policy](../data/llm_ledger/README.md).
- `diff_dumps.py rPREV rNEXT --out diff.md --summary-json summary.json` writes the review report (PD flips, identity changes, works added or removed, label transitions, schema changes).
- `check_release.py --against rPREV` fails if composers change by more than 3%, works drop by more than 5%, a column disappears, or coverage falls by more than five percentage points for `has_files`, authority IDs, `imslp_open_licences`, `imslp_style`, or `llm_style_tags` where comparable. These coverage checks catch missing file, licence, authority, and style enrichments.
- `check_release.py` validates the rights and file evidence vocabularies, open-licence tokens and scope, and catalogue licence links. Open scope and licences must be populated together, formats require a licence, and EU PD composers can have edition scope only. It also checks PD years and years remaining, and compares exported viewer IDs, counts, and the optional PD reference year with the dump. It warns on new IMSLP file servers and when more than 20% of at least 10 works in the cohort entering EU PD that year still carry `nonpd_eu`.
- `EU_PD_DATA_DIR` / `EU_PD_CACHE_DIR` move the data and cache dirs (staging uses them).

The builder folds duplicate composers before checking IMSLP categories in batches of 50. It then lists works by composer category and groups their unique page IDs across the whole dump for work-category requests. At r021 scale, the two stages use 68 instead of 3,369 category-existence requests and 581 instead of 1,346 initial work-category batches for 29,033 unique pages. That is 4,066 fewer base requests on a cold cache, before continuation or retries. IMSLP request starts remain rate-limited to one per second by default. [Automation details](AUTOMATION.md)

The viewer uses the browser calendar year for EU PD buckets and the manifest's PD reference year to identify rollovers since the snapshot. Its notices explain when IMSLP flags may lag. [Viewer details](../viewer/README.md)

## Typical commands

```bash
# Full scrape (long; heartbeats every 30s) — calendar id OK for raw scrapes
python scripts/build_dump.py --date YYYY-MM-DD

# Promote into revision series
python scripts/legacy/promote_revision.py --from-dump YYYY-MM-DD --to rNNN

# Complete IMSLP work categories for a dump (network, resumable, ~1 req/s)
python scripts/refetch_work_categories.py --dump r008

# Refresh categories from that cache, recompute force + PD labels → next revision
python scripts/remap_force.py --from-dump r008 --to r009 --refresh-categories

# Rank-aware Wikidata dates, scope, qa_flags from cached entities → next revision
python scripts/remap_composers.py --from-dump r009 --to r010

# Files linked from each work page into cache (network, resumable), then replay
# work evidence (rights categories, has_files, imslp_file_hosts) → next revision
python scripts/refetch_work_files.py --dump r015
python scripts/remap_work_evidence.py --from-dump r015 --to r016

# Work-page wikitext into cache (network, resumable), then open-licence and
# General Information columns (instrumentation_raw, piece_style_raw,
# composition_year, catalogue_number) from the same cache
python scripts/refetch_work_wikitext.py --dump r020
python scripts/remap_open_licences.py --from-dump r020 --to r021
python scripts/remap_geninfo.py --from-dump r021 --to r022

# Replay committed grounded style consensus (offline; no model calls)
python scripts/apply_llm_styles.py --from-dump r014 --to r015

# Hand-reviewed overrides (data/overrides/composers.tsv) → next revision
python scripts/apply_overrides.py --from-dump r010 --to r011

# IMSLP composer pages into cache (network), then verify matches → next revision
python scripts/refetch_composer_pages.py --dump r011
python scripts/remap_imslp_matches.py --from-dump r011 --to r012

# Legacy one-off passes (scripts/legacy/; not run by the pipeline)
python scripts/legacy/enrich_geninfo.py --from-dump rNNN --to rNNN+1 --limit 200 --remap-styles
python scripts/legacy/prepare_llm_residual.py --dump rNNN
python scripts/legacy/llm_residual.py --from-dump rNNN --to rNNN+1 --reasoning xhigh
```

Caches: `data/cache/` (gitignored). Complete work categories under `imslp_page_cats/`, linked files under `imslp_page_files/` (both by page id); composer pages under `imslp_cat_page/` (by page id; the old title-keyed `imslp_work_cats/` is truncated — do not use). GenInfo under `imslp_geninfo/`; LLM batches under hashed cache keys. Older dumps: git history only.

## Filter viewer

```bash
python scripts/export_viewer_json.py --dump r021
python scripts/check_release.py --dump r021 --viewer-data viewer/data
python -m http.server 8080 --directory viewer
```

Static UI under `viewer/`; GitHub Pages workflow publishes that folder from **`main`**.
