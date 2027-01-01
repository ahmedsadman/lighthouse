"""Benchmark harness tests: fake client, no network, no OpenRouter."""

import importlib.util
import json
from pathlib import Path

import pytest

from lighthouse.pipeline.llm import Classification, LLMJobError, LLMUsage

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "benchmark" / "postings.jsonl"

_spec = importlib.util.spec_from_file_location("benchmark_models", ROOT / "scripts" / "benchmark_models.py")
bm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bm)

EXPECTED_KEYS = {
    "relocation_support",
    "visa_sponsorship",
    "work_authorization_requirements",
    "work_mode",
    "remote_scope_type",
}
POSTING_KEYS = {
    "id",
    "source",
    "url",
    "title",
    "company",
    "location",
    "source_remote_flag",
    "description",
    "expected",
}


def cls(*, reloc=False, visa="not_mentioned", auth=(), mode="onsite", scope=None, values=()):
    data = {
        "relocation_support": reloc,
        "visa_sponsorship": visa,
        "work_authorization_requirements": [{"scope": s, "value": v, "kind": k} for s, v, k in auth],
        "titles": ["Engineer"],
        "work_mode": mode,
    }
    if scope is not None:
        data["remote_scope"] = {"type": scope, "values": list(values)}
    return Classification.model_validate(data)


def exp(**over):
    base = {
        "relocation_support": False,
        "visa_sponsorship": "not_mentioned",
        "work_authorization_requirements": [],
        "work_mode": "onsite",
        "remote_scope_type": "none",
    }
    base.update(over)
    return base


# ---- fixture integrity ----


def _postings():
    return [json.loads(line) for line in FIXTURE.read_text().splitlines() if line.strip()]


def test_fixture_lines_parse_and_have_all_keys():
    postings = _postings()
    assert len(postings) >= 40
    ids = [p["id"] for p in postings]
    assert len(ids) == len(set(ids))
    for p in postings:
        assert POSTING_KEYS <= p.keys(), p["id"]
        assert set(p["expected"]) == EXPECTED_KEYS, p["id"]
        e = p["expected"]
        assert isinstance(e["relocation_support"], bool)
        assert e["visa_sponsorship"] in {"yes", "no", "not_mentioned"}
        assert e["work_mode"] in {"onsite", "hybrid", "remote"}
        assert e["remote_scope_type"] in {"worldwide", "countries", "regions", "timezones", "unspecified", "none"}
        for item in e["work_authorization_requirements"]:
            assert set(item) == {"scope", "value", "kind"}
        assert 0 < len(p["description"]) <= 6000, p["id"]
        assert p["title"]


def test_fixture_covers_required_mix():
    postings = _postings()
    e = [p["expected"] for p in postings]
    assert any(x["visa_sponsorship"] == "yes" for x in e)
    assert any(x["visa_sponsorship"] == "no" for x in e)
    assert any(x["relocation_support"] and x["visa_sponsorship"] == "not_mentioned" for x in e)
    assert any(r["scope"] == "bloc" for x in e for r in x["work_authorization_requirements"])
    for scope in ("worldwide", "countries", "regions", "unspecified"):
        assert any(x["remote_scope_type"] == scope for x in e)
    assert any(x["work_mode"] == "onsite" for x in e)


# ---- scoring ----


def test_score_exact_fields_all_correct():
    c = cls(reloc=True, visa="yes", mode="hybrid")
    s = bm.score_posting(exp(relocation_support=True, visa_sponsorship="yes", work_mode="hybrid"), c)
    assert s == {
        "relocation_support": True,
        "visa_sponsorship": True,
        "work_mode": True,
        "remote_scope_type": True,
        "work_authorization": True,
    }


def test_score_exact_fields_wrong():
    s = bm.score_posting(exp(relocation_support=True, visa_sponsorship="yes", work_mode="remote"), cls())
    assert not s["relocation_support"] and not s["visa_sponsorship"] and not s["work_mode"]


