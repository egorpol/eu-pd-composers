"""Agreement metrics on a tiny fixture with known values."""

from __future__ import annotations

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

