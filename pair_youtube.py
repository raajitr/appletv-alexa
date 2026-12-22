#!/usr/bin/env python3
"""One-time pairing with the native Apple TV YouTube app via 'Link with TV code'."""
import asyncio
import json
import sys
from pathlib import Path
from pyytlounge import YtLoungeApi

YT_LOUNGE_PATH = Path.home() / "appletv-alexa" / "yt_lounge.json"


async def main():
    code = "".join(ch for ch in (sys.argv[1] if len(sys.argv) > 1 else input("Enter the 12-digit YouTube TV code: ")) if ch.isdigit())
    if len(code) != 12:
        raise SystemExit(f"Expected 12 digits, got {len(code)} ({code!r})")

    async with YtLoungeApi("Alexa Apple TV") as api:
        print(f"Pairing with YouTube TV code {code}...")
        ok = await api.pair(code)
        if not ok:
            raise SystemExit("Pairing failed! Double-check the code on your TV screen and try again.")
        state = api.store_auth_state()
        YT_LOUNGE_PATH.parent.mkdir(parents=True, exist_ok=True)
        YT_LOUNGE_PATH.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        YT_LOUNGE_PATH.chmod(0o600)
        print(f"Paired! Saved credentials to {YT_LOUNGE_PATH}")
        if await api.connect():
            print(f"Verified connection to: {api.screen_name!r} ({api.screen_device_name!r})")


if __name__ == "__main__":
    asyncio.run(main())