def test_work_authorization_is_set_match_order_insensitive():
    expected = exp(
        work_authorization_requirements=[
            {"scope": "country", "value": "FR", "kind": "existing_work_authorization"},
            {"scope": "country", "value": "NL", "kind": "existing_work_authorization"},
        ]
    )
    both = cls(
        auth=[("country", "NL", "existing_work_authorization"), ("country", "FR", "existing_work_authorization")]
    )
    one = cls(auth=[("country", "FR", "existing_work_authorization")])
    extra = cls(
        auth=[
            ("country", "FR", "existing_work_authorization"),
            ("country", "NL", "existing_work_authorization"),
            ("country", "DE", "existing_work_authorization"),
        ]
    )
    wrong_kind = cls(auth=[("country", "FR", "citizenship"), ("country", "NL", "existing_work_authorization")])
    assert bm.score_posting(expected, both)["work_authorization"] is True
    assert bm.score_posting(expected, one)["work_authorization"] is False
    assert bm.score_posting(expected, extra)["work_authorization"] is False
    assert bm.score_posting(expected, wrong_kind)["work_authorization"] is False


def test_work_authorization_empty_matches_empty():
    assert bm.score_posting(exp(), cls())["work_authorization"] is True
    assert bm.score_posting(exp(), cls(auth=[("bloc", "eu", "citizenship")]))["work_authorization"] is False


def test_remote_scope_type_treats_none_and_unspecified_alike():
    assert bm.score_posting(exp(remote_scope_type="none"), cls())["remote_scope_type"] is True
    assert bm.score_posting(exp(remote_scope_type="none"), cls(scope="unspecified"))["remote_scope_type"] is True
    assert bm.score_posting(exp(remote_scope_type="unspecified"), cls())["remote_scope_type"] is True
    worldwide = cls(mode="remote", scope="worldwide")
    assert bm.score_posting(exp(remote_scope_type="worldwide", work_mode="remote"), worldwide)["remote_scope_type"]
    assert not bm.score_posting(exp(remote_scope_type="unspecified"), worldwide)["remote_scope_type"]
    assert not bm.score_posting(exp(remote_scope_type="worldwide"), cls())["remote_scope_type"]


# ---- run over fixture postings with a fake client ----


class FakeClient:
    """Answers from the fixture's own labels, except where told to fail or err."""

    def __init__(self, postings, fail_ids=(), stop_on=None):
        self.by_title = {p["title"] + "|" + (p["company"] or ""): p for p in postings}
        self.fail_ids = set(fail_ids)
        self.stop_on = stop_on
        self.calls = 0

    async def classify(self, job):
        self.calls += 1
        p = self.by_title[job.title + "|" + (job.company or "")]
        if p["id"] in self.fail_ids:
            raise LLMJobError("boom")
        e = p["expected"]
        scope = e["remote_scope_type"]
        c = cls(
            reloc=e["relocation_support"],
            visa=e["visa_sponsorship"],
            auth=[(r["scope"], r["value"], r["kind"]) for r in e["work_authorization_requirements"]],
            mode=e["work_mode"],
            scope=None if scope == "none" else scope,
            values=["US"]
            if scope == "countries"
            else (["eu"] if scope == "regions" else ([[-8, 2]] if scope == "timezones" else [])),
        )
        return c, LLMUsage(2000, 200, 0.001)


async def test_run_model_perfect_client_scores_everything_correct():
    postings = _postings()[:3]
    res = await bm.run_model("m/perfect", postings, FakeClient(postings), concurrency=2)
    assert res.n == 3 and res.errors == 0
    assert res.accuracy() == {k: 1.0 for k in bm.FIELDS}
    assert (res.tokens_in, res.tokens_out) == (6000, 600)
    assert res.cost_usd == pytest.approx(0.003)


