<!-- hass-standards:header:start -->
# Bluadio

Play Home Assistant music and announcements on Bluetooth speakers or wired outputs through a Bluadio proxy.

**English** | [한국어](README.ko.md)

<!-- hass-standards:badges:start -->
[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5?style=flat)](#installation)
[![Home Assistant minimum](https://img.shields.io/badge/HA-%E2%89%A5%202026.8.0-41BDF5?style=flat)](hacs.json)
[![Tests](https://img.shields.io/github/actions/workflow/status/eigger/hass-bluadio/tests.yml?branch=main&style=flat&label=Tests)](https://github.com/eigger/hass-bluadio/actions/workflows/tests.yml)
[![Validate](https://img.shields.io/github/actions/workflow/status/eigger/hass-bluadio/validate.yml?branch=main&style=flat&label=Validate)](https://github.com/eigger/hass-bluadio/actions/workflows/validate.yml)
[![License](https://img.shields.io/github/license/eigger/hass-bluadio?style=flat)](LICENSE)
[![Downloads](https://img.shields.io/github/downloads/eigger/hass-bluadio/latest/total?style=flat&color=41BDF5&label=Downloads)](https://github.com/eigger/hass-bluadio/releases)
<!-- hass-standards:badges:end -->
<!-- hass-standards:header:end -->

During development, update the Bluadio service first, then the Home Assistant integration. This guide covers current features. Version-specific compatibility and migration guidance will start with the first stable release.

## Requirements

- **Home Assistant:** 2026.8.0 or later, with an internal URL the proxy can reach.
- **Proxy:** a separate host running the [Bluadio service](https://github.com/eigger/bluadio) with a wired output or a Classic Bluetooth A2DP adapter. A BLE proxy cannot send speaker audio.
- **Network:** connect the proxy by Ethernet where possible. Boards such as the Raspberry Pi use one chip for Wi-Fi and Bluetooth, so playback over Wi-Fi can stall or stop. If you must use Wi-Fi, prefer 5 GHz.

## Installation

<!-- hass-standards:installation:start -->
[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=eigger&repository=hass-bluadio&category=integration)
<!-- hass-standards:installation:end -->

1. Install the [Bluadio service](https://github.com/eigger/bluadio#first-run) on the audio host. Keep the address, fingerprint and code it shows.
2. Add this repository to HACS with the button above and download Bluadio.
3. Restart Home Assistant.

<a id="proxy-registration"></a>

## Register a proxy

1. Go to **Settings → Devices & services**. A discovered proxy is listed by its ID and address: select **Add** on it. Otherwise select **Add integration → Bluadio** and enter its HTTPS address.
2. Check the fingerprint against the one shown on the host, then enter the one-time code. Never share the code or your Home Assistant storage.
3. Codes expire after 10 minutes. If it fails, run `~/.local/bin/bluadio enroll` on the host for a new code.

To add more proxies, use their discovery cards or **Add proxy** on the Bluadio integration page. All proxies share one integration.

## Add an audio or input device

Devices are grouped under **Proxies**, **Audio devices** and **Input devices**.

- **Audio devices** — Select **Add audio device** for speakers, headsets, microphones and wired outputs (USB DAC, AUX or HDMI). Put Bluetooth devices in pairing mode, select a device from the live scan list, and confirm **Use as speaker**, **Add Bluetooth features**, or both. Wired outputs and audio-only proxies register immediately after confirmation. If a wired output is missing, check **Audio → Sinks** in `wpctl status` on the proxy.
- **Input devices** — Select **Add input device** for mice, trackballs, keyboards, remotes, gamepads and media controls. After pairing, review exclusions before saving. Keyboard input may include passwords. Relative movement is off by default.

If a previous registration is still pending, reopen the matching flow and choose **Check a previous registration**. Configure roles, HID approvals, learned buttons and Assist from the gear icon (**Configure**) on **Audio devices** or **Input devices**. On the device page, **Delete** also removes the pairing created by Bluadio. For standalone Bluetooth devices, use **Configure → device → Delete device but keep pairing** to keep it.

## Play

Lower the volume first. On the **Media** page, select the speaker at the bottom and choose a file. For speech, use the `tts.speak` action in an automation with the speaker as the media player. Only media served by Home Assistant plays; internet radio and other external sources do not.

To stop playback, run `media_player.media_stop` on the player under **Developer tools → Actions**.

**Unclear result:** reconnect the original proxy and stop before trying again. Repeating a request can play audio twice.

[Playback, audio settings, automations and troubleshooting](GUIDE.md)

## Optional Bluetooth proxy (experimental)

> [!WARNING]
> **Do not use the Bluetooth proxy over Wi-Fi.** On a Raspberry Pi connected by Wi-Fi and using its built-in Bluetooth, playing audio while scanning blocked the Pi's network connections and stopped playback after about 40 seconds. The cause is still being investigated. Use Ethernet instead: the same Raspberry Pi then played for over three minutes while scanning without an interruption. A user also reported substantial improvement after switching to Ethernet. Long sessions remain unverified. If playback stops, turn it off under **Configure** and start playback again.

Under **Settings → Devices & services → Bluadio → Configure**, you can optionally enable **Use Bluetooth proxy** per proxy (defaults to **off** for new and existing installs). Choose per-adapter roles (audio only, BLE only, both, or unused), automatic, active or passive scanning, and optional GATT access without registering addresses (1–8 slots per adapter, default 1). Turning the option off immediately removes remote scanners and stops service-owned BLE work without interrupting playback.

[Development and verification](CONTRIBUTING.md) · [Security](SECURITY.md) · [Changes](CHANGELOG.md) · [GitHub Sponsors](https://github.com/sponsors/eigger)

## Headset Assist and physical volume

For Assist on the same headset, explicitly allow headset profile switching in Assist settings. With a compatible proxy, a fully received, seekable track of at most 8 MiB can be paused and restored after the response; a track that was already paused stays paused. Other tracks require playback to be stopped first. If suspension fails, the player may remain paused: resume it yourself or stop playback and start Assist again. If output recovery fails, reconnect the original headset and use **Restore original output** when available; start playback yourself afterward. Check an unconfirmed recovery request on the proxy before retrying.

Enable **Sync physical volume** under **Audio devices → Configure → device → Device settings → Volume, buttons and inputs** (off by default). On a supported active Bluetooth output, Bluadio automatically applies device volume control whenever playback connects or starts (including after reconnection or a new session). Start at a low volume. Switching preserves the current gain; mute remains a separate player control. If a change cannot be confirmed, stop playback before starting a new session. Hardware volume sync and media buttons were tested by the user in Sendspin; automatic re-activation on reconnect/new playback has not yet been retested on real hardware.

Saving a new **Input device** enables standard keys, buttons, the D-pad and wheel. Use **Keys and buttons** to exclude controls. Enable mouse or trackball movement and analog gamepad axes separately. **Allowed key and button presses are logged in HA Activity.** Do not connect keyboards used for passwords. See [feature settings and diagnostics](GUIDE.md#feature-settings-and-diagnostics).

## Optional Sendspin automatic switching

Sendspin is **disabled by default** on both the proxy and Home Assistant and never auto-enables on upgrade. Under **Configure**, select **Sendspin automatic switching** on a supported proxy to register an approved server. Proxies reporting `sendspin_discovery` auto-discover `_sendspin-server._tcp.local.` servers (filling in IP, port, path, and server ID automatically) and can also probe a manually entered `ws://<IP>:8927/sendspin` URL to fetch and confirm the server ID. Then configure each speaker in **Audio devices → Configure → device → Device settings → Sendspin automatic switching** with a single approved route. Idle server connections hold no playback lease. While Sendspin is active, supported transport commands control the current group. Individual volume/mute and album artwork still target only that speaker. Proxies reporting `sendspin_local_announce` support local TTS and chime announcements over Sendspin audio with automatic ducking and volume restoration (pass `extra.announcement_mode: pause` to mute the music during the announcement). Output delay automatically uses BlueZ A2DP delay reporting when available (otherwise 25 ms estimated for wired sinks or 50 ms for Bluetooth) and is shown on the Sendspin diagnostic sensor. Disabling or removing Sendspin keeps existing Bluetooth pairings and Music Assistant entities intact.

When the approved receiver is connected and ready, individual volume and mute changes sync between Home Assistant and Music Assistant even while idle. Playback uses software gain by default. To link speaker buttons automatically, lower the volume and enable **Sync physical volume** in the device's **Device settings** (**Volume, buttons and inputs**). Mute stays in software. If `buffer_overflow` persists, stop playback, update the proxy and wait for the server to reconnect before playing again. Keep the Bluetooth pairing.

Muting the speaker stops an active local announcement. Unmuting does not replay it. If playback changes and cancels an announcement, check the current output and playback state before requesting another one.

Enabling Sendspin for an unpaired speaker immediately opens a one-time pairing token (`SP:...`, valid for five minutes); if it is already paired, the dialog completes directly. Unpaired speakers can also reopen **Pair with Sendspin server** in the audio menu. Copy the token and paste it into the speaker’s pairing prompt in Music Assistant: the dialog advances automatically when pairing completes (via push event from updated proxies or status polling on older ones) without needing to submit, and closing it keeps the token active for five minutes so you can finish pairing in the same tab. The Sendspin diagnostic sensor reports `paired` while connected to the approved server. The proxy clears the token as soon as pairing succeeds, expires, or disconnects. When disabling Sendspin offline, reconnect the proxy and confirm synchronization before removing it.

Preemption defaults to off. Group controls may affect other speakers. To switch sources manually, stop playback in the original app, wait for the speaker to become idle, then start in the other app. FLAC/Opus codecs and Sendspin Source remain deferred. On real hardware in Sendspin, the user confirmed long-duration playback worked without issues, along with hardware volume sync and media button controls (previous/next track, etc.); multi-proxy, BLE+A2DP 60-minute coexistence, microphone/Assist, and the new automatic physical volume sync re-activation behavior remain unverified. If a start request fails, check the connection between Home Assistant and the proxy and wait until the speaker is ready before trying again.

<!-- hass-standards:support:start -->
## Support

- [Issues](https://github.com/eigger/hass-bluadio/issues): Report bugs or request features.
<!-- hass-standards:support:end -->

<!-- hass-standards:related-projects:start -->
<!-- hass-standards:related-projects:end -->

<!-- hass-standards:license:start -->
## License

Released under the [MIT License](LICENSE).
<!-- hass-standards:license:end -->
