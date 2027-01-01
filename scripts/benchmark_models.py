"""Benchmark OpenRouter models on the hand-labelled postings (spec 11).

    OPENROUTER_API_KEY=... uv run python scripts/benchmark_models.py --models <id...> [--limit N]
        [--reasoning off|default|minimal|low|medium|high] [--provider-sort price|throughput|latency|""]

--reasoning and --provider-sort default to the production settings (OPENROUTER_REASONING,
OPENROUTER_PROVIDER_SORT), so the benchmark measures what the worker sends.

This spends real money. It prints an estimate first and asks for confirmation unless --yes is given.
"""

import argparse
import asyncio
import json
import os
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from lighthouse.config import Settings, parse_provider_sort, parse_reasoning
from lighthouse.pipeline.llm import Classification, JobForLLM, LLMClient, LLMJobError, LLMStopError
from lighthouse.sources.http import make_client

ROOT = Path(__file__).resolve().parent.parent
POSTINGS_PATH = ROOT / "tests" / "fixtures" / "benchmark" / "postings.jsonl"
RESULTS_DIR = Path(__file__).resolve().parent / "benchmark_results"

FIELDS = ("relocation_support", "visa_sponsorship", "work_mode", "remote_scope_type", "work_authorization")

# Spec 11 candidates: OpenRouter prices on 2026-12-28, USD per million tokens (in, out).
# The six ids are verified against OpenRouter's model list; override a price with --prices if it changes.
PRICES: dict[str, tuple[float, float]] = {
    "qwen/qwen3.7-flash": (0.03, 0.13),
    "mistralai/mistral-5-nano": (0.04, 0.12),
    "deepseek/deepseek-v4.1-flash": (0.05, 0.24),
    "openai/gpt-oss-120b": (0.09, 0.36),
    "anthropic/claude-haiku-5.5": (0.10, 0.50),
    "openai/gpt-6-luna": (0.10, 0.50),
    # 2026-12-29 production choice: cheapest provider's price (with --provider-sort price).
    "deepseek/deepseek-v4.1-flash-1214": (0.02, 0.10),
}
CANDIDATES = tuple(PRICES)

EST_TOKENS_IN = 2500
EST_TOKENS_OUT = 250


# ---- scoring ----


def _scope_type(value: str | None) -> str:
    """No remote scope and 'unspecified' mean the same thing: the posting does not say."""
    return "unspecified" if value in (None, "none", "unspecified") else value


def _auth_set(items) -> set[tuple[str, str, str]]:
    return {(i["scope"], i["value"], i["kind"]) for i in items}


def score_posting(expected: dict, c: Classification) -> dict[str, bool]:
    predicted_scope = c.remote_scope.type if c.remote_scope else None
    predicted_auth = [r.model_dump() for r in c.work_authorization_requirements]
    return {
        "relocation_support": c.relocation_support == expected["relocation_support"],
        "visa_sponsorship": c.visa_sponsorship == expected["visa_sponsorship"],
        "work_mode": c.work_mode == expected["work_mode"],
        "remote_scope_type": _scope_type(predicted_scope) == _scope_type(expected["remote_scope_type"]),
        "work_authorization": _auth_set(predicted_auth) == _auth_set(expected["work_authorization_requirements"]),
    }


# ---- running ----


@dataclass
class ModelResult:
    model: str
    n: int = 0
    errors: int = 0
    stopped: str | None = None
    correct: dict[str, int] = field(default_factory=lambda: dict.fromkeys(FIELDS, 0))
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    failures: list[dict] = field(default_factory=list)

    @property
    def cost_is_lower_bound(self) -> bool:
        """Failed calls expose no usage, so any error means tokens/cost are undercounted."""
        return self.errors > 0

    def accuracy(self) -> dict[str, float]:
        """Share of all postings answered correctly; a failed call counts as wrong."""
        return {k: (self.correct[k] / self.n if self.n else 0.0) for k in FIELDS}

    def to_json(self) -> dict:
        return {
            "model": self.model,
            "n": self.n,
            "errors": self.errors,
            "stopped": self.stopped,
            "accuracy": self.accuracy(),
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "cost_usd": self.cost_usd,
            "cost_is_lower_bound": self.cost_is_lower_bound,
            "failures": self.failures,
        }


def to_job(p: dict) -> JobForLLM:
    return JobForLLM(
        title=p["title"],
        company=p["company"],
        location=p["location"],
        source_remote_flag=p["source_remote_flag"],
        description=p["description"],
    )


async def run_model(model: str, postings: list[dict], client, concurrency: int = 4) -> ModelResult:
    res = ModelResult(model=model, n=len(postings))
    sem = asyncio.Semaphore(max(1, concurrency))

    async def one(p: dict) -> None:
        if res.stopped:
            res.errors += 1
            return
        async with sem:
            if res.stopped:
                res.errors += 1
                return
            try:
                c, usage = await client.classify(to_job(p))
            except LLMStopError as exc:
                res.stopped = str(exc)
                res.errors += 1
                return
            except LLMJobError as exc:
                res.errors += 1
                res.failures.append({"id": p["id"], "error": str(exc)[:300]})
                return
        res.tokens_in += usage.tokens_in
        res.tokens_out += usage.tokens_out
        res.cost_usd += usage.cost_usd
        scores = score_posting(p["expected"], c)
        for k, ok in scores.items():
            res.correct[k] += int(ok)
        wrong = [k for k, ok in scores.items() if not ok]
        if wrong:
            res.failures.append({"id": p["id"], "wrong": wrong})

    await asyncio.gather(*(one(p) for p in postings))
    return res


