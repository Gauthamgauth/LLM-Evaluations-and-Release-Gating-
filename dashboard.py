"""Streamlit dashboard for LLM release intelligence evals.

Reads runs, results and gate decisions from PostgreSQL (read-only) and shows
a baseline-vs-candidate comparison using the same rules as gate.py.

Run:
    python -m streamlit run dashboard.py
"""
import altair as alt
import pandas as pd
import streamlit as st
from sqlalchemy import text

from db import engine
from gate import compare, decide

st.set_page_config(page_title="LLM release gate", page_icon=":material/rule:", layout="wide")


# ---------------------------------------------------------------- 1. load data
@st.cache_data(ttl=60)  # re-query the database at most once a minute
def load_runs():
    sql = """
        SELECT r.id, r.version_label, r.model_name, r.status, r.started_at,
               COUNT(rr.id) AS items
        FROM runs r
        LEFT JOIN run_results rr ON rr.run_id = r.id
        GROUP BY r.id
        ORDER BY r.id DESC
    """
    return pd.read_sql(text(sql), engine)


@st.cache_data(ttl=60)
def load_results(run_id):
    sql = """
        SELECT rr.item_id, e.category, e.difficulty, e.prompt, e.reference,
               rr.output, rr.score::float AS score, rr.latency_ms,
               rr.score_breakdown->>'method'      AS method,
               rr.score_breakdown->>'judge_score' AS judge_score,
               rr.score_breakdown->>'reason'      AS judge_reason
        FROM run_results rr
        JOIN eval_items e ON e.item_id = rr.item_id
        WHERE rr.run_id = :run_id
        ORDER BY rr.item_id
    """
    return pd.read_sql(text(sql), engine, params={"run_id": run_id})


@st.cache_data(ttl=60)
def load_gate_history():
    sql = """
        SELECT g.id, g.created_at, g.baseline_run_id, b.model_name AS baseline_model,
               g.run_id AS candidate_run_id, c.model_name AS candidate_model,
               g.decision, g.reasons
        FROM gate_decisions g
        JOIN runs b ON b.id = g.baseline_run_id
        JOIN runs c ON c.id = g.run_id
        ORDER BY g.id DESC
    """
    return pd.read_sql(text(sql), engine)


runs = load_runs()
completed = runs[runs["status"] == "completed"]
gates = load_gate_history()

st.title("LLM release gate")
st.caption("Golden-set evaluation of a candidate model against a baseline")

if len(completed) < 2:
    st.info("You need at least two completed runs. Run runner.py first.", icon=":material/info:")
    st.stop()


# --------------------------------------------------------- 2. choose two runs
def run_label(run_id):
    r = completed.set_index("id").loc[run_id]
    return f"Run {run_id} · {r['model_name']} · {r['items']} items"


run_ids = completed["id"].tolist()
# Default to the most recent gate decision's pair, if there is one
if not gates.empty:
    default_base, default_cand = int(gates.iloc[0]["baseline_run_id"]), int(gates.iloc[0]["candidate_run_id"])
else:
    default_base, default_cand = run_ids[1], run_ids[0]

with st.sidebar:
    st.header("Compare runs")
    baseline_id = st.selectbox("Baseline", run_ids, format_func=run_label,
                               index=run_ids.index(default_base) if default_base in run_ids else 1)
    candidate_id = st.selectbox("Candidate", run_ids, format_func=run_label,
                                index=run_ids.index(default_cand) if default_cand in run_ids else 0)
    st.caption("Only completed runs are listed. Data refreshes every minute.")
    if st.button("Refresh now", icon=":material/refresh:", width="stretch"):
        st.cache_data.clear()
        st.rerun()

if baseline_id == candidate_id:
    st.warning("Pick two different runs.", icon=":material/warning:")
    st.stop()

base_df, cand_df = load_results(baseline_id), load_results(candidate_id)
shared = sorted(set(base_df["item_id"]) & set(cand_df["item_id"]))
if not shared:
    st.warning("These two runs have no items in common.", icon=":material/warning:")
    st.stop()

# Re-use gate.py so the dashboard and the CLI always agree
to_dict = lambda df: {row["item_id"]: row for row in df.to_dict("records")}
category_deltas, overall, latency = compare(to_dict(base_df), to_dict(cand_df))
decision, reasons = decide(category_deltas, overall, latency)

base_name = completed.set_index("id").loc[baseline_id, "model_name"]
cand_name = completed.set_index("id").loc[candidate_id, "model_name"]


# ----------------------------------------------------------- 3. decision + KPIs
alert = {"PASS": st.success, "WARN": st.warning, "BLOCK": st.error}[decision]
icon = {"PASS": ":material/check_circle:", "WARN": ":material/warning:", "BLOCK": ":material/block:"}[decision]
alert("\n".join(f"- {r}" for r in reasons), title=f"Decision: {decision}", icon=icon)

