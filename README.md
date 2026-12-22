# appletv-alexa

Voice control your **Apple TV** from an **Amazon Echo** (including Alexa+) via a self-hosted **Raspberry Pi** bridge—no AWS account required.

Pairs with [`rpi-infra`](https://github.com/raajitr/rpi-infra) for headless Raspberry Pi provisioning and free permanent HTTPS ingress via **Tailscale Funnel**.

## Features

- **Power on / off** (idempotent wake via `pyatv` + HDMI-CEC—never toggles an already-on TV off)
- **Launch any installed app** (YouTube, Netflix, Disney+, Prime Video, HBO Max, JioHotstar, Plex, etc.)
- **Dynamic YouTube video & playlist playback inside the native YouTube app** (`yt-dlp` search + `pyytlounge` casting, preserving YouTube Premium & Autoplay!)
- **Dynamic Netflix / Disney+ / Prime Video show & movie playback** (live JustWatch GraphQL deep-link lookup + automatic `Select` to hit Play/Continue)
- **Interactive follow-up prompts** (`"play youtube on tv"` → *"Which video?"* → *"Wheels on the Bus"*)
- **Volume up/down (±2 ticks)** and playback controls (`pause`, `resume`, `home`, `back`, `next`, `previous`)
- **Cryptographic Alexa request signature verification** + Skill ID lock

## Architecture

```text
Echo Spot ─► Amazon Alexa (Custom Skill)
               │  HTTPS POST /alexa (RSA-signed)
               ▼
        Tailscale Funnel (free permanent HTTPS)
               │  proxy -> 127.0.0.1:8080
               ▼
   Raspberry Pi (FastAPI server.py, systemd)
        ├── pyatv        ──► Apple TV (power, apps, deep links, volume, remote)
        ├── pyytlounge   ──► Native Apple TV YouTube app (videos & playlists)
        ├── yt-dlp       ──► Dynamic YouTube video & playlist search
        └── JustWatch    ──► Dynamic Netflix / Disney+ / streaming deep links
```

## Quick Start

1. Set up your Raspberry Pi and Tailscale Funnel using [`rpi-infra`](https://github.com/raajitr/rpi-infra).
2. Clone and install on the Raspberry Pi:
   ```bash
   git clone https://github.com/raajitr/appletv-alexa.git ~/appletv-alexa
   ~/appletv-alexa/deploy/install.sh
   ```
3. Pair with your Apple TV & YouTube app and set up your Custom Alexa Skill — see **[SKILLS.md](SKILLS.md)** for the full step-by-step runbooks!

## Files

```text
appletv-alexa/
├── AGENTS.md                                       # Agent instructions & safety conventions
├── SKILLS.md                                       # Manual pairing, Alexa Console & Routine runbooks
├── server.py                                       # FastAPI Alexa Skill backend
├── pair_atv.py                                     # Interactive Apple TV Companion + AirPlay pairing
├── pair_youtube.py                                 # One-time YouTube TV code Lounge pairing
├── requirements.txt                                # Pinned Python deps (incl. srptools<2.0)
├── deploy/
│   ├── appletv-alexa.service                       # systemd unit
│   └── install.sh                                  # Idempotent Pi installer
├── config.examples/
│   ├── skill_config.json.example
│   └── favorites.json.example
└── skill-package/
    ├── skill.json                                  # ASK CLI manifest template
    └── interactionModels/custom/en-GB.json         # Alexa interaction model
```