async def test_run_model_counts_job_errors_and_scores_them_wrong():
    postings = _postings()[:3]
    client = FakeClient(postings, fail_ids=[postings[1]["id"]])
    res = await bm.run_model("m/flaky", postings, client, concurrency=1)
    assert res.n == 3 and res.errors == 1
    assert client.calls == 3
    assert res.accuracy()["visa_sponsorship"] == pytest.approx(2 / 3)
    assert res.cost_usd == pytest.approx(0.002)  # errors cost nothing we can see


async def test_run_model_stops_on_stop_error():
    from lighthouse.pipeline.llm import LLMStopError

    postings = _postings()[:3]

    class Stopper:
        async def classify(self, job):
            raise LLMStopError("402")

    res = await bm.run_model("m/broke", postings, Stopper(), concurrency=1)
    assert res.stopped == "402"
    assert res.errors == 3


async def test_table_rows_sorted_by_cost_with_expected_columns():
    postings = _postings()[:3]
    cheap = await bm.run_model("m/cheap", postings, FakeClient(postings), concurrency=2)
    pricey = await bm.run_model("m/pricey", postings, FakeClient(postings, fail_ids=[postings[0]["id"]]), concurrency=2)
    pricey.cost_usd = 5.0
    out = bm.format_table([pricey, cheap])
    lines = out.splitlines()
    assert lines[0].split()[0] == "model"
    assert lines[2].startswith("m/cheap") and lines[3].startswith("m/pricey")
    assert "100.0%" in lines[2]
    assert "$0.0030" in lines[2]
    assert "tok_in" in lines[0] and "errors" in lines[0]


async def test_run_model_writes_results_json(tmp_path):
    postings = _postings()[:3]
    res = await bm.run_model("m/perfect", postings, FakeClient(postings), concurrency=2)
    path = bm.write_results([res], tmp_path)
    data = json.loads(path.read_text())
    assert data["results"][0]["model"] == "m/perfect"
    assert data["results"][0]["accuracy"]["work_mode"] == 1.0
    assert path.parent == tmp_path


# ---- estimate and CLI guard ----


def test_builtin_prices_cover_spec_candidates_and_production_default():
    from lighthouse.config import Settings

    assert len(bm.CANDIDATES) == 7  # six spec 11 candidates plus the 2026-12-29 choice
    assert set(bm.CANDIDATES) <= set(bm.PRICES)
    assert bm.PRICES["deepseek/deepseek-v4.1-flash-1214"] == (0.02, 0.10)
    assert Settings.model_fields["openrouter_model"].default in bm.PRICES


def test_estimate_cost_uses_assumed_token_counts():
    est = bm.estimate_cost(["a", "b", "x"], 10, {"a": (0.10, 0.50), "b": (0.03, 0.13)})
    # 10 postings * (2500 in, 250 out)
    assert est.per_model["a"] == pytest.approx(10 * (2500 * 0.10 + 250 * 0.50) / 1e6)
    assert est.per_model["b"] == pytest.approx(10 * (2500 * 0.03 + 250 * 0.13) / 1e6)
    assert est.unknown == ["x"]
    assert est.total == pytest.approx(est.per_model["a"] + est.per_model["b"])


def test_parse_prices_overrides():
    assert bm.parse_prices(["foo/bar=0.2,0.9"]) == {"foo/bar": (0.2, 0.9)}
    with pytest.raises(ValueError):
        bm.parse_prices(["nonsense"])


def test_main_refuses_without_api_key(monkeypatch, capsys):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    code = bm.main(["--models", "m/x", "--yes"])
    assert code == 2
    assert "OPENROUTER_API_KEY" in capsys.readouterr().err


def test_main_refuses_empty_api_key(monkeypatch, capsys):
    monkeypatch.setenv("OPENROUTER_API_KEY", "  ")
    assert bm.main(["--models", "m/x", "--yes"]) == 2
    assert "OPENROUTER_API_KEY" in capsys.readouterr().err


