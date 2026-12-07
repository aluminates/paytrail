"""Typed settings from the environment (or .env). One place for every switch.

Modes:
  SIE_MODE=mock  -> read/ answers from ground-truth sidecars written by the data generator
  SIE_MODE=live  -> real SIE (Serverless with SIE_API_KEY, or SIE_BASE_URL for Local/Cluster)
  LLM_MODE=mock  -> a deterministic scripted agent (offline tests, CI)
  LLM_MODE=live  -> Claude via the Anthropic API (ANTHROPIC_API_KEY)
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", env_file_encoding="utf-8", extra="ignore")

    # storage
    database_url: str = f"sqlite:///{ROOT / 'paytrail.db'}"
    media_backend: str = "local"  # local | s3
    media_dir: Path = ROOT / "runs" / "media"
    s3_endpoint_url: str | None = None
    s3_access_key: str | None = None
    s3_secret_key: str | None = None
    s3_bucket: str = "paytrail-media"

    # models
    sie_mode: str = "mock"  # mock | live
    sie_api_key: str | None = None
    sie_base_url: str | None = None
    sie_timeout_s: float = 600.0  # Serverless cold starts can take minutes
    sie_cache_dir: Path = ROOT / "runs" / ".sie_cache"
    pdf_max_pages: int = 10  # scanned PDFs: pages OCR'd per upload
    llm_mode: str = "mock"  # mock | live
    llm_provider: str = "anthropic"  # anthropic | foundry (Claude on Azure AI Foundry) | azure_openai (OpenAI model)
    anthropic_api_key: str | None = None
    anthropic_foundry_api_key: str | None = None  # empty -> Entra ID (DefaultAzureCredential, 'azure' extra)
    anthropic_foundry_resource: str | None = None  # https://<resource>.services.ai.azure.com/anthropic
    anthropic_foundry_base_url: str | None = None  # instead of the resource name
    claude_deployment: str | None = None  # Foundry deployment name; overrides knowledge/agents.yaml model
    azure_openai_base_url: str | None = None  # https://<resource>.openai.azure.com/openai/v1/ (or .services.ai.azure.com)
    azure_openai_api_key: str | None = None  # empty -> Entra ID (DefaultAzureCredential, 'azure' extra)
    azure_openai_deployment: str | None = None  # the deployment name, sent as `model` (e.g. gpt-6-luna)

    # TLS for SIE and the LLM (paytrail/tls.py): never disabled, only told which roots to trust
    tls_trust: str = "certifi"  # certifi | system (OS store: proxy/antivirus roots) | bundle (certifi + TLS_CA_BUNDLE)
    tls_ca_bundle: Path | None = None  # .pem with the extra root(s) for TLS_TRUST=bundle

    # paths
    knowledge_dir: Path = ROOT / "knowledge"
    data_dir: Path = ROOT / "data"
    runs_dir: Path = ROOT / "runs"

    # behaviour
    inline_jobs: bool = True  # run jobs synchronously (demo/tests); False -> worker process
    whatsapp_provider: str = "mock"  # mock | cloud
    demo_controls: bool = False  # /api/demo/* (mode switch, pre-warm) for a recorded demo; never in production
    whatsapp_token: str | None = None
    whatsapp_phone_number_id: str | None = None
    whatsapp_app_secret: str | None = None
    whatsapp_verify_token: str = "paytrail-verify"
    whatsapp_api_version: str = "v21.0"
    owner_phone: str = "+910000000001"
    auto_approve: bool = False  # never True outside eval; the owner approves every message

    # costs (optional; the run report shows rupees only where a price is set)
    usd_inr: float = 85.0
    claude_input_usd_per_mtok: float | None = None
    claude_output_usd_per_mtok: float | None = None

    @field_validator("tls_trust", mode="before")
    @classmethod
    def _tls_trust(cls, value: str | None) -> str:
        mode = (value or "certifi").strip().lower()
        if mode not in ("certifi", "system", "bundle"):
            raise ValueError(f"TLS_TRUST must be certifi, system or bundle, not {value!r}")
        return mode

    @field_validator("tls_ca_bundle", mode="before")
    @classmethod
    def _empty_is_none(cls, value):
        return value or None


@lru_cache
def get_settings() -> Settings:
    from paytrail import tls

    settings = Settings()
    tls.setup(settings)  # TLS_TRUST=system: the OS trust store for every client in this process
    return settings


def reset_settings_cache() -> None:
    get_settings.cache_clear()
