# backend/sector.py

SECTOR_KEYWORDS = {
    "BANK": [
        "deposits", "advances", "net interest income", "NIM", "CASA",
        "RBI", "gross NPA", "net NPA", "capital adequacy", "CRAR",
        "scheduled commercial bank", "banking operations", "loan book"
    ],
    "IT": [
    "revenue from operations",
    "software services",
    "headcount",
    "utilization",
    "offshore",
    "onsite",
    "digital transformation",
    "IT services",
    "consulting",
    "attrition",
    "software development",
    "technology services",
    "digital services",
    "it solutions",
    "tcs",
    "infosys",
    "wipro",
    "hcl",
    "tech mahindra"
],
    "PHARMA": [
        "formulations", "API", "ANDA", "FDA", "drug", "clinical trials",
        "R&D expenses", "active pharmaceutical", "generics", "biosimilar"
    ],
    "ENERGY": [
        "barrels", "refinery", "crude oil", "upstream", "downstream",
        "exploration", "petroleum", "natural gas", "hydrocarbon"
    ],
    "MANUFACTURING": [
        "EBITDA", "plant", "capacity utilization", "raw material",
        "inventory", "capex", "tonnes", "manufacturing facilities"
    ],
}

def detect_sector(text: str) -> str:
    text_lower = text[:50000].lower()
    scores = {}
    for sector, keywords in SECTOR_KEYWORDS.items():
        scores[sector] = sum(1 for kw in keywords if kw.lower() in text_lower)
    best = max(scores, key=scores.get)
    return best if scores[best] >= 3 else "GENERAL"


if __name__ == "__main__":
    # test
    test_texts = {
        "bank": "The bank reported total deposits and advances. NIM improved. Gross NPA declined. CASA ratio stood at 45%. RBI guidelines followed.",
        "it": "Revenue from operations grew 8%. Headcount increased. Utilization rate was 84%. Attrition was 12%. Offshore delivery model.",
        "general": "The company reported strong results this year."
    }
    for name, text in test_texts.items():
        print(f"{name}: {detect_sector(text)}")