async def run_all(
    models: list[str],
    postings: list[dict],
    api_key: str,
    concurrency: int,
    reasoning: str = "off",
    provider_sort: str = "price",
) -> list[ModelResult]:
    results = []
    async with make_client() as http:
        for model in models:
            print(f"running {model} on {len(postings)} postings ...", flush=True)
            client = LLMClient(api_key, model, http, reasoning=reasoning, provider_sort=provider_sort)
            results.append(await run_model(model, postings, client, concurrency))
    return results


# ---- output ----


def format_table(results: list[ModelResult]) -> str:
    cols = ("model", "n", "errors", "reloc", "visa", "mode", "scope", "auth", "tok_in", "tok_out", "cost")
    rows = [cols]
    for r in sorted(results, key=lambda r: r.cost_usd):
        acc = r.accuracy()
        rows.append(
            (
                r.model,
                str(r.n),
                str(r.errors),
                *(f"{acc[k] * 100:.1f}%" for k in FIELDS),
                str(r.tokens_in),
                str(r.tokens_out),
                f"${r.cost_usd:.4f}" + ("*" if r.cost_is_lower_bound else ""),
            )
        )
    widths = [max(len(row[i]) for row in rows) for i in range(len(cols))]
    lines = ["  ".join(cell.ljust(w) for cell, w in zip(row, widths, strict=True)).rstrip() for row in rows]
    lines.insert(1, "  ".join("-" * w for w in widths))
    if any(r.cost_is_lower_bound for r in results):
        lines.append("* lower bound: failed calls report no usage, so tokens and cost exclude them")
    return "\n".join(lines)


def write_results(results: list[ModelResult], directory: Path | None = None) -> Path:
    directory = directory or RESULTS_DIR
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = directory / f"benchmark-{stamp}.json"
    path.write_text(json.dumps({"created_at": stamp, "results": [r.to_json() for r in results]}, indent=2))
    return path


# ---- estimate ----


@dataclass
class Estimate:
    per_model: dict[str, float]
    unknown: list[str]

    @property
    def total(self) -> float:
        return sum(self.per_model.values())


def estimate_cost(models: list[str], n_postings: int, prices: dict[str, tuple[float, float]]) -> Estimate:
    per_model, unknown = {}, []
    for m in models:
        if m not in prices:
            unknown.append(m)
            continue
        p_in, p_out = prices[m]
        per_model[m] = n_postings * (EST_TOKENS_IN * p_in + EST_TOKENS_OUT * p_out) / 1e6
    return Estimate(per_model, unknown)


def parse_prices(items: list[str]) -> dict[str, tuple[float, float]]:
    out = {}
    for item in items:
        try:
            model, rest = item.rsplit("=", 1)
            p_in, p_out = (float(x) for x in rest.split(","))
        except ValueError:
            raise ValueError(f"bad --prices entry {item!r}; expected model=in,out (USD per million tokens)") from None
        out[model] = (p_in, p_out)
    return out


# ---- CLI ----


def load_postings(path: Path = POSTINGS_PATH) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _arg_type(parse):
    """Wrap a config validator for argparse so a bad value gets the validator's message."""

    def convert(value: str) -> str:
        try:
            return parse(value)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(str(exc)) from None

    return convert


def main(argv: list[str] | None = None) -> int:
    defaults = Settings.model_fields
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--models", nargs="+", required=True, help="OpenRouter model ids")
    ap.add_argument("--limit", type=int, help="only the first N postings")
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--prices", nargs="*", default=[], metavar="MODEL=IN,OUT", help="USD per million tokens")
    ap.add_argument("--yes", action="store_true", help="skip the cost confirmation")
    ap.add_argument(
        "--reasoning",
        type=_arg_type(parse_reasoning),
        default=defaults["openrouter_reasoning"].default,
        help="off, default, minimal, low, medium or high (default: %(default)s, as OPENROUTER_REASONING)",
    )
    ap.add_argument(
        "--provider-sort",
        type=_arg_type(parse_provider_sort),
        default=defaults["openrouter_provider_sort"].default,
        help='price, throughput, latency or "" for OpenRouter\'s default '
        "(default: %(default)s, as OPENROUTER_PROVIDER_SORT)",
    )
    args = ap.parse_args(argv)

    api_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not api_key:
        print("OPENROUTER_API_KEY is not set; refusing to run.", file=sys.stderr)
        return 2
    try:
        prices = {**PRICES, **parse_prices(args.prices)}
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    postings = load_postings()[: args.limit]
    est = estimate_cost(args.models, len(postings), prices)
    print(
        f"{len(postings)} postings x {len(args.models)} models "
        f"(assuming ~{EST_TOKENS_IN} in / {EST_TOKENS_OUT} out tokens each)"
    )
    print(f"reasoning: {args.reasoning}, provider sort: {args.provider_sort or 'OpenRouter default'}")
    for m, c in est.per_model.items():
        print(f"  {m}: ~${c:.4f}")
    if est.unknown:
        print(f"  no price known for: {', '.join(est.unknown)} (pass --prices MODEL=IN,OUT)")
    print(f"Estimated cost: ~${est.total:.4f}" + (" (excluding unpriced models)" if est.unknown else ""))
    if not args.yes and input("Run and spend this money? [y/N] ").strip().lower() not in ("y", "yes"):
        print("aborted.")
        return 1

    results = asyncio.run(run_all(args.models, postings, api_key, args.concurrency, args.reasoning, args.provider_sort))
    print()
    print(format_table(results))
    print(f"\nresults written to {write_results(results)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
