"""azd preprovision hook: create MEDIA_LINK_SECRET once in the azd environment (kept out of git)."""

import secrets
import subprocess
import sys

SHELL = sys.platform == "win32"


def main() -> None:
    current = subprocess.run(["azd", "env", "get-value", "MEDIA_LINK_SECRET"], capture_output=True, text=True, shell=SHELL)
    if current.returncode == 0 and len(current.stdout.strip()) >= 32:
        print("MEDIA_LINK_SECRET already set.")
        return
    subprocess.run(["azd", "env", "set", "MEDIA_LINK_SECRET", secrets.token_urlsafe(48)], check=True, shell=SHELL)
    print("Generated MEDIA_LINK_SECRET.")


if __name__ == "__main__":
    main()
