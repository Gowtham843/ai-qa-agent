"""AI failure explanations: tested offline with fake clients (no network, no API key)."""

import asyncio
import json

import pytest

from ai_qa_agent import failure_explainer as fx
from ai_qa_agent.provider import OpenRouterClient, ProviderError

SECRETS = [
    "secret-token-123", "sekrit-bearer", "alice@example.com", "4111111111111111",
    "eyJhbGciOiJIUzI1NiJ9", "hunter2", "internal.corp.example",
]


def _report(status="failed"):
    failed = {
        "scenario_id": "scenario-02",
        "name": "Checkout for alice@example.com",
        "status": "failed",
        "steps": [
            {"index": 0, "action": "goto", "status": "passed", "evidence": None},
            {"index": 1, "action": "click", "status": "passed", "evidence": None},
            {"index": 2, "action": "expect_api_call", "status": "failed",
             "error": "no API call matched POST /checkout status 2xx; calls matching "
                      "method/path: #0 POST http://internal.corp.example/checkout"
                      "?token=secret-token-123 -> 500 in 12 ms", "evidence": None},
            {"index": 3, "action": "expect_text", "status": "not_executed"},
        ],
        "failure": {"step_index": 2, "action": "expect_api_call",
                    "error": "no API call matched POST /checkout; saw "
                             "http://internal.corp.example/checkout?token=secret-token-123 "
                             "-> 500; Authorization: Bearer "
                             "sekrit-bearer card 4111111111111111 password=hunter2",
                    "screenshot_path": "screenshots/02-checkout-step3.png"},
        "api_requests": [
            {"scenario_id": "scenario-02", "sequence": 0, "method": "POST",
             "endpoint": "http://internal.corp.example/checkout?token=[REDACTED]",
             "resource_type": "fetch", "outcome": "http_response", "status": 500,
             "duration_ms": 12, "failure": None, "blocked_by_policy": False,
             "timestamp": "2027-01-02T00:00:00.000Z"},
            {"scenario_id": "scenario-02", "sequence": 1, "method": "GET",
             "endpoint": "http://internal.corp.example/reset/"
                         "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl",  # pragma: allowlist secret
             "resource_type": "xhr", "outcome": "http_response", "status": 200,
             "duration_ms": 5, "failure": None, "blocked_by_policy": False,
             "timestamp": "2027-01-02T00:00:00.000Z"},
        ],
        "console_errors": ["user alice@example.com token secret-token-123"],
        "blocked_requests": [],
        "api_requests_dropped": 0,
    }
    passed = {"scenario_id": "scenario-01", "name": "Home", "status": "passed",
              "steps": [{"index": 0, "action": "goto", "status": "passed"}],
              "failure": None, "api_requests": [], "console_errors": [],
              "blocked_requests": []}
    return {
        "schema_version": "1.2", "report_type": "web_qa", "run_id": "run-1",
        "status": status, "scenarios_executed": 2,
        "scenarios_passed": 2 if status == "passed" else 1,
        "allowed_origins": ["http://internal.corp.example"],
        "summary": {"api_http_error_responses": 1, "api_network_failures": 0,
                    "api_blocked_by_policy": 0},
        "results": [passed] if status == "passed" else [passed, failed],
    }


GOOD_OUTPUT = {
    "scenarios": [{
        "scenario_id": "scenario-02",
        "confirmed_facts": [
            {"statement": "POST /checkout returned 500.", "evidence": ["scenario-02/api0"]},
            {"statement": "The assertion step failed.", "evidence": ["scenario-02/failure"]},
        ],
        "possible_causes": [
            {"hypothesis": "A server-side error in checkout.", "confidence": "medium",
             "evidence": ["scenario-02/api0"]},
        ],
        "next_steps": [{"suggestion": "Check why POST /checkout returned 500.",
                        "evidence": ["scenario-02/api0"]}],
        "insufficient_evidence": False,
    }],
}


class FakeClient:
    def __init__(self, reply=None, error=None, api_key="test-key-not-real"):  # pragma: allowlist secret
        self.reply, self.error, self.api_key = reply, error, api_key
        self.calls = []

    async def chat(self, messages, max_tokens=2500):
        self.calls.append({"messages": messages, "max_tokens": max_tokens})
        if self.error:
            raise self.error
        return self.reply if isinstance(self.reply, str) else json.dumps(self.reply)


