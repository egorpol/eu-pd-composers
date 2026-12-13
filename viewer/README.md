# Static filter viewer

Composer-first UI over the versioned dump. No backend.

## Local

```bash
# Refresh JSON from a dump
python scripts/export_viewer_json.py --dump r021

# Serve (module scripts need HTTP)
python -m http.server 8080 --directory viewer
# open http://localhost:8080/
```

## Data

| File | Role |
|---|---|
| `data/manifest.json` | dump_id, build timestamp, optional `pd_reference_year`, facets (incl. `genre_form`, `qa_flags`, IMSLP period vocabulary + force-source tiers), `style_tags_coverage`, pageviews window label, disclaimer |
| `data/composers.json` | filterable composer rows (`film` when applicable; `qa` = composer `qa_flags` when present; missing pageviews are `null`) |
| `data/works_by_composer.json` | `composer_id` → work list (`gf` = genre/form, `np` = IMSLP player counts, `lb` = IMSLP librettists/text authors, `st` / `fp` / `cf` when present; `hf: false` when the page links no score or recording; `fh` = file hosts when any file is off IMSLP's main server) |
| `fonts/` | self-hosted variable WOFF2 subsets (`Fraunces` and `IBM Plex Sans`, SIL OFL 1.1) — zero third-party font requests |

## Filters & URL state

The filter panel is a collapsible `<details>` (“Filters · N active”): open by default above 900 px, closed below. Search stays visible above it. Facets use a responsive grid (`auto-fill`, `minmax(15rem, 1fr)`; single column below ~560 px). Long facet hints sit behind an ⓘ toggle so option lists share a top edge and a shared max height (~11 rem) with scrolling.

Filters are grouped:

- **Composer** — EU public domain (live), **Open licence** (music under an open licence / open-licence editions; independent of EU PD), Citizenship, **Style** (with **Style source**).
- **Works on IMSLP** — Has works for, **Genre / form**, Label source, “Only with IMSLP works”. A composer matches when at least one work satisfies all work filters (and open-licence filters, when selected).

Search folds diacritics and non-decomposing Latin letters (`Dvorak`, `Bartok`, `Lutoslawski`, `Sorensen`, `Strauss`, `Part`) across display names, sort names, and aliases.

**EU public domain** has five mutually exclusive buckets computed in the browser from `eu_year` and the current calendar year (`PD now` / enters next 1 January / enters within Y+2–Y+5 / later / no death date). Multi-select is a union; default is `PD now`. The results “EU” column and detail pane show this live state (not the dump-frozen `eu` status). The “as of YEAR” note lives in the ⓘ hint.

**Style** is one composer-level facet: the union of Wikidata composer tags
(`styles` / `style_src`), grounded LLM consensus (`ls`) and IMSLP work periods
(`st` on works). Export maps LLM period slugs to the same IMSLP names
(`romantic` → `Romantic`, `early_20th_century` → `Early 20th century`), so a
single option matches across sources. Options are ordered era-first; each option
shows a live composer count for the selected sources. **Style source** (Wikidata ·
IMSLP works · LLM, all on by default) chooses which sources count toward matching
and those counts. A composer matches when any selected style is present under
any selected source.

**LLM tags** chooses which model answers count as the LLM source: the dump's
consensus (`ls`, GPT-6.1 Sol and Grok 4.7 agree; the default), at least 2 of 3,
all 3, any model, or one model alone. Each option shows how many composers it
tags; the URL keeps a non-default choice as `llm=2of3|all|any|sol|grok|haiku`.
Rules other than the default are computed from the votes in the browser.
[docs/LLM_STYLES.md](../docs/LLM_STYLES.md) compares the models and the rules.

The optional composer fields `ls` (consensus list), `lp` (agreed period), `lv`
(style votes in manifest labeller order) and `lpv` (period votes, same order) are
omitted when absent. In `lv`, `[]` means abstention and `null` means a missing row;
in `lpv`, `""` means `unknown`. Policy, labeller identities, slugs and display
names live once in `manifest.llm_style_policy` (`consensus` lists the two labellers
behind `ls`); `style_tags_coverage.llm` counts composers with non-empty consensus. Coverage `tagged` is the union of composers
with Wikidata tags or LLM consensus.

Per-work IMSLP periods remain visible as chips. The compact detail style line shows
`Style — Wikidata: … · IMSLP works: …`. Below it, an LLM block shows the tags the
chosen rule keeps (`none` when it keeps none) and one line per model with its own
tags and period (`no style tags` for abstention, `not labelled` for a missing row).
Never-labelled composers omit the block.

Each work row shows best-effort genre/form (`gf`), IMSLP player counts (`np`, instrumental soloists, not voices), IMSLP periods (`st`), text authors / librettists (`lb`, truncated after two names with the full list in the tooltip and a separate-copyright reminder), and IMSLP's own rights evidence as badges (tooltips give IMSLP's meaning; none is a legal determination). Copyright warnings: not PD in EU / US, in copyright and hosted by permission (`nonpd_licensed`, `permission_granted`), licensed via BMI / ASCAP / GEMA, PD in US only (`pd_us_*`). Neutral notes: WIMA files, no files on the page (`hf: false`), files on IMSLP's US or life+50 servers (`fh`), and open-licence score blocks (`ol` / `os` / `of`: licence ids, music vs edition, non-PDF formats). Composer detail links an open-score catalogue when `ocu` / `ocl` are present, and shows any composer-level `qa_flags` (`qa`) as data-note badges (with a `⚑ check data` cue in the results list for date- or identity-conflict warnings).

