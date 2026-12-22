# SKILLS.md — Manual & Interactive Runbooks (appletv-alexa)

Step-by-step procedures for every interactive, physical-TV, or Amazon Console workflow.

---

## Skill 1: Pair Raspberry Pi with Apple TV (Companion + AirPlay)

Requires looking at your TV screen to read two 4-digit PINs.

1. If multicast mDNS doesn't find your Apple TV automatically (common when both `eth0` and `wlan0` are active), find its IP via Avahi:
   ```bash
   ssh rpi "avahi-browse -r -t _companion-link._tcp"
   ```
2. Run the interactive pairing script:
   ```bash
   ssh -t rpi "~/appletv-alexa/.venv/bin/python ~/appletv-alexa/pair_atv.py --host <APPLE_TV_IP>"
   ```
3. Enter the first **4-digit PIN** shown on the TV for **Companion** (power, apps, remote).
4. Enter the second **4-digit PIN** shown on the TV for **AirPlay**.
5. Verify both `~/appletv-alexa/atv_config.json` (`0600`) and `~/appletv-alexa/installed_apps.json` were created.

---

## Skill 2: Pair Native YouTube App via "Link with TV Code"

Enables playing specific YouTube videos and playlists inside the native Apple TV YouTube app (preserving YouTube Premium & Autoplay).

1. Open the **YouTube** app on your Apple TV (signed into your preferred profile).
2. Navigate to **Settings** (left sidebar) → **Link with TV code**.
3. Run on the Pi with the 12-digit code shown on screen:
   ```bash
   ssh rpi "~/appletv-alexa/.venv/bin/python ~/appletv-alexa/pair_youtube.py <12_DIGIT_CODE>"
   ```
4. Back out of the Settings screen on the TV to the YouTube home screen (YouTube ignores cast commands while the Link with TV code screen is open).
5. Credentials are saved to `~/appletv-alexa/yt_lounge.json` (`0600`) with an auto-refreshing token.

---

## Skill 3: Create & Configure the Custom Alexa Skill

### Option A: Alexa Developer Console (Browser, ~2 minutes)
1. Sign in at **https://developer.amazon.com/alexa/console/ask** using the **same Amazon account** linked to your Echo device.
2. **Create Skill:**
   - **Name:** `My TV`
   - **Primary locale:** `English (UK)` *(match your Echo device language)*
   - **Experience / Model:** `Other` → **Custom** → enable **Sync Locales**
   - **Hosting:** **Provision your own** *(no AWS required)*
   - **Template:** **Start from Scratch**
3. **Upload Voice Model:**
   - Left sidebar → **Interaction Model → JSON Editor**
   - Drag & drop `skill-package/interactionModels/custom/en-GB.json`
   - Click **Save** → **Build Skill** (wait for *Build Successful*)
4. **Set HTTPS Endpoint:**
   - Left sidebar → **Endpoint** → select **HTTPS**
   - **Default Region URI:** `https://<YOUR_TAILSCALE_DOMAIN>/alexa`
   - **SSL certificate type:** *"My development endpoint is a sub-domain of a domain that has a wildcard certificate from a certificate authority"*
   - Click **Save**
   - Copy **Your Skill ID** (`amzn1.ask.skill....`) and save it into `~/appletv-alexa/skill_config.json` on the Pi so requests from any other skill are rejected with `403`.
5. **Enable on your Echo:**
   - Top bar → **Test** tab → switch **"Skill testing is enabled in:"** from `Off` → **`Development`**.
   - In the Alexa phone app (**More → Skills & Games → Your Skills → Dev**), confirm **My TV** shows as **Enabled**.

### Option B: ASK CLI (`ask deploy`)
1. Install ASK CLI (`npm install -g ask-cli`) and run `ask configure` once.
2. Update `uri` in `skill-package/skill.json` (locally, without committing your domain) and deploy with `ask deploy`.

> **Alexa+ Note:** On Alexa+, avoid invocation names containing `"TV"` or `"home cinema"` (Amazon's built-in TV/Home Theater handlers intercept them). Use a distinct name like `apple box` and include the word `skill` in one-shot invocations (`tell the apple box skill to ...`).

---

## Skill 4: Configure Natural Alexa Routines (Alexa Phone App)

Amazon does not provide an API for personal Routines—configure them once in **Alexa app → More → Routines → `+`** (set **From:** *The device you speak to*):

| Routine Trigger (*When you say...*) | Custom Action (*Alexa Will → Custom*) | Behavior |
|---|---|---|
| `turn on apple tv` | `tell the apple box skill to turn on` | Wakes Apple TV & TV |
| `turn off apple tv` | `tell the apple box skill to turn off` | Sleeps Apple TV & TV |
| `open youtube on tv` | `tell the apple box skill to open youtube` | Opens YouTube (no prompt) |
| `open netflix on tv` | `tell the apple box skill to open netflix` | Opens Netflix (no prompt) |
| `open disney on tv` | `tell the apple box skill to open disney plus` | Opens Disney+ (no prompt) |
| `play youtube on tv` | `tell the apple box skill to play a video on youtube` | Asks *"Which video?"* → plays in native YouTube |
| `play netflix on tv` | `tell the apple box skill to play a show on netflix` | Asks *"Which show?"* → opens & plays in Netflix |
| `play disney on tv` | `tell the apple box skill to play a show on disney plus` | Asks *"Which show?"* → opens & plays in Disney+ |
| `tv volume up` | `tell the apple box skill volume up` | Volume +2 |
| `tv volume down` | `tell the apple box skill volume down` | Volume -2 |
| `pause tv` | `tell the apple box skill pause` | Pauses playback |
| `resume tv` | `tell the apple box skill resume` | Resumes playback |

*(Tip: Enable **Brief Mode** under Alexa app → More → Settings → Voice Responses to minimize Alexa's extra chatter.)*

---

## Skill 5: Backup & Restore Secrets (Zero Re-Pairing After SD Wipe)

Back up these 4 small JSON files from `~/appletv-alexa/` into a password manager (e.g. Bitwarden / 1Password):
- `atv_config.json`
- `yt_lounge.json`
- `skill_config.json`
- `favorites.json`

To restore on a fresh Pi after running `deploy/install.sh`:
```bash
# Copy backed-up JSON files into ~/appletv-alexa/ and tighten permissions:
chmod 600 ~/appletv-alexa/atv_config.json ~/appletv-alexa/yt_lounge.json
sudo systemctl restart appletv-alexa.service
```
