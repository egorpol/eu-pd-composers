"""Agreement metrics on a tiny fixture with known values."""

from __future__ import annotations

import json

import pandas as pd
import pytest

import style_agreement as sa


def test_jaccard_and_kappa_basics():
    assert sa.jaccard(["a", "b"], ["b", "c"]) == 1 / 3
    assert sa.jaccard([], []) == 1.0
    assert sa.jaccard(["a"], []) == 0.0
    # Perfect agreement
    assert sa.cohens_kappa([("x", "x"), ("y", "y"), ("x", "x")]) == 1.0
    # Chance-level-ish: always predict majority
    pairs = [("a", "a"), ("a", "b"), ("a", "a"), ("a", "b")]
    k = sa.cohens_kappa(pairs)
    assert k is not None
    assert -1.0 <= k <= 1.0


def test_micro_pr_known():
    preds = [{"romantic"}, {"modern", "serialism"}]
    refs = [{"romantic", "national_folk"}, {"modern"}]
    # tp: romantic + modern = 2; fp: serialism = 1; fn: national_folk = 1
    prec, rec, f1 = sa.micro_pr(preds, refs)
    assert prec == 2 / 3
    assert rec == 2 / 3
    assert abs(f1 - 2 / 3) < 1e-9


def test_dominant_imslp_period_ties():
    assert sa.dominant_imslp_period(["Romantic", "Romantic", "Modern"]) == {"romantic"}
    assert sa.dominant_imslp_period(["Romantic", "Modern"]) == {"romantic", "modern"}
    assert sa.dominant_imslp_period(["Romántico"]) == {"romantic"}
    assert sa.dominant_imslp_period([]) == set()


def test_build_report_fixture():
    composers = pd.DataFrame(
        [
            {
                "composer_id": "Q1",
                "style_tags": "serialism|avant_garde",
                "style_tags_src": "wikidata",
            },
            {
                "composer_id": "Q2",
                "style_tags": "",
                "style_tags_src": "",
            },
            {
                "composer_id": "Q3",
                "style_tags": "minimalism",
                "style_tags_src": "wikidata",
            },
        ]
    )
    works = pd.DataFrame(
        [
            {"composer_id": "Q1", "imslp_style": "Modern"},
            {"composer_id": "Q1", "imslp_style": "Modern"},
            {"composer_id": "Q1", "imslp_style": "Early 20th century"},
            {"composer_id": "Q2", "imslp_style": "Romantic"},
            {"composer_id": "Q3", "imslp_style": "Modern"},
            {"composer_id": "Q3", "imslp_style": "Romantic"},  # tie
        ]
    )
    ledger = [
        {
            "composer_id": "Q1",
            "model": "mA",
            "condition": "closed",
            "prompt_version": "style-v1",
            "styles": ["serialism"],
            "primary_period": "modern",
            "confidence": "high",
        },
        {
            "composer_id": "Q2",
            "model": "mA",
            "condition": "closed",
            "prompt_version": "style-v1",
            "styles": [],
            "primary_period": "unknown",
            "confidence": "low",
        },
        {
            "composer_id": "Q3",
            "model": "mA",
            "condition": "closed",
            "prompt_version": "style-v1",
            "styles": ["minimalism"],
            "primary_period": "modern",
            "confidence": "medium",
        },
        {
            "composer_id": "Q1",
            "model": "mA",
            "condition": "grounded",
            "prompt_version": "style-v2",
            "styles": ["serialism", "avant_garde"],
            "primary_period": "modern",
            "confidence": "high",
        },
        {
            "composer_id": "Q1",
            "model": "mB",
            "condition": "closed",
            "prompt_version": "style-v1",
            "styles": ["avant_garde"],
            "primary_period": "early_20th_century",
            "confidence": "medium",
        },
    ]
    report = sa.build_report(ledger, composers, works)
    assert "ground truth" in report["disclaimer"].lower() or "Not ground" in report["disclaimer"] or "no source is ground truth" in report["disclaimer"].lower()

    closed_a = next(
        r for r in report["per_model_condition"] if r["model"] == "mA" and r["condition"] == "closed@style-v1"
    )
    assert closed_a["coverage_n"] == 3
    assert closed_a["abstain_n"] == 1
    # Wikidata refs: Q1 and Q3
    assert closed_a["wikidata"]["n"] == 2
    # Q1: {serialism} vs {serialism, avant_garde} → 1/2; Q3: perfect → 1
    assert abs(closed_a["wikidata"]["mean_jaccard"] - 0.75) < 1e-9
    # IMSLP: Q1 modern in {modern} → hit; Q2 abstain period skipped; Q3 modern in {modern,romantic} → hit
    assert closed_a["imslp_primary_period"]["n"] == 2
    assert closed_a["imslp_primary_period"]["n_ties"] == 1
    assert closed_a["imslp_primary_period"]["accuracy"] == 1.0

    # inter-model on closed for Q1
    im = next(r for r in report["inter_model"] if r["condition"] == "closed@style-v1")
    assert im["n"] == 1
    assert im["mean_jaccard_styles"] == 0.0  # serialism vs avant_garde

    cvg = next(r for r in report["closed_vs_grounded"] if r["model"] == "mA")
    assert cvg["n"] == 1
    assert (cvg["closed"], cvg["grounded"]) == ("closed@style-v1", "grounded@style-v2")
    assert cvg["mean_jaccard_styles"] == 0.5  # {serialism} vs {serialism, avant_garde}

    md = sa.render_markdown(report)
    assert "Wikidata" in md
    assert "IMSLP" in md
    assert "not ground truth" in md.lower() or "Not ground truth" in md


