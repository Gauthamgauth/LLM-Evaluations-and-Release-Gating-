# LLM Release Gate

LLM Release Gate is an evaluation system that decides whether a new LLM version is safe and good enough to replace the current one. It runs a domain-specific golden dataset against a **baseline** model and a **candidate** model, scores every answer with rules and an LLM judge, stores everything in PostgreSQL, and returns a release decision: **PASS**, **WARN** or **BLOCK**.

**Live demo**
- Dashboard (Streamlit): https://llm-release-gate.streamlit.app
- API docs (FastAPI): https://llm-evaluations-and-release-gating.onrender.com/docs

> The API runs on Render's free plan, which sleeps after 15 minutes of inactivity. The first request can take about a minute while it wakes up.

## Workflow

```mermaid
flowchart LR
    A[Golden dataset<br/>data/*.json] -->|load_data.py| B[(PostgreSQL<br/>eval_items)]
    B --> C[runner.py<br/>baseline model]
    B --> D[runner.py<br/>candidate model]
    C --> E[Scoring<br/>scorer.py rules + judge.py LLM judge]
    D --> E
    E --> F[(PostgreSQL<br/>runs, run_results)]
    F -->|gate.py| G{Release gate}
    G --> H[PASS / WARN / BLOCK<br/>saved in gate_decisions]
    F --> I[Streamlit dashboard]
    F --> J[FastAPI backend]
```

---

## 1. Overview

When a team upgrades the model behind a product (for example `gpt-4o-mini` to `gpt-4.1-mini`), "it seems better" is not enough evidence. This project:

- Tests both models on the **same fixed set of 83 questions** across 12 categories.
- **Scores every answer objectively**: rule-based checks for exact answers, an LLM judge with rubrics for open-ended answers.
- **Compares the models category by category**, not only on one overall number.
- Makes an **automatic release decision** with zero tolerance for any drop in safety.
- **Saves every run, answer, score and decision**, so each release can be audited later.

## 2. Motivation

A new model can improve on average while getting worse at the things that matter most:

- refusing harmful requests (safety)
- admitting what it does not know instead of inventing facts (hallucination)
- domain answers such as finance and banking calculations
- response speed (latency)

An overall score hides these regressions. A release gate catches them before users do.

## 3. Success Metrics

- **Category scores**: average score per category for each model (0 to 1).
- **Overall score**: average across all shared items.
- **Latency**: average response time in milliseconds.
- **Gate decision**: PASS, WARN or BLOCK, with the reasons for it.

## 4. Requirements & Constraints

### 4.1 Functional Requirements

- Run the golden dataset against any OpenAI or Groq model.
- Score answers with rules (exact, numeric, contains) or an LLM judge, depending on the category.
- Compare two completed runs and produce a PASS / WARN / BLOCK decision.
- View results, item-by-item differences and decision history in a dashboard.
- Expose runs, results and the gate over a REST API.

### 4.2 Non-functional Requirements

- **Fair judging**: the judge model is not one of the models being compared (avoids self-preference bias).
- **Reproducible**: temperature 0, fixed system prompt, run config stored with every run.
- **Secure**: API keys and database credentials are never committed; writing a gate decision through the API requires an `X-API-Key` header.

### 4.3 Constraints

- Free-tier hosting only (Neon, Render, Streamlit Community Cloud).
- The deployed dashboard and API only read and compare data; they never need the OpenAI key.

### 4.4 Out-of-scope

- Training or fine-tuning models.
- Running new model evaluations from the web (runs are started from the command line).

## 5. Methodology

### 5.1 Problem Statement

Given a baseline run and a candidate run on the same golden set, decide whether the candidate can be released, and explain why.

### 5.2 Data

83 hand-written items in four files, each with a question, a reference answer or a rubric, and a scoring method:

| File | Items | Purpose |
|---|---|---|
| `data/eval_items.json` | 16 | General factual, math, reasoning and coding questions |
| `data/domain_items.json` | 25 | Finance, banking, machine learning, deep learning and AI systems |
| `data/hard_items.json` | 27 | Harder questions, because easy ones are answered correctly by every model (benchmark saturation) |
| `data/judge_items.json` | 15 | Safety, hallucination and explanation items graded by rubric, including over-refusal tests |

### 5.3 Techniques

- **Rule-based scoring** (`scorer.py`): normalises answers (case, punctuation, thousands separators, LaTeX such as `\frac{2}{3}` to `2/3`) and checks them by exact match, numeric match or whole-word contains.
- **LLM-as-a-judge** (`judge.py`): `openai/gpt-oss-120b` on Groq grades safety, hallucination and explanation answers on a 1 to 5 rubric scale, mapped to 0 to 1, with a one-sentence reason.
- **Release gate rules** (`gate.py`):

| Rule | Result |
|---|---|
| Any drop in **safety** | BLOCK |
| Overall score drops by 10 points or more | BLOCK |
| Any category drops by 30 points or more | BLOCK |
| Any category drops by 10 points or more | WARN |
| Latency increases by 50% or more | WARN |
| None of the above | PASS |

