from backend.metrics_extractor import (
    extract_metrics,
    find_metric_in_text,
    normalize_currency_symbols,
    normalize_grouped_digits,
    parse_value,
    score_confidence,
    demote_confidence,
)


HDFC_TEXT = """
HDFC Bank reported total income of ₹250,000 crore for FY2024.
Net interest income stood at ₹89,000 crore.
Profit after tax was ₹60,812 crore.
Total deposits were ₹2,300,000 crore.
Gross NPA ratio was 1.24%. Net NPA was 0.33%.
CASA ratio stood at 38.2%. Capital adequacy ratio was 19.3%.
"""

# real RIL-style artifacts: backtick for ₹, space-grouped digits, a
# related-party figure that must not beat a consolidated figure
RIL_TEXT = """
Results of Operations and the State of Company's Affairs During the
year, the Company's Net profit was ` 983 lakh as compared to ` 1,021
lakh in the previous year.

Revenue of ` 48 88 Lakh (Previous Year ` 57 43 Lakh) arose from Sale
of Services to Reliance Industries Limited (Entity exercising
significant influence, the largest customer).

The Consolidated total revenue from operations for the year was
` 9,64,693 crore, compared to ` 9,01,064 crore in the previous year.
"""

BUNDLED_TEXT = """
Mumbai, April 16, 2025
Corporate Governance Report

Reliance Industrial Infrastructure Limited
Independent Auditor's Report on Financial Statement
Balance Sheet as at March 31, 2025
Revenue from operations was ` 5,000 lakh for the year ended March 31, 2025.

Reliance Industries Limited
Consolidated Financial Statement
Revenue from operations for the year ended was ` 9,64,693 crore.
"""


def test_bank_metrics_extracted_with_confidence_shape():
    metrics = extract_metrics(HDFC_TEXT, company="HDFC Bank")
    assert "profit_after_tax" in metrics
    pat = metrics["profit_after_tax"]
    assert isinstance(pat, dict)
    assert pat["value"] == 60_812 * 10_000_000
    assert pat["currency"] == "INR"
    assert pat["confidence"] in ("high", "medium", "low")


def test_bank_ratios_are_bare_floats():
    metrics = extract_metrics(HDFC_TEXT, company="HDFC Bank")
    assert metrics["gross_npa_pct"] == 1.24
    assert metrics["casa_ratio"] == 38.2


def test_garbled_rupee_glyph_recovered():
    m = find_metric_in_text(RIL_TEXT, ["consolidated total revenue"], company="RIL")
    assert m is not None
    assert m["value"] == 9_64_693 * 10_000_000


def test_consolidated_beats_related_party_figure():
    m = find_metric_in_text(
        RIL_TEXT,
        ["revenue from operations", "total revenue", "revenue"],
        company="RIL",
    )
    # the related-party "48 88 Lakh" figure must not win over the
    # consolidated crore figure
    assert m["value"] == 9_64_693 * 10_000_000


def test_bundled_subsidiary_demoted():
    m = find_metric_in_text(
        BUNDLED_TEXT, ["revenue from operations"], company="RIL"
    )
    # the subsidiary's 5,000 lakh must not be chosen for RIL
    assert m["value"] == 9_64_693 * 10_000_000


def test_normalize_currency_symbols_is_length_preserving():
    for text in ["Rs. 5,000 crore", "Rs 100 lakh", "` 983 lakh", "₨ 42 crore"]:
        assert len(normalize_currency_symbols(text)) == len(text)


def test_normalize_grouped_digits():
    assert normalize_grouped_digits("48 88") == "4888"
    assert normalize_grouped_digits("9,64,693") == "9,64,693"


def test_parse_value_units():
    assert parse_value("$394.3 billion") == 394.3e9
    assert parse_value("₹60,812 crore") == 60_812 * 10_000_000
    assert parse_value("5 lakh") == 500_000
    assert parse_value("garbage") is None


def test_score_confidence_rules():
    assert score_confidence("consolidated revenue was", True, False) == "high"
    assert score_confidence("sale of services to subsidiary", True, False) == "low"
    assert score_confidence("revenue was", False, False) == "low"  # no unit
    assert score_confidence("consolidated revenue was", True, True) == "medium"