def test_pair_agreement_counts_both_abstain_separately():
    a = {
        "Q1": {"styles": [], "primary_period": "unknown"},
        "Q2": {"styles": ["romantic"], "primary_period": "romantic"},
        "Q3": {"styles": ["baroque"], "primary_period": "baroque"},
    }
    b = {
        "Q1": {"styles": [], "primary_period": "unknown"},
        "Q2": {"styles": ["romantic"], "primary_period": "romantic"},
        "Q3": {"styles": [], "primary_period": "unknown"},
    }
    out = sa.pair_agreement(a, b, ["Q1", "Q2", "Q3"])
    assert out["n"] == 3
    assert out["n_both_abstain_styles"] == 1
    assert out["n_styles_labelled"] == 2
    assert out["mean_jaccard_styles"] == 0.5  # Q2 = 1.0, Q3 = 0.0; Q1 not scored
    assert out["n_period_known"] == 1


def test_build_report_splits_codex_efforts():
    composers = pd.DataFrame([{"composer_id": "Q1", "style_tags": "", "style_tags_src": ""}])
    works = pd.DataFrame(columns=["composer_id", "imslp_style"])
    base = {"composer_id": "Q1", "condition": "closed", "prompt_version": "style-v1",
            "model": "gpt-x", "styles": ["romantic"], "primary_period": "romantic", "confidence": "high"}
    ledger = [{**base, "effort": "low"}, {**base, "effort": "medium"}]
    report = sa.build_report(ledger, composers, works)
    assert {r["model"] for r in report["per_model_condition"]} == {"gpt-x@low", "gpt-x@medium"}


def test_krippendorff_alpha_matches_pairwise_definition():
    a, b, ab, c = frozenset("a"), frozenset("b"), frozenset("ab"), frozenset("c")
    units = [[ab, a], [a, a, c], [b], [c, ab, b]]
    values = [v for u in units if len(u) >= 2 for v in u]
    n = len(values)
    d = sa.masi_distance
    observed = sum(
        sum(d(x, y) for i, x in enumerate(u) for j, y in enumerate(u) if i != j) / (len(u) - 1)
        for u in units
        if len(u) >= 2
    ) / n
    expected = sum(d(x, y) for i, x in enumerate(values) for j, y in enumerate(values) if i != j) / (n * (n - 1))
    assert sa.krippendorff_alpha(units, d) == pytest.approx(1 - observed / expected)


