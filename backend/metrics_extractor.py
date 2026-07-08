# backend/metrics_extractor.py
import re
from difflib import SequenceMatcher

from backend.entity_resolver import KNOWN_ALIASES
from backend.sector import detect_sector

_nlp = None


def get_spacy_nlp():
    """Lazily load and return ONE shared spaCy model instance, reused by
    both this file's MONEY-entity fallback AND parser.py's extract_entities()
    — previously each file loaded its own copy of en_core_web_sm
    independently, doubling load time/memory for no reason.

    Returns None (instead of crashing at import time) if spaCy or the
    model isn't installed — callers must check for None and skip
    spaCy-dependent steps gracefully, the same way parser.py already does
    for its own entity extraction."""
    global _nlp
    if _nlp is not None:
        return _nlp
    try:
        import spacy
        _nlp = spacy.load("en_core_web_sm")
    except (OSError, ImportError) as e:
        print(f"WARNING: could not load spaCy model 'en_core_web_sm': {e}")
        _nlp = None
    return _nlp

# ── normalization helpers ────────────────────────────────────

# PyMuPDF and other PDF extractors sometimes render the ₹ glyph as a
# fallback character depending on the embedded font encoding. Backtick
# is the most commonly observed substitute seen in real filings; adding
# a couple of other lookalikes defensively.
RUPEE_LOOKALIKES = ["`", "₨", "Rs.", "Rs"]


def normalize_currency_symbols(text: str) -> str:
    """Replace known rupee-glyph substitutes with canonical ₹ so the
    Indian-format regex actually matches against real PDF text.

    LENGTH-PRESERVING on purpose: multi-char symbols ("Rs.") are replaced
    by ₹ padded with spaces to the same width, so every char position in
    the normalized text maps 1:1 to the original — required for the
    char_pos → PDF-page provenance mapping in parser.py. The regexes that
    consume the ₹ all allow whitespace after it, so the padding is inert."""
    normalized = text
    for symbol in RUPEE_LOOKALIKES:
        # word-boundary-ish replace: only swap when followed by digits/space+digit,
        # to avoid mangling unrelated backticks/text that happen to appear
        normalized = re.sub(
            re.escape(symbol) + r"(?=\s?\d)",
            "₹" + " " * (len(symbol) - 1),
            normalized
        )
    return normalized


def normalize_grouped_digits(num_str: str) -> str:
    """Handle Indian-format numbers where digit groups got extracted with
    spaces instead of commas (e.g. '48 88' meaning the table column '48,88').
    Treated as straight digit concatenation, matching how PDF table
    extraction typically drops the comma/separator glyph but preserves
    the space gap between groups. This is a best-effort heuristic — flagged
    as lower confidence by the caller, not treated as certain."""
    # collapse internal whitespace between digit groups: "48 88" -> "4888"
    collapsed = re.sub(r"(?<=\d)\s+(?=\d)", "", num_str)
    return collapsed


def same_sentence_context(text: str, char_pos: int, window: int) -> str:
    """Backward context for keyword matching, cut off at the nearest
    sentence boundary within the window — not just a fixed char count.
    Without this, a fixed-width window in short, densely-packed sentences
    (common in financial filings: 'X was ₹A. Y stood at ₹B. Z was ₹C.')
    lets keywords from a PREVIOUS unrelated sentence bleed into the
    current number's match, e.g. 'total income' incorrectly matching
    a nearby but separate 'net interest income' figure."""
    raw = text[max(0, char_pos - window):char_pos]
    boundary_matches = list(re.finditer(r"[.!?]\s", raw))
    if boundary_matches:
        last = boundary_matches[-1]
        return raw[last.end():]
    return raw


# ── entity-boundary detection ─────────────────────────────────
# Real Indian filings often bundle a parent company's annual report
# together with annexed subsidiary financial statements in ONE PDF
# (e.g. RIL's report containing "Reliance Industrial Infrastructure
# Limited" as a fully separate subsidiary section with its own Balance
# Sheet/P&L). Without tracking which section we're currently inside,
# keyword matching will happily pull a subsidiary's revenue and treat
# it as the parent's — a wrong-entity bug, not a wrong-number bug.

