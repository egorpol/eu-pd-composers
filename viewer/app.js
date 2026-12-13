const DATA_BASE = new URL("./data/", import.meta.url);

const CATEGORY_SRCS = new Set(["imslp_tags", "imslp_geninfo"]);

const IMSLP_STATUS_LABELS = {
  rejected_heuristic: "IMSLP page belongs to a different person (name match rejected)",
  rejected_p839: "Wikidata's IMSLP link points to a different person",
  unverified_heuristic: "name match, not confirmed",
};

const CF_TOOLTIP =
  "IMSLP's own copyright flag on the work page — not a legal determination from this dump.";

const OPEN_LICENCE_TOOLTIP =
  "Uploader- or site-asserted open licence on the score — not a legal determination, and not the same as public domain.";

const OPEN_FACET_OPTIONS = [
  { value: "music", label: "Music under an open licence" },
  { value: "edition", label: "Open-licence editions" },
];
const OPEN_VALUES = new Set(OPEN_FACET_OPTIONS.map((o) => o.value));

/** IMSLP rights tokens → badge label, IMSLP's meaning, and whether it warns (copyright) or informs. */
const CF_BADGES = [
  { tokens: ["nonpd_eu"], label: "IMSLP: not PD in EU", note: "", warn: true },
  { tokens: ["nonpd_us"], label: "IMSLP: not PD in US", note: "", warn: true },
  {
    tokens: ["nonpd_licensed", "permission_granted"],
    label: "IMSLP: in copyright, hosted by permission",
    note: "Not public domain anywhere; hosted with the copyright owner's permission or under Creative Commons.",
    warn: true,
  },
  {
    tokens: ["pro_licensed"],
    label: "IMSLP: licensed via BMI / ASCAP / GEMA",
    note: "Hosted under a performing-rights-society licence.",
    warn: true,
  },
  {
    tokens: ["pd_us_only", "pd_us_notrenewed", "pd_us_no_notice"],
    label: "IMSLP: PD in US only",
    note: "Public domain in the US only (e.g. copyright not renewed or no notice); still protected elsewhere.",
    warn: true,
  },
  {
    tokens: ["wima"],
    label: "IMSLP: WIMA files",
    note: "Files from the Werner Icking Music Archive, usually new editions under their own licence.",
    warn: false,
  },
];

const FILE_HOST_BADGES = {
  us: {
    label: "Files: US server",
    note: "Some files are on IMSLP's US server (PMLUS), which hosts works that are public domain in the US only.",
  },
  asia: {
    label: "Files: life+50 server",
    note: "Some files are on IMSLP's PMLASIA server, which hosts works that are public domain under life+50 terms.",
  },
};

const STYLE_LABEL_OVERRIDES = {
  late_romantic: "Late Romantic",
  national_folk: "National / folk",
  avant_garde: "Avant-garde",
  atonal_modernism: "Atonal modernism",
  postminimalism: "Post-minimalism",
};

const GENRE_FORM_LABELS = {
  arrangement: "Arrangement",
  ballet: "Ballet",
  concerto: "Concerto",
  dance: "Dance",
  etude: "Etude",
  mass_requiem: "Mass / requiem",
  opera: "Opera",
  oratorio_cantata: "Oratorio / cantata",
  overture_tone_poem: "Overture / tone poem",
  prelude_fugue: "Prelude / fugue",
  sonata: "Sonata",
  song: "Song",
  song_cycle: "Song cycle",
  string_quartet: "String quartet",
  suite: "Suite",
  symphony: "Symphony",
  variations: "Variations",
};

/** Composer QA flags (matching scripts/common.py QA_FLAG_ORDER) → human label, note, and warning level. */
export const QA_FLAG_META = {
  birth_rank_conflict: {
    label: "Birth year conflict (Wikidata)",
    note: "Wikidata has competing birth-year claims at the same rank.",
    warn: false,
  },
  death_rank_conflict: {
    label: "Death year conflict (Wikidata)",
    note: "Wikidata has competing death-year claims at the same rank — verify EU PD status carefully.",
    warn: true,
  },
  birth_imprecise: {
    label: "Imprecise birth date",
    note: "Wikidata birth date is coarser than year precision.",
    warn: false,
  },
  death_imprecise: {
    label: "Imprecise death date",
    note: "Wikidata death date is coarser than year precision — verify EU PD status carefully.",
    warn: true,
  },
  implausible_lifespan: {
    label: "Implausible lifespan",
    note: "Recorded birth and death years produce an implausible lifespan — verify dates before relying on EU PD status.",
    warn: true,
  },
  death_before_birth: {
    label: "Death before birth",
    note: "Recorded death year precedes birth year — verify dates before relying on EU PD status.",
    warn: true,
  },
  not_human: {
    label: "Not marked human (Wikidata)",
    note: "Wikidata item lacks an instance-of human statement.",
    warn: true,
  },
  no_composer_occupation: {
    label: "No composer occupation (Wikidata)",
    note: "Wikidata item lacks a composer occupation statement.",
    warn: false,
  },
  birth_from_list: {
    label: "Birth year from Wikipedia list",
    note: "Birth year fell back to the Wikipedia composer list because Wikidata lacked one.",
    warn: false,
  },
  death_from_list: {
    label: "Death year from Wikipedia list",
    note: "Death year fell back to the Wikipedia composer list because Wikidata lacked one.",
    warn: false,
  },
  list_years_conflict: {
    label: "Wikipedia list vs Wikidata year conflict",
    note: "Birth or death year on the Wikipedia list disagrees with Wikidata.",
    warn: false,
  },
  imslp_dates_conflict: {
    label: "IMSLP life-date conflict",
    note: "IMSLP composer page life dates differ weakly from dump dates — verify identity and dates.",
    warn: true,
  },
  imslp_p839_wrong: {
    label: "Wikidata IMSLP link rejected",
    note: "Wikidata's P839 IMSLP link pointed to a different person and was rejected.",
    warn: true,
  },
  imslp_needs_recheck: {
    label: "IMSLP match needs recheck",
    note: "IMSLP composer link flagged for manual verification.",
    warn: false,
  },
  gnd_death_conflict: {
    label: "GND death-year conflict",
    note: "German National Library (GND) records a different death year — verify EU PD status carefully.",
    warn: true,
  },
  gnd_from_lobid: {
    label: "GND matched via lobid",
    note: "GND identifier matched via lobid-gnd name and life-date agreement.",
    warn: false,
  },
  manual_override: {
    label: "Manual override applied",
    note: "Hand-reviewed correction applied from data/overrides/overrides.tsv.",
    warn: false,
  },
};

const SEARCH_FOLDS = {
  ł: "l",
  ø: "o",
  đ: "d",
  ð: "d",
  ß: "ss",
  æ: "ae",
  œ: "oe",
  ı: "i",
  þ: "th",
};

const LIBRETTIST_MAX_SHOWN = 2;

/** Era-first union order for Style facet raw values (IMSLP display names + composer slugs). */
export const STYLE_CANONICAL_ORDER = [
  "Ancient",
  "Medieval",
  "Renaissance",
  "Baroque",
  "Classical",
  "Romantic",
  "late_romantic",
  "Early 20th century",
  "impressionism",
  "expressionism",
  "national_folk",
  "neoclassicism",
  "atonal_modernism",
  "serialism",
  "Modern",
  "avant_garde",
  "electroacoustic",
  "minimalism",
  "postminimalism",
  "spectralism",
  "polystylism",
  "Jazz",
  "Traditional (folk)",
  "Non-western classical",
];

const STYLE_SRC_ORDER = ["wikidata", "imslp", "llm"];
const STYLE_SRC_LABELS = {
  wikidata: "Wikidata",
  imslp: "IMSLP works",
  llm: "LLM",
};
const DEFAULT_STYLE_SRC = ["wikidata", "imslp", "llm"];
const STYLE_SRC_VALUES = new Set(STYLE_SRC_ORDER);
// The dump's own llm_style_tags (the policy's consensus pair); other rules are computed from the votes.
const DEFAULT_LLM_RULE = "consensus";

// Empty selection on a facet means "no filter" on that axis.
const FACETS = [
  { key: "force", manifest: "force_family", field: "forces", label: "Has works for", list: true, work: true },
  { key: "form", manifest: "genre_form", field: "forms", label: "Genre / form", list: true, work: true },
  { key: "cit", manifest: "citizenship_iso", field: "cit", label: "Citizenship", list: true },
  { key: "style", manifest: null, field: "styles", label: "Style", list: true, humanize: true },
];

const PD_BUCKET_DEFS = [
  { value: "now", label: "PD now" },
  { value: "next", labelPrefix: "Enters PD on 1 January " },
  { value: "soon", labelRange: true },
  { value: "later", label: "Later" },
  { value: "unknown", label: "No death date" },
];

const PD_VALUES = new Set(PD_BUCKET_DEFS.map((p) => p.value));
const LEGACY_PD_VALUES = new Set(["within5"]);

const EU_TO_PD = {
  pd: ["now"],
  not_pd: ["next", "soon", "later"],
  unknown_death: ["unknown"],
};

const DEFAULTS = {
  force: [],
  form: [],
  cit: [],
  style: [],
  styleSrc: [...DEFAULT_STYLE_SRC],
  llmRule: DEFAULT_LLM_RULE,
  pd: ["now"],
  open: [],
  labelSrc: "all",
  sort: "views",
  sortDir: "desc",
  hasWorks: true,
  q: "",
};

