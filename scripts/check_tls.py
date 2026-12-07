"""Why does HTTPS to SIE or the LLM fail? For each host: the certificate issuer Python sees, and whether
verification passes with certifi, the OS trust store (system) and certifi + TLS_CA_BUNDLE (bundle).
Every probe verifies the certificate; nothing is ever sent over an unverified connection.

  python scripts/check_tls.py                 # api.superlinked.com (or SIE_BASE_URL) and the LLM endpoint from .env
  python scripts/check_tls.py some.host.com   # any host
"""

from __future__ import annotations

import socket
import ssl
import sys
from pathlib import Path
from urllib.parse import urlparse

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from paytrail.settings import Settings  # noqa: E402  (not get_settings: that would inject the OS store into every mode)
from paytrail.tls import MODES, context_for  # noqa: E402


def hosts(s: Settings) -> list[str]:
    sie = s.sie_base_url or yaml.safe_load((ROOT / "knowledge" / "sie_models.yaml").read_text()).get("serverless_base_url")
    out = [urlparse(sie or "https://api.superlinked.com").hostname]
    if s.llm_provider == "azure_openai" and s.azure_openai_base_url:
        out.append(urlparse(s.azure_openai_base_url).hostname)
    elif s.llm_provider == "foundry" and (s.anthropic_foundry_base_url or s.anthropic_foundry_resource):
        out.append(urlparse(s.anthropic_foundry_base_url).hostname if s.anthropic_foundry_base_url
                   else f"{s.anthropic_foundry_resource}.services.ai.azure.com")
    elif s.llm_provider == "anthropic":
        out.append("api.anthropic.com")
    return [h for h in dict.fromkeys(out) if h]


def issuer_name(cert: dict) -> str:
    fields = {k: v for rdn in cert.get("issuer", ()) for k, v in rdn}
    return ", ".join(x for x in (fields.get("commonName"), fields.get("organizationName")) if x) or "unknown issuer"


def probe(host: str, ctx: ssl.SSLContext, timeout: float = 10.0) -> tuple[bool, str]:
    """(passed, issuer or the reason it failed). A verifying handshake only: no request is sent."""
    try:
        with socket.create_connection((host, 443), timeout=timeout) as raw, ctx.wrap_socket(raw, server_hostname=host) as tls:
            return True, issuer_name(tls.getpeercert())
    except ssl.SSLCertVerificationError as error:
        return False, error.verify_message or str(error)
    except (OSError, ssl.SSLError) as error:
        return False, f"cannot connect: {error}"


def diagnose(results: dict[str, tuple[bool, str] | None], configured: str) -> str:
    ok = {mode for mode, r in results.items() if r and r[0]}
    issuer = next((r[1] for r in results.values() if r and r[0]), None)
    if all(r is None or r[1].startswith("cannot connect") for r in results.values()):
        return f"no connection ({results['certifi'][1]}): check the network, VPN or host name"
    if "certifi" in ok:
        return f"OK: certifi trusts {issuer}; no interception (TLS_TRUST=certifi is enough)"
    if "system" in ok:
        hint = "already set" if configured == "system" else "set TLS_TRUST=system"
        return f"intercepted by {issuer}: {hint}"
    if "bundle" in ok:
        return f"intercepted by {issuer}: TLS_TRUST=bundle with your TLS_CA_BUNDLE works"
    return (f"not trusted by certifi or the OS store ({results['certifi'][1]}): export the proxy's root CA as a .pem, "
            "then set TLS_TRUST=bundle and TLS_CA_BUNDLE=<path>")


def main() -> None:
    s = Settings()
    print(f"configured: TLS_TRUST={s.tls_trust}" + (f", TLS_CA_BUNDLE={s.tls_ca_bundle}" if s.tls_ca_bundle else ""))
    for host in sys.argv[1:] or hosts(s):
        results: dict[str, tuple[bool, str] | None] = {}
        for mode in MODES:
            if mode == "bundle" and not s.tls_ca_bundle:
                results[mode] = None
                continue
            try:
                results[mode] = probe(host, context_for(mode, s.tls_ca_bundle))
            except RuntimeError as error:
                results[mode] = (False, str(error))
        seen = next((r[1] for r in results.values() if r and r[0]), "not verified under any mode")
        print(f"\n{host}\n  issuer: {seen}")
        for mode, r in results.items():
            print(f"  {mode:8} " + ("not configured (TLS_CA_BUNDLE empty)" if r is None else
                                    "pass" if r[0] else f"FAIL: {r[1]}"))
        print(f"  diagnosis: {diagnose(results, s.tls_trust)}")


if __name__ == "__main__":
    main()
