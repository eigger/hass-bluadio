<!-- hass-standards:header:start -->
# Bluadio

Manage Bluetooth speakers through Bluadio proxies in Home Assistant.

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

Play Home Assistant music and speech on Bluetooth speakers or wired outputs. You need:

- **Home Assistant:** 2026.8.0 or later, with an internal URL the proxy can reach.
- **Proxy:** a separate host running the [Bluadio service](https://github.com/eigger/bluadio) with a wired output or a Classic Bluetooth A2DP adapter. A BLE proxy cannot send speaker audio.

MQTT, ESPHome and Music Assistant are not needed.

**Tested on real hardware with one setup:** a Divoom DitooPro was paired and played audio through a Raspberry Pi. Other speakers, several proxies and long-running playback have only been tested with simulated devices or not at all.

## Installation

<!-- hass-standards:installation:start -->
[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=eigger&repository=hass-bluadio&category=integration)
<!-- hass-standards:installation:end -->

1. Install the [Bluadio service](https://github.com/eigger/bluadio#first-run) on the audio host. Keep the address, fingerprint and code it shows.
2. Add this repository to HACS with the button above and download the latest version.
3. Restart Home Assistant.

<a id="proxy-registration"></a>

## Register a proxy

1. Go to **Settings → Devices & services**. A discovered proxy is listed by address: select **Add** on it. Otherwise select **Add integration → Bluadio** and enter its HTTPS address.
2. Check the fingerprint against the one shown on the host, then enter the one-time code. Never share the code or your Home Assistant storage.
3. Codes expire after 10 minutes. If it fails, run `~/.local/bin/bluadio enroll` on the host for a new code.

To add more proxies, use their discovery cards or **Add proxy** on the Bluadio integration page. All proxies share one integration.

### Add a deleted proxy again

1. Run `~/.local/bin/bluadio enroll` in a terminal on the proxy to get a new one-time code.
2. In HA, select **Settings → Devices & services → Bluadio → Add proxy**. If you deleted the integration entry too, select **Add integration → Bluadio**.
3. Verify the HTTPS address and SHA-256 certificate fingerprint against the proxy’s output and enter the new code.
4. To reconnect a speaker through this proxy, put it in pairing mode and select **Add speaker**. For an existing speaker, choose the option to connect it through this proxy too.

## Add a speaker

**Wired outputs** require support in both the service and integration. In Bluadio → **Add speaker**, select a USB DAC, AUX or HDMI output and choose **Create**. Each output gets its own media player. Removing a registration leaves host audio settings intact.

Run `wpctl status` as the service user on the proxy and check Audio → Sinks. Only active profiles with distinct PipeWire outputs appear. Jacks sharing an output cannot be selected separately, and unplugging an AUX cable may leave the output visible. Reconnect a USB DAC to the same port to restore the existing player if the output identity is unchanged. Restart playback manually. Wired outputs have been tested with simulated devices.

**Bluetooth speakers**

1. Put the speaker in **pairing mode** and disconnect it from your phone or TV.
2. On the Bluadio integration page, select **Add speaker**. All responding proxies scan for up to 30 seconds and list speakers as they are found, including speakers already paired on a proxy (**already paired**). If the list is missing, reload the page or restart the app.
3. Choose your speaker and select **Create**, during or after the scan. **Create** authorizes pairing and verifies an audio connection before adding the speaker; scanning alone does not. **Stop** keeps the list, and **Scan again** searches once more. Do not wait long, because proxies soon forget unpaired devices.

A device marked **not confirmed as a speaker** is checked while pairing and is not added if it cannot play audio. Speakers that ask for a PIN are not supported.

## Play

Lower the volume first. On the **Media** page, select the speaker at the bottom and choose a file. For speech, use the `tts.speak` action in an automation with the speaker as the media player. Only media served by Home Assistant plays; internet radio and other external sources do not.

- **Stop:** Home Assistant shows no Stop button. Go to **Settings → Tools → Actions** and run `media_player.media_stop` on the player.
- **Unclear result:** reconnect the original proxy and stop before trying again. Repeating a request can play audio twice.
- **Seek:** use the progress bar (service 0.4.0 or later). If that part is no longer held, choose a point closer to the current position.
- **Queue:** `media_player.play_media` accepts `enqueue`: `replace` starts a new list, `play` plays now and keeps the list, `add` appends and `next` inserts after the current track. `extra` can hold `title`, `artist`, `album_name`, `playlist` and `thumb` (a `/local/` image). Stopping or reloading clears the list.
- **Service 0.5.0 or later:** `add`, `next`, repeat, shuffle, automatic advance, sound modes (Flat, Voice, Bass) and announcements (up to 120 seconds) that pause music and then restore it. Paused music stays paused. Volume, mute, pause or resume interrupts an announcement; stop or a new track cancels the restore.
- **Switching speakers on one adapter:** stop the first, then play on the other.

## Bluadio actions

Admins can search for Bluadio in **Developer tools → Actions** and select one device. Use the HA device ID in scripts. Scan, list and diagnosis require a response variable.

| Action | Device | Behavior |
| --- | --- | --- |
| `bluadio.scan` | Proxy | Returns `candidates` after about 30 seconds. |
| `bluadio.pair` | Proxy | Verify the name and address suffix, then supply the `candidate_id` from that proxy’s scan. Scan again if it expires. |
| `bluadio.list_speakers` | Proxy | Returns registered `speakers` with names and HA device IDs. |
| `bluadio.diagnose` | Proxy | Returns `online` and, when connected, version, adapter status, speaker count and error codes. |
| `bluadio.test` | Speaker | Requests a two-second tone at current volume. Active playback requires announcement support. |
| `bluadio.remove` | Speaker | Requests removal and unpairing on **all proxies**. Offline routes are cleaned up on reconnect. Register again to restore the speaker. |

```yaml
action: bluadio.scan
data:
  device_id: "YOUR_PROXY_DEVICE_ID"
response_variable: scan_result
```

## Manage

- **Rename, keep connected or pin:** toggle **Keep Bluetooth connected** under **Configuration** on the speaker's device page, or select the gear on **Speakers** and choose the speaker. **Keep Bluetooth connected** is on by default so idle speakers stay awake and respond faster; turn it off to disconnect and share the speaker with other devices. Multi-proxy speakers stay connected only when pinned to one proxy. A pinned speaker plays only when that proxy is available. The same form sets a preferred proxy or removes the connection through one proxy.
- **See or change a speaker's proxy:** if only one proxy can play a speaker, its device page shows it as connected through that proxy. With two or more, choose **Automatic** or one proxy under **Configuration → Proxy**. It cannot be changed during playback.
- **Check the state:** see **Diagnostic** on the device page. Speakers show **Bluetooth connection** (the `proxy` attribute names the proxy) and **Last error**. Proxies show **Status**, **Address**, **Bluetooth adapter** and **Speaker in use**. With service 0.7.0 or older, a speaker switched off while idle may still appear connected.
- **Use another proxy too:** select **Add speaker** again and choose the entry that says it also connects the existing speaker. The `proxy` attribute shows the proxy in use.
- **New address or certificate:** select **Reconfigure** on the integration, or the gear on **Proxies**, and enter the current address, fingerprint and new code shown by `~/.local/bin/bluadio enroll`. Speakers are kept.

## Update

1. Back up Home Assistant and stop playback.
2. Update the integration in HACS and restart. Do this first if a release is incompatible.
3. Install service updates from each proxy’s update entity (standalone installations). If a new version is shown without an **Install** button, the service is older than 0.3.1: run `~/.local/bin/bluadio update` on the proxy once.

To check for a new service at once (service 0.6.0 or later), run `homeassistant.update_entity` on the update entity. If its `check_status` is `failed`, check the proxy’s internet connection.

## Troubleshooting

- **Update result:** `rolled_back` in `update_status` means the previous version was restored. For `failed` or `unknown`, reconnect the proxy and check the installed version and result on the host before trying again.
- **Session records were lost** (for example after restoring a backup): reconnect every proxy registered for the speaker. If one cannot be recovered, restore a backup made before the error first appeared, while the speaker was not playing. An unreachable proxy cannot be skipped.
- **Restoring a backup:** first shut down the original Home Assistant and confirm all outputs have stopped; power off any proxy you cannot check. Never run two instances from the same backup.

## Remove

- **Speaker:** open its device page and select **Delete** from the device menu. It is removed from every proxy and unpaired if Home Assistant created the pairing (pre-existing OS pairings are kept); offline proxies are cleaned when they respond again.
- **Proxy:** unpin speakers from it first. Keep it on, stop playback, and select **Delete** on its device page. Speakers without another proxy stay unavailable until added again. For the last proxy, remove the integration.
- **Integration:** delete the integration entry, then remove it in HACS and restart. If a proxy was offline, run `~/.local/bin/bluadio revoke` on it. The service stays installed.

Deleting a **Proxies** or **Speakers** group does not delete devices: the registrations are kept and the group is created again. If devices stay missing, stop playback and reload the integration.

[Development and verification](CONTRIBUTING.md) · [Security](SECURITY.md) · [Changes](CHANGELOG.md) · [GitHub Sponsors](https://github.com/sponsors/eigger)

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