def test_build_three_way_shared_inputs_and_votes():
    composers = pd.DataFrame(
        [
            {"composer_id": "Q1", "style_tags": "serialism", "style_tags_src": "wikidata"},
            {"composer_id": "Q2", "style_tags": "", "style_tags_src": ""},
            {"composer_id": "Q3", "style_tags": "", "style_tags_src": ""},
        ]
    )
    works = pd.DataFrame(columns=["composer_id", "imslp_style"])
    haiku, sol, grok = ("claude-haiku-5-5", "low"), ("gpt-6.1-sol", "low"), ("grok-4.7-low", "")

    def row(cid, labeller, styles, record="r020"):
        return {"composer_id": cid, "condition": "grounded", "prompt_version": "style-v2",
                "model": labeller[0], "effort": labeller[1], "input_hash": f"{cid}-{record}",
                "styles": styles, "primary_period": "modern" if styles else "unknown", "confidence": "high"}

    ledger = [
        row("Q1", haiku, ["serialism"]), row("Q1", sol, ["serialism", "avant_garde"]),
        row("Q1", grok, ["avant_garde"]),
        row("Q2", haiku, []), row("Q2", sol, ["romantic"]), row("Q2", grok, ["romantic"]),
        # Grok saw an older input for Q3, so Q3 is left out.
        row("Q3", haiku, ["baroque"]), row("Q3", sol, ["baroque"]), row("Q3", grok, ["baroque"], "r014"),
    ]
    report = sa.build_three_way(ledger, composers, works, conditions=("grounded@style-v2",))
    (c,) = report["conditions"]
    assert (c["n_labelled_by_any"], c["n_shared"], c["n_left_out"]) == (3, 2, 1)
    assert c["per_labeller"][0]["abstain_n"] == 1  # Haiku on Q2
    assert c["per_labeller"][0]["wikidata"]["micro_f1"] == 1.0  # Q1: {serialism} vs {serialism}

    votes = {(v["rule"], tuple(v["members"])): v for v in c["votes"]}
    viewer = votes[("2 of 2", sa.VIEWER_CONSENSUS)]
    assert viewer["viewer_policy"] and viewer["covered_n"] == 2  # Q1 avant_garde, Q2 romantic
    assert not votes[("2 of 2", ("claude-haiku-5-5@low", "gpt-6.1-sol@low"))]["viewer_policy"]
    two_of_three = votes[("2 of 3", sa.THREE_WAY_LABELLERS)]
    assert two_of_three["covered_n"] == 2
    # Q1 vote {serialism, avant_garde} vs Wikidata {serialism}
    assert (two_of_three["wikidata"]["micro_precision"], two_of_three["wikidata"]["micro_recall"]) == (0.5, 1.0)
    assert votes[("3 of 3", sa.THREE_WAY_LABELLERS)]["covered_n"] == 0
    assert votes[("1 of 3", sa.THREE_WAY_LABELLERS)]["covered_n"] == 2

    # Q1 has three answers, Q2 two (Haiku abstained).
    assert c["alpha_styles"]["units"] == 2 and c["alpha_primary_period"]["units"] == 2
    assert "(viewer default)" in sa.render_three_way_markdown(report)


