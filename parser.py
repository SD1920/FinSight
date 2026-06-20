# backend/parser.py
# remove old METRICS, MULTIPLIERS dicts and old extract_metrics function
# add this import instead
from backend.metrics_extractor import extract_metrics
import fitz  # PyMuPDF
import re
import spacy
from pathlib import Path

nlp = spacy.load("en_core_web_sm")

METRICS = {
    "revenue": r"revenues?\s+(?:of\s+)?\$?([\d,\.]+)\s*(billion|million|thousand)?",
    "net_income": r"net\s+income\s+(?:of\s+|was\s+)?\$?([\d,\.]+)\s*(billion|million|thousand)?",
    "gross_profit": r"gross\s+(?:margin|profit)\s+(?:of\s+|was\s+)?\$?([\d,\.]+)\s*(billion|million|thousand)?",
    "operating_income": r"(?:income|earnings)\s+from\s+operations\s+(?:of\s+|was\s+)?\$?([\d,\.]+)\s*(billion|million|thousand)?",
    "eps": r"earnings\s+per\s+share\s+(?:of\s+|reached\s+|was\s+)?\$?([\d,\.]+)",
    "total_assets": r"total\s+assets\s+(?:of\s+|stood\s+at\s+|was\s+)?\$?([\d,\.]+)\s*(billion|million|thousand)?",
    "total_debt": r"(?:long.term\s+)?debt\s+(?:of\s+|was\s+)?\$?([\d,\.]+)\s*(billion|million|thousand)?",
    "cash": r"cash\s+and\s+cash\s+equivalents\s+(?:of\s+|were\s+|was\s+)?\$?([\d,\.]+)\s*(billion|million|thousand)?",
}

MULTIPLIERS = {
    "billion": 1_000_000_000,
    "million": 1_000_000,
    "thousand": 1_000,
    None: 1_000_000  # SEC filings default to millions
}

def pdf_to_text(pdf_path: str) -> str:
    path = str(pdf_path)
    
    # HTML file
    if path.endswith(".html") or path.endswith(".htm"):
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            raw = f.read()
        # strip HTML tags
        text = re.sub(r"<[^>]+>", " ", raw)
        text = re.sub(r"&nbsp;", " ", text)
        text = re.sub(r"&amp;", "&", text)
        text = re.sub(r"&lt;", "<", text)
        text = re.sub(r"&gt;", ">", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        text = re.sub(r" {2,}", " ", text)
        return text.strip()
    
    # PDF file
    doc = fitz.open(path)
    pages = [page.get_text() for page in doc]
    doc.close()
    text = "\n".join(pages)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r" {2,}", " ", text)
    return text.strip()

# def extract_metrics(text: str) -> dict:
#     metrics = {}
#     doc = nlp(text[:100000])
#     money_ents = [(ent.text, ent.start_char) for ent in doc.ents if ent.label_ == "MONEY"]

#     context_map = {
#         "revenue": ["total net sales", "net sales", "total revenue", "revenues"],
#         "net_income": ["net income"],
#         "gross_profit": ["gross profit"],
#         "operating_income": ["income from operations", "operating income"],
#         "eps": ["earnings per share", "diluted eps"],
#         "total_assets": ["total assets"],
#         "cash": ["cash and cash equivalents"],
#         "total_debt": ["long-term debt", "total debt"],
#     }

#     # collect ALL candidates per metric, pick largest for revenue
#     candidates = {metric: [] for metric in context_map}

#     for money_text, char_pos in money_ents:
#         context = text[max(0, char_pos-300):char_pos].lower()
#         for metric, keywords in context_map.items():
#             if any(kw in context for kw in keywords):
#                 num = re.sub(r"[^\d\.]", "", money_text.replace(",", ""))
#                 try:
#                     value = float(num)
#                     mt = money_text.lower()
#                     if "trillion" in mt:
#                         value *= 1_000_000_000_000
#                     elif "billion" in mt:
#                         value *= 1_000_000_000
#                     elif "million" in mt:
#                         value *= 1_000_000
#                     if value > 1_000_000:  # skip tiny values
#                         candidates[metric].append(value)
#                 except:
#                     continue

