"""Database helpers for LLM release intelligence evals project."""

import json

from sqlalchemy import create_engine,text

from config import DATABASE_URL

engine = create_engine(DATABASE_URL,pool_pre_ping=True)


## eval items 

def upsert_eval_items(items):

    """Insert eval items, or update them if the item_id already exits.
    
    items: list of dicts with keys item_id,category,prompt,
           and optionally reference, difficulty.
    """

    sql = text(""" 
        INSERT INTO eval_items (item_id,category,prompt,reference,difficulty)
        VALUES (:item_id, :category, :prompt, :reference, :difficulty)
        ON CONFLICT (item_id) DO UPDATE SET
            category = EXCLUDED.category,
            prompt   = EXCLUDED.prompt,
            reference = EXCLUDED.reference,
            difficulty = EXCLUDED.difficulty
    """)

    rows = [
        {
            "item_id" : i["item_id"],
            "category" : i["category"],
            "prompt" : i["prompt"],
            "reference" : i.get("reference"),
            "difficulty" : i.get("difficulty"),
        }

        for i in items
    ]
    with engine.begin() as conn:
        conn.execute(sql,rows)
    return len(rows)

def get_eval_items(category = None):
    """Return all eval items as a list of dicts (optionally one category)."""
    sql = "SELECT * FROM eval_items"
    params = {}
    if category:
        sql += " WHERE category = :category"
        params["category"] = category
    sql += " ORDER BY item_id"
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(text(sql), params).mappings()]


## runs 

def create_run(version_label, model_name,config=None):
    """Start a new run and return its id."""

    sql = text("""
        INSERT INTO runs (version_label, model_name,config)
        VALUES (:version_label, :model_name,CAST(:config AS JSONB))
        RETURNING id
    """)

    with engine.begin() as conn:
        return conn.execute(sql,{
            "version_label" : version_label,
            "model_name" : model_name,
            "config" : json.dumps(config or {}),
        }).scalar_one()


def finish_run(run_id,status="completed"):
    """Mark a run a finished (status:completed / failed)."""

    sql = text ("""
        UPDATE runs SET status = :status,completed_at = NOW()
        WHERE id = :run_id
    """)
    with engine.begin() as conn:
        conn.execute(sql,{"run_id" : run_id, "status" : status})


def get_run(run_id):
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT * FROM runs WHERE id = :id"), {"id" : run_id}
        ).mappings().first()
        return dict(row) if row else None


## RUN results 

def save_result(run_id,item_id,output,score,score_breakdown=None,latency_ms=None):
    """Save the model's and score for one eval item."""

    sql = text("""
        INSERT INTO run_results
            (run_id,item_id,output,score,score_breakdown,latency_ms)
        VALUES
            (:run_id, :item_id, :output, :score, CAST(:score_breakdown AS JSONB), :latency_ms)
        RETURNING id
    """)
    with engine.begin() as conn:
        return conn.execute(sql,{
            "run_id" : run_id,
            "item_id" : item_id,
            "output" : output,
            "score" : score,
            "score_breakdown" : json.dumps(score_breakdown or {}),
            "latency_ms" : latency_ms,
        }).scalar_one()

def get_run_results(run_id):
    """Return every result of a run, joined with the item's category."""
    sql = text("""
        SELECT r.*, e.category
        FROM run_results r
        JOIN eval_items e ON e.item_id = r.item_id
        WHERE r.run_id = :run_id
        ORDER BY r.item_id
    """)
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(sql, {"run_id": run_id}).mappings()]


# ---------- gate_decisions ----------

def save_gate_decision(run_id, baseline_run_id, decision, category_deltas, reasons):
    """Save a PASS / WARN / BLOCK verdict comparing a run to its baseline."""
    sql = text("""
        INSERT INTO gate_decisions
            (run_id, baseline_run_id, decision, category_deltas, reasons)
        VALUES
            (:run_id, :baseline_run_id, :decision, CAST(:category_deltas AS JSONB), :reasons)
        RETURNING id
    """)
    with engine.begin() as conn:
        return conn.execute(sql, {
            "run_id": run_id,
            "baseline_run_id": baseline_run_id,
            "decision": decision,
            "category_deltas": json.dumps(category_deltas or {}),
            "reasons": list(reasons or []),
        }).scalar_one()


def list_runs(status=None):
    """Return all runs, newest first, with how many results each has."""
    sql = """
        SELECT r.id, r.version_label, r.model_name, r.status,
               r.started_at, r.completed_at, COUNT(rr.id) AS items
        FROM runs r
        LEFT JOIN run_results rr ON rr.run_id = r.id
    """
    params = {}
    if status:
        sql += " WHERE r.status = :status"
        params["status"] = status
    sql += " GROUP BY r.id ORDER BY r.id DESC"
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(text(sql), params).mappings()]


def list_gate_decisions():
    """Return all gate decisions, newest first."""
    sql = text("""
        SELECT id, baseline_run_id, run_id AS candidate_run_id, decision,
               category_deltas, reasons, created_at
        FROM gate_decisions
        ORDER BY id DESC
    """)
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(sql).mappings()]


if __name__ == "__main__":
    # Quick connection check: python db.py
    with engine.connect() as conn:
        tables = conn.execute(text(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' ORDER BY table_name"
        )).scalars().all()
    print("Connected. Tables:", tables)