def test_lenient_imslp_and_wikidata_in_vocab_and_sensitivity():
    composers = pd.DataFrame(
        [
            {"composer_id": "Q1", "style_tags": "serialism", "style_tags_src": "wikidata"},
            {"composer_id": "Q2", "style_tags": "", "style_tags_src": ""},
            {"composer_id": "Q3", "style_tags": "", "style_tags_src": ""},
        ]
    )
    works = pd.DataFrame(
        [
            {"composer_id": "Q1", "imslp_style": "Modern"},
            {"composer_id": "Q2", "imslp_style": "Romantic"},
        ]
    )
    haiku, sol, grok, neon = (
        ("claude-haiku-5-5", "low"),
        ("gpt-6.1-sol", "low"),
        ("grok-4.7-low", ""),
        ("gemini-4-neon", "xhigh"),
    )

    def mk(cid, lab, cond, pv, styles, period):
        return {
            "composer_id": cid,
            "condition": cond,
            "prompt_version": pv,
            "model": lab[0],
            "effort": lab[1],
            "input_hash": f"{cid}-{pv}",
            "styles": styles,
            "primary_period": period,
            "confidence": "high",
        }

    ledger = []
    for cond, pv in (("closed", "style-v1"), ("grounded", "style-v2")):
        # Q1: Neon emits serialism + modern (modern is outside the 13-slug Wikidata crosswalk)
        ledger.extend([
            mk("Q1", haiku, cond, pv, ["serialism"], "modern"),
            mk("Q1", sol, cond, pv, ["serialism", "modern"], "modern"),
            mk("Q1", grok, cond, pv, ["serialism"], "modern"),
            mk("Q1", neon, cond, pv, ["serialism", "modern"], "modern"),
            # Q2: late_romantic vs IMSLP Romantic tests lenient period scoring
            mk("Q2", haiku, cond, pv, ["romantic"], "romantic"),
            mk("Q2", sol, cond, pv, ["romantic"], "romantic"),
            mk("Q2", grok, cond, pv, ["late_romantic"], "late_romantic"),
            mk("Q2", neon, cond, pv, ["late_romantic"], "late_romantic"),
            # Q3: tail composer (no IMSLP, no Wikidata)
            mk("Q3", haiku, cond, pv, [], "unknown"),
            mk("Q3", sol, cond, pv, ["modern"], "modern"),
            mk("Q3", grok, cond, pv, ["modern"], "modern"),
            mk("Q3", neon, cond, pv, ["modern"], "modern"),
        ])

    rep = sa.build_sensitivity(ledger, composers, works, ids=["Q1", "Q2", "Q3"], n_bootstrap=100, seed=7)
    gr = next(c for c in rep["conditions"] if c["condition"] == "grounded@style-v2")
    assert gr["n_shared"] == 3
    neon_row = next(m for m in gr["per_labeller"] if m["model"] == "gemini-4-neon@xhigh")
    # Raw precision on Q1 is 1/2 (modern not in Wikidata); in-13-vocab precision is 1/1.
    assert neon_row["wikidata"]["micro_precision"] == pytest.approx(0.5)
    assert neon_row["wikidata_in_vocab"]["micro_precision"] == pytest.approx(1.0)
    assert neon_row["wikidata_in_vocab"]["tags_outside_wd_vocab"] == 1
    # Exact IMSLP accuracy: Q1 hit, Q2 miss (late_romantic vs romantic) -> 0.5; lenient -> 1.0
    assert neon_row["imslp_primary_period"]["accuracy"] == pytest.approx(0.5)
    assert neon_row["imslp_primary_period"]["accuracy_lenient"] == pytest.approx(1.0)
    assert neon_row["imslp_primary_period"]["late_romantic_share"] == pytest.approx(0.5)
    md = sa.render_sensitivity_markdown(rep)
    assert "4th-vendor / reasoning-tier" in md
    assert "Q1" not in md and "Q2" not in md and "Q3" not in md