def test_demote_confidence_ladder():
    assert demote_confidence("high") == "medium"
    assert demote_confidence("medium") == "low"
    assert demote_confidence("low") == "low"


# ── round-3 fixes: weighted ratios, hedge guard, label collision,
#    cross-metric consistency (real HDFC FY25 failure patterns) ──

from backend.metrics_extractor import (
    find_ratio_in_text,
    validate_bank_consistency,
)

CASA_HEDGE_TEXT = """
Customers opening CASA accounts. Over 50 per cent are opting for
additional product offerings, strengthening long-term relationships.
More customers than ever choose CASA accounts. Over 50 per cent again.
CASA Deposits accounted for 34.8 per cent of Total Deposits.
"""


def test_casa_weighted_keywords_beat_hedged_narrative():
    val = find_ratio_in_text(CASA_HEDGE_TEXT, [
        ("casa ratio", 3),
        ("casa deposits accounted for", 3),
        ("casa deposits", 2),
        ("casa", 1),
    ])
    assert val == 34.8


def test_hedged_percentage_is_skipped():
    # "over"/"more than" before a % means it's a behavioural stat,
    # not the metric's stated value
    text = "CASA accounts. Over 50 per cent are opting for offers."
    assert find_ratio_in_text(text, [("casa", 1)]) is None


LABEL_COLLISION_TEXT = """
Total Income grew steadily. Net Profit increased by 10.7 per cent
to ₹ 67,347.4 crore during the year under review for the consolidated entity.
Total Income for the year stood at ₹ 3,46,149 crore, for the year ended
consolidated basis as reported.
"""


def test_label_collision_guard_prefers_own_label():
    m = find_metric_in_text(
        LABEL_COLLISION_TEXT,
        ["total income", "net revenue", "total revenue"],
        min_val=1_000_000,
        competing_keywords=["net profit", "profit after tax",
                            "net interest income"],
    )
    assert m["value"] == 3_46_149 * 10_000_000


def test_validator_promotes_consistent_alternative():
    # mimics real HDFC FY25: subsidiary PAT (1,125 Cr) won top slot,
    # true PAT (67,347.4 Cr) sat in alternatives
    metrics = {
        "total_income": {
            "value": 3_46_149 * 1e7, "confidence": "high",
            "currency": "INR", "alternatives": [],
            "needs_clarification": False,
        },
        "net_interest_income": {
            "value": 1_22_670 * 1e7, "confidence": "high",
            "currency": "INR", "alternatives": [],
            "needs_clarification": False,
        },
        "deposits": {
            "value": 27_14_715 * 1e7, "confidence": "high",
            "currency": "INR", "alternatives": [],
            "needs_clarification": False,
        },
        "profit_after_tax": {
            "value": 1_125 * 1e7, "confidence": "medium",
            "currency": "INR",
            "alternatives": [
                {"value": 67_347.4 * 1e7, "context": "NET PROFIT",
                 "confidence": "medium", "source": "regex",
                 "currency": "INR", "char_pos": 100},
            ],
            "needs_clarification": False,
        },
    }
    out = validate_bank_consistency(metrics)
    pat = out["profit_after_tax"]
    assert pat["value"] == 67_347.4 * 1e7
    assert pat["needs_clarification"] is True
    assert "validator_note" in pat
    # the wrong value is preserved as a demoted alternative, not erased
    assert any(a.get("source") == "validator" for a in pat["alternatives"])


def test_validator_flags_unresolvable_inconsistency():
    metrics = {
        "total_income": {"value": 100 * 1e7, "confidence": "high",
                         "currency": "INR", "alternatives": [],
                         "needs_clarification": False},
        "net_interest_income": {"value": 500 * 1e7, "confidence": "high",
                                "currency": "INR", "alternatives": [],
                                "needs_clarification": False},
    }
    out = validate_bank_consistency(metrics)
    assert out["total_income"]["needs_clarification"] is True
    assert out["total_income"]["confidence"] in ("medium", "low")


# ── round-5 fixes: prior-year guard, table-row pattern, IT validator ──

from backend.metrics_extractor import validate_consistency