def test_main_aborts_when_not_confirmed(monkeypatch, capsys):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    monkeypatch.setattr("builtins.input", lambda *_: "n")
    called = []
    monkeypatch.setattr(bm, "run_all", lambda *a, **k: called.append(1))
    assert bm.main(["--models", "m/x", "--limit", "2"]) == 1
    assert not called
    assert "Estimated cost" in capsys.readouterr().out


# ---- fixture values validate against the real schema ----


def test_fixture_expected_values_validate_against_llm_schema():
    from lighthouse.pipeline.llm import AuthReq

    for p in _postings():
        for item in p["expected"]["work_authorization_requirements"]:
            AuthReq.model_validate(item)  # raises on bad scope/value/kind
        assert p["label_note"].strip(), p["id"]


# ---- lower-bound cost and main() paths ----


async def test_errors_mark_cost_as_lower_bound():
    postings = _postings()[:3]
    ok = await bm.run_model("m/ok", postings, FakeClient(postings), concurrency=1)
    bad = await bm.run_model("m/bad", postings, FakeClient(postings, fail_ids=[postings[0]["id"]]), concurrency=1)
    assert ok.cost_is_lower_bound is False and bad.cost_is_lower_bound is True
    assert bad.to_json()["cost_is_lower_bound"] is True and ok.to_json()["cost_is_lower_bound"] is False
    table = bm.format_table([ok, bad])
    assert "lower bound" in table
    assert "lower bound" not in bm.format_table([ok])


class _Made(list):
    """Models the fake LLMClient was built for, plus the (reasoning, provider_sort) each got."""

    def __init__(self):
        super().__init__()
        self.routing: list[tuple[str, str]] = []


def _install_fake_llm(monkeypatch, tmp_path, fail_first=False):
    postings = _postings()
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    monkeypatch.setattr(bm, "RESULTS_DIR", tmp_path / "results")
    made = _Made()

    class Fake(FakeClient):
        def __init__(self, api_key, model, http, *, reasoning, provider_sort):
            assert api_key == "sk-test"
            made.append(model)
            made.routing.append((reasoning, provider_sort))
            super().__init__(postings, fail_ids=[postings[0]["id"]] if fail_first else ())

    monkeypatch.setattr(bm, "LLMClient", Fake)
    return made


def test_main_happy_path_writes_results(monkeypatch, tmp_path, capsys):
    made = _install_fake_llm(monkeypatch, tmp_path)
    assert bm.main(["--models", "a/one", "b/two", "--limit", "2", "--yes", "--concurrency", "1"]) == 0
    assert made == ["a/one", "b/two"]
    out = capsys.readouterr().out
    assert "Estimated cost" in out and "a/one" in out and "b/two" in out
    (path,) = (tmp_path / "results").glob("benchmark-*.json")
    data = json.loads(path.read_text())
    assert [r["model"] for r in data["results"]] == ["a/one", "b/two"]
    for r in data["results"]:
        assert r["n"] == 2 and r["errors"] == 0
        assert set(r["accuracy"]) == set(bm.FIELDS)
        assert {"tokens_in", "tokens_out", "cost_usd", "cost_is_lower_bound"} <= r.keys()
        assert r["cost_usd"] == pytest.approx(0.002)


def test_main_confirmed_without_yes_runs(monkeypatch, tmp_path):
    _install_fake_llm(monkeypatch, tmp_path)
    monkeypatch.setattr("builtins.input", lambda *_: "y")
    assert bm.main(["--models", "a/one", "--limit", "1"]) == 0
    assert len(list((tmp_path / "results").glob("benchmark-*.json"))) == 1


