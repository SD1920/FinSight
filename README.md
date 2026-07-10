# FinSight — Grounded Financial Filing Analyzer

**Live demo: https://finsight-sd.duckdns.org/** · FastAPI + React/TS · deployed on AWS EC2 behind Caddy (auto-HTTPS)

Upload an annual report or 10-K. Ask questions. Get answers where **every number is traceable to the document** — with a confidence label, page-level citations, a sector-aware red-flag scan, an auditable BUY / HOLD / AVOID / SKIP call, and a knowledge-graph view of the filing. Built for the case where the filing is confidential and cloud AI is not an option.

**Design thesis: numbers never come from the LLM.** Deterministic extraction owns every figure; the LLM only narrates, and a post-generation verifier traces each number it writes back to the source. That is what makes answers grounded — and why a small local model on a CPU is enough.

## Measured results

From `python -m eval.run_eval` against hand-labeled, page-referenced ground truth (`eval/ground_truth.json`) across **two real filings** — a 590-page Indian bank annual report (HDFC Bank FY25) and a 340-page IT-services report (TCS FY24):

| Metric | Result |
|---|---|
| Top-candidate extraction accuracy | **13/13 (100%)** |
| Extraction recall (true value present in candidates) | 13/13 (100%) |
| Retrieval quality (needed fact reaches the context) | 6/6 on documented dense-only misses |
| Prompt-token reduction vs naive top-20 RAG | **71.2%** (len/4 approximation, top-5 hybrid retrieval) |
| Metric questions answered with **zero LLM tokens** | 7/7 |
| Tests | 75 pytest |

Accuracy history on the same harness: 0% → 67% (proximity ranking) → 75% (ratio majority-voting) → **100%** (label-collision guard + cross-metric consistency validation). Every improvement came from a bug found in a real filing, and each has a regression test.

## Architecture

```mermaid
flowchart LR
    A[PDF / HTML filing] --> B[Parser<br/>PyMuPDF, page-preserving offsets]
    B --> C[Sector detector<br/>BANK / IT / PHARMA / ENERGY / MFG]
    C --> D[Metric extractor<br/>multi-candidate, confidence-scored,<br/>currency-aware, subsidiary + prior-period guards,<br/>statement-table tier]
    D --> V[Consistency validator<br/>per-sector accounting identities,<br/>promotes correct alternatives with audit notes]
    B --> E[Entity resolver<br/>alias table + fuzzy matching + quality filter]
    E --> F[Knowledge graph — NetworkX<br/>companies, filings, chunks, typed relations]
    V --> F
    B --> G[ChromaDB — local MiniLM] --> J
    B --> G2[BM25 index] --> J
    F --> H[Red-flag engine<br/>sector thresholds, zero LLM]
    H --> I[Recommendation engine<br/>BUY / HOLD / AVOID / SKIP, zero LLM]
    F --> J[Hybrid retrieval<br/>Reciprocal Rank Fusion, top-5]
    J -->|metric question| K[Direct graph lookup<br/>ZERO LLM tokens]
    J -->|open question| L[LLM narration<br/>local Ollama default / Groq opt-in]
    L --> M[Numeric verifier<br/>every generated number traced to source]
```

## What makes it different

