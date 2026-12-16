"""Prepare a Microsoft Entra client for the Copilot Cowork (Microsoft 365) MCP connector.

Microsoft 365 needs a statically registered OAuth client (Entra ID has no dynamic client registration).
This script:
  1. creates/updates the app registration "Foundry Media Studio - Cowork connector" with the Microsoft 365 redirect URI,
  2. grants it the MCP server's user_impersonation scope,
  3. adds it to PRE_AUTHORIZED_CLIENT_IDS in the azd environment (run `azd provision` afterwards),
  4. with --create-secret, creates a client secret and prints it once (store it only in the Microsoft 365 OAuth registration).

Then register the OAuth client in the Teams Developer Portal (Tools > OAuth client registration) with the printed values
and reference it from the plugin's MCP connector. See README.md > Copilot Cowork.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys

SHELL = sys.platform == "win32"
DISPLAY_NAME = "Foundry Media Studio - Cowork connector"
M365_REDIRECT = "https://teams.microsoft.com/api/platform/v1.0/oAuthRedirect"


def run(*args: str) -> str:
    return subprocess.run(list(args), capture_output=True, text=True, check=True, shell=SHELL).stdout.strip()


def azd_value(name: str) -> str:
    result = subprocess.run(["azd", "env", "get-value", name], capture_output=True, text=True, shell=SHELL)
    return result.stdout.strip() if result.returncode == 0 else ""


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--create-secret", action="store_true")
    args = parser.parse_args()

    server_app_id = azd_value("ENTRA_APPLICATION_ID")
    scope_uri = azd_value("MCP_SCOPE")
    tenant = azd_value("AZURE_TENANT_ID")
    scope_id = run("az", "ad", "app", "show", "--id", server_app_id, "--query",
                   "api.oauth2PermissionScopes[?value=='user_impersonation'].id | [0]", "-o", "tsv")

    existing = json.loads(run("az", "ad", "app", "list", "--display-name", DISPLAY_NAME, "--query", "[].appId", "-o", "json"))
    if existing:
        client_id = existing[0]
        run("az", "ad", "app", "update", "--id", client_id, "--web-redirect-uris", M365_REDIRECT)
    else:
        client_id = run("az", "ad", "app", "create", "--display-name", DISPLAY_NAME, "--sign-in-audience", "AzureADMyOrg",
                        "--web-redirect-uris", M365_REDIRECT, "--query", "appId", "-o", "tsv")
        run("az", "ad", "sp", "create", "--id", client_id)
    subprocess.run(["az", "ad", "app", "permission", "add", "--id", client_id, "--api", server_app_id,
                    "--api-permissions", f"{scope_id}=Scope"], capture_output=True, text=True, shell=SHELL)

    current = [c.strip() for c in azd_value("PRE_AUTHORIZED_CLIENT_IDS").split(",") if c.strip()]
    defaults = ["aebc6443-996d-45c2-90f0-388ff96faa56", "04b07795-8ddb-461a-bbee-02f9e1bf7b46",
                "5ecc71bb-0fa6-4d6b-a31b-de12184c4b1a", "ea31b3ac-3225-4c75-b81e-34e3091871d5"]  # = infra/main.bicep default
    merged = list(dict.fromkeys((current or defaults) + [client_id]))
    run("azd", "env", "set", "PRE_AUTHORIZED_CLIENT_IDS", ",".join(merged))

    print(f"Cowork client id     : {client_id}")
    print(f"Authorization URL    : https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize")
    print(f"Token / refresh URL  : https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token")
    print(f"Scopes               : {scope_uri} offline_access")
    print(f"PRE_AUTHORIZED_CLIENT_IDS = {','.join(merged)}  (run `azd provision` to apply)")
    if args.create_secret:
        secret = run("az", "ad", "app", "credential", "reset", "--id", client_id, "--append", "--display-name", "m365-cowork",
                     "--years", "1", "--query", "password", "-o", "tsv")
        print(f"Client secret (shown once, store only in the Microsoft 365 OAuth registration): {secret}")


if __name__ == "__main__":
    main()
