# backend/entity_resolver.py
import re
from rapidfuzz import fuzz

LEGAL_SUFFIXES = [
    "incorporated", "corporation", "limited", "inc", "ltd", "llc", "corp",
    "co", "plc", "company", "industries", "group", "holdings"
]

KNOWN_ALIASES = {
    "apple": "Apple", "aapl": "Apple", "apple inc": "Apple",
    "microsoft": "Microsoft", "msft": "Microsoft",
    "amazon": "Amazon", "amzn": "Amazon", "amazoncom": "Amazon",
    "google": "Google", "alphabet": "Google", "googl": "Google",
    "tesla": "Tesla", "tsla": "Tesla",
    "3m": "3M",
    "boeing": "Boeing", "the boeing company": "Boeing",
    "amd": "AMD", "advanced micro devices": "AMD",
    "hdfc bank": "HDFC Bank", "hdfc": "HDFC Bank",
    "tcs": "TCS", "tata consultancy services": "TCS",
    "infosys": "Infosys", "infy": "Infosys",
    "reliance": "Reliance Industries", "reliance industries": "Reliance Industries", "ril": "Reliance Industries",
    "icici bank": "ICICI Bank", "icici": "ICICI Bank",
    "wipro": "Wipro",
    "hul": "Hindustan Unilever", "hindustan unilever": "Hindustan Unilever",
    "itc": "ITC",
    "l&t": "Larsen & Toubro", "larsen & toubro": "Larsen & Toubro", "larsen and toubro": "Larsen & Toubro",
    "bajaj finance": "Bajaj Finance",
    "tata motors": "Tata Motors",
    "maruti": "Maruti Suzuki", "maruti suzuki": "Maruti Suzuki",
    "asian paints": "Asian Paints",
    "sun pharma": "Sun Pharma", "sun pharmaceutical": "Sun Pharma",
    "axis bank": "Axis Bank",
    "kotak": "Kotak Mahindra Bank", "kotak mahindra bank": "Kotak Mahindra Bank",
    "titan": "Titan Company",
    "nestle": "Nestle India", "nestle india": "Nestle India",
    "ultratech": "UltraTech Cement", "ultratech cement": "UltraTech Cement",
    "sbi": "State Bank of India", "state bank of india": "State Bank of India",
}


def canonical_company_name(name: str) -> str:
    """Map a user-typed company name to its canonical form via
    KNOWN_ALIASES ("hdfc" / "HDFC" -> "HDFC Bank"), passthrough when
    unknown. Applied at every API boundary that takes a company param so
    an upload as "HDFC" and the seeded "HDFC Bank" land on ONE graph
    node instead of two half-graphs (seen live on the demo)."""
    n = (name or "").strip()
    return KNOWN_ALIASES.get(n.lower(), n)


# ── entity-quality filter ────────────────────────────────────
# spaCy NER over messy PDF text produces junk fragments ("Un", "Csr",
# "Healthcare") that become graph nodes and poison the relation view
# ("HDFC Bank PARTNERED_WITH Un" — real output before this filter).
# Used at BOTH ends: parser.py drops junk at extraction, and
# graph.get_company_graph drops it at serving so graphs built before
# the filter existed still render clean.

GENERIC_ENTITY_WORDS = {
    "healthcare", "bank", "banks", "limited", "ltd", "company", "group",
    "india", "board", "committee", "csr", "esg", "annual", "report",
    "management", "director", "directors", "digital", "financial",
    "services", "insurance", "corporate", "governance", "un", "state",
    "value", "account", "accounts", "loss", "profit", "income",
    "statement", "balance", "sheet", "assets", "liabilities", "equity",
    "development", "rural", "national", "general", "audit", "risk",
    "transactions", "finance", "today", "year", "years", "quarter",
    "fiscal",
}

# Acronyms spaCy tags as ORG that are financial CONCEPTS, not
# organisations — an "AI ACQUIRED HDFC Bank" edge came straight from
# this class of junk.
NON_ORG_ACRONYMS = {
    "ai", "ipo", "gdp", "fy", "csr", "esg", "kyc", "emi", "atm", "upi",
    "roa", "roe", "eps", "npa", "nps", "nri", "msme", "sme", "casa",
    "crar", "nii", "pat", "ebitda", "ebit", "yoy", "cagr", "dbu",
}


