# AGENTS.md — appletv-alexa

Instructions for AI coding agents working on the Apple TV Alexa Skill bridge.

## Project Context

- **Host:** Raspberry Pi 5 (`ssh rpi` → `pi@rpi.local`), base infrastructure lives in the companion repo [`rpi-infra`](https://github.com/raajitr/rpi-infra).
- **Runtime:** FastAPI + Uvicorn running on `127.0.0.1:8080` as systemd service `appletv-alexa.service`, exposed over HTTPS via **Tailscale Funnel**.
- **Public repo:** This repository is **public**. NEVER commit secrets, device tokens, Skill IDs, personal IPs, or `*.ts.net` URLs.

## Local-Only Runtime Files on the Pi (Gitignored — DO NOT COMMIT)

These files live exclusively in `~/appletv-alexa/` on the Raspberry Pi:
- `atv_config.json` (`0600`): Apple TV IP, identifier, Companion & AirPlay credentials
- `yt_lounge.json` (`0600`): YouTube TV Lounge OAuth/refresh tokens
- `skill_config.json`: `{"country": "GB", "skill_id": "amzn1.ask.skill...", "verify_signature": true}`
- `installed_apps.json`: Cached `{app_name: bundle_id}` list fetched from the Apple TV
- `favorites.json`: Optional custom `{spoken_phrase: url_or_video_id}` overrides

## Key Technical Invariants & Known Gotchas

1. **`srptools<2.0` is mandatory for `pyatv 0.18.0`:**
   - `srptools 2.0.0` made `private` keyword-only in `SRPClientSession.__init__`, breaking `pyatv` pairing. Always keep `srptools<2.0` in `requirements.txt`.
2. **Alexa 8-second response timeout:**
   - Never block `POST /alexa` on slow Apple TV / `yt-dlp` / JustWatch calls. Always dispatch via `asyncio.create_task(run_atv_action(...))` and return the Alexa JSON immediately.
3. **`AMAZON.SearchQuery` rules in Alexa Interaction Model:**
   - Cannot be combined with another slot in the same sample utterance (`play {query} on {app}` is rejected by Alexa!). Keep `PlayMediaIntent` single-slot (`{query}`) and parse trailing `on <app>` in `server.py` (`split_query_and_app`).
4. **Alexa `Dialog.ElicitSlot` cannot cross intents:**
   - Only emit `Dialog.ElicitSlot` when the incoming intent is already `PlayMediaIntent`. If Alexa routes `"play youtube"` into `LaunchAppIntent`, reply with plain `shouldEndSession: false` + `sessionAttributes={"pending_app": display}`.
5. **YouTube native playback via `pyytlounge`:**
   - tvOS rejects `https://www.youtube.com/watch?v=...` via `atv.apps.launch_app` (`Open URL failed`). Always launch `com.google.ios.youtube` via `pyatv` and cast the video/playlist via `pyytlounge` `setPlaylist`.
   - **Never call `api.disconnect()`** right after `setPlaylist` — `disconnect()` sends `TYPE=terminate` (`DISCONNECTED_BY_USER`) which aborts playback on the TV. Let the `async with YtLoungeApi(...)` context close the HTTP session cleanly instead.
6. **Streaming deep links (Disney+, Netflix, Prime Video):**
   - Deep links open the title detail page with `Play`/`Continue` focused. `server.py` waits 4 seconds and presses `atv.remote_control.select()` to start playback automatically.
7. **Idempotent power:**
   - Never use blind power-toggle logic. `ensure_awake()` checks `atv.power.power_state` and calls `atv.power.turn_on()` only when not already on.

## Deploy & Debug Commands (on `rpi`)

```bash
# Restart service after editing server.py
ssh rpi "sudo systemctl restart appletv-alexa.service && sleep 2 && sudo systemctl is-active appletv-alexa.service"

# Tail live Alexa & Apple TV logs
ssh rpi "journalctl -u appletv-alexa -n 40 --no-pager"

# Health check
ssh rpi "curl -fsS http://127.0.0.1:8080/health"
```

Refer to `SKILLS.md` for interactive/manual setup workflows (PIN pairing, YouTube TV code, Alexa Developer Console, Routines, and backups).