const LABEL_SRC_VALUES = new Set(["all", "no_llm", "category"]);
const SORT_VALUES = new Set(["views", "name", "eu_year", "works", "matching"]);
const SORT_DIR_VALUES = new Set(["asc", "desc"]);

const state = {
  manifest: null,
  composers: [],
  worksByComposer: {},
  styleVocab: [],
  formVocab: [],
  styleSrcCoverage: { wikidata: 0, imslp: 0, llm: 0 },
  llmRule: DEFAULT_LLM_RULE,
  llmRules: [],
  llmRuleCounts: {},
  selectedId: null,
  detailForce: "",
  pickedWork: null,
  pickNote: "",
  pickSeen: new Set(),
  currentYear: new Date().getFullYear(),
  urlReady: false,
  filtersMq: null,
};

const el = {};

function bindElements() {
  Object.assign(el, {
    filtersPanel: document.getElementById("filtersPanel"),
    activeFilterCount: document.getElementById("activeFilterCount"),
    disclaimer: document.getElementById("disclaimer"),
    stalePdNotice: document.getElementById("stalePdNotice"),
    meta: document.getElementById("meta"),
    announce: document.getElementById("announce"),
    dumpLabel: document.getElementById("dumpLabel"),
    rows: document.getElementById("rows"),
    detail: document.getElementById("detail"),
    q: document.getElementById("q"),
    sort: document.getElementById("sort"),
    sortDir: document.getElementById("sortDir"),
    hasWorks: document.getElementById("hasWorks"),
    labelSrc: document.getElementById("labelSrc"),
    clearAll: document.getElementById("clearAll"),
    resetDefaults: document.getElementById("resetDefaults"),
    euAsOf: document.getElementById("euAsOf"),
    styleSrc: document.getElementById("styleSrc"),
    llmRule: document.getElementById("llmRule"),
    viewsHeader: document.getElementById("viewsHeader"),
    pd: document.getElementById("pd"),
    open: document.getElementById("open"),
    results: document.querySelector(".results"),
    pickComposer: document.getElementById("pickComposer"),
    pickWork: document.getElementById("pickWork"),
    pickMsg: document.getElementById("pickMsg"),
  });
  for (const f of FACETS) el[f.key] = document.getElementById(f.key);
}

/**
 * Mutually exclusive live EU PD bucket from eu_year and calendar year Y.
 * Boundaries: ≤Y → now; Y+1 → next; Y+2…Y+5 → soon; >Y+5 → later; missing → unknown.
 * @param {string|number|null|undefined} euYear
 * @param {number} year
 */
export function pdBucket(euYear, year) {
  if (euYear === "" || euYear == null) return "unknown";
  const y = Number(euYear);
  if (!Number.isFinite(y)) return "unknown";
  if (y <= year) return "now";
  if (y === year + 1) return "next";
  if (y <= year + 5) return "soon";
  return "later";
}

export function dumpReferenceYear(manifest) {
  if (Number.isInteger(manifest?.pd_reference_year)) return manifest.pd_reference_year;
  const year = String(manifest?.created_at_utc ?? "").match(/^\d{4}/)?.[0];
  return year ? Number(year) : null;
}

export function dumpDateLabel(manifest) {
  return String(manifest?.created_at_utc ?? "").match(/^\d{4}-\d{2}-\d{2}/)?.[0]
    || String(dumpReferenceYear(manifest) || "");
}

export function isNewlyPdSinceDump(euYear, dumpYear, currentYear) {
  if (!Number.isInteger(dumpYear) || !Number.isInteger(currentYear) || currentYear <= dumpYear) {
    return false;
  }
  if (typeof euYear !== "number" && (typeof euYear !== "string" || !euYear.trim())) return false;
  const year = Number(euYear);
  return Number.isFinite(year) && dumpYear < year && year <= currentYear;
}

function nonPdEuWorkCount(works) {
  return works.filter((w) => w.cf?.includes("nonpd_eu")).length;
}

export function newlyPdNoticeText(composers, worksByComposer, manifest, currentYear) {
  const dumpYear = dumpReferenceYear(manifest);
  const newlyPd = composers.filter((c) => isNewlyPdSinceDump(c.eu_year, dumpYear, currentYear));
  if (!newlyPd.length) return "";
  const rollover = currentYear === dumpYear + 1
    ? `Public Domain Day ${currentYear} (died ${currentYear - 71})`
    : `Public Domain Days ${dumpYear + 1}–${currentYear}`;
  const notice = `${rollover} moved ${newlyPd.length} ${newlyPd.length === 1 ? "composer" : "composers"} into “PD now” (death+70 heuristic) since this dump was built (${dumpDateLabel(manifest)}).`;
  let totalWorks = 0;
  let staleWorks = 0;
  for (const c of newlyPd) {
    const works = worksByComposer[c.id] || [];
    totalWorks += works.length;
    staleWorks += nonPdEuWorkCount(works);
  }
  return staleWorks
    ? `${notice} ${staleWorks} of their ${totalWorks} ${totalWorks === 1 ? "work" : "works"} still carry “not PD in EU” flags from the ${dumpYear} snapshot. Check IMSLP directly until the next refresh.`
    : notice;
}

export function composerPdCaveatText(composer, works, manifest, currentYear) {
  const dumpYear = dumpReferenceYear(manifest);
  if (!isNewlyPdSinceDump(composer.eu_year, dumpYear, currentYear)) return "";
  const list = works || [];
  const staleWorks = nonPdEuWorkCount(list);
  const lead = `Moved into “PD now” on 1 January ${composer.eu_year} (death+70 heuristic), after this dump was built (${dumpDateLabel(manifest)}).`;
  if (staleWorks) {
    const workWord = list.length === 1 ? "work" : "works";
    const badgeWord = staleWorks === 1 ? "badge" : "badges";
    const verb = staleWorks === 1 ? "comes" : "come";
    return `${lead} The IMSLP “not PD in EU” ${badgeWord} below (${staleWorks} of ${list.length} ${workWord}) ${verb} from the ${dumpYear} snapshot and may be outdated. Check IMSLP directly.`;
  }
  if (list.length) {
    return `${lead} IMSLP rights flags below come from the ${dumpYear} snapshot and may be outdated. Check IMSLP directly.`;
  }
  return `${lead} IMSLP data here comes from the ${dumpYear} snapshot.`;
}

/** @deprecated Prefer pdBucket; kept for callers that still pass euStatus. */
export function pdPresetKeys(euYear, _euStatus, year) {
  return [pdBucket(euYear, year)];
}

/** Human label for a Style facet raw value (composer slug or IMSLP period name). */
export function humanizeStyleTag(raw) {
  if (!raw) return "";
  if (STYLE_LABEL_OVERRIDES[raw]) return STYLE_LABEL_OVERRIDES[raw];
  return String(raw)
    .split("_")
    .filter(Boolean)
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
    .join(" ");
}

/** Human label for a genre_form slug. */
export function humanizeGenreForm(raw) {
  if (!raw) return "";
  if (GENRE_FORM_LABELS[raw]) return GENRE_FORM_LABELS[raw];
  return String(raw)
    .split("_")
    .filter(Boolean)
    .map((w, i) => (i === 0 ? w.charAt(0).toUpperCase() + w.slice(1) : w))
    .join(" ");
}

/** Fold accents, combining marks, and non-decomposing Latin letters for ASCII-friendly search. */
export function foldSearch(s) {
  return String(s || "")
    .normalize("NFKD")
    .replace(/\p{M}/gu, "")
    .toLowerCase()
    .replace(/[łøđðßæœıþ]/g, (ch) => SEARCH_FOLDS[ch] || ch);
}

/** Map legacy URL facet values into current pd buckets (unknown values dropped). */
export function mapLegacyPdUrl(pdValues, euValues) {
  const out = new Set();
  for (const v of pdValues || []) {
    if (v === "within5") {
      out.add("next");
      out.add("soon");
    } else if (PD_VALUES.has(v)) {
      out.add(v);
    }
  }
  for (const v of euValues || []) {
    const mapped = EU_TO_PD[v];
    if (mapped) for (const m of mapped) out.add(m);
  }
  return [...out];
}

/**
 * Ordered union of style vocabularies: canonical era-first order, then unknown values A–Z.
 * @param {Iterable<string>} values
 */
export function buildStyleVocab(values) {
  const present = new Set([...values].filter(Boolean));
  const known = new Set(STYLE_CANONICAL_ORDER);
  const ordered = STYLE_CANONICAL_ORDER.filter((v) => present.has(v));
  const extras = [...present].filter((v) => !known.has(v)).sort((a, b) => a.localeCompare(b));
  return [...ordered, ...extras];
}

function labellerSlug(labeller, i) {
  return labeller.slug || `m${i + 1}`;
}

function labellerShort(labeller) {
  return labeller.slug ? labeller.slug[0].toUpperCase() + labeller.slug.slice(1) : labeller.name;
}

/**
 * LLM tag rules on offer, default first: a short menu label and a full title.
 * Older manifests list two labellers and no slugs.
 * @param {{ labellers?: Array<{ key: string, name: string, slug?: string }>, consensus?: string[] }} policy
 */
