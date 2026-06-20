# backend/main.py
import sys
sys.path.insert(0, ".")

import os
import json
import time
import shutil
from pathlib import Path
from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.parser import parse_document
from backend.graph import FinancialGraph
from backend.llm import ask, generate_report, compare_companies as llm_compare

app = FastAPI(title="FinSight API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

DATA_DIR = Path("data")
DATA_DIR.mkdir(exist_ok=True)
GRAPH_PATH = str(DATA_DIR / "graph.json")
UPLOADS_DIR = DATA_DIR / "uploads"
UPLOADS_DIR.mkdir(exist_ok=True)

# global graph
fg = FinancialGraph()
if Path(GRAPH_PATH).exists():
    fg.load(GRAPH_PATH)

# ── models ────────────────────────────────────────────────
class QueryRequest(BaseModel):
    question: str
    company: str = None

class CompareRequest(BaseModel):
    companies: list[str]
    metric: str = "revenue"
    question: str = None

# ── endpoints ─────────────────────────────────────────────

@app.get("/")
def root():
    return {"status": "ok", "service": "FinSight API"}

@app.post("/upload")
async def upload_document(
    file: UploadFile = File(...),
    company: str = Form(...),
    year: str = Form(...)
):
    # save uploaded file
    file_path = UPLOADS_DIR / file.filename
    with open(file_path, "wb") as f:
        shutil.copyfileobj(file.file, f)

    # parse
    try:
        parsed = parse_document(str(file_path), company, "2024")
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

    # add to graph
    fg.add_document(parsed)
    fg.save(GRAPH_PATH)

    return {
        "status": "ok",
        "company": company,
        "year": year,
        "chunks": parsed["chunk_count"],
        "metrics": parsed["metrics"],
        "entities": len(parsed["entities"])
    }

@app.post("/query")
def query(req: QueryRequest):
    t0 = time.time()
    chunks = fg.get_relevant_chunks(req.question, req.company)
    
    # inject metrics into context
    metrics_context = ""
    if req.company:
        all_metrics = fg.get_company_metrics(req.company)
        if all_metrics:
            lines = []
            for year, m in all_metrics.items():
                for k, v in m.items():
                    if v and v >= 1_000_000_000:
                        lines.append(f"{req.company} {year} {k}: ${v/1_000_000_000:.1f}B")
                    elif v:
                        lines.append(f"{req.company} {year} {k}: ${v/1_000_000:.1f}M")
            metrics_context = "Key Metrics:\n" + "\n".join(lines) + "\n\n"

    context = metrics_context + "\n\n".join(chunks)
    answer = ask(req.question, context)
    return {
        "answer": answer,
        "latency": round(time.time() - t0, 2),
        "chunks_used": len(chunks)
    }

@app.get("/report/{company}/{year}")
def get_report(company: str, year: str):
    t0 = time.time()
    metrics = fg.get_company_metrics(company)
    if year not in metrics:
        raise HTTPException(status_code=404, detail=f"No data for {company} {year}")

    chunks = fg.get_relevant_chunks(f"{company} financial performance {year}", company)
    context = "\n\n".join(chunks)
    report = generate_report(company, year, metrics[year], context)

    return {
        "company": company,
        "year": year,
        "metrics": metrics[year],
        "report": report,
        "latency": round(time.time() - t0, 2)
    }

@app.get("/metrics/{company}")
def get_metrics(company: str):
    metrics = fg.get_company_metrics(company)
    if not metrics:
        raise HTTPException(status_code=404, detail=f"No data for {company}")
    return {"company": company, "metrics": metrics}

@app.post("/compare")
def compare(req: CompareRequest):
    t0 = time.time()
    metric_data = fg.compare_companies(req.companies, req.metric)
    analysis = llm_compare(req.companies, metric_data, req.question)    
    return {
        "metric": req.metric,
        "data": metric_data,
        "analysis": analysis,
        "latency": round(time.time() - t0, 2)
    }

@app.get("/companies")
def list_companies():
    companies = set()
    for node, data in fg.G.nodes(data=True):
        if data.get("type") == "company":
            companies.add(node)
    return {"companies": list(companies)}