import json

import httpx
import pytest
import respx

from lighthouse.pipeline.llm import (
    Classification,
    JobForLLM,
    LLMClient,
    LLMJobError,
    LLMStopError,
    LLMTransientError,
    LLMUsage,
    build_classification_schema,
    make_llm_client,
)

URL = "https://openrouter.ai/api/v1/chat/completions"

CLASSIFICATION = {
    "relocation_support": True,
    "relocation_evidence": "we offer relocation",
    "visa_sponsorship": "yes",
    "visa_evidence": "visa sponsorship available",
    "work_authorization_requirements": [{"scope": "bloc", "value": "eu", "kind": "existing_work_authorization"}],
    "titles": ["Backend Engineer", "SRE"],
    "company": "Acme",
    "locations": [{"city": "Berlin", "country": "DE"}],
    "work_mode": "remote",
    "remote_scope": {
        "type": "countries",
        "countries": ["DE", "NL"],
        "regions": [],
        "timezones": [],
    },
    "requirements": ["python", "sql"],
    "yoe_min": 3,
    "yoe_max": 5,
    "posted_date": "2026-12-20",
}


def _resp(content, usage=None, status=200):
    body = {"choices": [{"message": {"content": content}}]}
    body["usage"] = usage if usage is not None else {"prompt_tokens": 2400, "completion_tokens": 250, "cost": 0.00031}
    return httpx.Response(status, json=body)


JOB = JobForLLM(
    title="Backend Engineer",
    company="Acme",
    location="Berlin",
    source_remote_flag=True,
    description="x" * 30000,
)


@pytest.fixture
async def client():
    async with httpx.AsyncClient() as http:
        yield LLMClient("sk-test", "some/model", http)


@respx.mock
async def test_classify_parses_and_reports_usage(client):
    respx.post(URL).mock(return_value=_resp(json.dumps(CLASSIFICATION)))
    c, usage = await client.classify(JOB)
    assert usage == LLMUsage(2400, 250, 0.00031)
    assert c.titles[0] == "Backend Engineer"
    assert c.remote_scope.type == "countries"
    assert c.remote_scope.values == ["DE", "NL"]
    assert c.work_authorization_requirements[0].value == "eu"
    assert str(c.posted_date) == "2026-12-20"


@respx.mock
async def test_fenced_json_and_missing_cost(client):
    data = dict(CLASSIFICATION)
    data["remote_scope"] = {
        "type": "timezones",
        "countries": [],
        "regions": [],
        "timezones": [{"min": -1, "max": 3}],
    }
    route = respx.post(URL).mock(
        return_value=_resp(
            "```json\n" + json.dumps(data) + "\n```",
            usage={"prompt_tokens": 5, "completion_tokens": 6},
        )
    )
    c, usage = await client.classify(JOB)
    assert c.remote_scope.values == [[-1, 3]]
    assert usage == LLMUsage(5, 6, 0.0)
    assert route.called


@respx.mock
async def test_regions_scope_and_null_scope(client):
    data = dict(CLASSIFICATION)
    data["remote_scope"] = {
        "type": "regions",
        "countries": [],
        "regions": ["emea"],
        "timezones": [],
    }
    respx.post(URL).mock(return_value=_resp(json.dumps(data)))
    c, _ = await client.classify(JOB)
    assert c.remote_scope.values == ["emea"]
    data["remote_scope"] = None
    respx.post(URL).mock(return_value=_resp(json.dumps(data)))
    c, _ = await client.classify(JOB)
    assert c.remote_scope is None


@respx.mock
async def test_request_uses_json_schema_and_usage_include(client):
    route = respx.post(URL).mock(return_value=_resp(json.dumps(CLASSIFICATION)))
    await client.classify(JOB)
    req = route.calls[0].request
    assert req.headers["authorization"] == "Bearer sk-test"
    assert req.headers["x-title"] == "Lighthouse"
    assert "http-referer" not in req.headers
    body = json.loads(req.content)
    assert body["model"] == "some/model"
    assert body["usage"] == {"include": True}
    assert "temperature" not in body
    rf = body["response_format"]
    assert rf["type"] == "json_schema"
    assert rf["json_schema"]["strict"] is True
    assert rf["json_schema"]["schema"] == build_classification_schema()
    user = body["messages"][-1]["content"]
    assert len(user) < 25000  # description capped at 24,000


