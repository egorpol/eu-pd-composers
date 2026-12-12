"""Verify year rollover and IMSLP evidence badges in the viewer's ESM module."""

import json
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is needed for viewer tests")
def test_viewer_pd_rollover(tmp_path):
    app = tmp_path / "app.mjs"
    app.write_text((Path(__file__).resolve().parents[1] / "viewer/app.js").read_text())
    code = "import * as app from " + json.dumps(app.as_uri()) + ";\n" + r"""
        import assert from 'node:assert/strict';
        const { dumpReferenceYear, dumpDateLabel, isNewlyPdSinceDump, newlyPdNoticeText,
                composerPdCaveatText, workEvidenceHtml } = app;
        const manifest = {created_at_utc: '2040-08-03T03:04:05Z'};
        assert.equal(dumpReferenceYear(manifest), 2040);
        assert.equal(dumpReferenceYear({...manifest, pd_reference_year: 2039}), 2039);
        for (const bad of [Infinity, NaN, 2040.5, '2039', null]) {
          assert.equal(dumpReferenceYear({...manifest, pd_reference_year: bad}), 2040);
        }
        assert.equal(dumpReferenceYear({created_at_utc: 'undated'}), null);
        assert.equal(dumpDateLabel(manifest), '2040-08-03');
        assert.equal(dumpDateLabel({pd_reference_year: 2039}), '2039');
        assert.equal(dumpDateLabel({}), '');
        assert(isNewlyPdSinceDump('2041', 2040, 2041));
        assert(isNewlyPdSinceDump(2041, 2040, 2043));
        for (const euYear of ['', ' ', null, undefined, Infinity, NaN, 2040, 2042]) {
          assert(!isNewlyPdSinceDump(euYear, 2040, 2041));
        }
        for (const [dump, current] of [[2040, 2039], [2040, 2040], [2040, 2041.5], [null, 2041],
                                       ['2040', 2041], [2040, '2041'], [2040, Infinity]]) {
          assert(!isNewlyPdSinceDump(2041, dump, current));
        }

        const composers = [{id: 'A', eu_year: 2041}, {id: 'B', eu_year: 2042}, {id: 'C', eu_year: 2040}];
        const work = {cf: ['nonpd_eu', 'nonpd_us', 'wima', 'pro_licensed', 'pd_us_only'],
                      hf: false, fh: ['us'], ol: ['CC-BY-4.0'], os: 'edition', fp: 1940};
        const works = {A: [work, {}], B: [{}], C: [{cf: ['nonpd_eu']}]};
        for (const current of [2039, 2040]) {
          assert.equal(newlyPdNoticeText(composers, works, manifest, current), '');
          assert.equal(composerPdCaveatText(composers[0], works.A, manifest, current), '');
        }
        assert.equal(newlyPdNoticeText([composers[2]], works, manifest, 2041), '');
        assert.match(newlyPdNoticeText(composers, works, manifest, 2041),
                     /Public Domain Day 2041 \(died 1970\).*1 composer.*2040-08-03.*1 of their 2 works.*“not PD in EU”.*2040 snapshot.*Check IMSLP directly/);
        assert.match(newlyPdNoticeText(composers, works, manifest, 2042),
                     /2041–2042.*2 composers.*1 of their 3 works/);
        assert.equal(newlyPdNoticeText(composers, works, {...manifest, pd_reference_year: 2041}, 2041), '');
        assert.doesNotMatch(newlyPdNoticeText(composers, {}, manifest, 2042), /not PD in EU/);
        assert.match(composerPdCaveatText(composers[0], works.A, manifest, 2041),
                     /1 January 2041.*2040-08-03.*“not PD in EU” badge below \(1 of 2 works\) comes from the 2040 snapshot.*Check IMSLP directly/);
        assert.match(composerPdCaveatText(composers[0], [work], manifest, 2041),
                     /“not PD in EU” badge below \(1 of 1 work\) comes from the 2040 snapshot/);
        assert.match(composerPdCaveatText(composers[0], [work, work], manifest, 2041),
                     /“not PD in EU” badges below \(2 of 2 works\) come from the 2040 snapshot/);
        assert.match(composerPdCaveatText(composers[1], works.B, manifest, 2042),
                     /IMSLP rights flags below come from the 2040 snapshot/);
        assert.doesNotMatch(composerPdCaveatText(composers[1], works.B, manifest, 2042), /0 of/);
        assert.match(composerPdCaveatText(composers[1], [], manifest, 2042),
                     /IMSLP data here comes from the 2040 snapshot/);
        assert.doesNotMatch(composerPdCaveatText(composers[1], [], manifest, 2042), /badges below/);
        assert.equal(composerPdCaveatText(composers[2], works.C, manifest, 2042), '');

        const normal = workEvidenceHtml(work);
        assert.equal(workEvidenceHtml(work, {}), normal);
        assert.equal(workEvidenceHtml(work, {staleNonPdEu: false}), normal);
        const stale = workEvidenceHtml(work, {
          staleNonPdEu: true, dumpYear: 2040, dumpDate: '2040-08-03', euYear: 2041,
        });
        assert.match(stale, /class="ev-badge stale" title="[^"]*2040-08-03[^"]*1 January 2041[^"]*Check the IMSLP page[^"]*not a legal determination[^"]*">IMSLP: not PD in EU \(2040 snapshot\)/);
        const withoutEuBadge = (html) => html.replace(/<span[^>]*>IMSLP: not PD in EU[^<]*<\/span>/, '');
        assert.equal(withoutEuBadge(stale), withoutEuBadge(normal));
        assert.match(workEvidenceHtml(work, {staleNonPdEu: true}), /IMSLP: not PD in EU \(pre-PD snapshot\)/);
    """
    subprocess.run(["node", "--input-type=module", "-e", code], check=True, capture_output=True, text=True)