def is_quality_entity_name(text: str, label: str = "ORG") -> bool:
    """True when an NER mention looks like a real named entity worth a
    graph node. Rules (cheap, auditable):
      - must contain letters, length >= 2
      - single generic word ("Healthcare", "State") -> junk
      - concept acronyms ("AI", "IPO", "MSME") -> junk; other 2-6 char
        ALL-CAPS tokens survive (RBI, SEBI, TCS, HDB)
      - single short non-acronym token ("Un", "Csr") -> junk
      - multi-word names survive unless every significant word is
        generic ("the Board of Directors", "Loss Account" -> junk;
        "Reserve Bank of India" -> real)
    """
    t = " ".join((text or "").split())  # collapse PDF newlines/spaces
    # PDF ligature glyphs defeat the generic-word check ("Proﬁt" would
    # not match "profit") — normalize the common ones first
    t = t.replace("ﬁ", "fi").replace("ﬂ", "fl").replace("ﬀ", "ff")
    if len(t) < 2 or not re.search(r"[A-Za-z]", t):
        return False

    words = t.split()
    # leading article is never part of a proper name's significance
    if words and words[0].lower() == "the":
        words = words[1:]
    if not words:
        return False

    if len(words) == 1:
        w = words[0]
        letters = re.sub(r"[^A-Za-z]", "", w)
        if letters.lower() in GENERIC_ENTITY_WORDS:
            return False
        if letters.lower() in NON_ORG_ACRONYMS:
            return False
        if w.isupper() and 2 <= len(letters) <= 6:
            return True  # acronym (RBI, SEBI, HDB)
        if len(letters) < 4:
            return False  # "Un", "Csr" — titlecase fragments
        return True

    # multi-word: ignore short filler words ("of", "and"); junk when
    # every significant word is generic
    significant = [
        re.sub(r"[^A-Za-z]", "", w).lower()
        for w in words
        if len(re.sub(r"[^A-Za-z]", "", w)) > 3
    ]
    if significant and all(
        w in GENERIC_ENTITY_WORDS or w in NON_ORG_ACRONYMS
        for w in significant
    ):
        return False
    return True


def normalize_org_name(text: str) -> str:
    t = text.lower().strip()
    t = re.sub(r"[^\w\s&]", "", t)
    words = t.split()
    while words and words[-1] in LEGAL_SUFFIXES:
        words.pop()
    return " ".join(words).strip()


def resolve_entity(text: str, label: str, existing_orgs: list = None) -> str:
    """Returns canonical entity ID for graph node deduplication."""
    if label != "ORG":
        clean = re.sub(r"\s+", " ", text.strip())
        return f"{label}_{clean[:50]}"

    normalized = normalize_org_name(text)

    if normalized in KNOWN_ALIASES:
        return f"ORG_{KNOWN_ALIASES[normalized]}"

    if existing_orgs:
        best_match, best_score = None, 0
        for existing in existing_orgs:
            score = fuzz.token_sort_ratio(normalized, existing.lower())
            if score > best_score:
                best_score, best_match = score, existing
        if best_score >= 85:
            return f"ORG_{best_match}"

    return f"ORG_{normalized.title()}"


def format_money(value: float, currency: str = "USD") -> str:
    """Format a raw monetary value for display, currency-aware.

    Takes an explicit `currency` ("INR" or "USD") rather than guessing
    from the company name — guessing is unreliable (the same product
    handles both US and Indian filings, and even Indian companies
    sometimes report figures in USD). Callers should pass the
    `currency` tag that metrics_extractor.py now attaches to each
    extracted metric, e.g.:

        formatted = format_money(raw["value"], raw.get("currency", "USD"))

    INR values are shown in crore (and lakh crore for very large
    figures) since that's the unit Indian filings and their readers
    actually think in — converting to USD billions would require an
    exchange-rate assumption that goes stale and adds a layer of
    unnecessary approximation on top of an already-extracted figure.
    """
    if value is None:
        return "N/A"

    if currency == "INR":
        crore = value / 1_00_00_000  # 1 crore = 10,000,000
        if abs(crore) >= 1_00_000:  # >= 1 lakh crore
            return f"₹{crore / 1_00_000:.2f} Lakh Cr"
        return f"₹{crore:,.1f} Cr"

    # USD (default)
    if abs(value) >= 1_000_000_000:
        return f"${value / 1_000_000_000:.1f}B"
    if abs(value) >= 1_000_000:
        return f"${value / 1_000_000:.1f}M"
    return f"${value:,.2f}"


# Ratio metrics from find_ratio_in_text are percentages (or multiples),
# not money — running them through format_money would render
# gross_npa_pct 1.33 as "$1.33". Money metrics are dicts carrying their
# own currency tag; everything else falls back to a bare number.
# Shared by main.py (direct lookups, RAG context) and llm.py (report/
# compare narration) — one formatter, so every surface shows the same
# string for the same number.
PERCENT_METRIC_KEYS = {
    "casa_ratio", "capital_adequacy", "attrition",
    "ebit_margin", "ebitda_margin",
}
BARE_NUMBER_METRIC_KEYS = {"de_ratio", "eps"}


def format_metric_value(key: str, raw) -> str:
    """Format one extracted metric (dict shape from find_metric_in_text
    OR bare float from find_ratio_in_text) for display, keyed by the
    metric name so percentages/ratios don't get money formatting."""
    if isinstance(raw, dict):
        value = raw.get("value")
    elif isinstance(raw, (int, float)):
        value = float(raw)
    else:
        value = None
    if value is None:
        return "N/A"
    if key.endswith("_pct") or key in PERCENT_METRIC_KEYS:
        return f"{value}%"
    if key in BARE_NUMBER_METRIC_KEYS:
        return f"{value}"
    currency = raw.get("currency", "USD") if isinstance(raw, dict) else "USD"
    return format_money(value, currency)


if __name__ == "__main__":
    existing = ["Apple", "HDFC Bank", "3M"]
    tests = [
        ("Apple Inc.", "ORG"), ("Apple", "ORG"), ("AAPL", "ORG"),
        ("HDFC Bank Limited", "ORG"), ("3M Company", "ORG"),
        ("$394.3 billion", "MONEY"),
    ]
    for text, label in tests:
        print(f"{text!r} ({label}) -> {resolve_entity(text, label, existing)}")