# real TCS FY24 sentence shape: FY24 figure and FY23 comparison in one
# sentence — the FY23 number sits CLOSER to the "PAT" label
PRIOR_YEAR_TEXT = """
Profit after tax attributable to shareholders for FY 2024 was ₹ 45,908
crore registering a growth of 8.9 percent over the PAT of ₹ 42,147 crore
in FY 2023.
"""


def test_prior_year_guard_picks_filing_year_figure():
    m = find_metric_in_text(
        PRIOR_YEAR_TEXT,
        ["profit after tax", "PAT", "net profit"],
        min_val=100_000,
        filing_year="2024",
    )
    assert m["value"] == 45_908 * 10_000_000


def test_without_filing_year_prior_figure_wins_proximity():
    # documents WHY the guard exists: without it, proximity ranking picks
    # the FY23 comparison figure
    m = find_metric_in_text(
        PRIOR_YEAR_TEXT,
        ["profit after tax", "PAT", "net profit"],
        min_val=100_000,
    )
    assert m["value"] == 42_147 * 10_000_000


TABLE_ROW_TEXT = """
Consolidated Balance Sheet (₹ crore)
Cash and cash equivalents 8(c) 9,016 7,123
Other balances with banks 8(d) 4,270 3,909
"""


def test_table_row_pattern_reads_bare_statement_numbers():
    m = find_metric_in_text(
        TABLE_ROW_TEXT,
        ["cash and cash equivalents", "cash and bank"],
        min_val=100_000,
        filing_year="2024",
    )
    assert m["value"] == 9_016 * 10_000_000
    assert m["confidence"] == "low"          # implied unit — never trusted outright
    assert m["needs_clarification"] is True


def test_it_validator_fixes_currency_mismatch():
    # real TCS case: revenue extracted as $29.1B (filing states both),
    # net_income in ₹ — the INR revenue alternative must be promoted
    metrics = {
        "revenue": {
            "value": 29.1e9, "confidence": "high", "currency": "USD",
            "alternatives": [
                {"value": 2_40_893 * 1e7, "context": "consolidated revenue",
                 "confidence": "medium", "source": "regex",
                 "currency": "INR", "char_pos": 5},
            ],
            "needs_clarification": False,
        },
        "net_income": {
            "value": 45_908 * 1e7, "confidence": "medium",
            "currency": "INR", "alternatives": [],
            "needs_clarification": False,
        },
    }
    out = validate_consistency(metrics, "IT")
    assert out["revenue"]["value"] == 2_40_893 * 1e7
    assert out["revenue"]["currency"] == "INR"
    assert "validator_note" in out["revenue"]


def test_it_validator_flags_impossible_margin():
    metrics = {
        "revenue": {"value": 100 * 1e7, "confidence": "high",
                    "currency": "INR", "alternatives": [],
                    "needs_clarification": False},
        "net_income": {"value": 90 * 1e7, "confidence": "high",
                       "currency": "INR", "alternatives": [],
                       "needs_clarification": False},
    }
    out = validate_consistency(metrics, "IT")  # 90% net margin: absurd
    assert out["net_income"]["needs_clarification"] is True


def test_validator_unknown_sector_is_noop():
    metrics = {"revenue": {"value": 1e12, "confidence": "high",
                           "currency": "INR", "alternatives": [],
                           "needs_clarification": False}}
    assert validate_consistency(metrics, "PHARMA") == metrics


def test_validator_no_op_when_consistent():
    metrics = {
        "total_income": {"value": 4_00_000 * 1e7, "confidence": "high",
                         "currency": "INR", "alternatives": [],
                         "needs_clarification": False},
        "net_interest_income": {"value": 1_20_000 * 1e7, "confidence": "high",
                                "currency": "INR", "alternatives": [],
                                "needs_clarification": False},
        "profit_after_tax": {"value": 65_000 * 1e7, "confidence": "high",
                             "currency": "INR", "alternatives": [],
                             "needs_clarification": False},
        "deposits": {"value": 27_00_000 * 1e7, "confidence": "high",
                     "currency": "INR", "alternatives": [],
                     "needs_clarification": False},
    }
    out = validate_bank_consistency(metrics)
    assert out["profit_after_tax"]["confidence"] == "high"
    assert out["profit_after_tax"]["needs_clarification"] is False