HEADING_SECTION_TRIGGERS = [
    "independent auditor", "balance sheet", "statement of profit",
    "statement of cash flow", "notes to the financial statement",
    "standalone financial statement", "consolidated financial statement",
]


def find_company_headings(text: str) -> list:
    """Scan the document for lines that look like a standalone company-
    name heading immediately preceding a financial-statement section
    (e.g. 'Reliance Industrial Infrastructure Limited' followed by
    'Independent Auditor's Report'). Heuristic — catches the common
    bundled-subsidiary pattern, not guaranteed exhaustive for every
    possible filing layout.

    Returns list of (char_pos, heading_text), in document order."""
    headings = []
    lines = text.split("\n")
    pos = 0

    for i, line in enumerate(lines):
        stripped = line.strip()
        line_len = len(line) + 1  # +1 accounts for the \n split() consumed

        is_name_shaped = (
            2 <= len(stripped.split()) <= 8
            and re.search(r"\b(limited|ltd)\b", stripped, re.IGNORECASE)
            and not re.search(r"\d", stripped)
        )

        if is_name_shaped:
            lookahead = " ".join(lines[i:i + 5]).lower()
            if any(trig in lookahead for trig in HEADING_SECTION_TRIGGERS):
                headings.append((pos, stripped))

        pos += line_len

    return headings


def find_section_owner(char_pos: int, headings: list) -> str | None:
    """Given a list of (char_pos, heading_text) in document order, find
    the nearest heading that appears BEFORE char_pos. Returns None if no
    heading precedes this position (e.g. still in the document's main/
    opening section before any subsidiary annexure begins)."""
    owner = None
    for pos, name in headings:
        if pos <= char_pos:
            owner = name
        else:
            break
    return owner


def _normalize_for_boundary_check(text: str) -> str:
    """Lighter-touch normalization than entity_resolver's
    normalize_org_name — deliberately does NOT strip words like
    'Industries'/'Group' as generic suffixes, because those words are
    often exactly what DISTINGUISHES a parent from a similarly-named
    subsidiary (e.g. 'Industries' vs 'Industrial Infrastructure').
    Stripping them caused real false-positive matches in testing."""
    t = text.lower().strip()
    t = re.sub(r"[^\w\s&]", "", t)
    t = re.sub(r"\b(limited|ltd|inc|incorporated|corp|corporation|plc)\b", "", t)
    return re.sub(r"\s+", " ", t).strip()


def _resolve_via_alias(name: str) -> str | None:
    """Look up a name in entity_resolver's KNOWN_ALIASES (same dict used
    for graph entity resolution) to catch short forms / tickers, e.g.
    'RIL' -> 'Reliance Industries'. Returns canonical name or None."""
    norm = _normalize_for_boundary_check(name)
    return KNOWN_ALIASES.get(norm)


def is_target_company(
    owner_name: str | None,
    target_company: str,
    similarity_threshold: float = 0.85
) -> bool | None:
    """Compare a detected section-heading name against the company the
    caller actually wants metrics for.

    Returns:
        True  - confident match (same company)
        False - confident mismatch (different entity, e.g. a subsidiary)
        None  - no heading found yet; can't tell, caller should NOT
                penalize (we may just be in the document's main section
                before any subsidiary annexure begins)
    """
    if owner_name is None:
        return None

    owner_alias = _resolve_via_alias(owner_name)
    target_alias = _resolve_via_alias(target_company)

    # if both resolve to known canonical names, that's the most reliable
    # comparison — handles short forms/tickers like "RIL" correctly
    if owner_alias and target_alias:
        return owner_alias == target_alias

    norm_owner = _normalize_for_boundary_check(owner_alias or owner_name)
    norm_target = _normalize_for_boundary_check(target_alias or target_company)

    if norm_owner == norm_target:
        return True

    similarity = SequenceMatcher(None, norm_owner, norm_target).ratio()
    return similarity >= similarity_threshold