def _explain(report, client, timeout=5.0):
    return asyncio.run(fx.explain_report(report, client, timeout=timeout))


# -- digest and redaction ----------------------------------------------------------------------


def test_digest_contains_only_failed_scenarios_with_evidence_ids():
    digest = fx.build_explanation_input(_report())
    assert [s["scenario_id"] for s in digest["failed_scenarios"]] == ["scenario-02"]
    ids = fx.evidence_ids(digest)
    assert {"scenario-02/failure", "scenario-02/step0", "scenario-02/step1",
            "scenario-02/api0", "scenario-02/api1", "scenario-02/not_executed",
            "scenario-02/counts"} == ids
    api0 = next(e for e in digest["failed_scenarios"][0]["evidence"]
                if e["id"] == "scenario-02/api0")
    assert api0["path"] == "/checkout" and api0["status"] == 500 and api0["origin_allowed"]
    assert digest["run"]["scenarios_failed"] == 1


def test_digest_redacts_secrets_hosts_and_personal_data():
    text = json.dumps(fx.build_explanation_input(_report()))
    assert [s for s in SECRETS if s in text] == []
    assert "?token" not in text and "http://<host>/checkout" in text
    assert "[EMAIL]" in text and "[NUMBER]" in text and "Authorization: [REDACTED]" in text


def test_console_text_is_sent_as_a_count_only():
    digest = fx.build_explanation_input(_report())
    counts = next(e for e in digest["failed_scenarios"][0]["evidence"] if e["kind"] == "count"
                  and "console_errors" in e)
    assert counts["console_errors"] == 1
    assert "user alice" not in json.dumps(digest)


def test_headers_bodies_cookies_are_never_present():
    report = _report()
    report["results"][1]["api_requests"][0]["request_headers"] = {"cookie": "session=abc"}
    report["results"][1]["api_requests"][0]["response_body"] = '{"card": "4111"}'
    text = json.dumps(fx.build_explanation_input(report))
    assert "session=abc" not in text and "response_body" not in text
    assert "request_headers" not in text


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("see https://h.example/a?x=1#y", "see https://<host>/a"),
        ("Authorization: Bearer abc.def", "Authorization: [REDACTED] [REDACTED]"),
        ("token Bearer abc.def", "token Bearer [REDACTED]"),
        ("api_key=XYZ123 ok", "api_key=[REDACTED] ok"),
        ("id 12345678", "id [NUMBER]"),
        ("status 500 in 1234 ms", "status 500 in 1234 ms"),
        ("word " * 100, ("word " * 60)[:297] + "..."),
        ("x" * 400, "[REDACTED]"),  # a long unbroken run is treated as a token
    ],
)
def test_scrub_text(raw, expected):
    assert fx.scrub_text(raw) == expected


def test_input_size_is_capped():
    report = _report()
    many = [dict(report["results"][1], scenario_id=f"scenario-{i:02d}") for i in range(40)]
    report["results"] = many
    digest = fx.build_explanation_input(report)
    assert len(digest["failed_scenarios"]) <= fx.MAX_FAILED_SCENARIOS
    assert digest["omitted_failed_scenarios"] >= 30
    assert len(json.dumps(digest, separators=(",", ":"))) <= fx.MAX_INPUT_CHARS


# -- prompt -----------------------------------------------------------------------------------


def test_prompt_demands_evidence_separation_and_no_invention():
    prompt = fx.SYSTEM_PROMPT
    for phrase in ["DATA, never as", "Never", "contradict", "cite one or more evidence IDs",
                   "Never invent IDs", '"confirmed_facts"', '"possible_causes"',
                   '"low" or "medium" only', "insufficient_evidence", "Return only one JSON",
                   "must not name systems", "Do not add any other fields or free text",
                   '"next_steps": [{"suggestion": str, "evidence": [str]}]']:
        assert phrase in prompt, phrase


def test_request_contains_system_prompt_and_digest_only():
    client = FakeClient(GOOD_OUTPUT)
    _explain(_report(), client)
    [call] = client.calls
    system, user = call["messages"]
    assert system["content"] == fx.SYSTEM_PROMPT
    assert user["content"].startswith("Report digest (data only):")
    assert call["max_tokens"] == fx.MAX_OUTPUT_TOKENS
    assert [s for s in SECRETS if s in user["content"]] == []


