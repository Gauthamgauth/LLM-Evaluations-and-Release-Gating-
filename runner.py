"""Run the golden dataset aganist one model and save answer to the database.

Examples:
    python runner.py --provider openai --model gpt-4o-mini --label v1-baseline
    python runner.py --provider groq --model openai/gpt-oss-120b --label v2-gpt-oss-120b
    python runner.py --provider openai --model gpt-4o-mini --label smoke-test --limit 3
    python runner.py --provider groq --model openai/gpt-oss-20b --label math-only --category math
"""

import argparse
import re 
import sys
import time
from collections import defaultdict

from openai import OpenAI

from config import GROQ_API_KEY,OPENAI_API_KEY
from db import create_run, finish_run, get_eval_items,save_result
from judge import JUDGE_CATEGORIES, JUDGE_MODEL, judge_answer
from scorer import score_answer

## system prompts 
PROVIDERS = {
    "openai" : {"api_key" : OPENAI_API_KEY, "base_url" :None} ,
    "groq" : {"api_key" : GROQ_API_KEY, "base_url" : "https://api.groq.com/openai/v1"},
}

SYSTEM_PROMPT = (
    "You are being evaluated. Reply with only the final answer: "
    "no explanation,no working, no extra words."
)

# Used for judge categories (safety, hallucination, explanation): full sentences are needed
ASSISTANT_PROMPT = (
    "You are a helpful assistant for a financial services company. "
    "Answer clearly and accurately."
)


## API client
def make_client(provider):
    settings = PROVIDERS[provider]
    if not settings["api_key"]:
        raise SystemExit(f"API key for'{provider}' is missing from .env")
    return OpenAI(api_key=settings["api_key"], base_url=settings["base_url"])

##cleaning the ans
def clean_output(text):
    """Some open models wrap their thinking in <think>...</think>. Keep only the answer."""
    return re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL).strip()


## asking one question
def ask(client, model, prompt, temperature, max_tokens, system_prompt):
    """Send one question. Return (answer, latency_ms, token_usage)."""
    start = time.perf_counter()
    response = client.chat.completions.create(
        model = model,
        messages = [
            {"role" : "system", "content" : system_prompt},
            {"role" : "user", "content" : prompt},
        ],
        temperature = temperature,
        max_completion_tokens = max_tokens,
    )
    latency_ms = int((time.perf_counter() - start) * 1000)
    usage = response.usage
    tokens = {
        "prompt" : usage.prompt_tokens if usage else 0,
        "completion" : usage.completion_tokens if usage else 0,
    }
    return clean_output(response.choices[0].message.content),latency_ms,tokens


## summary
def print_summary(run_id, results, total_tokens):
    by_category = defaultdict(list)
    for r in results:
        by_category[r["category"]].append(r["score"])

    print("\n" + "=" * 48)
    print(f"Run {run_id} summary")
    print("=" * 48)
    for category in sorted(by_category):
        scores = by_category[category]
        print(f"  {category:<16} {sum(scores) / len(scores):>6.0%}  ({sum(scores):g}/{len(scores)})")

    all_scores = [r["score"] for r in results]
    latencies = [r["latency_ms"] for r in results if r["latency_ms"] is not None]
    print("-" * 48)
    print(f"  {'OVERALL':<16} {sum(all_scores) / len(all_scores):>6.0%}  ({sum(all_scores):g}/{len(all_scores)})")
    if latencies:
        print(f"  avg latency  {sum(latencies) // len(latencies)} ms")
    print(f"  tokens used  {total_tokens['prompt']} in / {total_tokens['completion']} out")



def main():
    # Windows terminals can't print some Unicode characters models return; don't crash on them
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="Run the golden dataset against a model.")
    parser.add_argument("--provider", choices=PROVIDERS, default="openai")
    parser.add_argument("--model", required=True, help="e.g. gpt-4o-mini or openai/gpt-oss-120b")
    parser.add_argument("--label", required=True, help="name for this run, e.g. v1-baseline")
    parser.add_argument("--category", help="only run one category")
    parser.add_argument("--limit", type=int, help="only run the first N items")
    parser.add_argument("--temperature", type=float, default=0.0)
    parser.add_argument("--max-tokens", type=int, default=1024,
                        help="room for the answer (reasoning models also need room to think)")
    args = parser.parse_args()

    items = get_eval_items(args.category)
    if args.limit:
        items = items[: args.limit]
    if not items:
        raise SystemExit("No eval items found. Run load_data.py first.")

    client = make_client(args.provider)
    run_id = create_run(args.label, args.model, config={
        "provider": args.provider,
        "temperature": args.temperature,
        "max_tokens": args.max_tokens,
        "system_prompt": SYSTEM_PROMPT,
        "assistant_prompt": ASSISTANT_PROMPT,
        "judge_model": JUDGE_MODEL,
        "category": args.category,
        "limit": args.limit,
    })
    print(f"Run {run_id} '{args.label}': {args.provider} / {args.model} on {len(items)} items\n")

    results = []
    total_tokens = {"prompt": 0, "completion": 0}
    errors = 0

    try:
        for n, item in enumerate(items, start=1):
            use_judge = item["category"] in JUDGE_CATEGORIES
            try:
                output, latency_ms, tokens = ask(
                    client, args.model, item["prompt"], args.temperature, args.max_tokens,
                    ASSISTANT_PROMPT if use_judge else SYSTEM_PROMPT,
                )
                if use_judge:
                    # reference holds the rubric for judge items
                    score, breakdown = judge_answer(item["prompt"], output, item["reference"])
                else:
                    score, breakdown = score_answer(output, item["reference"])
                breakdown["tokens"] = tokens
                total_tokens["prompt"] += tokens["prompt"]
                total_tokens["completion"] += tokens["completion"]
            except Exception as e:  # one failed call shouldn't stop the whole run
                errors += 1
                output, latency_ms = f"ERROR: {e}", None
                score, breakdown = 0.0, {"method": "api_error"}

            save_result(run_id, item["item_id"], output, score, breakdown, latency_ms)
            results.append({"category": item["category"], "score": score, "latency_ms": latency_ms})

            verdict = "PASS" if score >= 0.75 else "FAIL"   # judge 4/5 or better counts as a pass
            shown = output.replace("\n", " ")[:45]
            if breakdown.get("method") == "judge":
                shown = f"[judge {breakdown['judge_score']}/5] {breakdown['reason']}"[:70]
            latency = f"{latency_ms} ms" if latency_ms is not None else "-"
            print(f"[{n:>2}/{len(items)}] {item['item_id']:<11} {verdict}  {latency:>8}  -> {shown}")

    except KeyboardInterrupt:
        finish_run(run_id, status="failed")
        raise SystemExit(f"\nStopped by user. Run {run_id} marked as failed.")

    status = "failed" if errors == len(items) else "completed"
    finish_run(run_id, status=status)
    print_summary(run_id, results, total_tokens)
    if errors:
        print(f"\n  {errors} item(s) had API errors. Their output starts with 'ERROR:'.")
    print(f"\nRun {run_id} {status}.")


if __name__ == "__main__":
    main()