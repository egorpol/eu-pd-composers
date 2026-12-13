"""Tests for viewer GDPR self-hosted fonts, diacritic search, Open licence alignment,
Genre/form replacement of Scope, and surfaced work/composer metadata."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from common import QA_FLAG_ORDER

REPO = Path(__file__).resolve().parents[1]
VIEWER = REPO / "viewer"


def _run_node(tmp_path: Path, body: str) -> str:
    app = tmp_path / "app.mjs"
    app.write_text((VIEWER / "app.js").read_text(encoding="utf-8"), encoding="utf-8")
    code = f"import * as app from {json.dumps(app.as_uri())};\n" + body
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", code],
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout


def test_viewer_has_no_external_fonts_and_ships_local_woff2():
    html = (VIEWER / "index.html").read_text(encoding="utf-8")
    css = (VIEWER / "styles.css").read_text(encoding="utf-8")

    # Zero third-party font requests (GDPR) in HTML and CSS.
    for text in (html, css):
        assert "fonts.googleapis.com" not in text
        assert "fonts.gstatic.com" not in text
    assert not re.search(r"<link\b[^>]*https?://", html, flags=re.IGNORECASE)
    assert not re.search(r"@import\b", css, flags=re.IGNORECASE)
    assert not re.search(r"url\(\s*['\"]?https?://", css, flags=re.IGNORECASE)

    # Every local font URL in CSS resolves to a genuine WOFF2 file in viewer/fonts/.
    font_urls = re.findall(r'url\("([^"]+\.woff2)"\)', css)
    assert len(font_urls) >= 4
    for rel in font_urls:
        font_path = VIEWER / rel
        assert font_path.is_file(), f"Missing font file: {font_path}"
        assert font_path.read_bytes()[:4] == b"wOF2", f"Invalid WOFF2 magic in {font_path}"

    # SIL OFL 1.1 license notices ship alongside the fonts.
    assert (VIEWER / "fonts" / "OFL-Fraunces.txt").is_file()
    assert (VIEWER / "fonts" / "OFL-IBMPlexSans.txt").is_file()


def test_viewer_replaces_scope_facet_with_genre_form():
    html = (VIEWER / "index.html").read_text(encoding="utf-8")
    assert 'data-facet="scope"' not in html
    assert 'id="scope"' not in html
    assert 'data-facet="form"' in html
    assert 'id="form"' in html


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is needed for viewer tests")
def test_diacritic_search_and_r021_accented_names(tmp_path):
    composers_path = VIEWER / "data" / "composers.json"
    _run_node(
        tmp_path,
        f"""
        import assert from 'node:assert/strict';
        import fs from 'node:fs';
        const {{ foldSearch, matchesQuery }} = app;

        assert.equal(foldSearch('Antonín Dvořák'), 'antonin dvorak');
        assert.equal(foldSearch('Béla Bartók'), 'bela bartok');
        assert.equal(foldSearch('Arvo Pärt'), 'arvo part');
        assert.equal(foldSearch('Witold Lutosławski'), 'witold lutoslawski');
        assert.equal(foldSearch('Bent Sørensen'), 'bent sorensen');
        assert.equal(foldSearch('Richard Strauß'), 'richard strauss');
        assert.equal(foldSearch('Đorđević'), 'dordevic');
        assert.equal(foldSearch('Camille Saint-Saëns'), 'camille saint-saens');
        assert.equal(foldSearch('Nguyễn Văn Quỳ'), 'nguyen van quy');
        assert.equal(foldSearch('İstanbul ı'), 'istanbul i');

        const dvorak = {{ name: 'Antonín Dvořák', sort: 'Dvořák, Antonín', aliases: [] }};
        assert.equal(matchesQuery(dvorak, 'dvorak'), true);
        assert.equal(matchesQuery(dvorak, 'Dvořák'), true);
        assert.equal(matchesQuery(dvorak, 'ANTONIN DVORAK'), true);
        assert.equal(matchesQuery(dvorak, 'bartok'), false);
        assert.equal(matchesQuery(dvorak, ''), true);

        const luto = {{ name: 'Witold Lutosławski', sort: '', aliases: [] }};
        assert.equal(matchesQuery(luto, 'lutoslawski'), true);
        assert.equal(matchesQuery(luto, 'Lutosławski'), true);

        // Real exported viewer data: every composer matches their ASCII-folded display name.
        const composers = JSON.parse(fs.readFileSync({json.dumps(str(composers_path))}, 'utf8'));
        let accented = 0;
        for (const c of composers) {{
          const folded = foldSearch(c.name);
          if (folded !== c.name.toLowerCase()) accented += 1;
          c._hay = foldSearch([c.name, c.sort, ...(c.aliases || [])].join(' '));
          assert.equal(matchesQuery(c, folded), true, `Failed ASCII query for ${{c.name}}`);
        }}
        assert(accented >= 500, `Expected >=500 folded names, got ${{accented}}`);
        """,
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is needed for viewer tests")
def test_open_licence_and_genre_form_alignment(tmp_path):
    works_path = VIEWER / "data" / "works_by_composer.json"
    _run_node(
        tmp_path,
        f"""
        import assert from 'node:assert/strict';
        import fs from 'node:fs';
        const {{
          workMatchesOpenLicence,
          workMatchesFilters,
          workFilterActive,
          composerMatchesWorkAndOpenFilters,
          encodeUrlState,
          decodeUrlState,
          humanizeGenreForm,
        }} = app;

        const wOpenEdOrch = {{ f: 'orchestral', s: 'imslp_tags', gf: 'symphony', os: 'edition' }};
        const wClosedPiano = {{ f: 'piano_solo', s: 'imslp_tags', gf: 'sonata' }};
        const wOpenCompPiano = {{ f: 'piano_solo', s: 'imslp_tags', gf: 'sonata', os: 'composition' }};
        const wOpenEdPiano = {{ f: 'piano_solo', s: 'imslp_tags', gf: 'etude', os: 'edition' }};

        assert.equal(workMatchesOpenLicence(wOpenCompPiano, new Set(['music'])), true);
        assert.equal(workMatchesOpenLicence(wOpenEdOrch, new Set(['music'])), false);
        assert.equal(workMatchesOpenLicence(wOpenEdOrch, new Set(['edition'])), true);
        assert.equal(workMatchesOpenLicence(wClosedPiano, new Set(['edition'])), false);
        assert.equal(workMatchesOpenLicence(wClosedPiano, new Set()), true);

        // Open licence + force must match on the SAME work, not separate works of one composer.
        const mixed = composerMatchesWorkAndOpenFilters(
          {{ id: 'Q1' }},
          [wOpenEdOrch, wClosedPiano],
          {{ forceSet: new Set(['piano_solo']), openSel: new Set(['edition']) }}
        );
        assert.equal(mixed.ok, false);
        assert.deepEqual(mixed.matched, []);

        const aligned = composerMatchesWorkAndOpenFilters(
          {{ id: 'Q2' }},
          [wOpenEdOrch, wClosedPiano, wOpenEdPiano],
          {{ forceSet: new Set(['piano_solo']), openSel: new Set(['edition']) }}
        );
        assert.equal(aligned.ok, true);
        assert.deepEqual(aligned.matched, [wOpenEdPiano]);

        // Composer open-licence catalogue (c.ocu) satisfies Open licence: music when no IMSLP axis is active.
        const catOnly = composerMatchesWorkAndOpenFilters(
          {{ id: 'Q3', ocu: 'https://example.org/scores' }},
          [],
          {{ openSel: new Set(['music']) }}
        );
        assert.equal(catOnly.ok, true);
        assert.deepEqual(catOnly.matched, []);

        // Adding a force/form axis requires a matching IMSLP work (c.ocu alone cannot match piano_solo).
        const catWithForce = composerMatchesWorkAndOpenFilters(
          {{ id: 'Q3', ocu: 'https://example.org/scores' }},
          [],
          {{ forceSet: new Set(['piano_solo']), openSel: new Set(['music']) }}
        );
        assert.equal(catWithForce.ok, false);

        // c.ocu does not satisfy Open licence: edition.
        const catEdition = composerMatchesWorkAndOpenFilters(
          {{ id: 'Q3', ocu: 'https://example.org/scores' }},
          [],
          {{ openSel: new Set(['edition']) }}
        );
        assert.equal(catEdition.ok, false);

        // Genre/form filters works cleanly.
        assert.equal(
          workMatchesFilters(wOpenEdPiano, new Set(), 'all', {{ formSet: new Set(['etude']), openSel: new Set(['edition']) }}),
          true
        );
        assert.equal(
          workMatchesFilters(wOpenEdPiano, new Set(), 'all', {{ formSet: new Set(['sonata']), openSel: new Set(['edition']) }}),
          false
        );

        assert.equal(workFilterActive(new Set(), 'all', new Set(), new Set()), false);
        assert.equal(workFilterActive(new Set(), 'all', new Set(['sonata']), new Set()), true);
        assert.equal(workFilterActive(new Set(), 'all', new Set(), new Set(['edition'])), true);

        // URL round-trip for form= and graceful ignore of legacy scope=.
        const qs = encodeUrlState({{ form: ['sonata', 'symphony'], open: ['edition'] }});
        assert.match(qs, /form=sonata%2Csymphony/);
        assert.doesNotMatch(qs, /scope=/);
        const decoded = decodeUrlState('?v=1&scope=classical_core&form=sonata,bogus&open=edition', {{
          form: new Set(['sonata', 'symphony']),
        }});
        assert.deepEqual(decoded.form, ['sonata']);
        assert.deepEqual(decoded.open, ['edition']);
        assert.equal('scope' in decoded, false);

        assert.equal(humanizeGenreForm('string_quartet'), 'String quartet');
        assert.equal(humanizeGenreForm('overture_tone_poem'), 'Overture / tone poem');
        assert.equal(humanizeGenreForm('custom_new_form'), 'Custom new form');

        // Real exported viewer data: Open-licence edition + piano_solo aligns on the same work
        // (computed independently from the snapshot so future dumps like r022 keep passing).
        const worksByComposer = JSON.parse(fs.readFileSync({json.dumps(str(works_path))}, 'utf8'));
        let expectedAligned = 0;
        let misalignedOldRule = 0;
        let actualAligned = 0;
        for (const [cid, list] of Object.entries(worksByComposer)) {{
          const hasAligned = list.some((w) => w.f === 'piano_solo' && w.os === 'edition');
          const hasBothSeparate =
            list.some((w) => w.f === 'piano_solo') && list.some((w) => w.os === 'edition');
          if (hasAligned) expectedAligned += 1;
          if (hasBothSeparate) misalignedOldRule += 1;
          const res = composerMatchesWorkAndOpenFilters(
            {{ id: cid }},
            list,
            {{ forceSet: new Set(['piano_solo']), openSel: new Set(['edition']) }}
          );
          if (res.ok) {{
            actualAligned += 1;
            assert(res.matched.length > 0);
            assert(res.matched.every((w) => w.f === 'piano_solo' && w.os === 'edition'));
          }}
        }}
        assert(expectedAligned > 0);
        assert.equal(actualAligned, expectedAligned);
        assert(actualAligned < misalignedOldRule, 'Expected aligned filter to exclude cross-work false matches');
        """,
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is needed for viewer tests")
def test_surfaced_metadata_helpers_and_qa_flag_coverage(tmp_path):
    _run_node(
        tmp_path,
        f"""
        import assert from 'node:assert/strict';
        const {{
          QA_FLAG_META,
          formatPlayers,
          workMetaChipsHtml,
          workLibrettistsHtml,
          qaFlagsDetailHtml,
          qaWarningLabels,
        }} = app;

        // Every canonical QA flag in scripts/common.py has viewer metadata.
        const canonical = {json.dumps(list(QA_FLAG_ORDER))};
        for (const flag of canonical) {{
          assert(flag in QA_FLAG_META, `Missing QA_FLAG_META entry for ${{flag}}`);
          assert(QA_FLAG_META[flag].label && QA_FLAG_META[flag].note);
        }}

        assert.equal(formatPlayers([1]), '1 player');
        assert.equal(formatPlayers([2]), '2 players');
        assert.equal(formatPlayers([1, 2]), '1–2 players');
        assert.equal(formatPlayers([1, 2, 3, 4, 5]), '1–5 players');
        assert.equal(formatPlayers([1, 3]), '1, 3 players');
        assert.equal(formatPlayers([4, 2]), '2, 4 players');
        assert.equal(formatPlayers([]), '');
        assert.equal(formatPlayers(null), '');

        const chips = workMetaChipsHtml({{ gf: 'string_quartet', np: [4] }});
        assert.match(chips, /class="work-chip form"[^>]*>String quartet<\\/span>/);
        assert.match(chips, /class="work-chip players"[^>]*instrumental soloists[^>]*>4 players<\\/span>/);
        assert.equal(workMetaChipsHtml({{}}), '');

        const lbShort = workLibrettistsHtml({{ lb: ['Goethe, Johann Wolfgang von', 'Heine, Heinrich'] }});
        assert.match(lbShort, /Text: Goethe, Johann Wolfgang von; Heine, Heinrich<\\/span>/);
        assert.match(lbShort, /text copyright is separate/);
        assert.doesNotMatch(lbShort, /more\\)/);

        const lbLong = workLibrettistsHtml({{ lb: ['A <x>', 'B & C', 'D "e"', 'F'] }});
        assert.match(lbLong, /Text: A &lt;x&gt;; B &amp; C \\(\\+2 more\\)<\\/span>/);
        assert.match(lbLong, /Full list: A &lt;x&gt;; B &amp; C; D &quot;e&quot;; F/);
        assert.equal(workLibrettistsHtml({{}}), '');

        const qaHtml = qaFlagsDetailHtml(['gnd_death_conflict', 'list_years_conflict', 'future_flag']);
        assert.match(qaHtml, /class="detail-qa"/);
        assert.match(qaHtml, /class="ev-badge" title="German National Library[^>]*>GND death-year conflict<\\/span>/);
        assert.match(qaHtml, /class="ev-badge info" title="Birth or death year[^>]*>Wikipedia list vs Wikidata year conflict<\\/span>/);
        assert.match(qaHtml, /class="ev-badge info"[^>]*>Future flag<\\/span>/);
        assert.equal(qaFlagsDetailHtml([]), '');

        assert.deepEqual(
          qaWarningLabels(['gnd_death_conflict', 'list_years_conflict', 'manual_override']),
          ['GND death-year conflict']
        );
        assert.deepEqual(qaWarningLabels(['list_years_conflict', 'manual_override']), []);
        """,
    )