When the browser's calendar year is later than the dump's PD reference year,
the viewer shows a notice for composers who have since entered the EU public
domain under its death-year heuristic. Older manifests use the year of
`created_at_utc` as the reference. The composer detail shows the PD date, and
any IMSLP “not PD in EU” badges for that composer carry a muted snapshot label.
Check the IMSLP work page for its current status. In the r021 snapshot, the
2027 rollover affects 21 composers, and 360 of their 420 works carry that flag.

**Open licence** is independent of EU public domain and aligns with the work list,
matching-works counts, and **Random work**: *music under an open licence* matches
a composer with ≥1 IMSLP work of scope `composition` (or, when no IMSLP work
filter is active, a linked open-licence catalogue); *open-licence editions*
matches ≥1 work with scope `edition`. When an Open licence option is selected,
the composer detail work list and **Random work** restrict to matching works.
Empty selection = no filter. These are uploader-/site-asserted licences, not a
legal determination.

Filters, sort, and selected composer id are mirrored into the query string (`history.replaceState`) for shareable links (`form=sonata`, `style`, `styleSrc=wikidata,imslp,llm`, `open=music,edition`). Legacy URLs keep working: `eu=pd` → `pd=now`; `eu=not_pd` → `pd=next,soon,later`; `eu=unknown_death` → `pd=unknown`; `pd=within5` → `pd=next,soon`; `ist=X` / `imslpStyle=X` → `style=X` with `styleSrc=imslp`; bare `style=Y` still applies with all sources on; legacy `scope=` is safely ignored.

## Random pick

Below the search box, **Random composer** opens a random composer from those the filters match, and **Random work**
opens a random composer with ≥1 matching work and highlights one of those works (the work filters apply, so
"Has works for: chamber" draws a chamber work). The draw is two-stage on purpose: every composer is equally likely,
whatever their number of works. **Lesser-known** keeps only the less-viewed half of the matches by Wikipedia
pageviews (missing pageviews count as 0); **Anyone** keeps all. Within a page visit a composer is not drawn twice
until the pool is used up. The pick goes into the URL (`id`, plus `work` = the IMSLP page name), so a link reopens
it with the work highlighted; selecting another composer by hand drops the pick.

## Layout breakpoints

| Width | Behaviour |
|---|---|
| ≥901 px | Filters panel open by default; results + detail side by side |
| ≤900 px | Filters panel closed by default; results/detail stack vertically |
| ≤560 px | Facet grid becomes a single column |
| ≥320 px | Controls row wraps with gaps; no overlapping controls |

## GitHub Pages

Workflow: `.github/workflows/pages.yml` publishes the `viewer/` folder on push to **`main`**.

Live site: https://egorpol.github.io/eu-pd-composers/

In the GitHub repo: **Settings → Pages → Source = GitHub Actions**.