def parse_value(money_text: str) -> float | None:
    """Convert money string to absolute float value."""
    try:
        mt = money_text.lower().strip()
        num_str = re.sub(r"[^\d\.]", "", mt.replace(",", ""))
        if not num_str:
            return None
        value = float(num_str)

        if "trillion" in mt:
            value *= 1_000_000_000_000
        elif "billion" in mt:
            value *= 1_000_000_000
        elif "million" in mt:
            value *= 1_000_000
        elif "crore" in mt:
            value *= 10_000_000  # Indian crore
        elif "lakh" in mt:
            value *= 100_000     # Indian lakh

        return value if value > 0 else None
    except Exception:
        return None


# ── confidence scoring ───────────────────────────────────────

# Context phrases that suggest this is the COMPANY'S OWN consolidated
# figure, not a segment/subsidiary/related-party number.
HIGH_CONFIDENCE_MARKERS = [
    "consolidated", "total revenue", "total income", "company's revenue",
    "net sales", "for the year ended", "standalone financial statements",
]

# Context phrases that suggest this is a segment, footnote, or related-party
# figure — real, but NOT the headline number a user is usually asking for.
LOW_CONFIDENCE_MARKERS = [
    "subsidiary", "related party", "segment", "sale of services to",
    "associate", "joint venture", "entity exercising significant influence",
    "previous year", "transportation services", "infrastructure support",
]


def score_confidence(context: str, has_explicit_unit: bool, was_space_grouped: bool) -> str:
    """Cheap, rule-based confidence label: 'high', 'medium', or 'low'.
    No ML — just keyword presence in the surrounding context, plus
    whether the number's unit/format was unambiguous."""
    ctx = context.lower()

    has_high_marker = any(m in ctx for m in HIGH_CONFIDENCE_MARKERS)
    has_low_marker = any(m in ctx for m in LOW_CONFIDENCE_MARKERS)

    if has_low_marker:
        return "low"

    if not has_explicit_unit:
        return "low"  # bare number, no crore/lakh/etc word — too risky to trust

    if was_space_grouped:
        # parsing itself involved a heuristic guess, cap at medium even
        # if context looks otherwise trustworthy
        return "medium" if has_high_marker else "low"

    if has_high_marker:
        return "high"

    return "medium"


def keyword_distance(context: str, keywords: list) -> int:
    """Chars between the END of the nearest keyword occurrence and the
    number (context ends where the number starts). On dense highlight
    pages ('Total Deposits ₹X crore − Total Advances ₹Y crore − …') every
    number has SEVERAL labels in its backward window — the right one is
    the label nearest to the number, so distance is the tie-breaker that
    picks the value actually belonging to this metric."""
    ctx = context.lower()
    best = None
    for kw in keywords:
        idx = ctx.rfind(kw.lower())
        if idx != -1:
            d = len(ctx) - (idx + len(kw))
            if best is None or d < best:
                best = d
    return best if best is not None else 1_000_000


def demote_confidence(confidence: str) -> str:
    """Drop a confidence label by one level. Used when a candidate's
    surrounding section doesn't belong to the target company (e.g. a
    bundled subsidiary's financials) — the number itself may be
    perfectly real, just not about the company being asked about."""
    if confidence == "high":
        return "medium"
    if confidence == "medium":
        return "low"
    return "low"


# ── core extraction: multi-candidate, not first-match-wins ──

