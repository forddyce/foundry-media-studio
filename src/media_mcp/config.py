"""Runtime settings, read from app settings (Azure), .env (local), or local.settings.json."""

from __future__ import annotations

import importlib.util
import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _env(name: str, default: str | None = None, required: bool = False) -> str:
    value = os.environ.get(name, default)
    if required and not value:
        raise RuntimeError(f"Missing required setting: {name}")
    return value or ""


def _resolve_provider(explicit: str, global_override: str, fallback: str) -> str:
    choice = (explicit or "").strip().lower()
    if choice and choice != "auto":
        return choice
    override = (global_override or "").strip().lower()
    if override and override != "auto":
        return override
    return fallback


@dataclass(frozen=True)
class Settings:
    storage_backend: str = "local"  # "local" | "azure"
    local_storage_dir: str = ""
    image_provider: str = "mock"  # "foundry" | "fal" | "openai" | "gemini" | "mock"
    video_provider: str = "mock"  # "foundry" | "fal" | "mock"
    speech_provider: str = "mock"  # "foundry" | "edge" | "openai" | "mock"
    foundry_account: str = ""
    foundry_resource_id: str = ""
    region: str = "eastus2"
    image_final_deployment: str = "gpt-image-2"
    image_draft_deployment: str = "gpt-image-2.5-flare"
    video_deployments: dict[str, str] = field(default_factory=dict)
    blob_endpoint: str = ""
    container: str = "media"
    default_voice: str = "en-US-Harper:MAI-Voice-2.1"
    max_video_seconds_per_day: int = 300
    managed_identity_client_id: str = ""
    # Direct API provider credentials & models (used in hybrid/local mode)
    fal_key: str = ""
    fal_image_draft_model: str = "fal-ai/flux/schnell"
    fal_image_final_model: str = "fal-ai/flux-pro/v1.1"
    fal_image_edit_model: str = "fal-ai/flux-pro/kontext"
    openai_api_key: str = ""
    openai_image_draft_model: str = "gpt-image-1-mini"
    openai_image_final_model: str = "gpt-image-1"
    openai_tts_model: str = "gpt-4o-mini-tts"
    openai_tts_voice: str = "coral"
    gemini_api_key: str = ""
    gemini_image_draft_model: str = "gemini-2.5-flash-image"
    gemini_image_final_model: str = "imagen-3.0-generate-002"

    @property
    def openai_base(self) -> str:
        if not self.foundry_account:
            raise RuntimeError("Missing required setting: FOUNDRY_ACCOUNT_NAME")
        return f"https://{self.foundry_account}.openai.azure.com/openai/v1"

    @property
    def services_base(self) -> str:
        if not self.foundry_account:
            raise RuntimeError("Missing required setting: FOUNDRY_ACCOUNT_NAME")
        return f"https://{self.foundry_account}.services.ai.azure.com"

    @property
    def cognitive_base(self) -> str:
        if not self.foundry_account:
            raise RuntimeError("Missing required setting: FOUNDRY_ACCOUNT_NAME")
        return f"https://{self.foundry_account}.cognitiveservices.azure.com"

    @property
    def tts_regional_base(self) -> str:
        return f"https://{self.region}.tts.speech.microsoft.com"

    def provider_summary(self) -> dict[str, str]:
        return {
            "storage": self.storage_backend,
            "images": self.image_provider,
            "video": self.video_provider,
            "speech": self.speech_provider,
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    blob_endpoint = _env("MEDIA_BLOB_ENDPOINT") or _env("AzureWebJobsStorage__blobServiceUri")
    explicit_storage = _env("STORAGE_BACKEND", "").strip().lower()
    if explicit_storage in ("local", "azure"):
        storage_backend = explicit_storage
    else:
        storage_backend = "azure" if blob_endpoint else "local"

    local_dir = _env("LOCAL_STORAGE_DIR") or str(REPO_ROOT / ".local_data")

    foundry_account = _env("FOUNDRY_ACCOUNT_NAME")
    foundry_resource_id = _env("FOUNDRY_RESOURCE_ID")
    fal_key = _env("FAL_KEY")
    openai_api_key = _env("OPENAI_API_KEY")
    gemini_api_key = _env("GEMINI_API_KEY")
    global_provider = _env("MEDIA_PROVIDER", "auto")

    auto_image = (
        "foundry" if foundry_account else
        "fal" if fal_key else
        "openai" if openai_api_key else
        "gemini" if gemini_api_key else
        "mock"
    )
    auto_video = (
        "foundry" if foundry_account else
        "fal" if fal_key else
        "mock"
    )
    has_edge_tts = importlib.util.find_spec("edge_tts") is not None
    auto_speech = (
        "foundry" if (foundry_account and foundry_resource_id) else
        "edge" if has_edge_tts else
        "openai" if openai_api_key else
        "mock"
    )

    image_provider = _resolve_provider(_env("IMAGE_PROVIDER", "auto"), global_provider, auto_image)
    video_provider = _resolve_provider(_env("VIDEO_PROVIDER", "auto"), global_provider, auto_video)
    speech_provider = _resolve_provider(_env("SPEECH_PROVIDER", "auto"), global_provider, auto_speech)

    default_voice_env = _env("DEFAULT_VOICE")
    if default_voice_env:
        default_voice = default_voice_env
    elif speech_provider == "edge":
        default_voice = "en-US-AvaNeural"
    elif speech_provider == "openai":
        default_voice = _env("OPENAI_TTS_VOICE", "coral")
    else:
        default_voice = "en-US-Harper:MAI-Voice-2.1"

    return Settings(
        storage_backend=storage_backend,
        local_storage_dir=local_dir,
        image_provider=image_provider,
        video_provider=video_provider,
        speech_provider=speech_provider,
        foundry_account=foundry_account,
        foundry_resource_id=foundry_resource_id,
        region=_env("FOUNDRY_REGION", "eastus2"),
        image_final_deployment=_env("IMAGE_DEPLOYMENT_FINAL", "gpt-image-2"),
        image_draft_deployment=_env("IMAGE_DEPLOYMENT_DRAFT", "gpt-image-2.5-flare"),
        video_deployments={
            "ltx-fast": _env("VIDEO_DEPLOYMENT_LTX_FAST", "ltx-2-5-fast"),
            "ltx-pro": _env("VIDEO_DEPLOYMENT_LTX_PRO", "ltx-2-5-pro"),
            "kling-v3-pro": _env("VIDEO_DEPLOYMENT_KLING", "kling-v3-pro"),
            "minimax-h3-max": _env("VIDEO_DEPLOYMENT_MINIMAX", "minimax-h3-max"),
        },
        blob_endpoint=blob_endpoint.rstrip("/") + "/" if blob_endpoint else "",
        container=_env("MEDIA_CONTAINER", "media"),
        default_voice=default_voice,
        max_video_seconds_per_day=int(_env("MAX_VIDEO_SECONDS_PER_DAY", "300") or 300),
        managed_identity_client_id=_env("AZURE_CLIENT_ID", ""),
        fal_key=fal_key,
        fal_image_draft_model=_env("FAL_IMAGE_DRAFT_MODEL", "fal-ai/flux/schnell"),
        fal_image_final_model=_env("FAL_IMAGE_FINAL_MODEL", "fal-ai/flux-pro/v1.1"),
        fal_image_edit_model=_env("FAL_IMAGE_EDIT_MODEL", "fal-ai/flux-pro/kontext"),
        openai_api_key=openai_api_key,
        openai_image_draft_model=_env("OPENAI_IMAGE_DRAFT_MODEL", "gpt-image-1-mini"),
        openai_image_final_model=_env("OPENAI_IMAGE_FINAL_MODEL", "gpt-image-1"),
        openai_tts_model=_env("OPENAI_TTS_MODEL", "gpt-4o-mini-tts"),
        openai_tts_voice=_env("OPENAI_TTS_VOICE", "coral"),
        gemini_api_key=gemini_api_key,
        gemini_image_draft_model=_env("GEMINI_IMAGE_DRAFT_MODEL", "gemini-2.5-flash-image"),
        gemini_image_final_model=_env("GEMINI_IMAGE_FINAL_MODEL", "imagen-3.0-generate-002"),
    )


def clear_settings_cache() -> None:
    get_settings.cache_clear()
