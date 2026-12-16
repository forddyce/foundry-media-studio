"""Package plugin/ as a zip that points at your MCP server, for Copilot Cowork and other plugin hosts.

The checked-in plugin/.mcp.json has a placeholder URL. This script takes MCP_SERVER_URL from the azd environment
(or --url) and writes dist/foundry-media-studio-plugin.zip. It doesn't change any tracked file.
"""

import argparse
import json
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugin"
SHELL = sys.platform == "win32"


def azd_value(name: str) -> str:
    result = subprocess.run(["azd", "env", "get-value", name], capture_output=True, text=True, shell=SHELL, cwd=ROOT)
    return result.stdout.strip() if result.returncode == 0 else ""


def main() -> None:
    parser = argparse.ArgumentParser(description="Package plugin/ with your MCP server URL.")
    parser.add_argument("--url", help="MCP server URL (default: azd env get-value MCP_SERVER_URL)")
    parser.add_argument("--out", default=str(ROOT / "dist" / "foundry-media-studio-plugin.zip"), help="Output zip path")
    args = parser.parse_args()

    url = (args.url or azd_value("MCP_SERVER_URL")).strip()
    if not url.startswith("https://") or "<" in url:
        sys.exit("No MCP server URL: run azd up first, or pass --url https://<app>.azurewebsites.net/runtime/webhooks/mcp")

    config = json.loads((PLUGIN / ".mcp.json").read_text(encoding="utf-8"))
    for server in config["mcpServers"].values():
        server["url"] = url

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(PLUGIN.rglob("*")):
            if path.is_file() and path.name != ".mcp.json":
                archive.write(path, path.relative_to(PLUGIN).as_posix())
        archive.writestr(".mcp.json", json.dumps(config, indent=2) + "\n")
    print(f"Wrote {out} for {url}")


if __name__ == "__main__":
    main()
