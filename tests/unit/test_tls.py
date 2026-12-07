"""TLS trust settings and the verifying http clients handed to SIE and the LLM SDKs (no network)."""

from __future__ import annotations

import importlib.util
import ssl

import certifi
import pytest
from pydantic import ValidationError

from paytrail import tls
from paytrail.settings import ROOT, Settings


def settings(**kw) -> Settings:
    return Settings(_env_file=None, **kw)


def test_tls_settings_parse():
    assert settings().tls_trust == "certifi" and settings().tls_ca_bundle is None
    assert settings(tls_trust=" System ").tls_trust == "system"
    assert settings(tls_trust="bundle", tls_ca_bundle="").tls_ca_bundle is None
    with pytest.raises(ValidationError, match="TLS_TRUST must be certifi, system or bundle"):
        settings(tls_trust="off")


def test_bundle_needs_a_pem_and_adds_it_to_certifi(tmp_path):
    with pytest.raises(RuntimeError, match="TLS_CA_BUNDLE"):
        tls.context_for("bundle", tmp_path / "missing.pem")
    ctx = tls.context_for("bundle", certifi.where())
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname


def test_certifi_keeps_the_sdk_default_and_system_injects_once(monkeypatch):
    assert tls.http_client(settings()) is None
    calls = []
    monkeypatch.setattr(tls, "_injected", False)
    monkeypatch.setattr("truststore.inject_into_ssl", lambda: calls.append(1))
    tls.setup(settings())
    tls.setup(settings(tls_trust="system"))
    tls.setup(settings(tls_trust="system"))
    assert calls == [1]


@pytest.fixture()
def fake_ctx(monkeypatch):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)  # stands in for the truststore / bundle context
    monkeypatch.setattr(tls, "ssl_context", lambda s: ctx)
    return ctx


def test_sie_gets_a_verifying_client_with_its_base_url(fake_ctx, monkeypatch):
    from paytrail.read import sie_client

    s = settings(sie_mode="live", sie_api_key="k", tls_trust="system", sie_timeout_s=42)
    monkeypatch.setattr(sie_client, "get_settings", lambda: s)
    backend = sie_client.LiveBackend()
    client = backend.client._client
    assert client.follow_redirects is False and client.timeout.read == 42
    assert str(client.base_url).rstrip("/") == "https://api.superlinked.com"
    assert client._transport._pool._ssl_context is fake_ctx


@pytest.mark.parametrize("provider", ["azure_openai", "foundry", "anthropic"])
def test_llm_clients_use_the_verifying_client(fake_ctx, provider):
    from paytrail.agents.llm import build_azure_openai_client, build_client

    s = settings(tls_trust="bundle", llm_provider=provider, anthropic_api_key="k", anthropic_foundry_api_key="k",
                 anthropic_foundry_resource="my-res", azure_openai_api_key="k", azure_openai_deployment="gpt",
                 azure_openai_base_url="https://my-res.openai.azure.com/openai/v1/")
    client, _ = (build_azure_openai_client if provider == "azure_openai" else build_client)(s)
    assert client._client._transport._pool._ssl_context is fake_ctx


def test_check_tls_diagnosis():
    spec = importlib.util.spec_from_file_location("check_tls", ROOT / "scripts" / "check_tls.py")
    check = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(check)
    failed = (False, "self-signed certificate in certificate chain")
    assert check.diagnose({"certifi": failed, "system": (True, "ca.goskope.com"), "bundle": None}, "certifi") == \
        "intercepted by ca.goskope.com: set TLS_TRUST=system"
    assert check.diagnose({"certifi": (True, "DigiCert"), "system": (True, "DigiCert"), "bundle": None},
                          "certifi").startswith("OK: certifi trusts DigiCert")
    assert "TLS_TRUST=bundle and TLS_CA_BUNDLE" in check.diagnose({"certifi": failed, "system": failed, "bundle": None},
                                                                  "system")
