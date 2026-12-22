#!/usr/bin/env python3
"""Interactive one-time pairing for Apple TV (Companion + AirPlay) via pyatv."""
import argparse
import asyncio
import json
from pathlib import Path
import pyatv
from pyatv.const import Protocol

CONFIG_PATH = Path.home() / "appletv-alexa" / "atv_config.json"
APPS_PATH = Path.home() / "appletv-alexa" / "installed_apps.json"


async def pair_protocol(conf, protocol: Protocol, label: str) -> str:
    print(f"\n=== Pairing {label} ===")
    print("Look at your TV screen — a 4-digit PIN should appear now...")
    pairing = await pyatv.pair(conf, protocol, asyncio.get_running_loop())
    await pairing.begin()
    try:
        if pairing.device_provides_pin:
            pin = input(f"Enter the 4-digit PIN shown on your TV for {label}: ").strip()
            pairing.pin(int(pin))
        else:
            print("Enter PIN 1234 on your Apple TV...")
            pairing.pin(1234)
        await pairing.finish()
        if not pairing.has_paired:
            raise RuntimeError(f"{label} pairing did not complete.")
        creds = pairing.service.credentials
        print(f"{label} paired successfully!")
        return creds
    finally:
        await pairing.close()


async def main():
    parser = argparse.ArgumentParser(description="Pair Raspberry Pi with an Apple TV")
    parser.add_argument(
        "--host",
        help="Optional Apple TV IP address for unicast scan (helpful if multicast mDNS misses it)",
    )
    args = parser.parse_args()

    loop = asyncio.get_running_loop()
    if args.host:
        print(f"Scanning Apple TV at {args.host}...")
        atvs = await pyatv.scan(loop, hosts=[args.host], timeout=8)
    else:
        print("Scanning local network for Apple TVs...")
        atvs = await pyatv.scan(loop, timeout=8)

    # Filter to devices exposing the Companion protocol (actual Apple TVs)
    apple_tvs = [d for d in atvs if d.get_service(Protocol.Companion)]
    if not apple_tvs:
        raise SystemExit(
            "No Apple TV found with Companion service. "
            "Try running `avahi-browse -r -t _companion-link._tcp` to find its IP and re-run with --host <IP>."
        )

    if len(apple_tvs) == 1:
        conf = apple_tvs[0]
    else:
        print("\nFound multiple Apple TVs:")
        for idx, d in enumerate(apple_tvs, 1):
            print(f"  {idx}. {d.name} ({d.address}) — {d.identifier}")
        choice = int(input("Pick number: ").strip()) - 1
        conf = apple_tvs[choice]

    print(f"Selected: {conf.name} ({conf.address}) — ID: {conf.identifier}")

    companion_creds = await pair_protocol(conf, Protocol.Companion, "Companion (Power & Apps)")
    airplay_creds = await pair_protocol(conf, Protocol.AirPlay, "AirPlay (Media Streaming)")

    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "name": conf.name,
        "identifier": conf.identifier,
        "address": str(conf.address),
        "credentials": {
            "companion": companion_creds,
            "airplay": airplay_creds,
        },
    }
    CONFIG_PATH.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    CONFIG_PATH.chmod(0o600)
    print(f"\nSaved credentials to {CONFIG_PATH}")

    # Verify connection and cache installed apps
    conf.set_credentials(Protocol.Companion, companion_creds)
    conf.set_credentials(Protocol.AirPlay, airplay_creds)
    print("\nVerifying connection and fetching installed apps...")
    atv = await pyatv.connect(conf, loop)
    try:
        apps = await atv.apps.app_list()
        apps_map = {app.name: app.identifier for app in sorted(apps, key=lambda a: a.name.lower())}
        APPS_PATH.write_text(json.dumps(apps_map, indent=2) + "\n", encoding="utf-8")
        print(f"Connected! Found {len(apps_map)} apps on your Apple TV:")
        for name, bid in apps_map.items():
            print(f"  - {name}: {bid}")
    finally:
        atv.close()

    print("\nPAIRING_COMPLETE")


if __name__ == "__main__":
    asyncio.run(main())
