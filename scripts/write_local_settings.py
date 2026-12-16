"""Write src/local.settings.json from `azd env get-values` so `func start` and local tests use the provisioned resources."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

KEYS = [
    "FOUNDRY_ACCOUNT_NAME", "FOUNDRY_RESOURCE_ID", "FOUNDRY_REGION", "FOUNDRY_PROJECT_NAME",
    "IMAGE_DEPLOYMENT_FINAL", "IMAGE_DEPLOYMENT_DRAFT",
    "VIDEO_DEPLOYMENT_LTX_FAST", "VIDEO_DEPLOYMENT_LTX_PRO", "VIDEO_DEPLOYMENT_KLING", "VIDEO_DEPLOYMENT_MINIMAX",
    "MEDIA_BLOB_ENDPOINT", "MEDIA_CONTAINER", "DEFAULT_VOICE", "MAX_VIDEO_SECONDS_PER_DAY",
]


def azd_values() -> dict[str, str]:
    out = subprocess.run(["azd", "env", "get-values"], capture_output=True, text=True, check=True, shell=sys.platform == "win32").stdout
    values = {}
    for line in out.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"')
    return values


def main() -> None:
    values = azd_values()
    blob = values["MEDIA_BLOB_ENDPOINT"]
    settings = {
        "IsEncrypted": False,
        "Values": {
            "FUNCTIONS_WORKER_RUNTIME": "python",
            "AzureWebJobsStorage__blobServiceUri": blob,
            "AzureWebJobsStorage__queueServiceUri": blob.replace(".blob.", ".queue."),
            "AZURE_FUNCTIONS_ENVIRONMENT": "Development",
            **{key: values.get(key, "") for key in KEYS},
        },
    }
    path = Path(__file__).resolve().parents[1] / "src" / "local.settings.json"
    path.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    print(f"Wrote {path}")


if __name__ == "__main__":
    main()