def test_main_prices_flag_merges_with_builtin_table(monkeypatch, tmp_path, capsys):
    _install_fake_llm(monkeypatch, tmp_path)
    builtin = bm.CANDIDATES[0]
    assert bm.main(["--models", builtin, "x/custom", "--limit", "2", "--yes", "--prices", "x/custom=1.0,2.0"]) == 0
    out = capsys.readouterr().out
    assert "no price known" not in out
    assert f"x/custom: ~${2 * (2500 * 1.0 + 250 * 2.0) / 1e6:.4f}" in out
    p_in, p_out = bm.PRICES[builtin]
    assert f"{builtin}: ~${2 * (2500 * p_in + 250 * p_out) / 1e6:.4f}" in out


def test_main_prices_override_replaces_builtin(monkeypatch, tmp_path, capsys):
    _install_fake_llm(monkeypatch, tmp_path)
    builtin = bm.CANDIDATES[0]
    bm.main(["--models", builtin, "--limit", "1", "--yes", "--prices", f"{builtin}=10,20"])
    assert f"{builtin}: ~${(2500 * 10 + 250 * 20) / 1e6:.4f}" in capsys.readouterr().out


def test_main_unpriced_model_is_flagged_and_still_runs_with_yes(monkeypatch, tmp_path, capsys):
    _install_fake_llm(monkeypatch, tmp_path)
    assert bm.main(["--models", "x/unknown", "--limit", "1", "--yes"]) == 0
    out = capsys.readouterr().out
    assert "no price known for: x/unknown" in out
    assert "excluding unpriced models" in out


def test_main_unpriced_model_still_asks_without_yes(monkeypatch, tmp_path, capsys):
    _install_fake_llm(monkeypatch, tmp_path)
    asked = []
    monkeypatch.setattr("builtins.input", lambda *_: asked.append(1) or "n")
    assert bm.main(["--models", "x/unknown", "--limit", "1"]) == 1
    assert asked and "no price known" in capsys.readouterr().out


def test_main_bad_prices_entry_exits_2(monkeypatch, capsys):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    assert bm.main(["--models", "m/x", "--yes", "--prices", "junk"]) == 2
    assert "bad --prices" in capsys.readouterr().err


def test_main_footer_marks_lower_bound_on_errors(monkeypatch, tmp_path, capsys):
    _install_fake_llm(monkeypatch, tmp_path, fail_first=True)
    assert bm.main(["--models", "a/one", "--limit", "2", "--yes"]) == 0
    assert "lower bound" in capsys.readouterr().out
    (path,) = (tmp_path / "results").glob("benchmark-*.json")
    assert json.loads(path.read_text())["results"][0]["cost_is_lower_bound"] is True


def test_main_routing_defaults_match_settings(monkeypatch, tmp_path):
    from lighthouse.config import Settings

    made = _install_fake_llm(monkeypatch, tmp_path)
    assert bm.main(["--models", "a/one", "--limit", "1", "--yes"]) == 0
    defaults = (
        Settings.model_fields["openrouter_reasoning"].default,
        Settings.model_fields["openrouter_provider_sort"].default,
    )
    assert made.routing == [defaults] == [("off", "price")]


def test_main_passes_reasoning_and_provider_sort(monkeypatch, tmp_path):
    made = _install_fake_llm(monkeypatch, tmp_path)
    args = ["--models", "a/one", "b/two", "--limit", "1", "--yes", "--reasoning", "Minimal", "--provider-sort", ""]
    assert bm.main(args) == 0
    assert made.routing == [("minimal", ""), ("minimal", "")]


@pytest.mark.parametrize("flags", [["--reasoning", "max"], ["--provider-sort", "cheapest"]])
def test_main_rejects_unknown_routing_values(monkeypatch, tmp_path, capsys, flags):
    made = _install_fake_llm(monkeypatch, tmp_path)
    with pytest.raises(SystemExit) as info:
        bm.main(["--models", "a/one", "--limit", "1", "--yes", *flags])
    assert info.value.code == 2 and made == []
    err = capsys.readouterr().err
    assert flags[0] in err and "must be one of" in err