export function llmRules(policy) {
  const labellers = policy?.labellers || [];
  const n = labellers.length;
  const pairKeys = policy?.consensus || labellers.slice(0, 2).map((l) => l.key);
  const pair = labellers.filter((l) => pairKeys.includes(l.key));
  const rules = [{
    value: DEFAULT_LLM_RULE,
    label: `${pair.map(labellerShort).join(" + ")} agree`,
    title: `${pair.map((l) => l.name).join(" and ")} agree`,
  }];
  if (n > 2) {
    const k = Math.floor(n / 2) + 1;
    rules.push({ value: `${k}of${n}`, label: `${k} of ${n} agree`, title: `At least ${k} of ${n} models agree` });
    rules.push({ value: "all", label: `All ${n} agree`, title: `All ${n} models agree` });
  }
  rules.push({ value: "any", label: "Any model", title: "Any model" });
  labellers.forEach((l, i) => rules.push({ value: labellerSlug(l, i), label: `${labellerShort(l)} only`, title: `${l.name} only` }));
  return rules;
}

/**
 * A composer's LLM style tags under one rule, in labeller order.
 * @param {{ ls?: string[], lv?: Array<string[]|null> }} composer
 * @param {string} rule
 * @param {{ labellers?: Array<{ slug?: string }> }} policy
 */
export function llmTags(composer, rule, policy) {
  if (!rule || rule === DEFAULT_LLM_RULE) return Array.isArray(composer.ls) ? composer.ls.slice() : [];
  const labellers = policy?.labellers || [];
  const votes = composer.lv || [];
  const single = labellers.findIndex((l, i) => labellerSlug(l, i) === rule);
  if (single >= 0) return Array.isArray(votes[single]) ? votes[single].slice() : [];
  const given = votes.filter(Array.isArray);
  let need;
  if (rule === "any") need = 1;
  else if (rule === "all") need = labellers.length;
  else {
    const m = /^(\d+)of\d+$/.exec(rule);
    if (!m) return [];
    need = Number(m[1]);
  }
  const counts = new Map();
  for (const tags of given) for (const t of new Set(tags)) counts.set(t, (counts.get(t) || 0) + 1);
  return [...counts].filter(([, k]) => k >= need).map(([t]) => t);
}

/**
 * Per-composer styles keyed by source.
 * Wikidata uses styles/style_src, LLM uses ls (or the votes under another rule); IMSLP is the union of work.st.
 * @param {{ styles?: string[], style_src?: string, ls?: string[], lv?: Array<string[]|null> }} composer
 * @param {Array<{ st?: string[] }>|undefined} works
 */
export function composerStylesBySource(composer, works, rule = DEFAULT_LLM_RULE, policy = undefined) {
  const by = { wikidata: [], llm: [], imslp: [] };
  const tags = Array.isArray(composer.styles) ? composer.styles : [];
  const src = composer.style_src || "";
  if (tags.length && src === "wikidata") by.wikidata = tags.slice();
  by.llm = llmTags(composer, rule, policy);
  const imslp = new Set();
  for (const w of works || []) {
    for (const s of w.st || []) if (s) imslp.add(s);
  }
  by.imslp = [...imslp];
  return by;
}

/**
 * Composer matches when any selected style appears under any selected source.
 * Empty styleSet → no style filter (always true). Empty srcSet with styles → no match.
 * @param {{ wikidata: string[], llm: string[], imslp: string[] }} bySource
 * @param {Set<string>} styleSet
 * @param {Set<string>} srcSet
 */
export function composerMatchesStyle(bySource, styleSet, srcSet) {
  if (!styleSet.size) return true;
  if (!srcSet.size) return false;
  for (const src of STYLE_SRC_ORDER) {
    if (!srcSet.has(src)) continue;
    const vals = bySource[src] || [];
    if (vals.some((v) => styleSet.has(v))) return true;
  }
  return false;
}

/** Live EU column / badge text for a composer. */
export function liveEuLabel(euYear, year) {
  const bucket = pdBucket(euYear, year);
  if (bucket === "now") return "PD";
  if (bucket === "unknown") return "—";
  return String(euYear);
}

/** Detail-pane sentence for live EU status. */
export function liveEuDetail(euYear, year) {
  const bucket = pdBucket(euYear, year);
  if (bucket === "now") return "In EU public domain now";
  if (bucket === "unknown") return "No death date — EU PD year unknown";
  return `Enters EU PD on 1 January ${euYear}`;
}

/** Missing/unknown sort last in both directions. */
export function compareNullable(a, b, asc) {
  const aMiss = a === "" || a == null || (typeof a === "number" && Number.isNaN(a));
  const bMiss = b === "" || b == null || (typeof b === "number" && Number.isNaN(b));
  if (aMiss && bMiss) return 0;
  if (aMiss) return 1;
  if (bMiss) return -1;
  const d = Number(a) - Number(b);
  return asc ? d : -d;
}

export function workMatchesSource(work, srcMode) {
  if (!srcMode || srcMode === "all") return true;
  const s = work.s || "";
  if (srcMode === "no_llm") return !s.startsWith("llm");
  if (srcMode === "category") return CATEGORY_SRCS.has(s);
  return true;
}

export function workMatchesOpenLicence(work, openSel) {
  if (!openSel || !openSel.size) return true;
  if (openSel.has("music") && work.os === "composition") return true;
  if (openSel.has("edition") && work.os === "edition") return true;
  return false;
}

export function workMatchesFilters(work, forceSet, srcMode, opts = {}) {
  if (!workMatchesSource(work, srcMode)) return false;
  if (forceSet && forceSet.size && !forceSet.has(work.f)) return false;
  const formSet = opts?.formSet;
  if (formSet && formSet.size && !formSet.has(work.gf)) return false;
  const openSel = opts?.openSel;
  if (openSel && openSel.size && !workMatchesOpenLicence(work, openSel)) return false;
  return true;
}

/**
 * Evaluate work-level filters (force, genre/form, label source) aligned with Open licence.
 * Returns { ok, matched } where `matched` is the composer's IMSLP works passing every active axis.
 */
export function composerMatchesWorkAndOpenFilters(
  composer,
  works,
  { forceSet = new Set(), formSet = new Set(), openSel = new Set(), srcMode = "all" } = {}
) {
  const list = works || [];
  const matched = list.filter((w) => workMatchesFilters(w, forceSet, srcMode, { formSet, openSel }));
  const imslpAxisActive = forceSet.size > 0 || formSet.size > 0 || (srcMode && srcMode !== "all");
  const openActive = openSel.size > 0;
  if (!imslpAxisActive && !openActive) {
    return { ok: true, matched };
  }
  if (matched.length > 0) {
    return { ok: true, matched };
  }
  if (!imslpAxisActive && openSel.has("music") && Boolean(composer?.ocu)) {
    return { ok: true, matched };
  }
  return { ok: false, matched };
}

/** A work's IMSLP page name, the `work=` URL value. */
export function workKey(work) {
  return work.u.split("/wiki/").pop();
}

/** Random-pick pool: "lesser" keeps the less-viewed half of the matches (no pageviews counts as 0). */
export function pickPool(composers, fame) {
  if (fame !== "lesser") return composers;
  const byViews = [...composers].sort((a, b) => (a.views ?? 0) - (b.views ?? 0));
  return byViews.slice(0, Math.ceil(byViews.length / 2));
}

/** One random item; with `seen` (ids), skips earlier picks until all were picked, then starts over. */
export function pickRandom(items, seen = null, rand = Math.random) {
  if (!items.length) return null;
  let fresh = seen ? items.filter((x) => !seen.has(x.id)) : items;
  if (!fresh.length) {
    seen.clear();
    fresh = items;
  }
  return fresh[Math.floor(rand() * fresh.length)];
}

export function encodeUrlState(params) {
  const sp = new URLSearchParams();
  // Marker so a shared URL with no filters means "cleared", not "use defaults".
  sp.set("v", "1");
  const setList = (key, values) => {
    if (values && values.length) sp.set(key, values.join(","));
  };
  if (params.q) sp.set("q", params.q);
  setList("force", params.force);
  setList("form", params.form);
  setList("cit", params.cit);
  setList("style", params.style);
  const srcs = params.styleSrc || [];
  const allSrc =
    srcs.length === DEFAULT_STYLE_SRC.length && DEFAULT_STYLE_SRC.every((s) => srcs.includes(s));
  if (srcs.length && !allSrc) setList("styleSrc", srcs);
  if (params.llmRule && params.llmRule !== DEFAULT_LLM_RULE) sp.set("llm", params.llmRule);
  setList("pd", params.pd);
  setList("open", params.open);
  if (params.labelSrc && params.labelSrc !== "all") sp.set("src", params.labelSrc);
  if (params.sort && params.sort !== "views") sp.set("sort", params.sort);
  if (params.sortDir && params.sortDir !== "desc") sp.set("dir", params.sortDir);
  if (params.hasWorks === false) sp.set("hasWorks", "0");
  if (params.id) sp.set("id", params.id);
  if (params.id && params.work) sp.set("work", params.work);
  return `?${sp.toString()}`;
}

/**
 * Decode shareable URL state. Legacy: `ist` / `imslpStyle` → style + styleSrc=imslp
 * when no modern `style` / `styleSrc` are present; bare `style=Y` keeps working.
 */
