# backend/graph.py

import json
from pathlib import Path

import chromadb
import networkx as nx
from sentence_transformers import SentenceTransformer

from backend.entity_resolver import resolve_entity

RELATION_TYPE_BY_LABEL = {
    "ORG": "MENTIONS_ORG",
    "PERSON": "MENTIONS_PERSON",
    "PRODUCT": "MENTIONS_PRODUCT",
    "MONEY": "MENTIONS_MONEY",
    "DATE": "MENTIONS_DATE",
    "GPE": "MENTIONS_LOCATION",
}


class FinancialGraph:
    def __init__(self):
        self.G = nx.Graph()

        # Vector DB
        self.embedder = SentenceTransformer("all-MiniLM-L6-v2")
        self.chroma = chromadb.PersistentClient(path="data/chroma")
        self.collection = self.chroma.get_or_create_collection("finsight")

    def add_document(self, parsed: dict):
        company = parsed["company"]
        year = str(parsed["year"])
        filing_id = f"{company}_{year}"

        self.G.add_node(company, type="company")

        self.G.add_node(
            filing_id,
            type="filing",
            company=company,
            year=year,
            metrics=parsed["metrics"]
        )
        self.G.add_edge(company, filing_id, rel="FILED")

        for chunk in parsed["chunks"]:
            cid = chunk["chunk_id"]

            self.G.add_node(
                cid,
                type="chunk",
                text=chunk["text"],
                company=company,
                year=year
            )

            self.G.add_edge(filing_id, cid, rel="CONTAINS")

        existing_orgs = [
            data.get("text")
            for node, data in self.G.nodes(data=True)
            if data.get("type") == "entity" and data.get("label") == "ORG"
        ]

        for ent in parsed["entities"]:
            eid = resolve_entity(ent["text"], ent["label"], existing_orgs)
            rel_type = RELATION_TYPE_BY_LABEL.get(ent["label"], "MENTIONS")

            if not self.G.has_node(eid):
                self.G.add_node(
                    eid,
                    type="entity",
                    label=ent["label"],
                    text=ent["text"],
                    canonical_id=eid
                )

            if not self.G.has_edge(company, eid):
                self.G.add_edge(company, eid, rel=rel_type)
            else:
                # update the edge label if a more specific relationship exists
                existing_rel = self.G.edges[company, eid].get("rel")
                if existing_rel == "MENTIONS" and rel_type != "MENTIONS":
                    self.G.edges[company, eid]["rel"] = rel_type

        # ===== ChromaDB indexing =====
        texts = [c["text"] for c in parsed["chunks"]]
        ids = [c["chunk_id"] for c in parsed["chunks"]]
        metadatas = [
            {
                "company": company,
                "year": year
            }
            for _ in parsed["chunks"]
        ]

        if texts:
            embeddings = self.embedder.encode(texts).tolist()

            batch_size = 100

            for i in range(0, len(texts), batch_size):
                self.collection.upsert(
                    documents=texts[i:i + batch_size],
                    ids=ids[i:i + batch_size],
                    embeddings=embeddings[i:i + batch_size],
                    metadatas=metadatas[i:i + batch_size]
                )

        print(
            f"Graph: {self.G.number_of_nodes()} nodes, "
            f"{self.G.number_of_edges()} edges"
        )

    def get_company_metrics(self, company: str) -> dict:
        metrics_by_year = {}

        for node, data in self.G.nodes(data=True):
            if data.get("type") != "filing":
                continue

            if data.get("company") != company:
                continue

            year = str(data.get("year", ""))

            if not year.isdigit():
                continue

            if int(year) < 2020 or int(year) > 2030:
                continue

            metrics_by_year[year] = data.get("metrics", {})

        return metrics_by_year

    def get_relevant_chunks(
        self,
        question: str,
        company: str = None,
        top_k: int = 3
    ) -> list:

        try:
            q_embedding = self.embedder.encode([question]).tolist()[0]

            where = {"company": company} if company else None

            results = self.collection.query(
                query_embeddings=[q_embedding],
                n_results=top_k,
                where=where
            )

            if results and results.get("documents"):
                return results["documents"][0]

        except Exception as e:
            print("Chroma query failed:", e)

        # ===== Fallback keyword search =====
        stopwords = {
            "what", "was", "the", "in", "of", "a", "an",
            "is", "are", "how", "did", "does", "we",
            "if", "that", "you", "as", "based", "on",
            "which", "has", "for"
        }

        keywords = [
            w.lower().strip("?.,")
            for w in question.split()
            if w.lower() not in stopwords and len(w) > 2
        ]

        chunk_scores = {}

        for node, data in self.G.nodes(data=True):
            if data.get("type") != "chunk":
                continue

            if (
                company
                and data.get("company", "").lower()
                != company.lower()
            ):
                continue

            text = data.get("text", "").lower()

            score = sum(
                1 for kw in keywords
                if kw in text
            )

            if score > 0:
                chunk_scores[node] = score

        top = sorted(
            chunk_scores,
            key=chunk_scores.get,
            reverse=True
        )[:top_k]

        return [
            self.G.nodes[n]["text"]
            for n in top
        ]

    def compare_companies(
        self,
        companies: list,
        metric: str
    ) -> dict:

        result = {}

        for company in companies:
            metrics = self.get_company_metrics(company)

            result[company] = {
                year: data.get(metric)
                for year, data in metrics.items()
                if data.get(metric) is not None
            }

        return result

    def save(self, path: str):
        data = nx.node_link_data(self.G)

        with open(path, "w") as f:
            json.dump(data, f)

        print(f"Graph saved to {path}")

    def load(self, path: str):
        with open(path) as f:
            data = json.load(f)

        self.G = nx.node_link_graph(data)

        print(
            f"Graph loaded: "
            f"{self.G.number_of_nodes()} nodes"
        )


if __name__ == "__main__":
    fg = FinancialGraph()

    doc1 = {
        "company": "Apple", "year": "2022", "file": "test1.pdf",
        "char_count": 100, "chunk_count": 1,
        "metrics": {"revenue": 394300000000.0},
        "entities": [{"text": "Apple Inc.", "label": "ORG"}],
        "chunks": [{"chunk_id": "Apple_2022_0000", "company": "Apple", "year": "2022",
                    "text": "Apple Inc. reported revenue of $394.3 billion."}]
    }

    doc2 = {
        "company": "Apple", "year": "2023", "file": "test2.pdf",
        "char_count": 100, "chunk_count": 1,
        "metrics": {"revenue": 383300000000.0},
        "entities": [{"text": "AAPL", "label": "ORG"}, {"text": "Apple", "label": "ORG"}],
        "chunks": [{"chunk_id": "Apple_2023_0000", "company": "Apple", "year": "2023",
                    "text": "AAPL reported revenue for fiscal 2023."}]
    }

    fg.add_document(doc1)
    fg.add_document(doc2)

    org_nodes = [n for n, d in fg.G.nodes(data=True)
                 if d.get("type") == "entity" and d.get("label") == "ORG"]
    print("ORG entity nodes:", org_nodes)
    print("Total nodes:", fg.G.number_of_nodes())
    print("Total edges:", fg.G.number_of_edges())