#     # for revenue — take largest (total revenue > segment revenue)
#     # for others — take first match
#     for metric, values in candidates.items():
#         if not values:
#             continue
#         if metric in ("revenue", "total_assets"):
#             metrics[metric] = round(max(values), 2)
#         else:
#             metrics[metric] = round(values[0], 2)

#     return metrics

def extract_metrics(text: str) -> dict:
    metrics = {}

    text_lower = text.lower()

    patterns = {
        "revenue": [
            r"net sales[^0-9]{0,50}([\d,]{3,})",
            r"total net sales[^0-9]{0,50}([\d,]{3,})",
            r"revenue[^0-9]{0,50}([\d,]{3,})",
        ],
        "net_income": [
            r"net income[^0-9]{0,50}([\d,]{3,})",
        ],
        "total_assets": [
            r"total assets[^0-9]{0,50}([\d,]{3,})",
        ],
        "cash": [
            r"cash and cash equivalents[^0-9]{0,50}([\d,]{3,})",
        ]
    }

    for metric, regexes in patterns.items():
        values = []

        for regex in regexes:
            matches = re.findall(regex, text_lower, re.IGNORECASE)

            for m in matches:
                try:
                    value = int(m.replace(",", ""))

                    # SEC statements usually report in millions
                    if value < 1_000_000:
                        value *= 1_000_000

                    values.append(value)

                except:
                    pass

        if values:
            metrics[metric] = max(values)

    print("METRICS EXTRACTED:", metrics)

    return metrics

def extract_entities(text: str) -> list:
    doc = nlp(text[:50000])  # cap for speed
    entities = []
    seen = set()
    for ent in doc.ents:
        if ent.label_ in {"ORG", "GPE", "MONEY", "DATE", "PRODUCT", "PERSON"}:
            key = (ent.text.strip(), ent.label_)
            if key not in seen:
                seen.add(key)
                entities.append({"text": ent.text.strip(), "label": ent.label_})
    return entities

def chunk_text(text: str, size: int = 512, overlap: int = 50) -> list:
    words = text.split()
    chunks = []
    start = 0
    while start < len(words):
        end = min(start + size, len(words))
        chunks.append(" ".join(words[start:end]))
        if end == len(words):
            break
        start += size - overlap
    return chunks

def parse_document(pdf_path: str, company: str, year: str) -> dict:
    print(f"Parsing {pdf_path}...")
    text = pdf_to_text(pdf_path)
    print(f"Text length: {len(text)} chars")
    print(f"Sample: {text[:200]}")
    metrics = extract_metrics(text)
    print(f"Metrics found: {metrics}")
    entities = extract_entities(text)
    print(f"Entities found: {len(entities)}")
    chunks = chunk_text(text)

    return {
        "company": company,
        "year": year,
        "file": pdf_path,
        "char_count": len(text),
        "chunk_count": len(chunks),
        "metrics": metrics,
        "entities": entities,
        "chunks": [
            {
                "chunk_id": f"{company}_{year}_{i:04d}",
                "company": company,
                "year": year,
                "text": c
            }
            for i, c in enumerate(chunks)
        ]
    }

if __name__ == "__main__":
    sample = """
    Apple Inc. reported total revenues of $394.3 billion for fiscal year 2022.
    Net income was $99.8 billion. Earnings per share reached $6.15.
    Total assets stood at $352.6 billion. Cash and cash equivalents were $23.6 billion.
    """
    print("Metrics:", extract_metrics(sample))
    print("Entities:", extract_entities(sample))
    print("Chunks:", len(chunk_text(sample)))
    print(f"Parsing: company={company}, year={year}")