export function decodeUrlState(search, allowed) {
  const sp = new URLSearchParams(search.startsWith("?") ? search.slice(1) : search);
  const list = (key, allow) => {
    const raw = sp.get(key);
    if (!raw) return [];
    return raw
      .split(",")
      .map((s) => s.trim())
      .filter((s) => s && (!allow || allow.has(s)));
  };
  // No state marker → caller should apply DEFAULTS (first visit / bare URL).
  if (!sp.has("v")) return { useDefaults: true };

  const out = { useDefaults: false };
  out.q = sp.has("q") ? sp.get("q") || "" : "";
  // Legacy `scope=` links are ignored now that the near-constant Scope facet has been replaced.
  out.force = list("force", allowed.force);
  out.form = list("form", allowed.form);
  out.cit = list("cit", allowed.cit);

  const styleAllow = allowed.style || null;
  const modernStyle = list("style", styleAllow);
  const legacyIst = [
    ...list("ist", styleAllow),
    ...list("imslpStyle", styleAllow),
  ];
  out.style = [...new Set([...modernStyle, ...legacyIst])];

  if (sp.has("styleSrc")) {
    const srcs = list("styleSrc", STYLE_SRC_VALUES);
    out.styleSrc = srcs.length ? srcs : [...DEFAULT_STYLE_SRC];
  } else if (legacyIst.length && !modernStyle.length) {
    out.styleSrc = ["imslp"];
  } else {
    out.styleSrc = [...DEFAULT_STYLE_SRC];
  }
  out.llmRule = DEFAULT_LLM_RULE;
  if (sp.has("llm")) {
    const rule = sp.get("llm");
    if (!allowed.llmRules || allowed.llmRules.has(rule)) out.llmRule = rule;
  }

  // Accept current pd buckets plus legacy within5; map eu=… separately.
  const pdAllow = new Set([...PD_VALUES, ...LEGACY_PD_VALUES]);
  const rawPd = list("pd", pdAllow);
  const rawEu = list("eu", new Set(Object.keys(EU_TO_PD)));
  out.pd = mapLegacyPdUrl(rawPd, rawEu);
  out.open = list("open", OPEN_VALUES);

  out.labelSrc = "all";
  if (sp.has("src")) {
    const src = sp.get("src");
    if (LABEL_SRC_VALUES.has(src)) out.labelSrc = src;
  }
  out.sort = "views";
  if (sp.has("sort")) {
    const sort = sp.get("sort");
    if (SORT_VALUES.has(sort)) out.sort = sort;
  }
  out.sortDir = "desc";
  if (sp.has("dir")) {
    const dir = sp.get("dir");
    if (SORT_DIR_VALUES.has(dir)) out.sortDir = dir;
  }
  out.hasWorks = true;
  if (sp.has("hasWorks")) {
    const hw = sp.get("hasWorks");
    if (hw === "0" || hw === "false") out.hasWorks = false;
    else if (hw === "1" || hw === "true") out.hasWorks = true;
  }
  if (sp.has("id")) {
    const id = sp.get("id");
    if (id && (!allowed.ids || allowed.ids.has(id))) out.id = id;
  }
  if (out.id && sp.get("work")) out.work = sp.get("work");
  return out;
}

function selectedValues(container) {
  if (!container) return [];
  return [...container.querySelectorAll("input:checked")].map((i) => i.value);
}

function facetValuesFromManifest(facet, facets) {
  const raw = facets[facet.manifest];
  if (!raw) return [];
  if (Array.isArray(raw)) return raw;
  return Object.keys(raw);
}

function optionLabel(facet, value) {
  if (facet.humanize) return humanizeStyleTag(value);
  return value;
}

function fillFacet(facet, values, selected) {
  const box = el[facet.key];
  if (facet.key === "style") {
    fillStyleFacet(selected);
    return;
  }
  if (facet.key === "form") {
    fillFormFacet(selected);
    return;
  }
  box.innerHTML = values
    .map(
      (v) => `<label class="opt"><input type="checkbox" name="${facet.key}" value="${escapeHtml(v)}"${
        selected.includes(v) ? " checked" : ""
      } /><span>${escapeHtml(optionLabel(facet, v))}</span></label>`
    )
    .join("");
  updateFacetButton(facet);
}

function formComposerCounts() {
  const counts = Object.create(null);
  for (const v of state.formVocab) counts[v] = 0;
  for (const c of state.composers) {
    const seen = new Set();
    for (const w of state.worksByComposer[c.id] || []) {
      if (w.gf && !seen.has(w.gf)) {
        seen.add(w.gf);
        if (w.gf in counts) counts[w.gf] += 1;
      }
    }
  }
  return counts;
}

function fillFormFacet(selected) {
  const counts = formComposerCounts();
  const sel = selected || selectedValues(el.form);
  el.form.innerHTML = state.formVocab
    .map((v) => {
      const n = counts[v] || 0;
      return `<label class="opt"><input type="checkbox" name="form" value="${escapeHtml(v)}"${
        sel.includes(v) ? " checked" : ""
      } /><span>${escapeHtml(humanizeGenreForm(v))}</span><span class="count">${n.toLocaleString()}</span></label>`;
    })
    .join("");
  updateFacetButton(FACETS.find((f) => f.key === "form"));
}

function styleCountsForSources(srcSet) {
  const counts = Object.create(null);
  for (const v of state.styleVocab) counts[v] = 0;
  for (const c of state.composers) {
    const by = c._stylesBySrc;
    const seen = new Set();
    for (const src of STYLE_SRC_ORDER) {
      if (!srcSet.has(src)) continue;
      for (const v of by[src] || []) {
        if (seen.has(v)) continue;
        seen.add(v);
        if (v in counts) counts[v] += 1;
      }
    }
  }
  return counts;
}

function fillStyleFacet(selected) {
  const srcSet = new Set(selectedValues(el.styleSrc));
  const counts = styleCountsForSources(srcSet);
  const sel = selected || selectedValues(el.style);
  el.style.innerHTML = state.styleVocab
    .map((v) => {
      const n = counts[v] || 0;
      return `<label class="opt"><input type="checkbox" name="style" value="${escapeHtml(v)}"${
        sel.includes(v) ? " checked" : ""
      } /><span>${escapeHtml(humanizeStyleTag(v))}</span><span class="count">${n.toLocaleString()}</span></label>`;
    })
    .join("");
  updateFacetButton(FACETS.find((f) => f.key === "style"));
}

function fillLlmRule(selected) {
  el.llmRule.innerHTML = state.llmRules
    .map((r) => {
      const n = (state.llmRuleCounts[r.value] || 0).toLocaleString();
      const title = r.value === DEFAULT_LLM_RULE ? `${r.title} (default)` : r.title;
      return `<option value="${escapeHtml(r.value)}" title="${escapeHtml(title)}"${r.value === selected ? " selected" : ""}>${escapeHtml(r.label)} · ${n}</option>`;
    })
    .join("");
}

/** Recompute every composer's LLM tags and the LLM coverage under one rule (data only). */
function setLlmRule(rule) {
  const policy = state.manifest?.llm_style_policy;
  state.llmRule = rule;
  for (const c of state.composers) c._stylesBySrc.llm = llmTags(c, rule, policy);
  state.styleSrcCoverage = computeStyleSrcCoverage(state.composers);
}

function applyLlmRule(rule) {
  setLlmRule(rule);
  if (el.llmRule.value !== rule) el.llmRule.value = rule;
  const label = el.styleSrc.querySelector('input[value="llm"] + span');
  if (label) label.textContent = `${STYLE_SRC_LABELS.llm} ${state.styleSrcCoverage.llm.toLocaleString()}`;
  fillStyleFacet(selectedValues(el.style));
}

function fillStyleSrc(selected) {
  const cov = state.styleSrcCoverage;
  const sel = selected.length ? selected : [...DEFAULT_STYLE_SRC];
  el.styleSrc.innerHTML = STYLE_SRC_ORDER.map((src) => {
    const n = cov[src] || 0;
    const label = STYLE_SRC_LABELS[src];
    return `<label class="opt"><input type="checkbox" name="styleSrc" value="${src}"${
      sel.includes(src) ? " checked" : ""
    } /><span>${escapeHtml(label)} ${n.toLocaleString()}</span></label>`;
  }).join("");
}

function pdOptionLabel(def, year) {
  if (def.value === "next") return `${def.labelPrefix}${year + 1}`;
  if (def.value === "soon") return `Enters PD ${year + 2}–${year + 5}`;
  return def.label;
}

function fillPdFacet(selected) {
  const year = state.currentYear;
  const options = PD_BUCKET_DEFS.map((p) => {
    const label = pdOptionLabel(p, year);
    return `<label class="opt"><input type="checkbox" name="pd" value="${p.value}"${
      selected.includes(p.value) ? " checked" : ""
    } /><span>${escapeHtml(label)}</span></label>`;
  });
  el.pd.innerHTML = options.join("");
  updatePdButton();
}

function fillOpenFacet(selected) {
  if (!el.open) return;
  el.open.innerHTML = OPEN_FACET_OPTIONS.map(
    (o) => `<label class="opt"><input type="checkbox" name="open" value="${o.value}"${
      selected.includes(o.value) ? " checked" : ""
    } /><span>${escapeHtml(o.label)}</span></label>`
  ).join("");
  updateOpenButton();
}

function setOpenFacet(values) {
  if (!el.open) return;
  for (const i of el.open.querySelectorAll("input")) i.checked = values.includes(i.value);
  updateOpenButton();
}

function updateOpenButton() {
  if (!el.open) return;
  const btn = el.open.closest(".facet").querySelector(".facet-clear");
  const n = selectedValues(el.open).length;
  btn.disabled = n === 0;
  btn.textContent = n ? `Clear (${n})` : "Any";
  btn.setAttribute(
    "aria-label",
    n ? `Clear open licence filter, ${n} selected` : "Open licence: any"
  );
}

function setFacet(facet, values) {
  for (const i of el[facet.key].querySelectorAll("input")) i.checked = values.includes(i.value);
  updateFacetButton(facet);
}

function setPdFacet(values) {
  for (const i of el.pd.querySelectorAll("input")) i.checked = values.includes(i.value);
  updatePdButton();
}