- **Confidence is a first-class value.** Every extracted metric is `{value, currency, confidence, alternatives, needs_clarification}` — scanned as *all* plausible candidates, not first-match-wins. Low-confidence numbers are surfaced for review, never silently trusted.
- **A validator that reads like an accountant.** Cross-metric identities per sector (net interest income ≤ total income; PAT within a sanity band of deposits; net margin bands; currency consistency). When extraction picks a wrong candidate, the validator promotes the alternative that satisfies the identities — and attaches an audit note saying exactly what it did and why. Real catch: a subsidiary's ₹1,125 crore PAT masquerading as the parent's ₹67,347 crore.
- **Prior-period guard.** Filings state last year's figure next to this year's ("PAT of ₹42,147 crore in FY 2023") — and the comparison figure often sits *closer* to the metric label. A forward-window year check demotes it.
- **Statement-table tier.** Balance sheets state units once in a header and rows are bare ("Cash and cash equivalents 8(c) 9,016"). A keyword-led row pattern captures these with an implied-crore reading at permanently low confidence — the validator and the UI arbitrate, nothing is silently trusted.
- **Wrong-entity protection.** Indian annual reports often bundle a subsidiary's full financial statements inside the parent's PDF. FinSight detects section-ownership headings and demotes numbers that belong to a different entity.
- **Indian-filing realities handled.** ₹ crore/lakh units, comma-grouped Indian digit formats, and PDF font encodings that render ₹ as `` ` ``, `J`, `C`, or `H` (each confirmed in real filings) — recovered via a unit-confirmation heuristic instead of glyph whack-a-mole.
- **Hybrid retrieval.** Dense embeddings miss exact lexical asks ("Parivartan", "9,455 branches", "97%"); BM25 nails them. Both rankings fuse with Reciprocal Rank Fusion — the 6/6 retrieval score above is measured on exactly the questions dense-only retrieval failed.
- **Token efficiency by architecture, not compression.** Metric questions are answered by direct graph lookup — zero LLM tokens. Open questions reach the LLM with top-5 chunks plus a compact metrics header, not the whole document. Every answer in the UI carries a token badge showing the measured saving for that question.
- **Post-generation numeric verification.** A prompt saying "use only the context" is a request, not a guarantee — so every number in a generated answer is checked against the source filing (unit-normalized across ₹ crore/lakh/$B/M). Unverified numbers are flagged in the response, never silently shipped.
- **Page-level citations.** Chunks carry the PDF page they came from; answers cite them, and every extracted metric records the page it was read from.
- **Analysis without any LLM ("Mode C").** Red flags (sector thresholds, severity-weighted risk score) and recommendations (explicit decision tree — `SKIP` is an honest answer when data is thin) are pure rules over extracted metrics. When the LLM is unavailable or out of quota, the app says so plainly and everything numeric keeps working; the hosted demo also falls back from a 70B to an 8B Groq model on rate limits before degrading.
- **Knowledge-graph UI.** A d3-force view of each filing's entities (quality-filtered NER), scoped to a single company by default with an opt-in cross-company view; pattern-extracted typed relations (SUPPLIER_OF, SUBSIDIARY_OF, …) are labeled *experimental* and hidden behind a toggle — honesty over spectacle.
- **The LLM never does math.** Calculation-intent questions get their stated inputs listed and an explicit "Derived value not stated in filing." — enforced in the prompt, reminded per-question, and backstopped by the verifier flagging any derived number.

## Run it

### Docker (what the live demo runs)

```bash
docker build -t finsight .
docker run -p 7860:7860 -e GROQ_API_KEY=<key> finsight   # key optional — see Mode C
```

One container builds the React frontend, installs the backend, and **parses the committed demo filing at image-build time**, so it boots with HDFC Bank's annual report already indexed.

### Local development

```bash
python -m venv venv
venv\Scripts\activate          # Windows  (source venv/bin/activate on Unix)
pip install -r requirements.txt
python -m spacy download en_core_web_sm
copy .env.example .env         # then edit as needed
uvicorn backend.main:app --reload --port 8000
```

```bash
cd frontend
npm install
npm run dev                    # http://localhost:5173, proxies /api -> :8000
```

### Local LLM (private mode)

Install [Ollama](https://ollama.com), then:

```bash
ollama pull qwen2.5:1.5b       # or any instruct model; set OLLAMA_MODEL
```

There is deliberately **no silent fallback from local to cloud** — if you chose the private backend and it's down, you get an honest message, not a privacy violation. No Ollama and no Groq key? Metric Q&A, red flags, and recommendations still work — only free-text narration is disabled.

### Tests & eval

```bash
python -m pytest tests/ -q     # 75 tests
python -m eval.run_eval        # measured numbers above; add a PDF + labeled entry to extend
```

## API

| Endpoint | What it does |
|---|---|
| `POST /upload` | Parse a filing (PDF/HTML), extract confidence-scored metrics, index into graph + vector store |
| `POST /query` | Ask a question — zero-token direct lookup when possible, hybrid RAG otherwise; returns verification + citations + token stats |
| `GET /metrics/{company}` | All extracted metrics by year, with confidence and alternatives |
| `GET /red_flags/{company}/{year}` | Rule-based red-flag scan with severity-weighted risk score |
| `GET /recommendation/{company}/{year}` | BUY / HOLD / AVOID / SKIP with explicit reasons |
| `GET /report/{company}/{year}` | Structured narrative report (LLM, grounded on extracted metrics, verified) |
| `POST /compare` | Side-by-side metrics for `{"entries": [{"company", "year"}, …]}` (legacy `{"companies", "metric"}` shape also accepted) |
| `GET /companies` | Indexed companies with their filing years |
| `GET /graph/{company}?scope=single\|connected` | Entity graph for the UI — single-company by default |

Company names are normalized at every boundary ("hdfc", "HDFC", "HDFC Bank" → one company).

## Honest limitations

- Extraction is heuristic (regex + NER + context windows + a table-row tier), not a full table parser. Treat outputs as assistance, not audited figures; the eval numbers quantify exactly how far to trust it.
- Standalone vs consolidated scope can mix across metrics (the narrative usually quotes standalone; some balance-sheet items are only extractable from consolidated tables). Scope-aware extraction is the top roadmap item.
- Ratio metrics (NPA%, attrition, …) don't carry confidence scores yet — they use weighted majority voting across the filing's repeated statements instead.
- The verifier confirms a number exists in the source; it does not (yet) confirm it's attached to the right claim — provenance, not correctness.
- Typed graph relations are pattern-extracted and sparse; they're labeled experimental in the UI for a reason.
- English filings only; scanned/image PDFs need OCR, which isn't wired in.
- Local narration on CPU is slow (a 1.5B model takes ~2–3 minutes for a long answer). That's the privacy trade; Groq mode is instant.
