# backend/metrics_extractor.py
import re
import spacy
from backend.sector import detect_sector

nlp = spacy.load("en_core_web_sm")

# ── helpers ───────────────────────────────────────────────

def parse_value(money_text: str) -> float | None:
    """Convert money string to absolute float value."""
    try:
        mt = money_text.lower().strip()
        # remove currency symbols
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
    except:
        return None


def find_metric_in_text(text: str, keywords: list, min_val: float = 0, max_val: float = 1e15) -> float | None:
    
    # approach 1 — regex for Indian formats (₹ crore/lakh) — run FIRST
    pattern = r"(?:₹|Rs\.?|INR)\s*([\d,]+(?:\.\d+)?)\s*(crore|lakh|million|billion)?"
    for match in re.finditer(pattern, text[:100000]):
        char_pos = match.start()
        context = text[max(0, char_pos-150):char_pos].lower()
        if any(kw.lower() in context for kw in keywords):
            num = match.group(1).replace(",","")
            unit = (match.group(2) or "").lower()
            try:
                val = float(num)
                if "crore" in unit: val *= 10_000_000
                elif "lakh" in unit: val *= 100_000
                elif "billion" in unit: val *= 1_000_000_000
                elif "million" in unit: val *= 1_000_000
                if min_val <= val <= max_val:
                    return val
            except:
                continue

    # approach 2 — spaCy MONEY entities fallback (for USD/western formats)
    doc = nlp(text[:100000])
    for ent in doc.ents:
        if ent.label_ != "MONEY":
            continue
        char_pos = ent.start_char
        context = text[max(0, char_pos-150):char_pos].lower()
        if any(kw.lower() in context for kw in keywords):
            val = parse_value(ent.text)
            if val and min_val <= val <= max_val:
                return val

    return None


def find_ratio_in_text(text: str, keywords: list) -> float | None:
    """Find percentage/ratio values near keywords."""
    text_lower = text[:100000].lower()
    for kw in keywords:
        idx = text_lower.find(kw.lower())
        if idx == -1:
            continue
        # look for % pattern within 200 chars after keyword
        snippet = text_lower[idx:idx+200]
        match = re.search(r"(\d+\.?\d*)\s*%", snippet)
        if match:
            try:
                return float(match.group(1))
            except:
                continue
    return None


# ── sector-specific extractors ────────────────────────────

def extract_bank(text: str) -> dict:
    return {
        "total_income": find_metric_in_text(text,
            ["total income", "net revenue", "total revenue"],
            min_val=1_000_000),
        "net_interest_income": find_metric_in_text(text,
            ["net interest income", "NII"],
            min_val=1_000_000),
        "profit_after_tax": find_metric_in_text(text,
            ["profit after tax", "PAT", "net profit"],
            min_val=100_000),
        "total_assets": find_metric_in_text(text,
            ["total assets", "balance sheet size"],
            min_val=1_000_000),
        "advances": find_metric_in_text(text,
            ["total advances", "gross advances", "loan book"],
            min_val=1_000_000),
        "deposits": find_metric_in_text(text,
            ["total deposits"],
            min_val=1_000_000),
        "gross_npa_pct": find_ratio_in_text(text,
            ["gross npa", "gnpa"]),
        "net_npa_pct": find_ratio_in_text(text,
            ["net npa", "nnpa"]),
        "casa_ratio": find_ratio_in_text(text,
            ["casa ratio", "casa"]),
        "capital_adequacy": find_ratio_in_text(text,
            ["capital adequacy", "crar", "car"]),
    }


def extract_it(text: str) -> dict:
    return {
        "revenue": find_metric_in_text(text,
            ["revenue from operations", "total revenue", "net revenue"],
            min_val=1_000_000),
        "net_income": find_metric_in_text(text,
            ["profit after tax", "PAT", "net income", "net profit"],
            min_val=100_000),
        "operating_income": find_metric_in_text(text,
            ["operating income", "EBIT", "income from operations"],
            min_val=100_000),
        "cash": find_metric_in_text(text,
            ["cash and cash equivalents", "cash and bank"],
            min_val=100_000),
        "total_assets": find_metric_in_text(text,
            ["total assets"],
            min_val=1_000_000),
        "ebit_margin": find_ratio_in_text(text,
            ["ebit margin", "operating margin"]),
        "attrition": find_ratio_in_text(text,
            ["attrition rate", "attrition"]),
    }