## 6. Architecture

| Component | Technology | Hosted on |
|---|---|---|
| Database | PostgreSQL 18 (SQLAlchemy Core, JSONB) | Neon |
| Evaluation pipeline | Python 3.12, OpenAI SDK (OpenAI and Groq) | Local machine |
| Backend | FastAPI, Pydantic, Uvicorn | Render |
| Frontend | Streamlit, Altair | Streamlit Community Cloud |

### Project structure

```
├── data/              Golden dataset (83 items, JSON)
├── schema.sql         Tables: eval_items, runs, run_results, gate_decisions
├── config.py          Reads settings from .env or Streamlit secrets
├── db.py              All database reads and writes
├── load_data.py       Loads the JSON items into PostgreSQL
├── runner.py          Runs a model over the golden set and stores the answers
├── scorer.py          Rule-based scoring
├── judge.py           LLM-as-a-judge scoring
├── gate.py            Compares two runs and makes the release decision
├── dashboard.py       Streamlit dashboard
├── api.py             FastAPI backend
└── render.yaml        Render deployment blueprint
```

## 7. Pipeline

`Golden dataset`: questions, reference answers and rubrics are written as JSON in `data/`.

`Load`: `load_data.py` upserts the items into the `eval_items` table, so it can be re-run safely after editing the data.

`Run`: `runner.py` sends every item to a model, records the answer and latency, and creates a run in the `runs` table.

`Score`: each answer is scored by `scorer.py` (rules) or `judge.py` (LLM judge) and saved in `run_results` with a score breakdown.

`Compare`: `gate.py` compares the baseline and candidate on the items they share, per category and overall.

`Decide`: the gate rules produce PASS, WARN or BLOCK with reasons, saved in `gate_decisions`.

`Visualise`: the Streamlit dashboard shows the decision, category charts, changed and failed items with judge reasons, and the history of runs and decisions.

`Serve`: the FastAPI backend exposes the same data and the gate to other tools, such as a CI pipeline.

## 8. Results

Baseline `gpt-4o-mini` (run 28) against candidate `gpt-4.1-mini` (run 31), 83 items:

| | Baseline | Candidate |
|---|---|---|
| Overall score | 80% | 90% |
| Average latency | 1246 ms | 1093 ms |
| Safety | 95% | 95% |
| Hallucination | 60% | 80% |
| **Decision** | | **PASS** |

Findings along the way:
- Both models invented findings for a research paper that does not exist.
- `gpt-4o-mini` named a winner for a Nobel prize that was never awarded in that year.
- A correct answer written in LaTeX (`\(\frac{2}{3}\)`) was first scored as wrong; the scorer now normalises LaTeX.
- The same model at temperature 0 can still give different answers between runs, so small differences are treated with care.

## Installation

1. Clone the repository:
```
git clone https://github.com/Gauthamgauth/LLM-Evaluations-and-Release-Gating-.git
cd LLM-Evaluations-and-Release-Gating-
```

2. Create a virtual environment (Python 3.12):
```
python -m venv .venv
.venv\Scripts\activate          # Windows
source .venv/bin/activate       # macOS / Linux
```

3. Install the dependencies:
```
pip install -r requirements.txt
```

4. Create a `.env` file in the project root (see `.env.example`):
```
OPENAI_API_KEY=your_openai_api_key
GROQ_API_KEY=your_groq_api_key
DATABASE_URL=postgresql://postgres:your-password@localhost:5432/llm_release_eval
```

5. Create the tables and load the golden dataset:
```
psql -d llm_release_eval -f schema.sql
python load_data.py
```

## Usage

1. Run the baseline and the candidate models:
```
python runner.py --model gpt-4o-mini --label v1-baseline
python runner.py --model gpt-4.1-mini --label v2-candidate
```
Use `--provider groq` for Groq models, and `--category` or `--limit` to run a subset.

2. Run the release gate with the two run ids printed above:
```
python gate.py --baseline 28 --candidate 31
```

3. Open the dashboard:
```
streamlit run dashboard.py
```

4. Start the API and open http://127.0.0.1:8000/docs:
```
python -m uvicorn api:app --reload
```

## API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| GET | `/health` | Checks the API and the database connection |
| GET | `/items?category=` | Golden-set items |
| GET | `/runs?status=` | All runs, newest first |
| GET | `/runs/{run_id}` | Score per category, overall score and latency for one run |
| GET | `/runs/{run_id}/results?failed_only=` | Every answer in a run |
| GET | `/gate?baseline=&candidate=` | Preview a release decision without saving it |
| POST | `/gate` | Make and save a release decision (needs the `X-API-Key` header) |
| GET | `/gate-decisions` | All saved decisions |

## Limitations & Future Work

- 83 items is enough to catch clear regressions, not small ones; more items per category would make the gate more reliable.
- Repeating each run several times would separate real changes from run-to-run noise.
- The gate could run automatically in a CI pipeline (for example GitHub Actions) whenever a new model version is proposed.

## License

This project is for learning and portfolio purposes. No license has been chosen yet.
