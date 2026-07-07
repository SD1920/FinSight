# backend/parser.py
from backend.metrics_extractor import extract_metrics, get_spacy_nlp
from backend.sector import detect_sector
import fitz  # PyMuPDF
import re


nlp = None


def get_parser_nlp():
    global nlp
    if nlp is not None:
        return nlp

    nlp = get_spacy_nlp()
    return nlp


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


def extract_entities(text: str) -> list:
    parser_nlp = get_parser_nlp()
    if parser_nlp is None:
        print("WARNING: spaCy model 'en_core_web_sm' not installed; extracted entities will be empty.")
        return []

    doc = parser_nlp(text[:50000])  # cap for speed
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
    # ascii-safe: PDF text often contains ligatures/₹ glyphs that crash
    # print() on Windows cp1252 consoles
    print("Sample:", text[:200].encode("ascii", "replace").decode("ascii"))

    # NOTE: company is now passed through to extract_metrics so the
    # entity-boundary detection in metrics_extractor.py can demote
    # numbers found inside a bundled subsidiary's section instead of
    # treating every match in the document as equally valid for `company`.
    metrics = extract_metrics(text, company=company)
    # metric dicts carry raw PDF context strings — ascii-safe for the same
    # cp1252 console reason as the sample print above
    print("Metrics found:", str(metrics).encode("ascii", "replace").decode("ascii"))

    sector = detect_sector(text)
    print(f"Sector detected: {sector}")

    entities = extract_entities(text)
    print(f"Entities found: {len(entities)}")
    chunks = chunk_text(text)

    return {
        "company": company,
        "year": year,
        "file": pdf_path,
        "sector": sector,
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
    print("Metrics:", extract_metrics(sample, company="Apple"))
    print("Entities:", extract_entities(sample))
    print("Chunks:", len(chunk_text(sample)))