def find_metric_candidates(
    text: str,
    keywords: list,
    min_val: float = 0,
    max_val: float = 1e15,
    context_window: int = 150,
    company: str | None = None
) -> list:
    """
    Scan the document for ALL plausible matches of a metric near the
    given keywords, instead of returning the first hit. Each candidate
    includes a confidence label so the caller (or the API layer) can
    decide whether to trust the top candidate or surface alternatives
    for disambiguation.

    If `company` is given, candidates found inside a bundled subsidiary's
    section (detected via find_company_headings/is_target_company) have
    their confidence demoted — the number may be real, just not about
    the company being asked about.

    Returns list of dicts, sorted by confidence (high > medium > low),
    each: {"value": float, "context": str, "confidence": str, "source": "regex"|"spacy"}
    """
    normalized_text = normalize_currency_symbols(text)
    candidates = []
    seen_spans = set()

    # NOTE: previously this function only scanned the first 100k-150k
    # characters. Real annual reports run 300k-400k+ characters, and
    # the actual financial statements (Balance Sheet, P&L) routinely
    # start PAST that cutoff (confirmed on a real filing: "revenue from
    # operations" first appeared at char ~252,000). The old cutoff meant
    # the real consolidated figures were never even scanned. Removing
    # the hard slice for the regex pass; spaCy is slower so it keeps a
    # generous but real cap rather than no cap at all.
    REGEX_SCAN_LIMIT = 600_000
    SPACY_SCAN_LIMIT = 300_000

    headings = find_company_headings(normalized_text) if company else []

    # ── approach 1: regex for Indian formats (₹/Rs/INR + crore/lakh) ──
    # unit group is intentionally still optional in the regex itself
    # (real filings DO sometimes state amounts without a unit word
    # right next to the number, relying on a table-header unit instead)
    # — but now we track has_explicit_unit and feed it into confidence
    # scoring instead of silently accepting bare numbers as "found."
    pattern = (
        r"₹\s*([\d][\d,\s]*(?:\.\d+)?)\s*"
        r"(crore|lakh|million|billion|trillion)?"
    )

    for match in re.finditer(pattern, normalized_text[:REGEX_SCAN_LIMIT], re.IGNORECASE):
        char_pos = match.start()
        context = same_sentence_context(normalized_text, char_pos, context_window)

        if not any(kw.lower() in context.lower() for kw in keywords):
            continue

        raw_num = match.group(1)
        unit = (match.group(2) or "").lower()
        has_explicit_unit = bool(unit)

        was_space_grouped = bool(re.search(r"\d\s+\d", raw_num))
        clean_num = normalize_grouped_digits(raw_num).replace(",", "")

        try:
            val = float(clean_num)
        except ValueError:
            continue

        if "crore" in unit:
            val *= 10_000_000
        elif "lakh" in unit:
            val *= 100_000
        elif "billion" in unit:
            val *= 1_000_000_000
        elif "million" in unit:
            val *= 1_000_000
        elif "trillion" in unit:
            val *= 1_000_000_000_000
        # no unit: val stays as the bare parsed number — low confidence,
        # handled by score_confidence, NOT silently trusted as-is

        if not (min_val <= val <= max_val):
            continue

        span_key = (char_pos, round(val, 2))
        if span_key in seen_spans:
            continue
        seen_spans.add(span_key)

        confidence = score_confidence(context, has_explicit_unit, was_space_grouped)

        if company:
            owner = find_section_owner(char_pos, headings)
            owner_match = is_target_company(owner, company)
            if owner_match is False:
                confidence = demote_confidence(confidence)

        candidates.append({
            "value": val,
            "context": context.strip(),
            "confidence": confidence,
            "source": "regex",
            "currency": "INR",  # this pattern only matches after an explicit ₹ symbol
            "char_pos": char_pos,
            "kw_distance": keyword_distance(context, keywords)
        })

    # ── approach 1b: garbled-symbol fallback (font-encoding artifacts) ──
    # Different PDFs — and even different SECTIONS of the SAME PDF, if
    # produced with different fonts — can render the ₹ glyph as a totally
    # different substitute character depending on the embedded font's
    # internal mapping (confirmed on a real filing: one section used a
    # backtick, another used "J", another used "C", another used "H" for
    # the same ₹ symbol). Hardcoding each substitute character as we find
    # them is a losing whack-a-mole game — there's no fixed list that
    # covers every possible font's encoding choice.
    #
    # Instead: treat ANY single capital letter immediately before a
    # number as a POSSIBLE garbled ₹, but only accept it when "crore"/
    # "lakh" appears right after the number — that confirmation is what
    # makes accepting an otherwise-ambiguous bare letter safe. A lone
    # capital letter next to a number could be almost anything; a lone
    # capital letter next to a number immediately followed by "crore" is
    # specific enough to trust.
    garbled_symbol_pattern = (
        r"\b[A-Z]\s?([\d][\d,\s]*(?:\.\d+)?)\s*"
        r"(crore|lakh|crores|lac)\b"
    )

    for match in re.finditer(garbled_symbol_pattern, normalized_text[:REGEX_SCAN_LIMIT], re.IGNORECASE):
        char_pos = match.start()
        context = same_sentence_context(normalized_text, char_pos, context_window)

        if not any(kw.lower() in context.lower() for kw in keywords):
            continue

        raw_num = match.group(1)
        unit = match.group(2).lower()  # always present — required by this pattern

        was_space_grouped = bool(re.search(r"\d\s+\d", raw_num))
        clean_num = normalize_grouped_digits(raw_num).replace(",", "")

        try:
            val = float(clean_num)
        except ValueError:
            continue

        if "crore" in unit:
            val *= 10_000_000
        elif "lakh" in unit or "lac" in unit:
            val *= 100_000

        if not (min_val <= val <= max_val):
            continue

        span_key = (char_pos, round(val, 2))
        if span_key in seen_spans:
            continue
        seen_spans.add(span_key)

        # unit is always present here by construction, so has_explicit_unit
        # is always True — confidence scoring proceeds the same way as the
        # main ₹ pattern, just via a different (less certain) symbol route
        confidence = score_confidence(context, True, was_space_grouped)

        if company:
            owner = find_section_owner(char_pos, headings)
            owner_match = is_target_company(owner, company)
            if owner_match is False:
                confidence = demote_confidence(confidence)

        candidates.append({
            "value": val,
            "context": context.strip(),
            "confidence": confidence,
            "source": "regex_garbled_symbol",
            "currency": "INR",  # this pattern requires crore/lakh confirmation by construction
            "char_pos": char_pos,
            "kw_distance": keyword_distance(context, keywords)
        })

    # ── approach 2: spaCy MONEY entities fallback (western $/£ formats) ──
    nlp = get_spacy_nlp()
    if nlp is not None:
        doc = nlp(normalized_text[:SPACY_SCAN_LIMIT])
        for ent in doc.ents:
            if ent.label_ != "MONEY":
                continue

            char_pos = ent.start_char
            context = same_sentence_context(normalized_text, char_pos, context_window)

            if not any(kw.lower() in context.lower() for kw in keywords):
                continue

            val = parse_value(ent.text)
            if val is None or not (min_val <= val <= max_val):
                continue

            span_key = (char_pos, round(val, 2))
            if span_key in seen_spans:
                continue
            seen_spans.add(span_key)

            has_explicit_unit = any(
                u in ent.text.lower()
                for u in ("billion", "million", "trillion", "crore", "lakh")
            )
            confidence = score_confidence(context, has_explicit_unit, False)

            currency = "INR" if any(
                u in ent.text.lower() for u in ("crore", "lakh")
            ) else "USD"

            if company:
                owner = find_section_owner(char_pos, headings)
                owner_match = is_target_company(owner, company)
                if owner_match is False:
                    confidence = demote_confidence(confidence)

            candidates.append({
                "value": val,
                "context": context.strip(),
                "confidence": confidence,
                "source": "spacy",
                "currency": currency,
                "char_pos": char_pos,
                "kw_distance": keyword_distance(context, keywords)
            })

    confidence_rank = {"high": 0, "medium": 1, "low": 2}
    # Ranking: a keyword sitting DIRECTLY before the number (<=25 chars,
    # i.e. "Total Deposits ₹27,14,714.9 crore") is stronger evidence that
    # the number belongs to THIS metric than any generic context marker —
    # on dense highlight pages the confidence markers ("total income",
    # "net sales") boost neighbouring items' numbers, so confidence alone
    # picked wrong values (measured 0/6 top-candidate on a real filing).
    # Within the same proximity bucket, confidence then distance decide.
    candidates.sort(key=lambda c: (
        0 if c.get("kw_distance", 1_000_000) <= 25 else 1,
        confidence_rank.get(c["confidence"], 3),
        c.get("kw_distance", 1_000_000)
    ))

    return candidates