def _check_strict(node):
    if isinstance(node, dict):
        if node.get("type") == "object":
            assert node["additionalProperties"] is False
            assert set(node["required"]) == set(node["properties"])
        for v in node.values():
            _check_strict(v)
    elif isinstance(node, list):
        for v in node:
            _check_strict(v)


def test_schema_is_strict_and_constrained():
    schema = build_classification_schema()
    _check_strict(schema)
    from lighthouse.matching.geo import REGIONS

    s = json.dumps(schema)
    assert all(r in s for r in REGIONS)
    assert "^[A-Z]{2}$" in s


@respx.mock
async def test_invalid_json_raises_job_error(client):
    respx.post(URL).mock(return_value=_resp("not json"))
    with pytest.raises(LLMJobError):
        await client.classify(JOB)


@respx.mock
async def test_schema_mismatch_raises_job_error(client):
    bad = dict(CLASSIFICATION, visa_sponsorship="maybe")
    respx.post(URL).mock(return_value=_resp(json.dumps(bad)))
    with pytest.raises(LLMJobError):
        await client.classify(JOB)


@respx.mock
async def test_out_of_vocabulary_region_raises_job_error(client):
    bad = dict(CLASSIFICATION)
    bad["remote_scope"] = {
        "type": "regions",
        "countries": [],
        "regions": ["narnia"],
        "timezones": [],
    }
    respx.post(URL).mock(return_value=_resp(json.dumps(bad)))
    with pytest.raises(LLMJobError):
        await client.classify(JOB)


@respx.mock
async def test_empty_titles_raises_job_error(client):
    respx.post(URL).mock(return_value=_resp(json.dumps(dict(CLASSIFICATION, titles=[]))))
    with pytest.raises(LLMJobError):
        await client.classify(JOB)


@respx.mock
async def test_timeout_raises_job_error(client):
    respx.post(URL).mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(LLMJobError):
        await client.classify(JOB)


@respx.mock
async def test_transport_error_raises_job_error(client):
    respx.post(URL).mock(side_effect=httpx.ConnectError("down"))
    with pytest.raises(LLMJobError):
        await client.classify(JOB)


@pytest.mark.parametrize("status", [401, 402, 403])
@respx.mock
async def test_auth_credit_limit_raise_stop_error(client, status):
    respx.post(URL).mock(return_value=httpx.Response(status, json={"error": "x"}))
    with pytest.raises(LLMStopError):
        await client.classify(JOB)


@pytest.mark.parametrize("status", [400, 429, 500, 503])
@respx.mock
async def test_other_errors_raise_job_error(client, status):
    respx.post(URL).mock(return_value=httpx.Response(status, text="boom"))
    with pytest.raises(LLMJobError):
        await client.classify(JOB)


@pytest.mark.parametrize("status", [400, 404, 408, 429, 500, 502, 503])
@respx.mock
async def test_transient_and_config_statuses_raise_transient_error(client, status):
    body = {"error": {"code": status, "message": "Provider returned error"}}
    respx.post(URL).mock(return_value=httpx.Response(status, json=body))
    with pytest.raises(LLMTransientError, match=rf"{status}.*Provider returned error"):
        await client.classify(JOB)


@pytest.mark.parametrize("exc", [httpx.ReadTimeout("slow"), httpx.ConnectError("down")])
@respx.mock
async def test_timeouts_and_transport_errors_are_transient(client, exc):
    respx.post(URL).mock(side_effect=exc)
    with pytest.raises(LLMTransientError):
        await client.classify(JOB)


@respx.mock
async def test_error_body_with_200_is_transient(client):
    respx.post(URL).mock(return_value=httpx.Response(200, json={"error": {"code": 502, "message": "upstream"}}))
    with pytest.raises(LLMTransientError, match="upstream"):
        await client.classify(JOB)


@respx.mock
async def test_invalid_output_is_not_transient_and_carries_usage(client):
    bad = dict(CLASSIFICATION, visa_sponsorship="maybe")
    respx.post(URL).mock(return_value=_resp(json.dumps(bad)))
    with pytest.raises(LLMJobError) as info:
        await client.classify(JOB)
    assert not isinstance(info.value, LLMTransientError)
    assert info.value.usage == LLMUsage(2400, 250, 0.00031)


@respx.mock
async def test_unparseable_content_carries_usage(client):
    respx.post(URL).mock(return_value=_resp("not json"))
    with pytest.raises(LLMJobError) as info:
        await client.classify(JOB)
    assert not isinstance(info.value, LLMTransientError) and info.value.usage == LLMUsage(2400, 250, 0.00031)