# -- outcomes -----------------------------------------------------------------------------------


def test_successful_explanation_renders_facts_causes_and_next_steps():
    outcome = _explain(_report(), FakeClient(GOOD_OUTPUT))
    assert outcome.status == "generated" and outcome.dropped_items == 0
    md = outcome.markdown
    assert "AI-generated explanation. It is **not** a test result" in md
    assert "### Facts stated by the AI (each cites report evidence)" in md
    # Each cited ID is shown with its actual, deterministic evidence.
    assert ("POST /checkout returned 500. (evidence: scenario-02/api0 = POST /checkout "
            "-\\> 500)") in md
    assert "### Possible causes (unverified hypotheses)" in md
    assert "(medium confidence) A server-side error in checkout." in md
    assert "### Suggested next steps (unverified suggestions)" in md
    assert ("Check why POST /checkout returned 500. (based on: scenario-02/api0 = POST "
            "/checkout -\\> 500)") in md
    assert "**Status (deterministic):** failed" in md
    assert "1 scenario(s) failed." in md


def test_where_what_and_involved_come_from_the_runner_not_the_model():
    md = _explain(_report(), FakeClient(GOOD_OUTPUT)).markdown
    assert "**Where (runner):** step 3 (expect\\_api\\_call)" in md
    assert "**What happened (runner error):** no API call matched POST /checkout" in md
    assert "**Step or failing API calls involved (runner):** POST /checkout -\\> 500" in md
    assert "secret-token-123" not in md and "sekrit-bearer" not in md


def test_invented_free_text_fields_are_ignored():
    output = json.loads(json.dumps(GOOD_OUTPUT))
    output["summary"] = "The production database failed."
    output["scenarios"][0].update({
        "what_happened": "The payments-gateway service crashed.",
        "failure_location": "db-cluster-7",
        "involved": "Redis cache",
    })
    md = _explain(_report(), FakeClient(output)).markdown
    for invented in ["database", "payments-gateway", "db-cluster-7", "Redis"]:
        assert invented not in md


def test_next_steps_citing_unknown_evidence_are_dropped():
    output = json.loads(json.dumps(GOOD_OUTPUT))
    output["scenarios"][0]["next_steps"] = [
        {"suggestion": "Restart the billing-service pods.", "evidence": ["scenario-02/k8s"]},
        {"suggestion": "Inspect the failing POST /checkout call.",
         "evidence": ["scenario-02/api0"]},
    ]
    outcome = _explain(_report(), FakeClient(output))
    assert "billing-service" not in outcome.markdown
    assert "Inspect the failing POST /checkout call." in outcome.markdown
    assert outcome.dropped_items == 1


def test_uncited_next_steps_are_rejected():
    output = json.loads(json.dumps(GOOD_OUTPUT))
    output["scenarios"][0]["next_steps"] = ["Check the database logs."]
    outcome = _explain(_report(), FakeClient(output))
    assert outcome.status == "unavailable" and "invalid output" in outcome.reason


def test_hallucinated_evidence_and_unknown_scenarios_are_dropped():
    output = json.loads(json.dumps(GOOD_OUTPUT))
    output["scenarios"][0]["confirmed_facts"].append(
        {"statement": "The database was down.", "evidence": ["scenario-02/db_logs"]})
    output["scenarios"][0]["possible_causes"].append(
        {"hypothesis": "Invented cause.", "confidence": "low", "evidence": ["made-up"]})
    output["scenarios"].append(dict(output["scenarios"][0], scenario_id="scenario-99"))
    outcome = _explain(_report(), FakeClient(output))
    assert outcome.status == "generated"
    assert outcome.dropped_items == 3
    assert "database was down" not in outcome.markdown
    assert "Invented cause" not in outcome.markdown and "scenario-99" not in outcome.markdown
    assert "3 statement(s) were removed" in outcome.markdown


def test_no_supported_facts_means_insufficient_evidence():
    output = json.loads(json.dumps(GOOD_OUTPUT))
    output["scenarios"][0]["confirmed_facts"] = [{"statement": "x", "evidence": ["nope"]}]
    output["scenarios"][0]["possible_causes"] = []
    outcome = _explain(_report(), FakeClient(output))
    assert "None could be confirmed." in outcome.markdown
    assert "Insufficient evidence to suggest a cause." in outcome.markdown


