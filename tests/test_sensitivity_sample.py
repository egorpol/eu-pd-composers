"""Determinism and stratification checks for the 500-composer sensitivity sample."""

from __future__ import annotations

import pandas as pd

import sensitivity_sample as ss


def _fake_dataset():
    composers = []
    works = []

    def add(cid, *, wd=False, pd_status="not_pd", imslp_periods=(), qa=""):
        composers.append(
            {
                "composer_id": cid,
                "style_tags": "serialism" if wd else "",
                "style_tags_src": "wikidata" if wd else "",
                "eu_pd_status": pd_status,
                "qa_flags": qa,
            }
        )
        for p in imslp_periods:
            works.append({"composer_id": cid, "imslp_style": p})

    gold_ids = []
    pilot_ids = []

    # 10 gold composers (2 overlap wikidata, 1 overlaps pilot)
    for i in range(10):
        cid = f"QG{i:03d}"
        gold_ids.append(cid)
        add(cid, wd=(i < 2), pd_status="pd" if i % 2 == 0 else "not_pd", imslp_periods=("Romantic",) if i < 4 else ())
    pilot_ids.append("QG000")

    # 8 additional wikidata composers (2 overlap pilot)
    for i in range(8):
        cid = f"QW{i:03d}"
        if i < 2:
            pilot_ids.append(cid)
        add(cid, wd=True, pd_status="not_pd", imslp_periods=("Modern",) if i < 3 else ())

    # 6 additional pilot composers
    for i in range(6):
        cid = f"QP{i:03d}"
        pilot_ids.append(cid)
        add(cid, pd_status="pd", imslp_periods=("Early 20th century",) if i < 3 else ())

    # IMSLP-period pool
    for i in range(15):
        add(f"QIR{i:03d}", pd_status="pd", imslp_periods=("Romantic",))
    for i in range(15):
        add(f"QIE{i:03d}", pd_status="pd", imslp_periods=("Early 20th century",))
    for i in range(10):
        add(f"QIM{i:03d}", pd_status="not_pd", imslp_periods=("Modern",))
    for i in range(6):
        add(f"QIO{i:03d}", pd_status="pd", imslp_periods=("Romantic", "Modern"))  # tie

    # Tail (no IMSLP period) pool
    for i in range(10):
        add(f"QTP{i:03d}", pd_status="pd")
    for i in range(20):
        add(f"QTN{i:03d}", pd_status="not_pd")
    for i in range(15):
        add(f"QTU{i:03d}", pd_status="unknown_death")

    # Excluded qa_flags must never appear
    add("QBAD1", wd=True, pd_status="pd", qa="not_human")
    add("QBAD2", pd_status="pd", qa="no_composer_occupation")

    return pd.DataFrame(composers), pd.DataFrame(works), gold_ids, pilot_ids


def test_sensitivity_sample_deterministic_stratified_and_shuffled():
    composers, works, gold_ids, pilot_ids = _fake_dataset()
    imslp_q = (("romantic", 4), ("early_20th_century", 4), ("modern", 2), ("other_or_tie", 2))
    tail_q = (("pd", 3), ("not_pd", 5), ("unknown_death", 4))

    ids_a, sum_a = ss.build_sample(
        composers, works, gold_ids=gold_ids, pilot_ids=pilot_ids,
        seed=42, imslp_quotas=imslp_q, tail_quotas=tail_q,
    )
    ids_b, sum_b = ss.build_sample(
        composers, works, gold_ids=gold_ids, pilot_ids=pilot_ids,
        seed=42, imslp_quotas=imslp_q, tail_quotas=tail_q,
    )
    ids_c, _ = ss.build_sample(
        composers, works, gold_ids=gold_ids, pilot_ids=pilot_ids,
        seed=43, imslp_quotas=imslp_q, tail_quotas=tail_q,
    )

    assert ids_a == ids_b
    assert sum_a == sum_b
    assert ids_a != ids_c
    # 10 gold + 8 new wd + 6 new pilot + 12 imslp + 12 tail = 48
    assert len(ids_a) == 48
    assert len(set(ids_a)) == 48
    assert set(gold_ids) <= set(ids_a)
    assert set(pilot_ids) <= set(ids_a)
    assert "QBAD1" not in ids_a and "QBAD2" not in ids_a
    # Shuffled order should not equal sorted order
    assert ids_a != sorted(ids_a)
    sc = sum_a["strata_counts"]
    assert sc["gold_v2_total"] == 10
    assert sc["wikidata_total"] == 10 and sc["wikidata_added"] == 8
    assert sc["pilot_total"] == 9 and sc["pilot_added"] == 6
    assert sc["imslp_stratified_added"] == 12
    assert sc["tail_stratified_added"] == 12


def test_sensitivity_sample_respects_eligible_ids():
    composers, works, gold_ids, pilot_ids = _fake_dataset()
    eligible = set(composers["composer_id"]) - {"QTP000", "QIR000"}
    ids, _ = ss.build_sample(
        composers, works, gold_ids=gold_ids, pilot_ids=pilot_ids,
        eligible_ids=eligible, seed=42,
        imslp_quotas=(("romantic", 4), ("early_20th_century", 4), ("modern", 2), ("other_or_tie", 2)),
        tail_quotas=(("pd", 3), ("not_pd", 5), ("unknown_death", 4)),
    )
    assert "QTP000" not in ids and "QIR000" not in ids
    assert set(ids) <= eligible