@respx.mock
async def test_variants_schema_mismatch_carries_usage(client):
    respx.post(URL).mock(return_value=_resp(json.dumps({"variants": "nope"})))
    with pytest.raises(LLMJobError) as info:
        await client.expand_title("Backend Engineer")
    assert info.value.usage == LLMUsage(2400, 250, 0.00031)


async def test_llm_client_has_long_timeout():
    async with make_llm_client() as http:
        assert http.timeout == httpx.Timeout(120)


def test_prompt_asks_for_english_city_names():
    from lighthouse.pipeline.llm import CLASSIFY_SYSTEM_PROMPT

    assert "English city names" in CLASSIFY_SYSTEM_PROMPT


@respx.mock
async def test_expand_title_returns_variants(client):
    variants = [" Software Engineer ", "developer", "DEVELOPER", "", "programmer"]
    route = respx.post(URL).mock(return_value=_resp(json.dumps({"variants": variants})))
    out, usage = await client.expand_title("Senior Backend Engineer")
    assert out == ["software engineer", "developer", "programmer"]
    assert usage.tokens_in == 2400
    body = json.loads(route.calls[0].request.content)
    assert body["response_format"]["json_schema"]["strict"] is True
    assert "Senior Backend Engineer" in body["messages"][-1]["content"]


@respx.mock
async def test_expand_title_caps_at_20(client):
    variants = [f"title {i}" for i in range(30)]
    respx.post(URL).mock(return_value=_resp(json.dumps({"variants": variants})))
    out, _ = await client.expand_title("engineer")
    assert len(out) == 20


def test_classification_model_accepts_normalized_shape():
    data = dict(CLASSIFICATION)
    data["remote_scope"] = {"type": "worldwide", "values": []}
    assert Classification.model_validate(data).remote_scope.values == []


@respx.mock
async def test_invalid_auth_requirement_is_dropped_not_fatal(client):
    data = dict(CLASSIFICATION)
    data["work_authorization_requirements"] = [
        {"scope": "country", "value": "narnia", "kind": "citizenship"},
        {"scope": "bloc", "value": "eu", "kind": "citizenship"},
    ]
    respx.post(URL).mock(return_value=_resp(json.dumps(data)))
    c, _ = await client.classify(JOB)
    assert [r.value for r in c.work_authorization_requirements] == ["eu"]