function setStyleSrc(values) {
  const want = values.length ? values : [...DEFAULT_STYLE_SRC];
  for (const i of el.styleSrc.querySelectorAll("input")) i.checked = want.includes(i.value);
}

function updateFacetButton(facet) {
  const btn = el[facet.key].closest(".facet").querySelector(".facet-clear");
  const n = selectedValues(el[facet.key]).length;
  btn.disabled = n === 0;
  btn.textContent = n ? `Clear (${n})` : "Any";
  btn.setAttribute("aria-label", n ? `Clear ${facet.label} filter, ${n} selected` : `${facet.label}: any`);
}

function updatePdButton() {
  const btn = el.pd.closest(".facet").querySelector(".facet-clear");
  const n = selectedValues(el.pd).length;
  btn.disabled = n === 0;
  btn.textContent = n ? `Clear (${n})` : "Any";
  btn.setAttribute(
    "aria-label",
    n ? `Clear EU public domain filter, ${n} selected` : "EU public domain: any"
  );
}

export function matchesQuery(c, q) {
  const folded = foldSearch(q).trim();
  if (!folded) return true;
  const hay = c._hay != null ? c._hay : foldSearch([c.name, c.sort, ...(c.aliases || [])].join(" "));
  return hay.includes(folded);
}

function lifeSpan(c, sep) {
  const b = c.birth !== "" && c.birth != null ? String(c.birth) : "";
  const d = c.death !== "" && c.death != null ? String(c.death) : "";
  if (b && d) return `${b}${sep}${d}`;
  if (b) return c.eu === "living" ? `b. ${b}` : `b. ${b}, death unknown`;
  if (d) return `d. ${d}`;
  if (c.eu === "unknown_death") return "death unknown";
  return "";
}

export function workFilterActive(forceSet, srcMode, formSet = null, openSel = null) {
  return (
    (forceSet?.size || 0) > 0 ||
    (formSet?.size || 0) > 0 ||
    (openSel?.size || 0) > 0 ||
    (srcMode && srcMode !== "all")
  );
}

function matchingWorksFor(c, forceSet, srcMode, formSet = null, openSel = null) {
  const works = state.worksByComposer[c.id] || [];
  return works.filter((w) => workMatchesFilters(w, forceSet, srcMode, { formSet, openSel }));
}

function readUiState() {
  const sel = {};
  for (const f of FACETS) sel[f.key] = selectedValues(el[f.key]);
  return {
    q: el.q.value.trim(),
    force: sel.force,
    form: sel.form,
    cit: sel.cit,
    style: sel.style,
    styleSrc: selectedValues(el.styleSrc),
    llmRule: el.llmRule ? el.llmRule.value : DEFAULT_LLM_RULE,
    pd: selectedValues(el.pd),
    open: selectedValues(el.open),
    labelSrc: el.labelSrc.value,
    sort: el.sort.value,
    sortDir: el.sortDir.value,
    hasWorks: el.hasWorks.checked,
    id: state.selectedId,
    work: state.pickedWork,
  };
}

function countActiveFilters(ui) {
  let n = 0;
  if (ui.q) n += 1;
  if (ui.force.length) n += 1;
  if (ui.form && ui.form.length) n += 1;
  if (ui.cit.length) n += 1;
  if (ui.style.length) n += 1;
  if (ui.pd.length) n += 1;
  if (ui.open && ui.open.length) n += 1;
  const allSrc =
    ui.styleSrc.length === DEFAULT_STYLE_SRC.length &&
    DEFAULT_STYLE_SRC.every((s) => ui.styleSrc.includes(s));
  if (ui.styleSrc.length && !allSrc) n += 1;
  if (ui.llmRule && ui.llmRule !== DEFAULT_LLM_RULE) n += 1;
  if (ui.labelSrc && ui.labelSrc !== "all") n += 1;
  if (ui.hasWorks) n += 1;
  return n;
}

function updateActiveFilterCount() {
  const n = countActiveFilters(readUiState());
  el.activeFilterCount.textContent = String(n);
}

function pushUrlState() {
  if (!state.urlReady) return;
  const qs = encodeUrlState(readUiState());
  const url = `${location.pathname}${qs}${location.hash || ""}`;
  history.replaceState(null, "", url);
}

function filteredComposers() {
  const q = foldSearch(el.q.value.trim());
  const sel = {};
  for (const f of FACETS) sel[f.key] = new Set(selectedValues(el[f.key]));
  const pdSel = new Set(selectedValues(el.pd));
  const openSel = new Set(selectedValues(el.open));
  const styleSrcSet = new Set(selectedValues(el.styleSrc));
  const onlyWorks = el.hasWorks.checked;
  const srcMode = el.labelSrc.value;
  const forceSet = sel.force;
  const formSet = sel.form;

  const rows = state.composers.filter((c) => {
    if (q && !c._hay.includes(q)) return false;
    if (onlyWorks && !(c.works_n > 0)) return false;

    for (const f of FACETS) {
      if (f.work || f.key === "style") continue;
      const s = sel[f.key];
      if (!s.size) continue;
      const v = c[f.field];
      if (f.list ? !v.some((x) => s.has(x)) : !s.has(v)) return false;
    }

    if (!composerMatchesStyle(c._stylesBySrc, sel.style, styleSrcSet)) return false;

    if (pdSel.size) {
      const bucket = pdBucket(c.eu_year, state.currentYear);
      if (!pdSel.has(bucket)) return false;
    }

    const workRes = composerMatchesWorkAndOpenFilters(c, state.worksByComposer[c.id], {
      forceSet,
      formSet,
      openSel,
      srcMode,
    });
    c._match_n = workRes.matched.length;
    if (!workRes.ok) return false;
    return true;
  });

  const sort = el.sort.value;
  const asc = el.sortDir.value === "asc";
  const byName = (a, b) => (a.sort || a.name).localeCompare(b.sort || b.name);
  rows.sort((a, b) => {
    if (sort === "name") {
      const d = byName(a, b);
      return asc ? d : -d;
    }
    let d;
    if (sort === "eu_year") d = compareNullable(a.eu_year, b.eu_year, asc);
    else if (sort === "works") d = compareNullable(a.works_n || 0, b.works_n || 0, asc);
    else if (sort === "matching") d = compareNullable(a._match_n || 0, b._match_n || 0, asc);
    else d = compareNullable(a.views, b.views, asc);
    return d || byName(a, b);
  });
  return rows;
}

function formatWorksCell(c, workActive) {
  const total = c.works_n || 0;
  if (!workActive || total === 0) return String(total);
  const n = c._match_n || 0;
  return `<span class="match-n">${n}</span><span class="match-sep">/</span>${total}`;
}

function renderRows() {
  const forceSet = new Set(selectedValues(el.force));
  const formSet = new Set(selectedValues(el.form));
  const openSel = new Set(selectedValues(el.open));
  const srcMode = el.labelSrc.value;
  const workActive = workFilterActive(forceSet, srcMode, formSet, openSel);
  const rows = filteredComposers();
  el.pickMsg.textContent = "";
  el.meta.textContent = `${rows.length.toLocaleString()} of ${state.composers.length.toLocaleString()} composers shown · ${state.manifest.dump_label || "dump " + state.manifest.dump_id}`;
  updateActiveFilterCount();

  if (state.selectedId != null) {
    const stillVisible = rows.some((c) => c.id === state.selectedId);
    if (!stillVisible) {
      state.selectedId = null;
      state.detailForce = "";
      el.announce.textContent = "";
      renderDetail();
    } else {
      state.pickNote = ""; // its match count no longer holds
      syncDetailForceFromFacet();
      renderDetail();
    }
  }

  pushUrlState();

  if (!rows.length) {
    el.rows.innerHTML = `<tr class="empty"><td colspan="4">No composers match these filters. Try “Any” on a facet, or clear the search.</td></tr>`;
    return;
  }
  const year = state.currentYear;
  el.rows.innerHTML = rows
    .map((c) => {
      const active = c.id === state.selectedId;
      const subParts = [];
      const span = lifeSpan(c, "–");
      if (span) subParts.push(escapeHtml(span));
      if (c.scope && c.scope !== "classical_core") subParts.push(escapeHtml(c.scope));
      const warnLabels = qaWarningLabels(c.qa);
      if (warnLabels.length) {
        subParts.push(
          `<span class="qa-flag-note" title="${escapeHtml(warnLabels.join("; "))}">⚑ check data</span>`
        );
      }
      const bucket = pdBucket(c.eu_year, year);
      const euText = liveEuLabel(c.eu_year, year);
      return `<tr data-id="${escapeHtml(c.id)}"${active ? ' class="active"' : ""}>
      <td>
        <button type="button" class="row-btn" aria-pressed="${active}">${escapeHtml(c.name)}</button>
        <span class="sub">${subParts.join(" · ")}</span>
      </td>
      <td><span class="badge ${escapeHtml(bucket)}">${escapeHtml(euText)}</span></td>
      <td class="num">${formatWorksCell(c, workActive)}</td>
      <td class="num">${formatViews(c.views)}</td></tr>`;
    })
    .join("");
}

/** Mirror "Has works for" into the detail works list when a composer is open. */
function syncDetailForceFromFacet() {
  if (state.selectedId == null) return;
  const c = state.composers.find((x) => x.id === state.selectedId);
  if (!c) return;
  const works = state.worksByComposer[c.id] || [];
  const mainForce = selectedValues(el.force);
  const formSet = new Set(selectedValues(el.form));
  const openSel = new Set(selectedValues(el.open));
  const srcMode = el.labelSrc.value;
  if (
    mainForce.length === 1 &&
    works.some((w) => workMatchesFilters(w, new Set([mainForce[0]]), srcMode, { formSet, openSel }))
  ) {
    state.detailForce = mainForce[0];
  } else {
    state.detailForce = "";
  }
}

