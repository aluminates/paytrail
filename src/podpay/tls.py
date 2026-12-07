"""Which certificates to trust for outbound HTTPS (SIE, the LLM provider). Verification is never turned off.

  TLS_TRUST=certifi  the Mozilla bundle that ships with Python packages (default)
  TLS_TRUST=system   the OS trust store via `truststore` (a corporate proxy's or antivirus root that IT installed)
  TLS_TRUST=bundle   certifi plus the extra roots in TLS_CA_BUNDLE (a .pem exported from the proxy)
"""

from __future__ import annotations

import ssl
from pathlib import Path
from typing import Any

MODES = ("certifi", "system", "bundle")
_injected = False


def context_for(mode: str, ca_bundle: Path | str | None = None) -> ssl.SSLContext:
    """A verifying SSL context for the mode (also used by scripts/check_tls.py to compare modes)."""
    if mode == "system":
        import truststore

        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    import certifi

    ctx = ssl.create_default_context(cafile=certifi.where())
    if mode == "bundle":
        if not ca_bundle or not Path(ca_bundle).is_file():
            raise RuntimeError(f"TLS_TRUST=bundle needs TLS_CA_BUNDLE pointing at a .pem file (got {ca_bundle!r})")
        ctx.load_verify_locations(cafile=str(ca_bundle))
    elif mode != "certifi":
        raise RuntimeError(f"TLS_TRUST must be one of {', '.join(MODES)}, not {mode!r}")
    return ctx


def ssl_context(s: Any) -> ssl.SSLContext | None:
    """None for certifi: the SDKs' own defaults already verify against certifi."""
    return None if s.tls_trust == "certifi" else context_for(s.tls_trust, s.tls_ca_bundle)


def setup(s: Any) -> None:
    """Once per process: TLS_TRUST=system makes every ssl.SSLContext use the OS trust store."""
    global _injected
    if s.tls_trust == "system" and not _injected:
        import truststore

        truststore.inject_into_ssl()
        _injected = True


def http_client(s: Any, base_url: str | None = None, timeout: float | None = None, factory: Any = None) -> Any:
    """An HTTP client that verifies with the configured trust, or None to keep the SDK default.
    factory: the SDK's own client class (anthropic and openai ship DefaultHttpxClient, which keeps their
    defaults; the Anthropic SDK accepts only its httpx2 build). Default httpx.Client, as the SIE SDK needs.
    Redirects stay off: the SIE SDK requires it (and an LLM API never needs them)."""
    ctx = ssl_context(s)
    if ctx is None:
        return None
    import httpx

    factory = factory or httpx.Client
    kwargs: dict[str, Any] = {"verify": ctx, "follow_redirects": False}
    if base_url:
        kwargs["base_url"] = base_url
    if timeout:
        kwargs["timeout"] = httpx.Timeout(timeout)
    return factory(**kwargs)