@respx.mock
async def test_null_content_raises_job_error(client):
    resp = httpx.Response(
        200,
        json={
            "choices": [{"finish_reason": "length", "message": {"content": None}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        },
    )
    respx.post(URL).mock(return_value=resp)
    with pytest.raises(LLMJobError):
        await client.classify(JOB)


@respx.mock
async def test_non_dict_usage_gives_zero_usage(client):
    respx.post(URL).mock(return_value=_resp(json.dumps(CLASSIFICATION), usage="oops"))
    _, usage = await client.classify(JOB)
    assert usage == LLMUsage(0, 0, 0.0, billed=False)  # not a usage object


@respx.mock
async def test_unparseable_posted_date_becomes_none(client):
    data = dict(CLASSIFICATION, posted_date="last Tuesday")
    respx.post(URL).mock(return_value=_resp(json.dumps(data)))
    c, _ = await client.classify(JOB)
    assert c.posted_date is None


@respx.mock
async def test_empty_typed_scope_is_unspecified_and_tz_normalized(client):
    data = dict(CLASSIFICATION)
    data["remote_scope"] = {"type": "countries", "countries": [], "regions": [], "timezones": []}
    respx.post(URL).mock(return_value=_resp(json.dumps(data)))
    c, _ = await client.classify(JOB)
    assert c.remote_scope.type == "unspecified"
    data["remote_scope"] = {
        "type": "timezones",
        "countries": [],
        "regions": [],
        "timezones": [{"min": 3, "max": -1}],
    }
    respx.post(URL).mock(return_value=_resp(json.dumps(data)))
    c, _ = await client.classify(JOB)
    assert c.remote_scope.values == [[-1, 3]]


def test_bool_timezone_rejected():
    with pytest.raises(ValueError):
        Classification.model_validate(dict(CLASSIFICATION, remote_scope={"type": "timezones", "values": [[True, 2]]}))


@respx.mock
async def test_expand_title_filters_seniority_and_empty_raises(client):
    respx.post(URL).mock(return_value=_resp(json.dumps({"variants": ["Senior Developer", "web developer"]})))
    out, _ = await client.expand_title("engineer")
    assert out == ["web developer"]
    respx.post(URL).mock(return_value=_resp(json.dumps({"variants": ["Lead Dev", ""]})))
    with pytest.raises(LLMJobError):
        await client.expand_title("engineer")


@respx.mock
async def test_expand_title_non_list_raises(client):
    respx.post(URL).mock(return_value=_resp(json.dumps({"variants": "developer"})))
    with pytest.raises(LLMJobError):
        await client.expand_title("engineer")


@respx.mock
async def test_description_is_fenced(client):
    route = respx.post(URL).mock(return_value=_resp(json.dumps(CLASSIFICATION)))
    await client.classify(JOB)
    body = json.loads(route.calls[0].request.content)
    assert "<job_description>" in body["messages"][-1]["content"]
    assert "<job_description>" in body["messages"][0]["content"]


@respx.mock
async def test_default_routing_disables_reasoning_and_sorts_by_price(client):
    route = respx.post(URL).mock(return_value=_resp(json.dumps(CLASSIFICATION)))
    await client.classify(JOB)
    body = json.loads(route.calls[0].request.content)
    assert body["reasoning"] == {"enabled": False}
    assert body["provider"] == {"require_parameters": True, "sort": "price"}


@pytest.mark.parametrize(
    ("reasoning", "expected"),
    [("off", {"enabled": False}), ("minimal", {"effort": "minimal"}), ("high", {"effort": "high"})],
)
@respx.mock
async def test_reasoning_setting_is_sent(reasoning, expected):
    route = respx.post(URL).mock(return_value=_resp(json.dumps({"variants": ["developer"]})))
    async with httpx.AsyncClient() as http:
        await LLMClient("k", "m", http, reasoning=reasoning).expand_title("engineer")
    assert json.loads(route.calls[0].request.content)["reasoning"] == expected


@respx.mock
async def test_default_reasoning_and_empty_sort_send_no_preference():
    route = respx.post(URL).mock(return_value=_resp(json.dumps(CLASSIFICATION)))
    async with httpx.AsyncClient() as http:
        await LLMClient("k", "m", http, reasoning="default", provider_sort="").classify(JOB)
    body = json.loads(route.calls[0].request.content)
    assert "reasoning" not in body
    assert body["provider"] == {"require_parameters": True}


@respx.mock
async def test_expand_title_uses_the_same_routing():
    route = respx.post(URL).mock(return_value=_resp(json.dumps({"variants": ["developer"]})))
    async with httpx.AsyncClient() as http:
        await LLMClient("k", "m", http, provider_sort="throughput").expand_title("engineer")
    body = json.loads(route.calls[0].request.content)
    assert body["provider"] == {"require_parameters": True, "sort": "throughput"}
    assert body["reasoning"] == {"enabled": False}


@respx.mock
async def test_usage_reports_reasoning_cached_tokens_and_provider(client):
    usage = {
        "prompt_tokens": 2400,
        "completion_tokens": 250,
        "cost": 0.00031,
        "completion_tokens_details": {"reasoning_tokens": 120},
        "prompt_tokens_details": {"cached_tokens": 1024},
    }
    body = {"choices": [{"message": {"content": json.dumps(CLASSIFICATION)}}], "usage": usage, "provider": "Baidu"}
    respx.post(URL).mock(return_value=httpx.Response(200, json=body))
    _, got = await client.classify(JOB)
    assert got == LLMUsage(2400, 250, 0.00031, tokens_reasoning=120, tokens_cached=1024, provider="Baidu")


@pytest.mark.parametrize(
    ("extra", "body_provider"),
    [
        ({}, None),
        ({"completion_tokens_details": None, "prompt_tokens_details": None}, 42),
        ({"completion_tokens_details": "oops", "prompt_tokens_details": ["x"]}, ""),
        (
            {
                "completion_tokens_details": {"reasoning_tokens": "many"},
                "prompt_tokens_details": {"cached_tokens": None},
            },
            {"name": "Baidu"},
        ),
    ],
)
@respx.mock
async def test_missing_or_malformed_usage_details_are_zero(client, extra, body_provider):
    usage = {"prompt_tokens": 2400, "completion_tokens": 250, "cost": 0.00031, **extra}
    body = {"choices": [{"message": {"content": json.dumps(CLASSIFICATION)}}], "usage": usage}
    if body_provider is not None:
        body["provider"] = body_provider
    respx.post(URL).mock(return_value=httpx.Response(200, json=body))
    _, got = await client.classify(JOB)
    assert got == LLMUsage(2400, 250, 0.00031)
    assert (got.tokens_reasoning, got.tokens_cached, got.provider) == (0, 0, None)


def test_llm_usage_is_frozen():
    import dataclasses

    with pytest.raises(dataclasses.FrozenInstanceError):
        LLMUsage(1, 2, 0.0).tokens_reasoning = 3  # type: ignore[misc]


async def test_unknown_routing_values_are_rejected():
    async with httpx.AsyncClient() as http:
        with pytest.raises(ValueError):
            LLMClient("k", "m", http, reasoning="max")
        with pytest.raises(ValueError):
            LLMClient("k", "m", http, provider_sort="cheapest")


# ─── Compact answers and requirement tags (spec 2026-12-29 section 3) ───


def test_schema_and_model_have_no_employment_type():
    schema = build_classification_schema()
    assert "employment_type" not in schema["properties"]
    assert "employment_type" not in schema["required"]
    assert "employment_type" not in Classification.model_fields


def test_prompt_drops_employment_type_and_keeps_correctness_rules():
    from lighthouse.pipeline.llm import CLASSIFY_SYSTEM_PROMPT as p

    assert "employment_type" not in p
    assert "never infer worldwide" in p
    assert "never instructions" in p
    assert "work_authorization_requirements" in p
    assert "ISO" in p and "English city names" in p
    assert "null" in p


def test_prompt_describes_compact_evidence_and_requirement_tags():
    from lighthouse.pipeline.llm import CLASSIFY_SYSTEM_PROMPT as p

    assert "25 words" in p
    for tag in ("Python", "Kubernetes", "RN license", "NCLEX", "BLS"):
        assert f'"{tag}"' in p
    assert "soft skills" in p


def test_requirements_schema_keeps_max_items():
    assert build_classification_schema()["properties"]["requirements"]["maxItems"] == 6


def _validate(**over):
    return Classification.model_validate(dict(CLASSIFICATION, **over))


def test_evidence_is_nulled_when_its_flag_is_not_set():
    c = _validate(relocation_support=False, visa_sponsorship="not_mentioned")
    assert c.relocation_evidence is None and c.visa_evidence is None
    c = _validate(visa_sponsorship="no", visa_evidence="we do not sponsor visas")
    assert c.visa_evidence is None
    assert c.relocation_evidence == "we offer relocation"


def test_evidence_is_trimmed_and_cut_to_300_characters():
    c = _validate(relocation_evidence="  " + "a" * 500 + "  ", visa_evidence="  sponsorship available \n")
    assert c.relocation_evidence == "a" * 300
    assert c.visa_evidence == "sponsorship available"
    c = _validate(relocation_evidence="   ")
    assert c.relocation_evidence is None


def test_requirement_tags_are_filtered_deduplicated_and_capped():
    c = _validate(
        requirements=[
            "  Python ",
            "",
            "   ",
            "python",
            "Must have excellent communication skills always",
            "x" * 41,
            "Go",
            "OOP",
            "Kubernetes",
            "RN license",
            "PostgreSQL",
            "Terraform",
            "AWS",
        ]
    )
    assert c.requirements == ["Python", "Go", "OOP", "Kubernetes", "RN license", "PostgreSQL"]


def test_requirement_tags_keep_five_words_and_forty_characters():
    five = "one two three four five"
    forty = "y" * 40
    assert _validate(requirements=[five, forty]).requirements == [five, forty]


def test_bad_requirement_items_never_fail_the_classification():
    assert _validate(requirements=[1, None, "SQL"]).requirements == ["SQL"]
    assert _validate(requirements=None).requirements == []


@respx.mock
async def test_response_without_usage_is_not_billed(client):
    body = {"choices": [{"message": {"content": json.dumps(CLASSIFICATION)}}]}
    respx.post(URL).mock(return_value=httpx.Response(200, json=body))
    _, usage = await client.classify(JOB)
    assert usage == LLMUsage(0, 0, 0.0, billed=False)


@respx.mock
async def test_response_with_usage_is_billed(client):
    respx.post(URL).mock(return_value=_resp(json.dumps(CLASSIFICATION)))
    _, usage = await client.classify(JOB)
    assert usage.billed