def extract_pharma(text: str) -> dict:
    return {
        "revenue": find_metric_in_text(text,
            ["revenue from operations", "net sales", "total revenue"],
            min_val=1_000_000),
        "net_income": find_metric_in_text(text,
            ["profit after tax", "PAT", "net profit"],
            min_val=100_000),
        "r_and_d": find_metric_in_text(text,
            ["research and development", "R&D expenditure", "r&d expenses"],
            min_val=100_000),
        "ebitda": find_metric_in_text(text,
            ["EBITDA"],
            min_val=100_000),
        "ebitda_margin": find_ratio_in_text(text,
            ["ebitda margin"]),
        "total_assets": find_metric_in_text(text,
            ["total assets"],
            min_val=1_000_000),
    }


def extract_energy(text: str) -> dict:
    return {
        "revenue": find_metric_in_text(text,
            ["revenue from operations", "total revenue", "turnover"],
            min_val=1_000_000),
        "net_income": find_metric_in_text(text,
            ["profit after tax", "PAT", "net profit"],
            min_val=100_000),
        "ebitda": find_metric_in_text(text,
            ["EBITDA"],
            min_val=100_000),
        "total_assets": find_metric_in_text(text,
            ["total assets"],
            min_val=1_000_000),
        "capex": find_metric_in_text(text,
            ["capital expenditure", "capex"],
            min_val=100_000),
        "debt": find_metric_in_text(text,
            ["total debt", "borrowings", "long-term debt"],
            min_val=100_000),
    }


def extract_manufacturing(text: str) -> dict:
    return {
        "revenue": find_metric_in_text(text,
            ["net sales", "revenue from operations", "turnover"],
            min_val=1_000_000),
        "net_income": find_metric_in_text(text,
            ["profit after tax", "PAT", "net profit"],
            min_val=100_000),
        "ebitda": find_metric_in_text(text,
            ["EBITDA"],
            min_val=100_000),
        "ebitda_margin": find_ratio_in_text(text,
            ["ebitda margin"]),
        "total_assets": find_metric_in_text(text,
            ["total assets"],
            min_val=1_000_000),
        "debt": find_metric_in_text(text,
            ["total debt", "borrowings"],
            min_val=100_000),
        "de_ratio": find_ratio_in_text(text,
            ["debt to equity", "d/e ratio"]),
    }


def extract_general(text: str) -> dict:
    return {
        "revenue": find_metric_in_text(text,
            ["total revenue", "net revenue", "revenue from operations",
             "net sales", "total net sales"],
            min_val=1_000_000),
        "net_income": find_metric_in_text(text,
            ["net income", "profit after tax", "PAT", "net profit"],
            min_val=100_000),
        "gross_profit": find_metric_in_text(text,
            ["gross profit"],
            min_val=100_000),
        "operating_income": find_metric_in_text(text,
            ["operating income", "income from operations"],
            min_val=100_000),
        "total_assets": find_metric_in_text(text,
            ["total assets"],
            min_val=1_000_000),
        "cash": find_metric_in_text(text,
            ["cash and cash equivalents"],
            min_val=100_000),
        "eps": find_ratio_in_text(text,
            ["earnings per share", "diluted eps", "basic eps"]),
    }


# ── main entry point ──────────────────────────────────────

SECTOR_EXTRACTORS = {
    "BANK": extract_bank,
    "IT": extract_it,
    "PHARMA": extract_pharma,
    "ENERGY": extract_energy,
    "MANUFACTURING": extract_manufacturing,
    "GENERAL": extract_general,
}

def extract_metrics(text: str) -> dict:
    sector = detect_sector(text)
    print(f"Detected sector: {sector}")
    extractor = SECTOR_EXTRACTORS.get(sector, extract_general)
    raw = extractor(text)
    # filter out None values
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
    print("Bank metrics:", extract_metrics(bank_text))

    it_text = """
    TCS reported revenue from operations of ₹240,893 crore for FY2024.
    Profit after tax was ₹46,099 crore. EBIT margin was 24.6%.
    Attrition rate stood at 12.5%. Cash and cash equivalents were ₹8,000 crore.
    """
    print("IT metrics:", extract_metrics(it_text))