def find_metric_in_text(
    text: str,
    keywords: list,
    min_val: float = 0,
    max_val: float = 1e15,
    company: str | None = None
) -> dict | None:
    """
    Main metric lookup. Returns a dict describing the best answer AND
    whether it's safe to trust outright:

      {"value": float, "confidence": "high"|"medium"|"low",
       "alternatives": [...], "needs_clarification": bool}

    needs_clarification is True when the top candidate isn't 'high'
    confidence, OR when multiple candidates disagree by a large margin
    (e.g. a segment figure vs a consolidated figure) — signaling the
    API layer should surface alternatives instead of silently picking one.

    `company`, if given, enables entity-boundary checking — candidates
    found inside a bundled subsidiary's section get demoted instead of
    competing equally with the actual target company's figures.
    """
    candidates = find_metric_candidates(
        text, keywords, min_val, max_val, company=company
    )

    if not candidates:
        return None

    top = candidates[0]
    alternatives = candidates[1:5]  # cap how many we carry around

    disagreement = False
    if alternatives:
        # if any other candidate differs by more than 10x from the top
        # candidate, that's a sign we may be looking at a segment number
        # vs a consolidated number rather than noise/duplicates
        for alt in alternatives:
            if top["value"] == 0:
                continue
            ratio = max(top["value"], alt["value"]) / min(
                top["value"], alt["value"]
            ) if min(top["value"], alt["value"]) > 0 else float("inf")
            if ratio >= 10:
                disagreement = True
                break

    needs_clarification = (top["confidence"] != "high") or disagreement

    return {
        "value": top["value"],
        "confidence": top["confidence"],
        "currency": top.get("currency", "USD"),
        "char_pos": top.get("char_pos"),
        "alternatives": alternatives,
        "needs_clarification": needs_clarification
    }