@pytest.fixture
def replicate_fixture():
    ids = [f"Q90817265{i}" for i in range(6)]
    wd, imslp_r, imslp_b, tail, changed, outside = ids
    composers = pd.DataFrame([
        {"composer_id": cid, "name_display": f"Blind Composer {i}",
         "style_tags": "serialism" if cid == wd else "", "style_tags_src": "wikidata" if cid == wd else ""}
        for i, cid in enumerate(ids)
    ])
    works = pd.DataFrame({"composer_id": [wd, imslp_r, imslp_b], "imslp_style": ["Modern", "Romantic", "Baroque"]})

    def row(cid, labeller, tags, period, **changes):
        model, _, effort = labeller.partition("@")
        return {"composer_id": cid, "name_display": composers.loc[ids.index(cid), "name_display"],
                "condition": "grounded", "prompt_version": "style-v2", "model": model, "effort": effort,
                "input_hash": f"{cid}-input", "styles": tags, "primary_period": period, "confidence": "high",
                "created_at": "2026-10-28T01:00:00Z", **changes}

    sol, grok = sa.VIEWER_CONSENSUS
    haiku, neon = sa.FOUR_WAY_LABELLERS[0], sa.FOUR_WAY_LABELLERS[-1]
    baseline = [
        row(wd, sol, ["serialism", "modern"], "modern", created_at="2026-10-28T02:00:00+02:00"),
        row(imslp_r, sol, ["romantic"], "romantic", replicate=None),
        row(imslp_b, sol, ["baroque"], "baroque"), row(tail, sol, [], "modern", confidence="low"),
        row(changed, sol, ["modern"], "modern"),
        row(outside, sol, ["historicism"], "romantic", created_at="2020-01-01T00:00:00Z"),
        row(wd, grok, ["serialism", "modern"], "modern"), row(imslp_r, grok, ["romantic"], "romantic"),
        row(imslp_b, grok, ["baroque"], "baroque"), row(tail, grok, ["serialism"], "modern"),
        row(changed, grok, ["modern"], "modern"), row(outside, grok, ["historicism"], "romantic"),
        row(wd, haiku, ["serialism"], "modern"), row(changed, haiku, ["modern"], "modern"),
        row(wd, neon, ["serialism"], "modern"), row(changed, neon, ["modern"], "modern", input_hash="other"),
        row(wd, "unrelated-baseline", ["serialism"], "modern"),
    ]
    draw = {"replicate": 1, "created_at": "2026-12-22T07:00:00Z"}
    replicates = [
        # The last row for this composer wins even when its timestamp is earlier.
        row(wd, sol, ["STALE_STYLE"], "baroque", replicate=1, created_at="2027-01-01T00:00:00Z", input_hash="stale"),
        row(wd, sol, ["serialism"], "modern", replicate=1, created_at="2026-12-22T06:00:00Z"),
        row(imslp_r, sol, ["romantic"], "late_romantic", confidence="medium", **draw),
        row(imslp_b, sol, [], "unknown", confidence="low", **draw),
        row(tail, sol, [], "modern", confidence="low", **draw),
        row(changed, sol, ["PRIVATE_STYLE"], "PRIVATE_PERIOD", input_hash="changed-input", **draw),
        row(outside, sol, ["PRIVATE_STYLE"], "PRIVATE_PERIOD", replicate=1, created_at="2020-01-01T00:00:00Z"),
        row(wd, grok, ["serialism"], "modern", **{**draw, "replicate": "1"}),
        row(imslp_r, grok, ["romantic"], "late_romantic", **draw),
        row(imslp_b, grok, ["baroque"], "baroque", **draw), row(tail, grok, ["serialism"], "baroque", **draw),
        row(changed, grok, ["modern"], "modern", **draw), row(outside, grok, ["PRIVATE_STYLE"], "PRIVATE_PERIOD", **draw),
        row(wd, sol, ["serialism"], "modern", replicate=2, created_at=None),
        row(wd, "replicate-only", ["serialism"], "modern", condition="closed", prompt_version="style-v1", replicate=3),
        row(wd, "replicate-only", ["serialism"], "modern", condition="closed", prompt_version="style-v1", replicate=1),
    ]
    return baseline, replicates, composers, works, ids[:-1]


def test_existing_reports_ignore_replicates(replicate_fixture):
    baseline, replicates, composers, works, ids = replicate_fixture
    mixed = baseline + replicates
    assert sa.group_ledger(mixed) == sa.group_ledger(baseline)
    sol = (sa.VIEWER_CONSENSUS[0], "grounded@style-v2")
    assert sa.group_ledger(mixed, replicate=1)[sol][ids[0]]["styles"] == ["serialism"]
    assert sa.group_ledger(mixed, replicate=2)[sol].keys() == {ids[0]}
    assert len(sa.group_ledger(mixed, replicate=1)) == 3

    for build, render, kwargs in (
        (sa.build_report, sa.render_markdown, {}),
        (sa.build_three_way, sa.render_three_way_markdown, {}),
        (sa.build_sensitivity, sa.render_sensitivity_markdown, {"ids": ids, "n_bootstrap": 10}),
    ):
        before = build(baseline, composers, works, **kwargs)
        after = build(mixed, composers, works, **kwargs)
        assert json.dumps(after) == json.dumps(before)
        assert render(after) == render(before)


