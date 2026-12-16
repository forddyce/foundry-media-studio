"""Runtime settings, read from app settings (Azure) or local.settings.json (local)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache


def _env(name: str, default: str | None = None, required: bool = False) -> str:
    value = os.environ.get(name, default)
    if required and not value:
        raise RuntimeError(f"Missing required setting: {name}")
    return value or ""


@dataclass(frozen=True)
class Settings:
    foundry_account: str
    foundry_resource_id: str
    region: str
    image_final_deployment: str
    image_draft_deployment: str
    video_deployments: dict[str, str] = field(default_factory=dict)
    blob_endpoint: str = ""
    container: str = "media"
    default_voice: str = "en-US-Harper:MAI-Voice-2.1"
    max_video_seconds_per_day: int = 300
    managed_identity_client_id: str = ""

    @property
    def openai_base(self) -> str:
        return f"https://{self.foundry_account}.openai.azure.com/openai/v1"

    @property
    def services_base(self) -> str:
        return f"https://{self.foundry_account}.services.ai.azure.com"

    @property
    def cognitive_base(self) -> str:
        return f"https://{self.foundry_account}.cognitiveservices.azure.com"

    @property
    def tts_regional_base(self) -> str:
        return f"https://{self.region}.tts.speech.microsoft.com"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    blob_endpoint = _env("MEDIA_BLOB_ENDPOINT") or _env("AzureWebJobsStorage__blobServiceUri")
    return Settings(
        foundry_account=_env("FOUNDRY_ACCOUNT_NAME", required=True),
        foundry_resource_id=_env("FOUNDRY_RESOURCE_ID", required=True),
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
        default_voice=_env("DEFAULT_VOICE", "en-US-Harper:MAI-Voice-2.1"),
        max_video_seconds_per_day=int(_env("MAX_VIDEO_SECONDS_PER_DAY", "300") or 300),
        managed_identity_client_id=_env("AZURE_CLIENT_ID", ""),
    )