def find_ratio_in_text(text: str, keywords: list) -> float | None:
    """Find percentage/ratio values near keywords. Scans the same range
    as the money pass — the old 100k-char cap silently missed ratios
    stated in highlight pages past that point (confirmed on a real
    filing: the correct capital-adequacy figure sat at ~char 130k while
    an unrelated early '%' matched instead)."""
    text_lower = text[:600_000].lower()
    votes = []
    for kw in keywords:
        # word-boundary match over ALL occurrences: substring find() let
        # short keywords hit inside other words ("car" matched "card" and
        # returned a random early percentage on a real filing), and the
        # first occurrence of a keyword often has no % nearby at all
        pattern = r"\b" + re.escape(kw.lower()) + r"\b"
        for m in list(re.finditer(pattern, text_lower))[:20]:
            snippet = text_lower[m.start():m.start() + 200]
            # Indian filings state ratios as "19.6%", "19.6 per cent" AND
            # in table form "ratio (%) 1.33" (number AFTER the % sign) —
            # counting every form lets the repeated true value outvote a
            # one-off layout-scrambled pairing
            pct = re.search(r"(\d+\.?\d*)\s*(?:%|per\s?cent\b|percent\b)", snippet)
            if not pct:
                pct = re.search(r"\(%\)\s*(\d+\.?\d*)", snippet)
            if pct:
                try:
                    votes.append(float(pct.group(1)))
                except ValueError:
                    continue
    # NOTE: all keywords vote (no early break) — for ratios the keyword
    # list is true synonyms ("gross npa"/"gnpa"), and the synonym
    # occurrences are exactly what outvotes a scrambled one-off

    if not votes:
        return None

    # Majority vote across occurrences: filings state their headline
    # ratios several times, while a layout-scrambled infographic page
    # (real case: 'capital adequacy ratio' immediately followed by the
    # return-on-assets figure after PDF text extraction) produces a
    # one-off wrong pairing. The repeated value is the trustworthy one;
    # ties fall back to first-seen order.
    counts = {}
    for v in votes:
        counts[v] = counts.get(v, 0) + 1
    return max(votes, key=lambda v: (counts[v], -votes.index(v)))


# ── sector-specific extractors ────────────────────────────────
# NOTE: these now return the dict shape from find_metric_in_text
# (value/confidence/alternatives/needs_clarification) instead of a bare
# float. main.py response building needs to account for this.

