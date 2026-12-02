[English](README.md) | [Русский](README.ru.md)

# God of War Ragnarök (PC) — DualSense Controller Speaker Fix

Restores the **DualSense / DualSense Edge controller speaker** in *God of War Ragnarök* on PC — working over **USB-C** out of the box, or wirelessly over **Bluetooth** with [DSX v3](https://store.steampowered.com/app/1812620/DSX/).

## Why the controller speaker is silent on PC

All DualSense speaker buses, aux sends, and audio assets are still present inside the PC Wwise soundbanks (`exec\wad\pc_le\soundbanks\*.sbp`), including the wolf sled jingles, low-health stingers, Verdandi whispers, and Helios banter in *Valhalla*. The speaker stays silent on PC because of **three bugs left over from the PS5 port**:

1. **`init.sbp` (Wwise 2021.1 / v140):** The `Controller_Speaker` audio device is still configured with the PS5-only `AudioDevice` sink plugin (`0x00B30007`) instead of Windows `System` (`0x00AE0007`), and its parent bus `spk_top` points to `System` instead of `Controller_Speaker`.
2. **`GoWR.exe`:** Calls `AK::SoundEngine::AddOutput("Controller_Speaker", idDevice = 0)`. With `idDevice = 0`, Wwise routes the output to your default Windows playback device (speakers/headphones) rather than the DualSense WASAPI endpoint.
3. **DualSense USB HID output path (native USB-C without DSX):** Windows boots DualSense with `OUTPUT_PATH_SEL = 0` — audio on channels 1–2 goes to the **3.5mm headphone jack only**, with the onboard speaker muted. DSX automatically sends a HID Output Report to enable the speaker; without DSX the speaker stays silent even though audio *is* reaching the DualSense. **v1.1.0 fixes this automatically** via a pure-Python `ctypes` HID report (zero extra dependencies).

> **DualSense USB audio architecture:** When connected via USB-C, DualSense registers in Windows as a **4.0 Quadraphonic** device. Channels 1–2 (FL/FR) feed the audio DAC that drives both the 3.5mm headphone jack and the onboard speaker (selected by `OUTPUT_PATH_SEL` in the HID report). Channels 3–4 (BL/BR) drive the **haptic actuators / voice coils** (rumble & adaptive triggers) — they are *not* the onboard speaker, even though they vibrate audibly during the Windows speaker test.

This patch fixes all three:
- **`patch_bank.py`** patches `init.sbp` (also locking `Controller_Speaker` to `2.0 Stereo` so surround audio never bleeds into DualSense haptics channels 3–4) and lets you choose between pure vanilla, native + developer-forgotten sounds, or an expanded HUD & Odin's Ravens pack. Every modified `.sbp` gets an automatic `.sbp.orig` backup.
- **`launch.py`** dynamically scans `GoWR.exe` for the `AddOutput("Controller_Speaker", idDevice=0)` call site, starts the process suspended, injects your DualSense endpoint's Wwise FNV-1 ID into `AkOutputSettings.idDevice` in memory, and resumes the game. **`GoWR.exe` on disk is never modified.** For native USB-C, it also sends a DualSense HID Output Report 0x02 to enable the onboard speaker.

---

## Choose Your Sound Pack

| Command | Mode | What plays through the DualSense speaker |
|---|---|---|
| `python patch_bank.py` | **Default (Recommended)** | All **7 native active groups** + **4 developer-forgotten sounds** (Hacksilver pickup, low-health pulse loop, and 2 extra Helios lines in *Valhalla* that already point to the speaker AuxBus in the shipped banks but had `bOverrideUserAuxSends` left off). |
| `python patch_bank.py --native-strict` | **Pure Vanilla** | Patches **only `init.sbp`** — strictly the 7 groups left active in the shipped PC banks. |
| `python patch_bank.py --extra` | **Native + Forgotten + Curated Pack** | Everything above **plus 27 subtle, clipping-free sounds** (`-7.0` to `-9.5 dB`): runic/relic/rage readiness, arrow switching, block burst, resurrection cues, loot rarity chimes, compass pin, and Odin's Raven shatter. |
| `python patch_bank.py --check` | **Inspect** | Prints current patch state and `.sbp.orig` backups. |
| `python patch_bank.py --restore` | **Uninstall** | Restores every patched `.sbp` file byte-for-byte from `.sbp.orig`. |

You can freely switch presets at any time — excluded banks are automatically restored from their `.sbp.orig` backups.

<details>
<summary><b>Full list of sounds (Native, Developer-Forgotten, and --extra)</b></summary>

### 1. Native active groups (all modes, including `--native-strict`)
| Bank | Sounds |
|---|---|
| `glb_perm.sbp` | Controller Speaker volume slider tick in Settings (`SND_UX_Menu_Volume_Slider_Tick_Controller_Speaker`) |
| `veh_wolf_sled.sbp` | Wolf sled harness jingles & bells (33 sounds) |
| `glb_perm.sbp` | Kratos low-health / death / resurrection stingers |
| `char_yak.sbp` | Yak riding saddle loop |
| `gpm_haptics.sbp`, `lvl_muspl_poi_forge_quake.sbp` | Gameplay quake / haptics events (5) and Muspelheim forge sword drops (8) |
| `*/vo_verdandi_level_banter.sbp` | Verdandi wisps whispers (6 lines, localized) |
| `*/vo_helios_dlc.sbp` | Helios head banter & chuckles in *Valhalla* DLC (9 lines, localized) |

### 2. Developer-forgotten sounds (enabled by default & `--extra`)
These nodes already have a `Controller_Speaker` AuxBus wired in the shipped PC soundbanks (`bHasAux = 1`), but `bOverrideUserAuxSends` was left `0`:
- `glb_perm.sbp`: `UX_HUD_Item_Notification_Hacksilver` (Hacksilver pickup chime)
- `glb_perm.sbp`: `UX_Health_Kratos_Low_Health_LP` (Kratos low-health heartbeat loop)
- `*/vo_helios_dlc.sbp` (all 13 language banks): `vo_int9dlc_lvl_val_pmd_main_s325_011_heo` & `_012_heo` (2 extra Helios lines in *Valhalla*)

*(Note: `char_realm_runner_shared.sbp` also contains 436 Gradungr sounds with `bHasAux=1, bOverride=0` — intentionally left off.)*

### 3. Curated HUD & Odin's Ravens pack (opt-in `--extra`)
Calibrated to `-7.0 .. -9.5 dB` to match native wolf-sled peaks (`~0.10–0.25`) without DualSense speaker clipping or distortion:
- **Combat & Abilities (`glb_perm.sbp`):** runic / relic / companion / revolver ready cues, cooldown refresh, Spartan Rage filled & Rage activation, block burst (Kratos & Atreus), resurrection death-save & revive.
- **Arrows (`glb_perm.sbp`, `atreus_shared.sbp`):** arrow type switch (Sonic / Hex), companion special arrow ready, Atreus parry counter.
- **Loot & World (`glb_perm.sbp`, `loot_odins_ravens.sbp`):** health/rage shard & item pickups, Rare / Epic / Legendary item notifications, compass pin set/unset, Odin's Raven shatter.

</details>

---

## Requirements

- **Windows 10 / 11**
- **DualSense** or **DualSense Edge** controller:
  - **USB-C wired:** works out of the box, no third-party controller apps needed (`launch.py` continuously keeps the DualSense HID speaker route active across title-screen init, USB reconnects, and DualSense Edge profile switches).
  - **Bluetooth wireless:** works with [DSX v3](https://store.steampowered.com/app/1812620/DSX/) (Virtual DualSense Emulation + Audio Passthrough) or **DS5 Untethered** (Windows does not expose the DualSense USB Audio device over standard Bluetooth).
- **Python 3.10+** ([python.org](https://www.python.org/downloads/) — check *"Add Python to PATH"* during install).

---

## Quick Start (USB-C Wired)

### 1. Download & install dependency
Clone this repository (or download & extract the ZIP) to a permanent folder, e.g. `C:\Tools\gowr-dualsense-speaker`, then open a terminal in that folder:

```powershell
pip install -r requirements.txt
```

*(Only `lz4` is required. Optional `pycaw` + `comtypes` enable speaker peak logging in `launch.log` and the standalone `meter.py` monitor.)*

### 2. Patch the soundbanks
Pick one mode (`patch_bank.py` auto-detects your Steam library):

```powershell
# Recommended: native + 4 developer-forgotten sounds
python patch_bank.py

# Or with the curated HUD & Odin's Ravens pack
python patch_bank.py --extra

# Or strictly init.sbp only (pure vanilla)
python patch_bank.py --native-strict
```

If your game is installed outside Steam or auto-detection fails, pass `--game-dir`:

```powershell
python patch_bank.py --game-dir "D:\Games\God of War Ragnarok"
```

### 3. Configure Steam Launch Options & Controller
1. Find your `pythonw.exe` path in PowerShell (`pythonw.exe` avoids flashing a console window):
   ```powershell
   where.exe pythonw
   ```
2. In Steam, right-click **God of War Ragnarök → Properties → General → Launch Options** and paste (using your actual paths):
   ```text
   "C:\Path\To\pythonw.exe" "C:\Tools\gowr-dualsense-speaker\launch.py" %command%
   ```
3. In the same **Properties** window, open **Controller** and set **Override for God of War Ragnarök** to **Disable Steam Input**.
4. Make sure the DualSense playback device is **enabled and not muted** in Windows (`Win+R` → `mmsys.cpl` → Playback tab → *Speakers (DualSense Wireless Controller)*). Keep your headphones/speakers as the **Default Device** — do **not** set DualSense as default.
5. Launch the game and test right away: open **Settings → Audio** and move the **Controller Speaker** volume slider — you should immediately hear ticks coming out of the DualSense!

### Optional: Route to any Windows audio device (`--list-devices` / `--device`)

You can route the Controller Speaker to **any active Windows audio output** (desktop speakers, USB DAC, virtual cable, etc.) instead of a DualSense:

```powershell
# See all active output devices with their wwise_id
python launch.py --list-devices

# Route to a specific device (case-insensitive substring match)
"C:\Path\To\pythonw.exe" "C:\Tools\gowr-dualsense-speaker\launch.py" --device "Realtek" %command%
"C:\Path\To\pythonw.exe" "C:\Tools\gowr-dualsense-speaker\launch.py" --device "DualSense" %command%
```

`--device` matching order: exact endpoint ID → substring of `"Name (Device)"` → name → device name. If not found, the game launches untouched and available device names are logged to `launch.log`.

**`--no-hid-route`** — skip the automatic DualSense HID speaker report (useful if you manage HID routing yourself or via DSX):
```text
"C:\Path\To\pythonw.exe" "C:\Tools\gowr-dualsense-speaker\launch.py" --no-hid-route %command%
```

---

## Wireless Setup (Bluetooth + DSX v3)

Over Bluetooth, Windows only sees DualSense as an HID gamepad and does not create its 4-channel USB Audio endpoint. **DSX v3** solves this by creating a virtual USB DualSense (bringing back speaker, haptics, and adaptive triggers wirelessly).

### Option A: Manual DSX launch
Just start DSX before launching *God of War Ragnarök*. `launch.py` automatically detects the virtual DualSense audio endpoint and patches the game.

### Option B: Zero-click UAC-free DSX auto-start & soft-stop (Recommended for BT)
If you only want DSX running while playing DualSense-speaker games — with zero UAC popups and clean HidHide teardown on exit:

1. In DSX v3, configure **Virtual DualSense Emulation** + **HidHide** + **Audio Passthrough** once and verify it works manually, then **close DSX**.
2. Run the one-time setup script in PowerShell:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\dsx\setup_dsx_autolaunch.ps1
   ```
   Accept the single UAC prompt. This registers two Windows Task Scheduler tasks (`DSX_Elevated_Start` and `DSX_Elevated_Stop`, `RunLevel=Highest`, executable by your user account without UAC) and enables `start_in_background` in DSX v3 settings.
3. Launch *God of War Ragnarök* normally from Steam via `launch.py`:
   - If your DualSense is off, the game starts immediately without DSX.
   - If DualSense is connected via USB-C, the existing endpoint is used directly without DSX.
   - If DualSense is connected via Bluetooth, `launch.py` silently starts elevated DSX, waits for the virtual audio endpoint + HidHide, patches `GoWR.exe`, and softly closes DSX via `WM_CLOSE` when you exit the game (so HidHide turns off cleanly).

> **Bonus for other PC games (`dsx\dsx_wrap.py`):**
> You can reuse the same zero-click DSX auto-start/stop for games that already have working native DualSense speaker/haptics on PC (*Marvel's Spider-Man 2*, *Silent Hill 2 Remake*, *Death Stranding*, *Returnal*, *The Last of Us Part I & II*):
> ```text
> "C:\Path\To\pythonw.exe" "C:\Tools\gowr-dualsense-speaker\dsx\dsx_wrap.py" %command%
> ```

---

## Troubleshooting

### Controller stops responding in-game (especially with DSX or gaming mice)
If the speaker works but buttons/sticks stop responding inside *God of War Ragnarök*, check **all three** Steam settings:
1. **Per-game:** Steam → *God of War Ragnarök* → Properties → Controller → **Disable Steam Input**.
2. **Global Generic Controllers:** Steam → **Settings → Controller** → disable **"Enable Steam Input for generic controllers"**.
   *Why:* Gaming mice with an integrated HID thumbstick/joystick (such as **ASUS ROG Chakram**) cause Steam's `gameoverlayrenderer64.dll` XInput hook to inject virtual Xbox controllers that hijack Player 1.
3. **Global PlayStation Support:** Steam → **Settings → Controller → PlayStation Controller Support** → set to **Disabled** (or *Enabled in games w/o support*) so `ISteamInput` doesn't grab DualSense with an empty binding profile.

### No sound from the DualSense speaker
- Open `launch.log` next to `launch.py`. A healthy USB-C launch (v1.1.0+) logs:
  ```text
  endpoint: ... | DualSense Wireless Controller | {0.0.0.00000000}.{...} -> wwise_id=...
  DualSense HID PID=0CE6: speaker route enabled (rpt=48B, audio_ctrl=0x30)
  patched OK (base=0x..., site=0x..., cave=0x...)
  ```
- If `launch.log` says `DualSense audio endpoint not found`: make sure the DualSense playback device is **Enabled** in `mmsys.cpl` (for Bluetooth, DSX v3 Audio Passthrough must be active).
- If you hear audio **only from the 3.5mm jack** but not the onboard speaker on USB-C: the HID route may have been suppressed. Check `launch.log` for `HID` lines. You can remove `--no-hid-route` if present, or verify DSX is not interfering.
- Check the in-game **Settings → Audio → Controller Speaker** volume slider (and Windows playback volume for the DualSense device).
- Optionally install `pip install pycaw comtypes` and run `python meter.py 60` while playing to see real-time peak meters. Activity on **ch 1–2** means audio is hitting the speaker/DAC path; activity on **ch 3–4** is haptics (voice coils), not the speaker.

### Temporary bypass, game updates & uninstall
- **Temporary bypass:** create an empty file named `nopatch` next to `launch.py` — the game will launch completely untouched.
- **Game updates:** `launch.py` finds the `AddOutput("Controller_Speaker")` call site dynamically via PE pattern scanning rather than hardcoded offsets. If a major update ever changes the layout, it safely launches untouched and logs a message. If Steam verifies/overwrites soundbanks, delete old `.sbp.orig` backups first if the banks changed, then re-run `python patch_bank.py`.
- **Full uninstall:** run `python patch_bank.py --restore` and remove the Steam Launch Options. (If you set up DSX tasks, remove `DSX_Elevated_Start` and `DSX_Elevated_Stop` in Task Scheduler.)

---

## Technical Notes & Safety

- **Zero binary disk modifications:** `GoWR.exe` is never modified on disk; the 15-byte code cave only runs in memory for the current session.
- **No copyrighted assets:** This repository contains only open-source Python and PowerShell scripts — no game soundbanks, audio files, or binaries.
- **Reversible:** Every touched `.sbp` file is backed up to `.sbp.orig` before its first modification and verified via LZ4 frame round-trip decompression.
- **DualSense USB-C HID speaker routing (v1.1.1):** `launch.py` sends a minimal USB HID Output Report `0x02` to the DualSense gamepad interface (`FILE_SHARE_READ | FILE_SHARE_WRITE` — never exclusive). Only audio fields are enabled: `valid_flag0=0xA0` (speaker volume + audio control), `valid_flag1=0x80` (audio_control2), `speaker_volume=0x64` (100%), `audio_control=0x30` (OUTPUT_PATH_SEL=3: route R-channel to onboard speaker), and `audio_control2=0x02` (+6 dB preamp). All motor, adaptive-trigger, LED, and mic valid bits are explicitly zero — those subsystems are completely untouched. The report is sent once before game start and silently re-asserted every 3 seconds while `GoWR.exe` runs so the onboard speaker survives title-screen pad init, USB reconnects, and DualSense Edge profile switches.

## Support

This fix is free and open-source (MIT). If it brought your DualSense speaker back to life and you'd like to buy me a coffee:

- **Ko-fi (PayPal / cards):** <https://ko-fi.com/alexsander720>
- **Patreon:** <https://patreon.com/alexsander720>
- **monobank jar:** <https://send.monobank.ua/jar/3zsHTXdRbt> · jar card `4874 1000 3320 3608`
- **USDT · TRC20 (Tron):** `TKhmtVEnuU5w73YMPT8adh7t3VZKJUUxmC`
- **USDT · BEP20 (BNB Smart Chain):** `0xDC0c682922bF3194693774743fBB3fd20E7754c3`

## License

[MIT](LICENSE)
