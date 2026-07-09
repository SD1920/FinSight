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


# ── prior-year guard ─────────────────────────────────────────
# Filings state last year's figure right next to this year's ("PAT for
# FY 2024 was ₹45,908 crore ... over the PAT of ₹42,147 crore in FY
# 2023"). The prior-year number often sits CLOSER to the metric label,
# so proximity ranking picks it. The year marker that disambiguates
# ("in FY 2023", "in the previous year") comes AFTER the number — a
# small forward peek catches it where the backward context can't.
FORWARD_YEAR_WINDOW = 32

_YEAR_TOKEN_RE = re.compile(r"(?:FY\s?'?|March 31,\s?)?(19\d\d|20\d\d)")
_PRIOR_PHRASE_RE = re.compile(r"previous year|prior year", re.IGNORECASE)


def is_prior_period_candidate(
    text: str, match_end: int, filing_year: str | None
) -> bool:
    """True when the text right after a matched number marks it as a
    prior period's figure: an explicit different year ("in FY 2023" on a
    2024 filing) or a "previous/prior year" phrase."""
    if not filing_year:
        return False
    fwd = text[match_end:match_end + FORWARD_YEAR_WINDOW]
    if _PRIOR_PHRASE_RE.search(fwd):
        return True
    try:
        target = int(str(filing_year)[:4])
    except ValueError:
        return False
    for m in _YEAR_TOKEN_RE.finditer(fwd):
        if int(m.group(1)) != target:
            return True
    return False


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
    company: str | None = None,
    competing_keywords: list | None = None,
    filing_year: str | None = None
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

        prior = is_prior_period_candidate(
            normalized_text, match.end(), filing_year)
        if prior:
            confidence = demote_confidence(confidence)

        candidates.append({
            "value": val,
            "context": context.strip(),
            "confidence": confidence,
            "source": "regex",
            "currency": "INR",  # this pattern only matches after an explicit ₹ symbol
            "char_pos": char_pos,
            "kw_distance": keyword_distance(context, keywords),
            "prior_period": prior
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

        prior = is_prior_period_candidate(
            normalized_text, match.end(), filing_year)
        if prior:
            confidence = demote_confidence(confidence)

        candidates.append({
            "value": val,
            "context": context.strip(),
            "confidence": confidence,
            "source": "regex_garbled_symbol",
            "currency": "INR",  # this pattern requires crore/lakh confirmation by construction
            "char_pos": char_pos,
            "kw_distance": keyword_distance(context, keywords),
            "prior_period": prior
        })

    # ── approach 1c: statement-table rows (bare numbers, implied crore) ──
    # Balance sheets state the unit ONCE in a header ("₹ crore") and the
    # rows are bare: "Cash and cash equivalents 8(c) 9,016 7,123". No ₹
    # near the number means the patterns above never see it — a real
    # filing's cash figure was unreachable through any of them. Capture
    # keyword-led rows with an implied-crore reading. ALWAYS low
    # confidence (no explicit unit) so it never outranks an explicit-unit
    # candidate on confidence — only on label proximity, which is the
    # honest signal a table row has. Only applied to crore-denominated
    # documents.
    if re.search(r"\bcrore\b", normalized_text[:600_000], re.IGNORECASE):
        for kw_spec in keywords:
            kw = kw_spec[0] if isinstance(kw_spec, tuple) else kw_spec
            if len(kw) < 5:
                continue  # "PAT"-length keywords too collision-prone here
            row_pattern = (
                re.escape(kw.lower())
                # gap: optional note ref "8(c)" and/or short words —
                # never digits-with-commas, ₹, or newlines
                + r"(?:\s*\d{1,2}\s*\([a-z]\))?[A-Za-z\s\(\)\-,:]{0,26}?"
                # first grouped number on the row (current year column)
                + r"(\d{1,2},\d{2,3}(?:,\d{3})*(?:\.\d+)?)\b"
            )
            for match in re.finditer(
                row_pattern, normalized_text[:REGEX_SCAN_LIMIT], re.IGNORECASE
            ):
                char_pos = match.start()
                context = same_sentence_context(
                    normalized_text, match.start(1), context_window)

                raw_num = match.group(1)
                try:
                    val = float(raw_num.replace(",", ""))
                except ValueError:
                    continue
                val *= 10_000_000  # implied crore

                if not (min_val <= val <= max_val):
                    continue

                span_key = (match.start(1), round(val, 2))
                if span_key in seen_spans:
                    continue
                seen_spans.add(span_key)

                confidence = "low"  # implied unit — never trust outright
                if company:
                    owner = find_section_owner(char_pos, headings)
                    if is_target_company(owner, company) is False:
                        continue  # subsidiary table row: skip entirely

                prior = is_prior_period_candidate(
                    normalized_text, match.end(1), filing_year)

                candidates.append({
                    "value": val,
                    "context": context.strip(),
                    "confidence": confidence,
                    "source": "table_row",
                    "currency": "INR",
                    "char_pos": char_pos,
                    "kw_distance": keyword_distance(context, keywords),
                    "prior_period": prior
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

            prior = is_prior_period_candidate(
                normalized_text, ent.end_char, filing_year)
            if prior:
                confidence = demote_confidence(confidence)

            candidates.append({
                "value": val,
                "context": context.strip(),
                "confidence": confidence,
                "source": "spacy",
                "currency": currency,
                "char_pos": char_pos,
                "kw_distance": keyword_distance(context, keywords),
                "prior_period": prior
            })

    # ── label-collision guard ────────────────────────────────
    # A backward context window can contain ANOTHER metric's label
    # sitting CLOSER to the number than this metric's own keyword
    # ("Total Income … Net Profit increased … to ₹67,347.4 crore" —
    # matched keyword "total income", but the number belongs to "net
    # profit"). When a competing label is nearer, the number is almost
    # certainly the competitor's: demote and strip the proximity
    # privilege so a clean candidate elsewhere outranks it. Short
    # competitor tokens ("PAT", "car") are excluded — substring rfind
    # would hit inside unrelated words.
    if competing_keywords:
        comp = [k for k in competing_keywords if len(k) >= 5]
        for c in candidates:
            comp_dist = keyword_distance(c["context"], comp)
            if comp_dist < c.get("kw_distance", 1_000_000):
                c["label_collision"] = True
                c["confidence"] = demote_confidence(c["confidence"])

    confidence_rank = {"high": 0, "medium": 1, "low": 2}
    # Ranking: a keyword sitting DIRECTLY before the number (<=25 chars,
    # i.e. "Total Deposits ₹27,14,714.9 crore") is stronger evidence that
    # the number belongs to THIS metric than any generic context marker —
    # on dense highlight pages the confidence markers ("total income",
    # "net sales") boost neighbouring items' numbers, so confidence alone
    # picked wrong values (measured 0/6 top-candidate on a real filing).
    # Within the same proximity bucket, confidence then distance decide.
    # Candidates whose window collided with a competing label lose the
    # proximity bucket regardless of their own distance.
    # Prior-period candidates lose the proximity bucket the same way
    # label collisions do — "PAT of ₹42,147 crore in FY 2023" sits
    # closest to the label precisely BECAUSE it's the comparison figure.
    candidates.sort(key=lambda c: (
        0 if (
            c.get("kw_distance", 1_000_000) <= 25
            and not c.get("label_collision")
            and not c.get("prior_period")
        ) else 1,
        confidence_rank.get(c["confidence"], 3),
        c.get("kw_distance", 1_000_000)
    ))

    return candidates


def find_metric_in_text(
    text: str,
    keywords: list,
    min_val: float = 0,
    max_val: float = 1e15,
    company: str | None = None,
    competing_keywords: list | None = None,
    filing_year: str | None = None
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
        text, keywords, min_val, max_val, company=company,
        competing_keywords=competing_keywords, filing_year=filing_year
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


# Hedge words that precede a percentage which is NOT a stated headline
# ratio ("Over 50 per cent are opting for additional products", "more
# than 97% of transactions"). Real headline ratios are stated bare:
# "CASA Deposits accounted for 34.8 per cent", "GNPA stood at 1.33%".
# Confirmed on a real filing: the hedged "Over 50 per cent" outvoted the
# true CASA figure before this guard existed.
RATIO_HEDGE_WORDS = re.compile(
    r"(?:over|more\s+than|up\s+to|nearly|about|around|at\s+least|almost)\s*$"
)


def find_ratio_in_text(text: str, keywords: list) -> float | None:
    """Find percentage/ratio values near keywords. Scans the same range
    as the money pass — the old 100k-char cap silently missed ratios
    stated in highlight pages past that point (confirmed on a real
    filing: the correct capital-adequacy figure sat at ~char 130k while
    an unrelated early '%' matched instead).

    `keywords` items are either "keyword" (vote weight 1) or
    ("keyword", weight). Weighting exists because bare fallback keywords
    ("casa") match narrative mentions that pair with unrelated
    percentages, while specific phrasings ("casa deposits accounted
    for") almost always sit next to the true figure — the specific
    match must be able to outvote several junk generic matches."""
    text_lower = text[:600_000].lower()
    votes = []  # (value, weight)
    for kw_spec in keywords:
        kw, weight = kw_spec if isinstance(kw_spec, tuple) else (kw_spec, 1)
        # word-boundary match over ALL occurrences: substring find() let
        # short keywords hit inside other words ("car" matched "card" and
        # returned a random early percentage on a real filing), and the
        # first occurrence of a keyword often has no % nearby at all
        pattern = r"\b" + re.escape(kw.lower()) + r"\b"
        for m in list(re.finditer(pattern, text_lower))[:20]:
            snippet = text_lower[m.start():m.start() + 120]
            # Indian filings state ratios as "19.6%", "19.6 per cent" AND
            # in table form "ratio (%) 1.33" (number AFTER the % sign) —
            # counting every form lets the repeated true value outvote a
            # one-off layout-scrambled pairing
            pct = re.search(r"(\d+\.?\d*)\s*(?:%|per\s?cent\b|percent\b)", snippet)
            if not pct:
                pct = re.search(r"\(%\)\s*(\d+\.?\d*)", snippet)
            if not pct:
                continue
            # skip hedged percentages — "over 50 per cent [do X]" is a
            # behavioural stat, not the metric's stated value
            preceding = snippet[max(0, pct.start() - 12):pct.start()]
            if RATIO_HEDGE_WORDS.search(preceding):
                continue
            try:
                votes.append((float(pct.group(1)), weight))
            except ValueError:
                continue
    # NOTE: all keywords vote (no early break) — synonym occurrences are
    # exactly what outvotes a scrambled one-off

    if not votes:
        return None

    # Weighted majority vote across occurrences: filings state their
    # headline ratios several times, while a layout-scrambled infographic
    # page produces a one-off wrong pairing. The repeated/specific value
    # is the trustworthy one; ties fall back to first-seen order.
    counts = {}
    first_seen = {}
    for i, (v, w) in enumerate(votes):
        counts[v] = counts.get(v, 0) + w
        first_seen.setdefault(v, i)
    return max(counts, key=lambda v: (counts[v], -first_seen[v]))


# ── sector-specific extractors ────────────────────────────────
# NOTE: these now return the dict shape from find_metric_in_text
# (value/confidence/alternatives/needs_clarification) instead of a bare
# float. main.py response building needs to account for this.

def _extract_money_metrics(
    text: str, spec: dict, company: str | None, year: str | None = None
) -> dict:
    """Run find_metric_in_text for every money metric in `spec`
    ({name: {"keywords": [...], "min_val": float}}), wiring each metric's
    competing_keywords to the union of its NEIGHBOURS' keywords — the
    label-collision guard can only work if a metric knows what the other
    labels on the same page look like. `year` powers the prior-period
    guard (comparison figures from last year demoted)."""
    out = {}
    for name, cfg in spec.items():
        competing = [
            kw
            for other, ocfg in spec.items() if other != name
            for kw in ocfg["keywords"]
        ]
        out[name] = find_metric_in_text(
            text,
            cfg["keywords"],
            min_val=cfg.get("min_val", 0),
            company=company,
            competing_keywords=competing,
            filing_year=year,
        )
    return out


BANK_MONEY_SPEC = {
    "total_income": {
        "keywords": ["total income", "net revenue", "total revenue"],
        "min_val": 1_000_000},
    "net_interest_income": {
        "keywords": ["net interest income", "NII"],
        "min_val": 1_000_000},
    "profit_after_tax": {
        "keywords": ["profit after tax", "PAT", "net profit"],
        "min_val": 100_000},
    "total_assets": {
        "keywords": ["total assets", "balance sheet size"],
        "min_val": 1_000_000},
    "advances": {
        "keywords": ["total advances", "gross advances", "loan book"],
        "min_val": 1_000_000},
    "deposits": {
        "keywords": ["total deposits"],
        "min_val": 1_000_000},
}


def extract_bank(text: str, company: str | None = None, year: str | None = None) -> dict:
    metrics = _extract_money_metrics(text, BANK_MONEY_SPEC, company, year=year)
    metrics.update({
        "gross_npa_pct": find_ratio_in_text(text,
            ["gross npa", "gnpa"]),
        "net_npa_pct": find_ratio_in_text(text,
            ["net npa", "nnpa"]),
        # weighted: filings rarely say "CASA ratio" — the true figure is
        # phrased "CASA Deposits accounted for 34.8 per cent" while bare
        # "CASA" narrative mentions pair with unrelated percentages
        "casa_ratio": find_ratio_in_text(text, [
            ("casa ratio", 3),
            ("casa deposits accounted for", 3),
            ("casa deposits", 2),
            ("casa", 1),
        ]),
        "capital_adequacy": find_ratio_in_text(text, [
            ("capital adequacy", 3),
            ("crar", 3),
            ("car", 1),
        ]),
    })
    return metrics


IT_MONEY_SPEC = {
    "revenue": {
        "keywords": ["revenue from operations", "total revenue", "net revenue", "consolidated revenue"],
        "min_val": 1_000_000},
    "net_income": {
        "keywords": ["profit after tax", "PAT", "net income", "net profit"],
        "min_val": 100_000},
    "operating_income": {
        "keywords": ["operating income", "EBIT", "income from operations"],
        "min_val": 100_000},
    "cash": {
        "keywords": ["cash and cash equivalents", "cash and bank"],
        "min_val": 100_000},
    "total_assets": {
        "keywords": ["total assets"],
        "min_val": 1_000_000},
}


def extract_it(text: str, company: str | None = None, year: str | None = None) -> dict:
    metrics = _extract_money_metrics(text, IT_MONEY_SPEC, company, year=year)
    metrics.update({
        "ebit_margin": find_ratio_in_text(text,
            [("ebit margin", 3), ("operating margin", 3)]),
        "attrition": find_ratio_in_text(text,
            [("attrition rate", 3), ("attrition", 1)]),
    })
    return metrics


PHARMA_MONEY_SPEC = {
    "revenue": {
        "keywords": ["revenue from operations", "net sales", "total revenue", "consolidated revenue"],
        "min_val": 1_000_000},
    "net_income": {
        "keywords": ["profit after tax", "PAT", "net profit"],
        "min_val": 100_000},
    "r_and_d": {
        "keywords": ["research and development", "R&D expenditure", "r&d expenses"],
        "min_val": 100_000},
    "ebitda": {
        "keywords": ["EBITDA"],
        "min_val": 100_000},
    "total_assets": {
        "keywords": ["total assets"],
        "min_val": 1_000_000},
}


def extract_pharma(text: str, company: str | None = None, year: str | None = None) -> dict:
    metrics = _extract_money_metrics(text, PHARMA_MONEY_SPEC, company, year=year)
    metrics.update({
        "ebitda_margin": find_ratio_in_text(text,
            ["ebitda margin"]),
    })
    return metrics


ENERGY_MONEY_SPEC = {
    "revenue": {
        "keywords": ["revenue from operations", "total revenue", "turnover", "consolidated revenue"],
        "min_val": 1_000_000},
    "net_income": {
        "keywords": ["profit after tax", "PAT", "net profit"],
        "min_val": 100_000},
    "ebitda": {
        "keywords": ["EBITDA"],
        "min_val": 100_000},
    "total_assets": {
        "keywords": ["total assets"],
        "min_val": 1_000_000},
    "capex": {
        "keywords": ["capital expenditure", "capex"],
        "min_val": 100_000},
    "debt": {
        "keywords": ["total debt", "borrowings", "long-term debt"],
        "min_val": 100_000},
}


def extract_energy(text: str, company: str | None = None, year: str | None = None) -> dict:
    return _extract_money_metrics(text, ENERGY_MONEY_SPEC, company, year=year)


MANUFACTURING_MONEY_SPEC = {
    "revenue": {
        "keywords": ["net sales", "revenue from operations", "turnover"],
        "min_val": 1_000_000},
    "net_income": {
        "keywords": ["profit after tax", "PAT", "net profit"],
        "min_val": 100_000},
    "ebitda": {
        "keywords": ["EBITDA"],
        "min_val": 100_000},
    "total_assets": {
        "keywords": ["total assets"],
        "min_val": 1_000_000},
    "debt": {
        "keywords": ["total debt", "borrowings"],
        "min_val": 100_000},
}


def extract_manufacturing(text: str, company: str | None = None, year: str | None = None) -> dict:
    metrics = _extract_money_metrics(text, MANUFACTURING_MONEY_SPEC, company, year=year)
    metrics.update({
        "ebitda_margin": find_ratio_in_text(text,
            ["ebitda margin"]),
        "de_ratio": find_ratio_in_text(text,
            ["debt to equity", "d/e ratio"]),
    })
    return metrics


GENERAL_MONEY_SPEC = {
    "revenue": {
        "keywords": ["total revenue", "net revenue", "revenue from operations",
                     "net sales", "total net sales", "consolidated revenue"],
        "min_val": 1_000_000},
    "net_income": {
        "keywords": ["net income", "profit after tax", "PAT", "net profit"],
        "min_val": 100_000},
    "gross_profit": {
        "keywords": ["gross profit"],
        "min_val": 100_000},
    "operating_income": {
        "keywords": ["operating income", "income from operations"],
        "min_val": 100_000},
    "total_assets": {
        "keywords": ["total assets"],
        "min_val": 1_000_000},
    "cash": {
        "keywords": ["cash and cash equivalents"],
        "min_val": 100_000},
}


def extract_general(text: str, company: str | None = None, year: str | None = None) -> dict:
    metrics = _extract_money_metrics(text, GENERAL_MONEY_SPEC, company, year=year)
    metrics.update({
        "eps": find_ratio_in_text(text,
            ["earnings per share", "diluted eps", "basic eps"]),
    })
    return metrics


# ── cross-metric consistency validation ──────────────────────
# Extraction picks each metric independently; an accountant reads the
# statement as a WHOLE. These rules encode the arithmetic relationships
# a bank's headline numbers must satisfy — when one is violated, the
# offending metric's own alternatives usually contain the true figure
# (confirmed on a real filing: the correct PAT sat in alternatives with
# context "NET PROFIT" while a subsidiary's PAT had won the top slot).
# Rule-based and auditable on purpose: numbers never come from the LLM,
# and neither do corrections.

def _metric_value(m):
    if isinstance(m, dict):
        return m.get("value")
    if isinstance(m, (int, float)):
        return float(m)
    return None


def _currencies_comparable(curs: dict, a: str, b: str) -> bool:
    """Cross-metric arithmetic only makes sense in one currency. Unknown
    (None) currencies are allowed through — ratios don't carry one."""
    ca, cb = curs.get(a), curs.get(b)
    return ca is None or cb is None or ca == cb


def _bank_violations(vals: dict, curs: dict) -> list:
    """vals: {metric_name: float|None}, curs: {metric_name: currency}.
    Returns a list of (rule_name, ordered_suspect_metrics) — first
    suspect is the metric most likely to be the wrong one."""
    out = []
    ti, nii = vals.get("total_income"), vals.get("net_interest_income")
    pat, dep = vals.get("profit_after_tax"), vals.get("deposits")

    # NII is a component of total income — can never exceed it. When
    # violated, total_income is the usual culprit (its label collides
    # with neighbouring narrative figures more often than NII's does).
    if ti is not None and nii is not None and \
            _currencies_comparable(curs, "total_income", "net_interest_income") \
            and ti < nii:
        out.append(("total_income >= net_interest_income",
                    ["total_income", "net_interest_income"]))

    if pat is not None and ti is not None and \
            _currencies_comparable(curs, "profit_after_tax", "total_income") \
            and pat >= ti:
        out.append(("profit_after_tax < total_income",
                    ["profit_after_tax", "total_income"]))

    # PAT for any real bank sits in a sane band relative to deposits
    # (HDFC FY25: 67,347/27,14,715 Cr ≈ 2.5%). A subsidiary's PAT
    # misattributed to the parent (real case: ₹1,125 Cr ≈ 0.04%) falls
    # far outside it.
    if pat is not None and dep and \
            _currencies_comparable(curs, "profit_after_tax", "deposits"):
        ratio = pat / dep
        if not (0.001 <= ratio <= 0.10):
            out.append(("profit_after_tax within [0.1%, 10%] of deposits",
                        ["profit_after_tax"]))

    return out


def _it_violations(vals: dict, curs: dict) -> list:
    """IT-sector accounting identities. Real case that motivated the
    currency rule: TCS revenue extracted as $29.1B (the filing states
    both) while net_income came out in ₹ — cross-metric arithmetic on
    mixed currencies is meaningless, and the fix (promote the ₹ revenue
    alternative) also makes the displayed metric set self-consistent."""
    out = []
    ni, rev = vals.get("net_income"), vals.get("revenue")
    cash, ta = vals.get("cash"), vals.get("total_assets")

    if ni is not None and rev is not None:
        if not _currencies_comparable(curs, "net_income", "revenue"):
            out.append(("net_income and revenue in the same currency",
                        ["revenue", "net_income"]))
        elif ni >= rev:
            out.append(("net_income < revenue", ["net_income", "revenue"]))
        # IT-services net margin band (TCS FY24 ≈ 19%) — catches
        # order-of-magnitude misattributions, not small mispicks
        elif not (0.03 <= ni / rev <= 0.40):
            out.append(("net_income within [3%, 40%] of revenue",
                        ["net_income", "revenue"]))

    if cash is not None and ta is not None and \
            _currencies_comparable(curs, "cash", "total_assets") and \
            cash > ta:
        out.append(("cash <= total_assets", ["cash", "total_assets"]))

    return out


SECTOR_VALIDATORS = {
    "BANK": _bank_violations,
    "IT": _it_violations,
}


def validate_bank_consistency(metrics: dict) -> dict:
    """Backward-compatible wrapper — the generic engine below now serves
    every sector that has a rule set in SECTOR_VALIDATORS."""
    return validate_consistency(metrics, "BANK")


def validate_consistency(metrics: dict, sector: str) -> dict:
    """Check extracted metrics against the sector's cross-metric rules;
    when a rule fails, try promoting an alternative candidate of the
    suspect metric that fixes it without introducing new violations.
    Promotions are capped at 'medium' confidence and flagged
    needs_clarification — the fix is surfaced, not hidden. Metrics that
    stay inconsistent are demoted + flagged instead."""
    violations_fn = SECTOR_VALIDATORS.get(sector)
    if violations_fn is None:
        return metrics

    def current_vals():
        return {n: _metric_value(m) for n, m in metrics.items()}

    def current_curs():
        return {
            n: (m.get("currency") if isinstance(m, dict) else None)
            for n, m in metrics.items()
        }

    for _pass in range(3):
        violations = violations_fn(current_vals(), current_curs())
        if not violations:
            return metrics

        fixed_something = False
        for rule_name, suspects in violations:
            for name in suspects:
                metric = metrics.get(name)
                if not isinstance(metric, dict):
                    continue
                for alt in metric.get("alternatives", []):
                    alt_val = alt.get("value")
                    if alt_val is None or alt_val == metric.get("value"):
                        continue
                    trial = current_vals()
                    trial[name] = alt_val
                    trial_curs = current_curs()
                    trial_curs[name] = alt.get("currency")
                    # An alternative qualifies if it fixes THIS rule
                    # without introducing any new violation. Requiring it
                    # to fix everything at once fails when several
                    # metrics are wrong simultaneously (real HDFC FY25:
                    # total_income AND profit_after_tax both held wrong
                    # values — no single swap could satisfy all rules,
                    # so nothing got promoted). One fix per pass, then
                    # re-evaluate; the outer loop converges.
                    before = {r for r, _ in violations}
                    after = {r for r, _ in violations_fn(trial, trial_curs)}
                    if rule_name in after or not after.issubset(before):
                        continue
                    # promote: this alternative satisfies every rule
                    demoted_top = {
                        "value": metric.get("value"),
                        "context": "demoted by consistency validator "
                                   f"(failed: {rule_name})",
                        "confidence": "low",
                        "source": "validator",
                        "currency": metric.get("currency"),
                        "char_pos": metric.get("char_pos"),
                    }
                    metric["value"] = alt_val
                    metric["currency"] = alt.get("currency", metric.get("currency"))
                    metric["char_pos"] = alt.get("char_pos", metric.get("char_pos"))
                    rank = {"high": 0, "medium": 1, "low": 2}
                    alt_conf = alt.get("confidence", "low")
                    metric["confidence"] = (
                        "medium" if rank.get(alt_conf, 2) <= 1 else "low"
                    )
                    metric["needs_clarification"] = True
                    alt_ctx = " ".join(str(alt.get("context", "")).split())[:60]
                    metric["validator_note"] = (
                        f"promoted alternative (context: "
                        f"'{alt_ctx}') to satisfy: {rule_name}"
                    )
                    metric["alternatives"] = (
                        [demoted_top]
                        + [a for a in metric.get("alternatives", []) if a is not alt]
                    )[:5]
                    fixed_something = True
                    break
                if fixed_something:
                    break
            if fixed_something:
                break  # re-evaluate all rules from scratch after each fix

        if not fixed_something:
            # no alternative resolves the remaining violations — demote
            # and flag every implicated metric rather than pick a side
            for rule_name, suspects in violations:
                for name in suspects:
                    metric = metrics.get(name)
                    if isinstance(metric, dict):
                        metric["confidence"] = demote_confidence(
                            metric.get("confidence", "medium"))
                        metric["needs_clarification"] = True
                        metric.setdefault(
                            "validator_note",
                            f"unresolved cross-metric inconsistency: {rule_name}")
            return metrics

    return metrics


# ── main entry point ──────────────────────────────────────────

SECTOR_EXTRACTORS = {
    "BANK": extract_bank,
    "IT": extract_it,
    "PHARMA": extract_pharma,
    "ENERGY": extract_energy,
    "MANUFACTURING": extract_manufacturing,
    "GENERAL": extract_general,
}


def extract_metrics(
    text: str, company: str | None = None, year: str | None = None
) -> dict:
    sector = detect_sector(text)
    print(f"Detected sector: {sector}")
    extractor = SECTOR_EXTRACTORS.get(sector, extract_general)
    raw = extractor(text, company=company, year=year)
    # filter out metrics where nothing was found at all (None);
    # metrics that WERE found but are low-confidence/ambiguous are
    # kept as-is (full dict shape) so the API layer can decide what to do
    metrics = {k: v for k, v in raw.items() if v is not None}
    metrics = validate_consistency(metrics, sector)
    return metrics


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