def extract_bank(text: str, company: str | None = None) -> dict:
    return {
        "total_income": find_metric_in_text(text,
            ["total income", "net revenue", "total revenue"],
            min_val=1_000_000, company=company),
        "net_interest_income": find_metric_in_text(text,
            ["net interest income", "NII"],
            min_val=1_000_000, company=company),
        "profit_after_tax": find_metric_in_text(text,
            ["profit after tax", "PAT", "net profit"],
            min_val=100_000, company=company),
        "total_assets": find_metric_in_text(text,
            ["total assets", "balance sheet size"],
            min_val=1_000_000, company=company),
        "advances": find_metric_in_text(text,
            ["total advances", "gross advances", "loan book"],
            min_val=1_000_000, company=company),
        "deposits": find_metric_in_text(text,
            ["total deposits"],
            min_val=1_000_000, company=company),
        "gross_npa_pct": find_ratio_in_text(text,
            ["gross npa", "gnpa"]),
        "net_npa_pct": find_ratio_in_text(text,
            ["net npa", "nnpa"]),
        "casa_ratio": find_ratio_in_text(text,
            ["casa ratio", "casa"]),
        "capital_adequacy": find_ratio_in_text(text,
            ["capital adequacy", "crar", "car"]),
    }


def extract_it(text: str, company: str | None = None) -> dict:
    return {
        "revenue": find_metric_in_text(text,
            ["revenue from operations", "total revenue", "net revenue", "consolidated revenue"],
            min_val=1_000_000, company=company),
        "net_income": find_metric_in_text(text,
            ["profit after tax", "PAT", "net income", "net profit"],
            min_val=100_000, company=company),
        "operating_income": find_metric_in_text(text,
            ["operating income", "EBIT", "income from operations"],
            min_val=100_000, company=company),
        "cash": find_metric_in_text(text,
            ["cash and cash equivalents", "cash and bank"],
            min_val=100_000, company=company),
        "total_assets": find_metric_in_text(text,
            ["total assets"],
            min_val=1_000_000, company=company),
        "ebit_margin": find_ratio_in_text(text,
            ["ebit margin", "operating margin"]),
        "attrition": find_ratio_in_text(text,
            ["attrition rate", "attrition"]),
    }


def extract_pharma(text: str, company: str | None = None) -> dict:
    return {
        "revenue": find_metric_in_text(text,
            ["revenue from operations", "net sales", "total revenue", "consolidated revenue"],
            min_val=1_000_000, company=company),
        "net_income": find_metric_in_text(text,
            ["profit after tax", "PAT", "net profit"],
            min_val=100_000, company=company),
        "r_and_d": find_metric_in_text(text,
            ["research and development", "R&D expenditure", "r&d expenses"],
            min_val=100_000, company=company),
        "ebitda": find_metric_in_text(text,
            ["EBITDA"],
            min_val=100_000, company=company),
        "ebitda_margin": find_ratio_in_text(text,
            ["ebitda margin"]),
        "total_assets": find_metric_in_text(text,
            ["total assets"],
            min_val=1_000_000, company=company),
    }


def extract_energy(text: str, company: str | None = None) -> dict:
    return {
        "revenue": find_metric_in_text(text,
            ["revenue from operations", "total revenue", "turnover", "consolidated revenue"],
            min_val=1_000_000, company=company),
        "net_income": find_metric_in_text(text,
            ["profit after tax", "PAT", "net profit"],
            min_val=100_000, company=company),
        "ebitda": find_metric_in_text(text,
            ["EBITDA"],
            min_val=100_000, company=company),
        "total_assets": find_metric_in_text(text,
            ["total assets"],
            min_val=1_000_000, company=company),
        "capex": find_metric_in_text(text,
            ["capital expenditure", "capex"],
            min_val=100_000, company=company),
        "debt": find_metric_in_text(text,
            ["total debt", "borrowings", "long-term debt"],
            min_val=100_000, company=company),
    }


def extract_manufacturing(text: str, company: str | None = None) -> dict:
    return {
        "revenue": find_metric_in_text(text,
            ["net sales", "revenue from operations", "turnover"],
            min_val=1_000_000, company=company),
        "net_income": find_metric_in_text(text,
            ["profit after tax", "PAT", "net profit"],
            min_val=100_000, company=company),
        "ebitda": find_metric_in_text(text,
            ["EBITDA"],
            min_val=100_000, company=company),
        "ebitda_margin": find_ratio_in_text(text,
            ["ebitda margin"]),
        "total_assets": find_metric_in_text(text,
            ["total assets"],
            min_val=1_000_000, company=company),
        "debt": find_metric_in_text(text,
            ["total debt", "borrowings"],
            min_val=100_000, company=company),
        "de_ratio": find_ratio_in_text(text,
            ["debt to equity", "d/e ratio"]),
    }