with st.container(horizontal=True):
    st.metric(f"Baseline · {base_name}", f"{overall['baseline']:.0%}", border=True)
    st.metric(f"Candidate · {cand_name}", f"{overall['candidate']:.0%}",
              f"{overall['delta'] * 100:+.1f} pts", border=True)
    st.metric("Avg latency (candidate)", f"{latency['candidate']:.0f} ms",
              f"{latency['candidate'] - latency['baseline']:+.0f} ms",
              delta_color="inverse", border=True)  # lower latency is better
    st.metric("Items compared", overall["items"], border=True)


# ------------------------------------------------------------------- 4. tabs
tab_cat, tab_items, tab_history = st.tabs(["By category", "Item details", "History"])

with tab_cat:
    cat_df = pd.DataFrame([
        {"category": c, "run": f"Baseline ({base_name})", "score": d["baseline"]}
        for c, d in category_deltas.items()
    ] + [
        {"category": c, "run": f"Candidate ({cand_name})", "score": d["candidate"]}
        for c, d in category_deltas.items()
    ])
    chart = (
        alt.Chart(cat_df)
        .mark_bar()
        .encode(
            x=alt.X("category:N", title=None, axis=alt.Axis(labelAngle=-30)),
            xOffset="run:N",
            y=alt.Y("score:Q", title="Score", axis=alt.Axis(format="%"), scale=alt.Scale(domain=[0, 1])),
            color=alt.Color("run:N", title=None, legend=alt.Legend(orient="top")),
            tooltip=["category:N", "run:N", alt.Tooltip("score:Q", format=".0%")],
        )
        .properties(height=360)
    )
    st.altair_chart(chart, alt="Score per category, baseline versus candidate")

    delta_table = pd.DataFrame([
        {"category": c, "baseline": d["baseline"], "candidate": d["candidate"],
         "delta": d["delta"] * 100, "items": d["items"]}
        for c, d in category_deltas.items()
    ])
    st.dataframe(
        delta_table, hide_index=True, alt="Category scores and deltas",
        height="content",  # show every category, no inner scrollbar
        column_config={
            # same blues as the chart above (light = baseline, dark = candidate)
            "baseline": st.column_config.ProgressColumn("Baseline", format="percent", min_value=0, max_value=1,
                                                        color="#83c9ff"),
            "candidate": st.column_config.ProgressColumn("Candidate", format="percent", min_value=0, max_value=1,
                                                         color="#0068c9"),
            "delta": st.column_config.NumberColumn("Delta (pts)", format="%+.1f"),
        },
    )

with tab_items:
    merged = base_df.merge(cand_df, on="item_id", suffixes=("_base", "_cand"))
    merged["category"] = merged["category_base"]
    merged["reference"] = merged["reference_base"]
    merged["judge_reason"] = merged["judge_reason_cand"].fillna("")

    view = st.segmented_control(
        "Show", ["Changed", "Failed by candidate", "All"], default="Changed", required=True, key="view",
    )
    categories = st.pills("Category", sorted(merged["category"].unique()), selection_mode="multi", key="categories")

    shown = merged
    if view == "Changed":
        shown = shown[shown["score_base"] != shown["score_cand"]]
    elif view == "Failed by candidate":
        shown = shown[shown["score_cand"] < 0.75]
    if categories:
        shown = shown[shown["category"].isin(categories)]

    st.caption(f"{len(shown)} of {len(merged)} items")
    st.dataframe(
        shown[["item_id", "category", "reference", "output_base", "score_base",
               "output_cand", "score_cand", "judge_reason"]],
        hide_index=True, alt="Per-item answers and scores for both runs",
        column_config={
            "item_id": "Item",
            "reference": st.column_config.TextColumn("Reference / rubric", width="medium"),
            "output_base": st.column_config.TextColumn(f"{base_name} answer", width="medium"),
            "score_base": st.column_config.NumberColumn("Base score", format="%.2f"),
            "output_cand": st.column_config.TextColumn(f"{cand_name} answer", width="medium"),
            "score_cand": st.column_config.NumberColumn("Cand score", format="%.2f"),
            "judge_reason": st.column_config.TextColumn("Judge reason (candidate)", width="large"),
        },
    )

with tab_history:
    st.subheader("Gate decisions")
    st.dataframe(gates, hide_index=True, alt="All saved gate decisions",
                 column_config={"id": "Gate", "created_at": st.column_config.DatetimeColumn("When")})
    st.subheader("Runs")
    st.dataframe(runs, hide_index=True, alt="All evaluation runs",
                 column_config={"id": "Run", "started_at": st.column_config.DatetimeColumn("Started")})
