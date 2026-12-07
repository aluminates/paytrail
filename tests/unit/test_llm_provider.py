"""Claude provider selection (Anthropic API vs Azure AI Foundry) with fake SDK clients: no network."""

from __future__ import annotations

import sys
import types

import anthropic
import pytest

from podpay.settings import Settings


class FakeClient:
    def __init__(self, **kwargs):
        self.kwargs = kwargs


@pytest.fixture()
def fakes(monkeypatch):
    monkeypatch.setattr(anthropic, "Anthropic", type("FakeAnthropic", (FakeClient,), {}))
    monkeypatch.setattr(anthropic, "AnthropicFoundry", type("FakeFoundry", (FakeClient,), {}))


def settings(**kw) -> Settings:
    return Settings(_env_file=None, **kw)


def test_anthropic_is_the_default(fakes):
    from podpay.agents.llm import build_client

    client, desc = build_client(settings(anthropic_api_key="sk-ant-x"))
    assert type(client).__name__ == "FakeAnthropic" and client.kwargs == {"api_key": "sk-ant-x"} and desc == "anthropic"


def test_foundry_with_resource_and_key(fakes):
    from podpay.agents.llm import build_client

    client, desc = build_client(settings(llm_provider="foundry", anthropic_foundry_resource="my-res",
                                         anthropic_foundry_api_key="k"))
    assert type(client).__name__ == "FakeFoundry" and client.kwargs == {"resource": "my-res", "api_key": "k"}
    assert "my-res" in desc and "api key" in desc


def test_foundry_base_url_wins_over_resource(fakes):
    from podpay.agents.llm import build_client

    url = "https://my-res.services.ai.azure.com/anthropic"
    client, _ = build_client(settings(llm_provider="foundry", anthropic_foundry_resource="other",
                                      anthropic_foundry_base_url=url, anthropic_foundry_api_key="k"))
    assert client.kwargs == {"base_url": url, "api_key": "k"}


def test_foundry_without_key_uses_entra_id(fakes, monkeypatch):
    from podpay.agents.llm import FOUNDRY_SCOPE, build_client

    calls = {}
    identity = types.ModuleType("azure.identity")
    identity.DefaultAzureCredential = lambda: "cred"
    identity.get_bearer_token_provider = lambda cred, scope: calls.update(cred=cred, scope=scope) or "provider"
    monkeypatch.setitem(sys.modules, "azure", types.ModuleType("azure"))
    monkeypatch.setitem(sys.modules, "azure.identity", identity)
    client, desc = build_client(settings(llm_provider="foundry", anthropic_foundry_resource="my-res"))
    assert client.kwargs == {"resource": "my-res", "azure_ad_token_provider": "provider"}
    assert calls == {"cred": "cred", "scope": FOUNDRY_SCOPE} and "Entra ID" in desc


def test_foundry_needs_a_resource(fakes):
    from podpay.agents.llm import build_client

    with pytest.raises(RuntimeError, match="ANTHROPIC_FOUNDRY_RESOURCE"):
        build_client(settings(llm_provider="foundry", anthropic_foundry_api_key="k"))


def test_deployment_overrides_model_id():
    from podpay.agents.llm import model_name
    from podpay.knowledge import get_knowledge

    assert model_name(settings()) == get_knowledge().agents["model"]
    assert model_name(settings(claude_deployment="my-claude")) == "my-claude"


def test_request_ids_are_read_from_error_headers():
    from podpay.agents.llm import request_ids

    error = types.SimpleNamespace(response=types.SimpleNamespace(headers={"apim-request-id": "abc", "x": "y"}))
    assert request_ids(error) == "apim-request-id=abc"
    assert request_ids(ValueError()) == "no request id"