def extract_general(text: str, company: str | None = None) -> dict:
    return {
        "revenue": find_metric_in_text(text,
            ["total revenue", "net revenue", "revenue from operations",
             "net sales", "total net sales", "consolidated revenue"],
            min_val=1_000_000, company=company),
        "net_income": find_metric_in_text(text,
            ["net income", "profit after tax", "PAT", "net profit"],
            min_val=100_000, company=company),
        "gross_profit": find_metric_in_text(text,
            ["gross profit"],
            min_val=100_000, company=company),
        "operating_income": find_metric_in_text(text,
            ["operating income", "income from operations"],
            min_val=100_000, company=company),
        "total_assets": find_metric_in_text(text,
            ["total assets"],
            min_val=1_000_000, company=company),
        "cash": find_metric_in_text(text,
            ["cash and cash equivalents"],
            min_val=100_000, company=company),
        "eps": find_ratio_in_text(text,
            ["earnings per share", "diluted eps", "basic eps"]),
    }


# ── main entry point ──────────────────────────────────────────

SECTOR_EXTRACTORS = {
    "BANK": extract_bank,
    "IT": extract_it,
    "PHARMA": extract_pharma,
    "ENERGY": extract_energy,
    "MANUFACTURING": extract_manufacturing,
    "GENERAL": extract_general,
}


def extract_metrics(text: str, company: str | None = None) -> dict:
    sector = detect_sector(text)
    print(f"Detected sector: {sector}")
    extractor = SECTOR_EXTRACTORS.get(sector, extract_general)
    raw = extractor(text, company=company)
    # filter out metrics where nothing was found at all (None);
    # metrics that WERE found but are low-confidence/ambiguous are
    # kept as-is (full dict shape) so the API layer can decide what to do
    return {k: v for k, v in raw.items() if v is not None}


if __name__ == "__main__":
    bank_text = """
    HDFC Bank reported total income of ₹250,000 crore for FY2024.
    Net interest income stood at ₹89,000 crore.
    Profit after tax was ₹60,812 crore.
    Total deposits were ₹2,300,000 crore.
    Gross NPA ratio was 1.24%. Net NPA was 0.33%.
    CASA ratio stood at 38.2%. Capital adequacy ratio was 19.3%.
    """
    print("Bank metrics:")
    for k, v in extract_metrics(bank_text, company="HDFC Bank").items():
        print(f"  {k}: {v}")

    print()

    # real RIL-style text: backtick instead of ₹, space-grouped digits,
    # a segment/related-party figure that should NOT win over a
    # consolidated figure stated elsewhere
    ril_text = """
    Results of Operations and the State of Company's Affairs During the
    year, the Company's Net profit was ` 983 lakh as compared to ` 1,021
    lakh in the previous year. Revenue from transportation services was
    ` 3,317 lakh as compared to ` 3,350 lakh in the previous year.

    Revenue of ` 48 88 Lakh (Previous Year ` 57 43 Lakh) arose from Sale
    of Services to Reliance Industries Limited (Entity exercising
    significant influence, the largest customer).

    The Consolidated total revenue from operations for the year was
    ` 9,64,693 crore, compared to ` 9,01,064 crore in the previous year.
    """
    print("RIL-style metrics:")
    for k, v in extract_metrics(ril_text, company="RIL").items():
        print(f"  {k}: {v}")

    print()

    # bundled-subsidiary test: simulates a real Indian filing where a
    # subsidiary's full financial statements are embedded inside the
    # parent's annual report PDF. Without entity-boundary checking, the
    # subsidiary's revenue could be mistaken for the parent's.
    bundled_text = """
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
    print("Bundled-subsidiary test metrics (target company = RIL):")
    for k, v in extract_metrics(bundled_text, company="RIL").items():
        print(f"  {k}: {v}")