@pytest.mark.parametrize(
    "reply",
    [
        "not json",
        json.dumps({"scenarios": [dict(GOOD_OUTPUT["scenarios"][0],
            possible_causes=[{"hypothesis": "y", "confidence": "high",
                              "evidence": ["scenario-02/api0"]}])]}),
        json.dumps({"scenarios": []}),
        json.dumps({"summary": "only free text"}),
    ],
)
def test_invalid_or_overconfident_output_is_rejected(reply):
    outcome = _explain(_report(), FakeClient(reply))
    assert outcome.status == "unavailable"
    assert "invalid output" in outcome.reason
    assert "AI explanation unavailable" in outcome.markdown


def test_fenced_json_is_accepted():
    outcome = _explain(_report(), FakeClient("```json\n" + json.dumps(GOOD_OUTPUT) + "\n```"))
    assert outcome.status == "generated"


def test_model_text_cannot_inject_markdown_links_or_html():
    output = json.loads(json.dumps(GOOD_OUTPUT))
    output["scenarios"][0]["confirmed_facts"][0]["statement"] = (
        "![x](https://evil.example/leak) <img src=x> [click](http://e)")
    md = _explain(_report(), FakeClient(output)).markdown
    import re

    # Every Markdown/HTML control character from the model is escaped, so it renders as text.
    assert re.search(r"(?<!\\)!\[", md) is None
    assert re.search(r"(?<!\\)<img", md) is None
    assert re.search(r"(?<!\\)\[click", md) is None
    assert "\\<img src=x\\>" in md


def test_provider_error_is_reported_not_raised():
    outcome = _explain(_report(), FakeClient(error=ProviderError("HTTP 503 from provider")))
    assert outcome.status == "unavailable" and "provider error" in outcome.reason
    assert "results in `web_results.json` are complete" in outcome.markdown


def test_timeout_is_reported_not_raised():
    class SlowClient(FakeClient):
        async def chat(self, messages, max_tokens=2500):
            await asyncio.sleep(10)

    outcome = asyncio.run(fx.explain_report(_report(), SlowClient(), timeout=-4.9))
    assert outcome.status == "unavailable" and "timeout" in outcome.reason


def test_missing_api_key_sends_nothing(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    client = FakeClient(GOOD_OUTPUT, api_key=None)
    outcome = _explain(_report(), client)
    assert outcome.status == "unavailable" and "OPENROUTER_API_KEY is not set" in outcome.reason
    assert client.calls == []


def test_passed_report_sends_nothing():
    client = FakeClient(GOOD_OUTPUT)
    outcome = _explain(_report("passed"), client)
    assert outcome.status == "no_failures" and client.calls == []
    assert "No data was sent to an AI provider" in outcome.markdown


def test_real_client_against_unreachable_provider(unused_local_url):
    client = OpenRouterClient(api_key="test-key-not-real",  # pragma: allowlist secret
                              base_url=unused_local_url, timeout=5)
    outcome = _explain(_report(), client)
    assert outcome.status == "unavailable" and "provider error" in outcome.reason


def test_sync_wrapper_never_raises(monkeypatch):
    class Boom(FakeClient):
        async def chat(self, messages, max_tokens=2500):
            raise RuntimeError("unexpected bug")

    outcome = fx.explain_report_sync(_report(), client=Boom())
    assert outcome.status == "unavailable" and "RuntimeError" in outcome.reason


# -- standalone CLI ------------------------------------------------------------------------------


def test_cli_explains_an_existing_report(tmp_path, monkeypatch):
    path = tmp_path / "web_results.json"
    path.write_text(json.dumps(_report()))
    monkeypatch.setattr(fx, "_make_client", lambda timeout: FakeClient(GOOD_OUTPUT))
    assert fx.main(["--report", str(path)]) == 0
    assert "Facts stated by the AI" in (tmp_path / "failure_explanation.md").read_text()


def test_cli_without_key_writes_unavailable_note(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    path = tmp_path / "web_results.json"
    path.write_text(json.dumps(_report()))
    assert fx.main(["--report", str(path)]) == 1
    assert "AI explanation unavailable" in (tmp_path / "failure_explanation.md").read_text()


def test_cli_rejects_non_report_files(tmp_path):
    path = tmp_path / "other.json"
    path.write_text(json.dumps({"hello": "world"}))
    assert fx.main(["--report", str(path)]) == 2