def test_build_replicates_and_render_aggregate_stability(replicate_fixture):
    baseline, replicates, composers, works, ids = replicate_fixture
    report = sa.build_replicates(baseline + replicates, composers, works, ids=ids, n_bootstrap=20, seed=7)
    pairs = {(p["labeller"], p["draw_a"], p["draw_b"]): p for p in report["replicate_pairs"]}
    sol, grok = sa.VIEWER_CONSENSUS
    assert set(pairs) == {(sol, "baseline", "rep1"), (sol, "baseline", "rep2"), (sol, "rep1", "rep2"),
                          (grok, "baseline", "rep1"), ("replicate-only", "rep1", "rep3")}
    assert pairs[(sol, "baseline", "rep2")]["span_days"] is None
    assert pairs[("replicate-only", "rep1", "rep3")]["comparison_kind"] == "replicate_vs_replicate"

    p = pairs[(sol, "baseline", "rep1")]
    assert p["comparison_kind"] == "baseline_vs_replicate"
    assert (p["n_shared"], p["n_excluded_hash_mismatch"]) == (4, 1)
    assert (p["started_a"], p["started_b"], p["span_days"]) == ("2026-10-28T00:00:00Z", "2026-12-22T06:00:00Z", 55.25)
    assert (p["abstain_n_a"], p["abstain_n_b"], p["n_both_abstain_styles"], p["n_abstain_flips"]) == (0, 1, 1, 1)
    assert (p["abstain_rate_a"], p["abstain_rate_b"], p["abstain_flip_rate"]) == (0, 0.25, 0.25)
    assert (p["n_styles_labelled"], p["styles_units"], p["mean_jaccard_styles"], p["exact_style_set_match"]) == (3, 2, 0.5, 0.5)
    assert p["exact_style_set_match_labelled"] == pytest.approx(1 / 3)
    assert p["any_overlap_rate_labelled"] == pytest.approx(2 / 3)
    assert (p["mean_tags_a"], p["mean_tags_b"]) == pytest.approx((4 / 3, 1))
    assert p["alpha_styles_masi"] == pytest.approx(4 / 7)
    assert p["alpha_styles_masi_incl_empty"] == pytest.approx(36 / 71)
    assert (p["n_period_known"], p["exact_period_match_all"], p["exact_confidence_match"]) == (3, 0.5, 0.5)
    assert p["exact_period_match"] == pytest.approx(2 / 3)
    assert p["lenient_period_match"] == 1
    assert p["cohens_kappa_primary_period"] == pytest.approx(2 / 5)
    assert p["cohens_kappa_primary_period_lenient"] == 1
    assert p["alpha_period"] == pytest.approx(4 / 9)

    assert (p["wikidata_a"]["micro_f1"], p["wikidata_b"]["micro_f1"]) == pytest.approx((2 / 3, 1))
    assert p["wikidata_in_vocab_a"]["micro_f1"] == p["wikidata_in_vocab_b"]["micro_f1"] == 1
    assert p["bootstrap_wikidata_f1_diff"]["raw"] == pytest.approx({"n": 1, "diff": 1 / 3, "ci_low": 1 / 3, "ci_high": 1 / 3})
    assert p["bootstrap_wikidata_f1_diff"]["in_vocab"]["diff"] == 0
    assert (p["imslp_a"]["n"], p["imslp_a"]["accuracy"], p["imslp_b"]["n"], p["imslp_b"]["accuracy"]) == (3, 1, 2, 0.5)
    assert p["imslp_b"]["accuracy_lenient"] == 1
    assert {"confusion", "confusion_axis_note"}.isdisjoint(p["imslp_a"])
    assert p["bootstrap_imslp_acc_diff"]["exact"]["n"] == 2
    assert p["bootstrap_imslp_acc_diff"]["exact"]["diff"] == -0.5
    assert p["bootstrap_imslp_acc_diff"]["lenient"]["diff"] == 0

    wd, imslp, tail = p["strata"]
    assert [(s["stratum"], s["n"]) for s in (wd, imslp, tail)] == [
        ("Wikidata-styled", 1), ("IMSLP-period (non-Wikidata)", 2), ("Tail (no IMSLP, no Wikidata)", 1),
    ]
    assert (wd["mean_jaccard_styles"], imslp["mean_jaccard_styles"], tail["mean_jaccard_styles"]) == (0.5, 0.5, None)
    assert (imslp["abstain_flip_rate"], imslp["exact_style_set_match"], tail["exact_style_set_match"]) == (0.5, 0.5, 1)
    assert imslp["cohens_kappa_primary_period"] == 0
    assert imslp["cohens_kappa_primary_period_lenient"] == 1

    (consensus,) = report["consensus_pairs"]
    assert (consensus["draw_a"], consensus["draw_b"], consensus["comparison_kind"]) == ("baseline", "rep1", "baseline_vs_replicate")
    assert (consensus["n_shared"], consensus["coverage_a"], consensus["coverage_b"]) == (4, 0.75, 0.5)
    assert (consensus["n_coverage_flips"], consensus["coverage_flip_rate"], consensus["n_both_abstain_styles"]) == (1, 0.25, 1)
    assert (consensus["n_styles_labelled"], consensus["styles_units"], consensus["mean_jaccard_styles"]) == (3, 2, 0.5)
    assert consensus["exact_style_set_match"] == 0.5
    assert consensus["alpha_styles_masi"] == pytest.approx(4 / 7)
    assert (consensus["period_coverage_a"], consensus["period_coverage_b"], consensus["n_period_known"]) == (1, 0.5, 2)
    assert consensus["exact_period_match"] == 0.5
    assert consensus["cohens_kappa_primary_period"] == pytest.approx(1 / 3)
    assert consensus["cohens_kappa_primary_period_lenient"] == 1
    assert consensus["bootstrap_wikidata_f1_diff"] == p["bootstrap_wikidata_f1_diff"]

    within = [row for row in report["signal_vs_noise"] if row["kind"] == "within_model"]
    cross = [row for row in report["signal_vs_noise"] if row["kind"] == "cross_model"]
    assert len(within) == len(pairs) and len(cross) == 6
    assert {lab for row in cross for lab in (row["model_a"], row["model_b"])} == set(sa.FOUR_WAY_LABELLERS)
    assert all(row["condition"] == "grounded@style-v2" and row["draw_a"] == row["draw_b"] == "baseline" for row in cross)
    sol_grok = next(row for row in cross if (row["model_a"], row["model_b"]) == (sol, grok))
    assert (sol_grok["n"], sol_grok["mean_jaccard_styles"], sol_grok["exact_style_set_match"]) == (5, 0.8, 0.8)
    assert sol_grok["alpha_styles_masi"] == sol_grok["cohens_kappa_primary_period"] == 1

    markdown = sa.render_replicates_markdown(report)
    for heading in ("Coverage, abstention and timing", "Style stability", "Period and confidence stability",
                    "Pre-LLM structural strata", "Viewer consensus stability", "Wikidata style agreement",
                    "IMSLP period agreement", "Paired bootstrap differences", "Signal vs. noise"):
        assert heading in markdown
    assert "No source is ground truth" in markdown and "Longitudinal comparisons" in markdown
    for output in (json.dumps(report), markdown):
        for value in (*composers.composer_id, *composers.name_display, "composer_id", "PRIVATE_STYLE",
                      "PRIVATE_PERIOD", "STALE_STYLE", "changed-input", '"primary_period":', '"styles":'):
            assert value not in output


def test_empty_replicate_report_and_empty_id_filter(replicate_fixture):
    baseline, replicates, composers, works, _ = replicate_fixture
    report = sa.build_replicates(baseline, composers, works)
    assert report["replicate_pairs"] == report["consensus_pairs"] == report["signal_vs_noise"] == []
    assert "No comparable replicate draws found." in sa.render_replicates_markdown(report)

    report = sa.build_replicates(baseline + replicates, composers, works, ids=[])
    assert report["replicate_pairs"]
    assert all(p["n_shared"] == p["n_excluded_hash_mismatch"] == 0 for p in report["replicate_pairs"])
    assert all(p["mean_jaccard_styles"] is p["exact_period_match_all"] is None for p in report["replicate_pairs"])
    assert all(row["kind"] == "within_model" for row in report["signal_vs_noise"])