function formatViews(v) {
  if (v === "" || v == null) return "—";
  const n = Number(v);
  if (!Number.isFinite(n)) return "—";
  if (n >= 1_000_000) return (n / 1_000_000).toFixed(1) + "M";
  if (n >= 1_000) return (n / 1_000).toFixed(0) + "k";
  return String(n);
}

function escapeHtml(s) {
  return String(s)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function imslpStatusText(status) {
  if (!status) return "";
  return IMSLP_STATUS_LABELS[status] || status;
}

function evBadge(label, note, warn) {
  const title = note ? `${note} ${CF_TOOLTIP}` : CF_TOOLTIP;
  return `<span class="ev-badge${warn ? "" : " info"}" title="${escapeHtml(title)}">${escapeHtml(label)}</span>`;
}

function openLicenceBadgeHtml(w) {
  const licences = w.ol || [];
  if (!licences.length) return "";
  const scope = w.os === "composition" ? "music" : w.os === "edition" ? "edition" : "";
  const formats = (w.of || []).filter((f) => f && f !== "pdf");
  const parts = [licences.join(", ")];
  if (scope) parts.push(scope);
  if (formats.length) parts.push(formats.join(", "));
  const label = `Open: ${parts.join(" · ")}`;
  return `<span class="ev-badge info open-lic" title="${escapeHtml(OPEN_LICENCE_TOOLTIP)}">${escapeHtml(label)}</span>`;
}

export function workEvidenceHtml(w, opts = {}) {
  const bits = [];
  const cf = w.cf || [];
  for (const badge of CF_BADGES) {
    if (!badge.tokens.some((t) => cf.includes(t))) continue;
    if (opts?.staleNonPdEu && badge.tokens.includes("nonpd_eu")) {
      const snapshot = opts.dumpYear == null ? "pre-PD snapshot" : `${opts.dumpYear} snapshot`;
      const dumpDate = opts.dumpDate || opts.dumpYear;
      const built = dumpDate ? ` when the dump was built (${dumpDate})` : " when the dump was built";
      const pdDate = opts.euYear == null ? "the composer's EU public-domain date" : `1 January ${opts.euYear}, the composer's EU public-domain date`;
      const title = `IMSLP flagged this work as not PD in the EU${built}, before ${pdDate}. Check the IMSLP page for current status. ${CF_TOOLTIP}`;
      bits.push(`<span class="ev-badge stale" title="${escapeHtml(title)}">${escapeHtml(badge.label)} (${escapeHtml(snapshot)})</span>`);
    } else {
      bits.push(evBadge(badge.label, badge.note, badge.warn));
    }
  }
  if (w.hf === false) {
    bits.push(evBadge("IMSLP: no files", "The IMSLP work page links no score or recording.", false));
  }
  for (const host of w.fh || []) {
    const badge = FILE_HOST_BADGES[host];
    if (badge) bits.push(evBadge(badge.label, badge.note, false));
  }
  const openBadge = openLicenceBadgeHtml(w);
  if (openBadge) bits.push(openBadge);
  if (w.fp != null && w.fp !== "") {
    bits.push(`<span class="pub-year">pub. ${escapeHtml(w.fp)}</span>`);
  }
  return bits.length ? ` ${bits.join(" ")}` : "";
}

function periodChipsHtml(w) {
  const st = w.st || [];
  if (!st.length) return "";
  return st
    .map((p) => `<span class="period-chip" title="IMSLP period">${escapeHtml(p)}</span>`)
    .join("");
}

/** Format IMSLP 'For N players' counts (ints or numeric strings) into a concise label. */
export function formatPlayers(np) {
  const raw = Array.isArray(np) ? np : np != null && np !== "" ? [np] : [];
  if (!raw.length) return "";
  const nums = [];
  const other = [];
  for (const v of raw) {
    const n = Number(v);
    if (Number.isInteger(n) && n > 0) nums.push(n);
    else if (String(v).trim()) other.push(String(v).trim());
  }
  if (!nums.length && !other.length) return "";
  if (other.length) return `${[...nums, ...other].join(", ")} players`;
  const uniq = [...new Set(nums)].sort((a, b) => a - b);
  if (uniq.length === 1) return uniq[0] === 1 ? "1 player" : `${uniq[0]} players`;
  const contiguous = uniq.every((v, i) => i === 0 || v === uniq[i - 1] + 1);
  if (contiguous) return `${uniq[0]}–${uniq[uniq.length - 1]} players`;
  return `${uniq.join(", ")} players`;
}

/** Work-level genre/form and player-count chips. */
export function workMetaChipsHtml(w) {
  const chips = [];
  if (w.gf) {
    chips.push(
      `<span class="work-chip form" title="Genre / form (best-effort IMSLP rule)">${escapeHtml(humanizeGenreForm(w.gf))}</span>`
    );
  }
  const players = formatPlayers(w.np);
  if (players) {
    chips.push(
      `<span class="work-chip players" title="IMSLP 'For N players' tag (instrumental soloists, not voices)">${escapeHtml(players)}</span>`
    );
  }
  return chips.join("");
}

/** Work-level IMSLP librettists / text authors (truncated when long, full list in tooltip). */
export function workLibrettistsHtml(w) {
  const lb = Array.isArray(w.lb) ? w.lb.filter(Boolean) : [];
  if (!lb.length) return "";
  const shown = lb.slice(0, LIBRETTIST_MAX_SHOWN).join("; ");
  const extra = lb.length > LIBRETTIST_MAX_SHOWN ? ` (+${lb.length - LIBRETTIST_MAX_SHOWN} more)` : "";
  const note =
    "Text author(s) / librettist(s) listed on IMSLP — text copyright is separate from the composer's EU PD status.";
  const title = lb.length > LIBRETTIST_MAX_SHOWN ? `${note} Full list: ${lb.join("; ")}` : note;
  return `<span class="work-librettists" title="${escapeHtml(title)}">Text: ${escapeHtml(shown + extra)}</span>`;
}

function qaFlagInfo(flag) {
  return (
    QA_FLAG_META[flag] || {
      label: humanizeGenreForm(flag),
      note: "Data-quality note from the dump build.",
      warn: false,
    }
  );
}

export function qaWarningLabels(qa) {
  if (!Array.isArray(qa) || !qa.length) return [];
  return qa
    .map((f) => qaFlagInfo(f))
    .filter((info) => info.warn)
    .map((info) => info.label);
}

/** Composer-level qa_flags badge strip for the detail pane. */
export function qaFlagsDetailHtml(qa) {
  if (!Array.isArray(qa) || !qa.length) return "";
  const badges = qa
    .filter(Boolean)
    .map((flag) => {
      const info = qaFlagInfo(flag);
      return `<span class="ev-badge${info.warn ? "" : " info"}" title="${escapeHtml(info.note)}">${escapeHtml(info.label)}</span>`;
    })
    .join("");
  if (!badges) return "";
  return `<div class="detail-qa" role="note"><span class="qa-heading">Data notes:</span>${badges}</div>`;
}

/** Wikidata and IMSLP styles; LLM tags have their own block (llmDetailHtml). */
export function styleDetailLine(c) {
  const by = c._stylesBySrc || composerStylesBySource(c, []);
  const parts = [];
  for (const src of STYLE_SRC_ORDER) {
    const vals = by[src] || [];
    if (src === "llm" || !vals.length) continue;
    const labels = vals.map(humanizeStyleTag).join(", ");
    parts.push(`${STYLE_SRC_LABELS[src]}: ${labels}`);
  }
  if (!parts.length) return "";
  return `Style — ${parts.join(" · ")}`;
}

/**
 * Each model's style tags and period, plus the tags the chosen rule keeps.
 * @param {{ ls?: string[], lp?: string, lv?: Array<string[]|null>, lpv?: Array<string|null> }} c
 */
export function llmDetailHtml(c, rule = state.llmRule, policy = state.manifest?.llm_style_policy) {
  const votes = c.lv || [];
  if (!votes.some(Array.isArray)) return "";
  const labellers = policy?.labellers || [];
  const periods = c.lpv || [];
  const ruleDef = llmRules(policy).find((r) => r.value === rule) || llmRules(policy)[0];
  const kept = llmTags(c, ruleDef.value, policy).map(humanizeStyleTag).join(", ") || "none";
  const agreed = ruleDef.value === DEFAULT_LLM_RULE && c.lp ? ` · period: ${humanizeStyleTag(c.lp)}` : "";
  const models = labellers.map((l, i) => {
    let text = "not labelled";
    if (Array.isArray(votes[i])) {
      text = votes[i].map(humanizeStyleTag).join(", ") || "no style tags";
      if (periods[i] != null) text += ` · period: ${periods[i] ? humanizeStyleTag(periods[i]) : "unknown"}`;
    }
    return `<li><span class="llm-model">${escapeHtml(l.name)}</span> ${escapeHtml(text)}</li>`;
  });
  return `<div class="detail-llm">
      <p>LLM style tags (${escapeHtml(ruleDef.title)}): <strong>${escapeHtml(kept)}</strong>${escapeHtml(agreed)}</p>
      <ul>${models.join("")}</ul>
    </div>`;
}

/** Scroll `item` to the upper third of its own scrolling pane, leaving the page alone. */
function scrollWithin(box, item) {
  box.scrollTop += item.getBoundingClientRect().top - box.getBoundingClientRect().top - box.clientHeight / 3;
}

/** Open a random composer (kind "composer") or one of their works (kind "work") from what the filters match. */
function randomPick(kind) {
  const forceSet = new Set(selectedValues(el.force));
  const formSet = new Set(selectedValues(el.form));
  const openSel = new Set(selectedValues(el.open));
  const srcMode = el.labelSrc.value;
  let matches = filteredComposers();
  if (kind === "work") {
    matches = matches.filter((c) => matchingWorksFor(c, forceSet, srcMode, formSet, openSel).length);
  }
  const fame = document.querySelector('input[name="pickFame"]:checked')?.value || "any";
  const pool = pickPool(matches, fame);
  const c = pickRandom(pool, state.pickSeen);
  if (!c) {
    el.pickMsg.textContent = `No ${kind === "work" ? "works" : "composers"} match these filters.`;
    return;
  }
  el.pickMsg.textContent = "";
  state.pickSeen.add(c.id);
  const work =
    kind === "work"
      ? workKey(pickRandom(matchingWorksFor(c, forceSet, srcMode, formSet, openSel)))
      : null;
  const n = matches.length.toLocaleString();
  const from = fame === "lesser" ? `the less-viewed half (${pool.length.toLocaleString()}) of ${n}` : n;
  selectComposer(c.id, { work, note: `Random ${kind} · from ${from} matching composers` });
}

function selectComposer(id, pick = null) {
  const prev = el.rows.querySelector("tr.active");
  if (prev) {
    prev.classList.remove("active");
    prev.querySelector(".row-btn")?.setAttribute("aria-pressed", "false");
  }
  const tr = el.rows.querySelector(`tr[data-id="${CSS.escape(id)}"]`);
  if (tr) {
    tr.classList.add("active");
    tr.querySelector(".row-btn")?.setAttribute("aria-pressed", "true");
  }

  state.selectedId = id;
  state.pickedWork = pick?.work || null;
  state.pickNote = pick?.note || "";
  const c = state.composers.find((x) => x.id === id);
  if (!c) return;
  const works = state.worksByComposer[c.id] || [];
  syncDetailForceFromFacet();
  renderDetail();
  pushUrlState();
  el.announce.textContent = `${pick?.note ? "Random pick: " : ""}${c.name}: ${works.length} IMSLP works`;
  const picked = el.detail.querySelector(".works-list li.picked");
  if (picked) scrollWithin(el.detail, picked);
  if (pick && tr) scrollWithin(el.results, tr);
  if (window.matchMedia("(max-width: 900px)").matches) {
    el.detail.scrollIntoView({ behavior: "smooth", block: "start" });
  } else if (pick?.note) {
    // The buttons sit above the filters panel, so bring the result into view.
    el.detail.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }
}

function renderDetail() {
  const c = state.composers.find((x) => x.id === state.selectedId);
  if (!c) {
    state.pickedWork = null;
    state.pickNote = "";
    el.detail.innerHTML = `<p class="detail-empty">Select a composer to see IMSLP works.</p>`;
    return;
  }
  const works = state.worksByComposer[c.id] || [];
  const pdNote = composerPdCaveatText(c, works, state.manifest, state.currentYear);
  const evidenceOpts = pdNote ? {
    staleNonPdEu: true,
    dumpYear: dumpReferenceYear(state.manifest),
    dumpDate: dumpDateLabel(state.manifest),
    euYear: c.eu_year,
  } : undefined;
  const srcMode = el.labelSrc.value;
  const facetForces = selectedValues(el.force);
  const formSet = new Set(selectedValues(el.form));
  const openSel = new Set(selectedValues(el.open));

  let forceFilter = new Set();
  if (state.detailForce) forceFilter = new Set([state.detailForce]);
  else if (facetForces.length) forceFilter = new Set(facetForces);

  const shown = works.filter((w) => workMatchesFilters(w, forceFilter, srcMode, { formSet, openSel }));
  const picked = state.pickedWork ? shown.find((w) => workKey(w) === state.pickedWork) : null;
  if (!picked) state.pickedWork = null;
  const forForceOptions = works.filter((w) =>
    workMatchesFilters(w, new Set(), srcMode, { formSet, openSel })
  );
  const forces = [...new Set(forForceOptions.map((w) => w.f).filter(Boolean))].sort();
  const forceSelect =
    state.detailForce && forces.includes(state.detailForce) ? state.detailForce : "";

  const links = [];
  if (c.wiki) links.push(`<a href="${escapeHtml(c.wiki)}" target="_blank" rel="noopener">Wikipedia</a>`);
  if (c.wikidata) links.push(`<a href="${escapeHtml(c.wikidata)}" target="_blank" rel="noopener">Wikidata</a>`);
  if (c.imslp) links.push(`<a href="${escapeHtml(c.imslp)}" target="_blank" rel="noopener">IMSLP</a>`);
  if (c.gnd) {
    links.push(`<a href="https://d-nb.info/gnd/${encodeURIComponent(c.gnd)}" target="_blank" rel="noopener" title="Gemeinsame Normdatei (German National Library)">GND</a>`);
  } else if (c.viaf) {
    links.push(`<a href="https://viaf.org/viaf/${encodeURIComponent(c.viaf)}" target="_blank" rel="noopener" title="Virtual International Authority File">VIAF</a>`);
  }
  if (c.ocu) {
    const lic = c.ocl ? ` (${escapeHtml(c.ocl)})` : "";
    links.push(
      `<a href="${escapeHtml(c.ocu)}" target="_blank" rel="noopener" title="${escapeHtml(OPEN_LICENCE_TOOLTIP)}">Open-licence scores${lic}</a>`
    );
  }

  const years = lifeSpan(c, " – ");
  const euDetail = liveEuDetail(c.eu_year, state.currentYear);
  const bucket = pdBucket(c.eu_year, state.currentYear);
  const euBit = ` · ${escapeHtml(euDetail)}`;

  const metaBits = [];
  if (c.imslp_status) {
    metaBits.push(`IMSLP match: ${escapeHtml(imslpStatusText(c.imslp_status))}`);
  }
  const styleLine = styleDetailLine(c);
  if (styleLine) metaBits.push(escapeHtml(styleLine));
  if (c.film) metaBits.push("also film composer");
  const metaLine = metaBits.length
    ? `<p class="detail-meta">${metaBits.join(" · ")}</p>`
    : "";

  let worksBlock;
  if (!works.length) {
    worksBlock = `<p class="detail-empty">No IMSLP works linked in this dump${
      c.imslp ? " — the IMSLP category page may still list scores" : ""
    }.</p>`;
  } else if (!shown.length) {
    const catalogueHint =
      openSel.has("music") && c.ocu
        ? " — see the composer's Open-licence scores link above"
        : "";
    worksBlock = `<p class="detail-empty">No IMSLP works match the current work filters for this composer${catalogueHint}.</p>`;
  } else {
    worksBlock = `
    <p class="force-filter">
      <label for="detailForce">Works (${shown.length}/${works.length})</label>
      <select id="detailForce">
        <option value="">all forces</option>
        ${forces.map((f) => `<option value="${escapeHtml(f)}" ${f === forceSelect ? "selected" : ""}>${escapeHtml(f)}</option>`).join("")}
      </select>
    </p>
    <ul class="works-list">
      ${shown
        .map(
          (w) => `<li${w === picked ? ' class="picked"' : ""}>
            <a href="${escapeHtml(w.u)}" target="_blank" rel="noopener">${escapeHtml(w.t || "Work")}</a>
            <span class="src">${escapeHtml(w.f)}${w.s ? " · " + escapeHtml(w.s) : ""}</span>${workMetaChipsHtml(w)}${periodChipsHtml(w)}${workEvidenceHtml(w, evidenceOpts)}${workLibrettistsHtml(w)}
          </li>`
        )
        .join("")}
    </ul>`;
  }

  el.detail.innerHTML = `
    ${state.pickNote ? `<p class="pick-note">${escapeHtml(state.pickNote)}</p>` : ""}
    <h2>${escapeHtml(c.name)}</h2>
    <p class="years">${years ? escapeHtml(years) + " · " : ""}<span class="badge ${escapeHtml(bucket)}">${escapeHtml(liveEuLabel(c.eu_year, state.currentYear))}</span>${euBit}</p>
    ${pdNote ? `<p class="detail-pd-note" role="note">${escapeHtml(pdNote)}</p>` : ""}
    ${qaFlagsDetailHtml(c.qa)}
    ${metaLine}
    ${llmDetailHtml(c)}
    <div class="detail-links">${links.join("") || "<span>No external links</span>"}</div>
    ${worksBlock}`;
  el.detail.scrollTop = 0;
}

let qTimer = 0;

function syncFiltersPanelOpen(force) {
  if (!el.filtersPanel || !state.filtersMq) return;
  if (force || !el.filtersPanel.dataset.userToggled) {
    el.filtersPanel.open = state.filtersMq.matches;
  }
}

function bindEvents() {
  el.q.addEventListener("input", () => {
    clearTimeout(qTimer);
    qTimer = setTimeout(renderRows, 120);
  });

  el.filtersPanel.addEventListener("toggle", () => {
    el.filtersPanel.dataset.userToggled = "1";
  });

  state.filtersMq = window.matchMedia("(min-width: 901px)");
  syncFiltersPanelOpen(true);
  const onMq = () => {
    delete el.filtersPanel.dataset.userToggled;
    syncFiltersPanelOpen(true);
  };
  if (state.filtersMq.addEventListener) state.filtersMq.addEventListener("change", onMq);
  else state.filtersMq.addListener(onMq);

  document.addEventListener("click", (e) => {
    const toggle = e.target.closest(".hint-toggle");
    if (!toggle) return;
    const id = toggle.getAttribute("aria-controls");
    const hint = id ? document.getElementById(id) : null;
    if (!hint) return;
    const open = toggle.getAttribute("aria-expanded") === "true";
    toggle.setAttribute("aria-expanded", open ? "false" : "true");
    hint.hidden = open;
  });

  const onFilterChange = (e) => {
    if (e.target === el.q) return;
    if (e.target === el.llmRule) applyLlmRule(el.llmRule.value);
    if (e.target.name === "styleSrc") {
      const checked = selectedValues(el.style);
      fillStyleFacet(checked);
    }
    const fs = e.target.closest(".facet");
    if (fs) {
      if (fs.dataset.facet === "pd") updatePdButton();
      else if (fs.dataset.facet === "open") updateOpenButton();
      else if (fs.dataset.facet === "style" && e.target.name === "style") {
        updateFacetButton(FACETS.find((f) => f.key === "style"));
      } else {
        const facet = FACETS.find((f) => f.key === fs.dataset.facet);
        if (facet && e.target.name !== "styleSrc") updateFacetButton(facet);
      }
    }
    renderRows();
  };

  el.filtersPanel.addEventListener("change", onFilterChange);

  el.filtersPanel.addEventListener("click", (e) => {
    const btn = e.target.closest(".facet-clear");
    if (!btn) return;
    const facetEl = btn.closest(".facet");
    if (facetEl.dataset.facet === "pd") {
      setPdFacet([]);
      el.pd.querySelector("input")?.focus();
    } else if (facetEl.dataset.facet === "open") {
      setOpenFacet([]);
      el.open.querySelector("input")?.focus();
    } else {
      const facet = FACETS.find((f) => f.key === facetEl.dataset.facet);
      setFacet(facet, []);
      el[facet.key].querySelector("input")?.focus();
    }
    renderRows();
  });

  el.clearAll.addEventListener("click", () => {
    for (const f of FACETS) setFacet(f, []);
    setPdFacet([]);
    setOpenFacet([]);
    setStyleSrc([...DEFAULT_STYLE_SRC]);
    applyLlmRule(DEFAULT_LLM_RULE);
    fillStyleFacet([]);
    el.q.value = "";
    el.hasWorks.checked = false;
    el.labelSrc.value = "all";
    state.selectedId = null;
    state.detailForce = "";
    renderDetail();
    renderRows();
  });

  el.resetDefaults.addEventListener("click", () => {
    for (const f of FACETS) {
      if (f.key === "style") continue;
      setFacet(f, DEFAULTS[f.key] || []);
    }
    setPdFacet(DEFAULTS.pd);
    setOpenFacet(DEFAULTS.open || []);
    setStyleSrc([...DEFAULT_STYLE_SRC]);
    applyLlmRule(DEFAULT_LLM_RULE);
    fillStyleFacet([]);
    el.q.value = "";
    el.hasWorks.checked = true;
    el.labelSrc.value = "all";
    el.sort.value = "views";
    el.sortDir.value = "desc";
    state.selectedId = null;
    state.detailForce = "";
    renderDetail();
    renderRows();
  });

  el.pickComposer.addEventListener("click", () => randomPick("composer"));
  el.pickWork.addEventListener("click", () => randomPick("work"));

  el.rows.addEventListener("click", (e) => {
    const tr = e.target.closest("tr[data-id]");
    if (tr) selectComposer(tr.dataset.id);
  });

  el.detail.addEventListener("change", (e) => {
    if (e.target.id !== "detailForce") return;
    state.detailForce = e.target.value;
    renderDetail();
    pushUrlState();
    document.getElementById("detailForce")?.focus();
  });
}

async function fetchJson(name) {
  const r = await fetch(new URL(name, DATA_BASE));
  if (!r.ok) throw new Error(`${name}: HTTP ${r.status}`);
  return r.json();
}

function applyPageviewsLabel(label) {
  const text = label ? `Views (${label})` : "Views";
  el.viewsHeader.textContent = text;
  const opt = el.sort.querySelector('option[value="views"]');
  if (opt) opt.textContent = label ? `Pageviews (${label})` : "Pageviews";
}

function computeStyleSrcCoverage(composers) {
  const cov = { wikidata: 0, imslp: 0, llm: 0 };
  for (const c of composers) {
    const by = c._stylesBySrc;
    if (by.wikidata.length) cov.wikidata += 1;
    if (by.imslp.length) cov.imslp += 1;
    if (by.llm.length) cov.llm += 1;
  }
  return cov;
}

async function load() {
  bindElements();
  el.meta.textContent = "Loading dump…";
  const manifest = await fetchJson("manifest.json");
  const files = manifest.files || {};
  const [composers, worksByComposer] = await Promise.all([
    fetchJson(files.composers || "composers.json"),
    fetchJson(files.works_by_composer || "works_by_composer.json"),
  ]);
  state.manifest = manifest;
  const policy = manifest.llm_style_policy;
  state.llmRules = llmRules(policy);
  const allStyleValues = new Set();
  const allFormValues = new Set((manifest.facets?.genre_form || []).filter(Boolean));
  composers.forEach((c) => {
    c._hay = foldSearch([c.name, c.sort, ...(c.aliases || [])].join(" "));
    for (const f of FACETS) {
      if (f.work || f.key === "style") continue;
      if (f.list && !Array.isArray(c[f.field])) c[f.field] = [];
    }
    if (!Array.isArray(c.styles)) c.styles = [];
    const cWorks = worksByComposer[c.id] || [];
    for (const w of cWorks) {
      if (w.gf) allFormValues.add(w.gf);
    }
    c._stylesBySrc = composerStylesBySource(c, cWorks);
    for (const src of STYLE_SRC_ORDER) {
      for (const v of c._stylesBySrc[src]) allStyleValues.add(v);
    }
    // Any rule can surface any model's tag.
    for (const tags of c.lv || []) for (const v of tags || []) allStyleValues.add(v);
  });
  for (const r of state.llmRules) {
    state.llmRuleCounts[r.value] = composers.filter((c) => llmTags(c, r.value, policy).length).length;
  }
  state.composers = composers;
  state.worksByComposer = worksByComposer;
  state.styleVocab = buildStyleVocab(allStyleValues);
  state.formVocab = [...allFormValues].sort((a, b) =>
    humanizeGenreForm(a).localeCompare(humanizeGenreForm(b))
  );
  state.styleSrcCoverage = computeStyleSrcCoverage(composers);

  if (manifest.disclaimer) el.disclaimer.textContent = manifest.disclaimer;
  const pdNotice = newlyPdNoticeText(composers, worksByComposer, manifest, state.currentYear);
  el.stalePdNotice.textContent = pdNotice;
  el.stalePdNotice.hidden = !pdNotice;
  el.dumpLabel.textContent = manifest.dump_label || `dump ${manifest.dump_id}`;
  if (el.euAsOf) el.euAsOf.textContent = `as of ${state.currentYear}`;
  applyPageviewsLabel(manifest.pageviews_window_label || "");

  const facets = manifest.facets || {};
  const allowed = {
    force: new Set(facets.force_family || []),
    form: new Set(state.formVocab),
    cit: new Set(facets.citizenship_iso || []),
    style: new Set(state.styleVocab),
    ids: new Set(composers.map((c) => c.id)),
    llmRules: new Set(state.llmRules.map((r) => r.value)),
  };

  const fromUrl = decodeUrlState(location.search, allowed);
  const init = fromUrl.useDefaults ? { ...DEFAULTS, styleSrc: [...DEFAULT_STYLE_SRC] } : fromUrl;

  setLlmRule(init.llmRule || DEFAULT_LLM_RULE);
  fillLlmRule(state.llmRule);
  fillStyleSrc(init.styleSrc || [...DEFAULT_STYLE_SRC]);

  for (const f of FACETS) {
    if (f.key === "style") {
      const preferred = init.style || [];
      fillStyleFacet(preferred.filter((v) => state.styleVocab.includes(v)));
      continue;
    }
    if (f.key === "form") {
      const preferred = init.form || [];
      fillFormFacet(preferred.filter((v) => state.formVocab.includes(v)));
      continue;
    }
    const values = facetValuesFromManifest(f, facets);
    const preferred = init[f.key] || [];
    fillFacet(
      f,
      values,
      preferred.filter((v) => values.includes(v))
    );
  }
  fillPdFacet((init.pd || []).filter((v) => PD_VALUES.has(v)));
  fillOpenFacet((init.open || []).filter((v) => OPEN_VALUES.has(v)));

  el.q.value = init.q || "";
  el.labelSrc.value = init.labelSrc || "all";
  el.sort.value = init.sort || "views";
  el.sortDir.value = init.sortDir || "desc";
  el.hasWorks.checked = init.hasWorks !== false;

  bindEvents();
  state.urlReady = true;
  renderRows();

  if (init.id && allowed.ids.has(init.id)) {
    selectComposer(init.id, init.work ? { work: init.work } : null);
  }
}

if (typeof document !== "undefined") {
  load().catch((err) => {
    console.error(err);
    if (el.meta) {
      el.meta.textContent =
        "Failed to load viewer data. Serve this folder over HTTP (GitHub Pages or a local static server).";
    }
  });
}
