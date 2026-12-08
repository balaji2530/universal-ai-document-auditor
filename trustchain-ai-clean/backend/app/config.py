"""Runtime configuration, read from the environment on every call (easy to test)."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    llm_provider: str
    anthropic_api_key: str
    nvidia_api_key: str
    gemini_api_key: str
    deepseek_api_key: str
    azure_api_key: str
    azure_endpoint: str
    azure_deployment: str
    bing_search_key: str
    openrouter_api_key: str
    nvidia_base_url: str
    model: str
    max_claims_per_audit: int
    audit_workers: int
    cors_origins: list[str]

    @property
    def ai_configured(self) -> bool:
        if self.llm_provider == "anthropic":
            return bool(self.anthropic_api_key)
        if self.llm_provider == "nvidia":
            return bool(self.nvidia_api_key)
        if self.llm_provider == "gemini":
            return bool(self.gemini_api_key)
        if self.llm_provider == "deepseek":
            return bool(self.deepseek_api_key)
        if self.llm_provider == "azure":
            return bool(self.azure_api_key) and bool(self.azure_endpoint) and bool(self.azure_deployment)
        if self.llm_provider == "openrouter":
            return bool(self.openrouter_api_key)
        return False

    @property
    def api_key_env_var(self) -> str:
        return {
            "anthropic": "ANTHROPIC_API_KEY",
            "nvidia": "NVIDIA_API_KEY",
            "gemini": "GEMINI_API_KEY",
            "deepseek": "DEEPSEEK_API_KEY",
            "azure": "AZURE_OPENAI_API_KEY",
            "openrouter": "OPENROUTER_API_KEY",
        }[self.llm_provider]

    @property
    def web_search_available(self) -> bool:
        return self.llm_provider in {"anthropic", "gemini", "deepseek", "azure"}


def get_settings() -> Settings:
    provider = os.getenv("LLM_PROVIDER", "nvidia").strip().lower()
    if provider not in {"anthropic", "nvidia", "gemini", "deepseek", "azure", "openrouter"}:
        raise ValueError("LLM_PROVIDER must be 'anthropic', 'nvidia', 'gemini', 'deepseek', 'azure', or 'openrouter'")

    model = os.getenv("TRUSTCHAIN_MODEL", "").strip()
    if not model:
        model_name = {
            "anthropic": "ANTHROPIC_MODEL",
            "nvidia": "NVIDIA_MODEL",
            "gemini": "GEMINI_MODEL",
            "deepseek": "DEEPSEEK_MODEL",
            "azure": "AZURE_DEPLOYMENT",
            "openrouter": "OPENROUTER_MODEL",
        }[provider]
        default_model = {
            "anthropic": "claude-sonnet-4-6",
            "nvidia": "nvidia/nemotron-3.5-super-vl-120b-a12b",
            "gemini": "gemini-3.6-flash",
            "deepseek": "deepseek-flash",
            "azure": "gpt-4o",
            "openrouter": "google/gemini-2.0-flash-exp",
        }[provider]
        model = os.getenv(model_name, default_model).strip() or default_model

    origins = os.getenv(
        "CORS_ORIGINS",
        "http://127.0.0.1:5173,http://localhost:5173,http://127.0.0.1:4173,http://localhost:4173",
    )
    return Settings(
        llm_provider=provider,
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", "").strip(),
        nvidia_api_key=os.getenv("NVIDIA_API_KEY", "").strip(),
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        deepseek_api_key=os.getenv("DEEPSEEK_API_KEY", "").strip(),
        azure_api_key=os.getenv("AZURE_OPENAI_API_KEY", "").strip(),
        azure_endpoint=os.getenv("AZURE_OPENAI_ENDPOINT", "").strip(),
        azure_deployment=os.getenv("AZURE_OPENAI_DEPLOYMENT", model).strip(),
        bing_search_key=os.getenv("BING_SEARCH_API_KEY", "").strip(),
        openrouter_api_key=os.getenv("OPENROUTER_API_KEY", "").strip(),
        nvidia_base_url=os.getenv("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1").strip().rstrip("/")
        or "https://integrate.api.nvidia.com/v1",
        model=model,
        max_claims_per_audit=int(os.getenv("MAX_CLAIMS_PER_AUDIT", "12")),
        audit_workers=max(1, int(os.getenv("AUDIT_WORKERS", "3"))),
        cors_origins=[o.strip() for o in origins.split(",") if o.strip()],
    )
