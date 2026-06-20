# backend/llm.py

import os
from groq import Groq
from dotenv import load_dotenv

load_dotenv()

client = Groq(api_key=os.getenv("GROQ_API_KEY"))
MODEL = "llama-3.3-70b-versatile"


def ask(question: str, context: str, max_tokens: int = 400) -> str:
    prompt = f"""You are a professional financial analyst.

Use ONLY the context below to answer the question.

Rules:
- Use only facts explicitly present in the context.
- Do not use external knowledge.
- Do not infer or speculate.
- If the answer is not present, reply: "Not available in filing."

Context:
{context}

Question:
{question}

Answer:"""

    r = client.chat.completions.create(
        model=MODEL,
        messages=[{"role": "user", "content": prompt}],
        max_tokens=max_tokens,
        temperature=0
    )

    return r.choices[0].message.content.strip()


def generate_report(company: str, year: str, metrics: dict, context: str) -> str:
    def fmt(val):
        if val is None:
            return "N/A"
        if val >= 1_000_000_000:
            return f"${val/1_000_000_000:.1f}B"
        if val >= 1_000_000:
            return f"${val/1_000_000:.1f}M"
        return f"${val:.2f}"

    metrics_str = "\n".join(
        [
            f"- {k.replace('_', ' ').title()}: {fmt(v)}"
            for k, v in metrics.items()
        ]
    )

    prompt = f"""You are a senior Wall Street analyst. Generate a financial report.

Company: {company}
Year: {year}

Extracted Metrics:
{metrics_str}

Source Document Context:
{context[:3000]}

Write a report with these sections:

1. Executive Summary
2. Financial Performance
3. Bull Case
4. Bear Case
5. Risk Score (1-10)

Rules:
- Use ONLY facts explicitly present in the metrics or context.
- Do NOT infer, assume, speculate, or use external knowledge.
- Every claim must be traceable to the provided context.
- If evidence for a section is missing, write: "Not available in filing."
- Do not mention products, initiatives, risks, strategies, or events unless explicitly stated in the context.
"""

    r = client.chat.completions.create(
        model=MODEL,
        messages=[{"role": "user", "content": prompt}],
        max_tokens=800,
        temperature=0
    )

    return r.choices[0].message.content.strip()


def compare_companies(
    companies: list,
    metric_data: dict,
    question: str = None
) -> str:

    lines = []

    for company, years in metric_data.items():
        for year, val in years.items():
            if val is None:
                continue

            if val >= 1_000_000_000:
                value = f"${val/1_000_000_000:.1f}B"
            else:
                value = f"${val/1_000_000:.1f}M"

            lines.append(f"{company} ({year}): {value}")

    data_str = "\n".join(lines)

    q = question or "Compare these companies based only on the provided data."

    prompt = f"""You are a financial analyst.

Use ONLY the information below.

Data:
{data_str}

Question:
{q}

Rules:
- Use only the provided data.
- Do not use external knowledge.
- Do not speculate.
- If data is insufficient, say so.
- Keep the answer concise.
"""

    r = client.chat.completions.create(
        model=MODEL,
        messages=[{"role": "user", "content": prompt}],
        max_tokens=400,
        temperature=0
    )

    return r.choices[0].message.content.strip()


if __name__ == "__main__":
    context = "Apple reported revenue of $394.3 billion in FY2022, up 8% YoY."

    print(
        ask(
            "What was Apple's revenue?",
            context
        )
    )

    print("---")

    metrics = {
        "revenue": 394300000000.0,
        "net_income": 99800000000.0,
        "eps": 6.15
    }

    print(
        generate_report(
            "Apple",
            "2022",
            metrics,
            context
        )
    )