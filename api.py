"""FastAPI backend for LLM release intelligence evals.

Exposes the eval data and the release gate over HTTP, so other tools
(a CI pipeline, a dashboard, another team) can use them.

Run:
    python -m uvicorn api:app --reload
Then open http://127.0.0.1:8000/docs for interactive documentation.
"""
from collections import defaultdict

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import text

from config import API_KEY
from db import (engine, get_eval_items, get_run, get_run_results,
                list_gate_decisions, list_runs, save_gate_decision)
from gate import compare, decide

app = FastAPI(
    title="LLM release intelligence evals",
    description="Golden-set results and PASS / WARN / BLOCK release decisions.",
    version="1.0.0",
)


# ------------------------------------------------------------------ models
class GateRequest(BaseModel):
    baseline_run_id: int
    candidate_run_id: int


class GateResult(BaseModel):
    baseline_run_id: int
    candidate_run_id: int
    decision: str                 # PASS / WARN / BLOCK
    reasons: list[str]
    overall: dict
    latency_ms: dict
    category_deltas: dict
    saved_gate_id: int | None = None   # set only when saved (POST)


# ----------------------------------------------------------------- helpers
def load_completed_run(run_id):
    """Like gate.load_completed_run, but returns HTTP errors instead of exiting."""
    run = get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {run_id} does not exist")
    if run["status"] != "completed":
        raise HTTPException(status_code=409,
                            detail=f"Run {run_id} is '{run['status']}', not 'completed'")
    return {r["item_id"]: r for r in get_run_results(run_id)}


def evaluate_gate(baseline_run_id, candidate_run_id):
    """Run the same comparison and rules as gate.py."""
    if baseline_run_id == candidate_run_id:
        raise HTTPException(status_code=400, detail="Baseline and candidate must be different runs")
    baseline = load_completed_run(baseline_run_id)
    candidate = load_completed_run(candidate_run_id)
    if not set(baseline) & set(candidate):
        raise HTTPException(status_code=400, detail="The two runs have no items in common")

    category_deltas, overall, latency = compare(baseline, candidate)
    decision, reasons = decide(category_deltas, overall, latency)
    return category_deltas, overall, latency, decision, reasons


# --------------------------------------------------------------- endpoints
@app.get("/", include_in_schema=False)
def home():
    """Send visitors of the bare URL to the interactive docs."""
    return RedirectResponse("/docs")


@app.get("/health", tags=["system"])
def health():
    """Check that the API is up and can reach the database."""
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ok", "database": "connected"}


@app.get("/items", tags=["golden set"])
def items(category: str | None = None):
    """List golden-set items, optionally for one category."""
    return get_eval_items(category)


@app.get("/runs", tags=["runs"])
def runs(status: str | None = Query(None, description="completed / failed / running")):
    """List all runs, newest first."""
    return list_runs(status)


@app.get("/runs/{run_id}", tags=["runs"])
def run_summary(run_id: int):
    """One run with its score per category, overall score and average latency."""
    run = get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {run_id} does not exist")

    results = get_run_results(run_id)
    by_category = defaultdict(list)
    for r in results:
        by_category[r["category"]].append(float(r["score"]))

    scores = [float(r["score"]) for r in results]
    latencies = [r["latency_ms"] for r in results if r["latency_ms"] is not None]
    return {
        "run": run,
        "items": len(results),
        "overall": round(sum(scores) / len(scores), 4) if scores else None,
        "avg_latency_ms": round(sum(latencies) / len(latencies)) if latencies else None,
        "categories": {c: round(sum(s) / len(s), 4) for c, s in sorted(by_category.items())},
    }


@app.get("/runs/{run_id}/results", tags=["runs"])
def run_results(run_id: int, failed_only: bool = False):
    """Every answer in a run. failed_only=true returns only items scoring below 0.75."""
    if get_run(run_id) is None:
        raise HTTPException(status_code=404, detail=f"Run {run_id} does not exist")
    results = get_run_results(run_id)
    if failed_only:
        results = [r for r in results if float(r["score"]) < 0.75]
    return results


@app.get("/gate", response_model=GateResult, tags=["release gate"])
def preview_gate(baseline: int, candidate: int):
    """Compare two runs WITHOUT saving: a dry run of the release gate."""
    category_deltas, overall, latency, decision, reasons = evaluate_gate(baseline, candidate)
    return GateResult(baseline_run_id=baseline, candidate_run_id=candidate,
                      decision=decision, reasons=reasons, overall=overall,
                      latency_ms=latency, category_deltas=category_deltas)


@app.post("/gate", response_model=GateResult, status_code=201, tags=["release gate"])
def run_gate(request: GateRequest, x_api_key: str | None = Header(None)):
    """Compare two runs and SAVE the decision in gate_decisions (same as gate.py).

    If the API_KEY environment variable is set, send it in the X-API-Key header.
    """
    if API_KEY and x_api_key != API_KEY:  # stop strangers writing to the database
        raise HTTPException(status_code=401, detail="Missing or wrong X-API-Key header")
    category_deltas, overall, latency, decision, reasons = evaluate_gate(
        request.baseline_run_id, request.candidate_run_id)
    gate_id = save_gate_decision(request.candidate_run_id, request.baseline_run_id,
                                 decision, category_deltas, reasons)
    return GateResult(baseline_run_id=request.baseline_run_id,
                      candidate_run_id=request.candidate_run_id,
                      decision=decision, reasons=reasons, overall=overall,
                      latency_ms=latency, category_deltas=category_deltas,
                      saved_gate_id=gate_id)


@app.get("/gate-decisions", tags=["release gate"])
def gate_decisions():
    """All saved gate decisions, newest first."""
    return list_gate_decisions()
