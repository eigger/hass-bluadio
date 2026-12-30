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

## Installation

**Tested on real hardware with one setup:** a Divoom DitooPro was paired and played audio through a Raspberry Pi. Other speakers, several proxies and long-running playback have only been tested with simulated devices or not at all.

1. Install the [Bluadio service](https://github.com/eigger/bluadio#first-run) on the audio host and keep the address, fingerprint and code it shows.
2. Add this repository to HACS with the button below and download the latest version.
3. Restart Home Assistant.

To test local sources instead, copy `custom_components/bluadio` to the Home Assistant config directory under `custom_components`, then restart.

Configure an internal Home Assistant URL. Under Settings → Devices & services → Add integration, select Bluadio. Enter the bridge address, SHA-256 fingerprint from its local installer and one-time code. If enrollment fails, verify the fingerprint locally and run `bluadio enroll` on the host. Never share the code or your HA storage.

To remove, delete the integration entry. If offline, run `bluadio revoke` locally. Remove the integration files and restart. The SBC service remains installed.

<!-- hass-standards:installation:start -->
[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=eigger&repository=hass-bluadio&category=integration)
<!-- hass-standards:installation:end -->


## Before pairing

Use Home Assistant 2026.8.0 or newer and a separate [Bluadio service](https://github.com/eigger/bluadio) on a host with a Classic Bluetooth A2DP adapter. A BLE proxy cannot send speaker audio. No MQTT, ESPHome or Music Assistant configuration is needed. We tested HTTPS integration and virtual speakers with service 0.1.0b1. Physical Bluetooth output remains unverified.

## Register and manage speakers

Back up HA before upgrading. Existing devices and entities move into **Proxies** and **Speakers** automatically. Proxies show a user name or address. Select the gear on **Proxies** to register one again.

1. Discovered proxies are listed by address. Select **Add** on the right one or enter its HTTPS address manually. Verify its fingerprint locally. Repeat for each proxy. All proxies share one integration entry.
2. Put the speaker in pairing mode and disconnect it from your phone or TV. Under **Settings → Devices & services → Bluadio**, select **Add speaker**. All responding proxies start scanning at once for up to 30 seconds, and each speaker appears in the list as soon as it is found. Choose it by name and address suffix and select **Create**, during the scan or after it. **Create** authorizes pairing. Scanning alone does not. **Stop** stops listing new finds and keeps the list. The proxy's own search still ends within 30 seconds. **Scan again** searches once more. Proxies soon forget a device that is not paired, so do not wait long. If nothing is found, the dialog says why. If the list does not appear after installing or updating, reload the page or restart the app. Some speakers do not say what they are before pairing. They are marked **not confirmed as a speaker** and checked while pairing. If the device cannot play audio, no speaker is added.
3. To reach a speaker through another proxy too, select **Add speaker** again and choose the entry that says it also connects the existing speaker. To change its name, pin a proxy or drop one of its proxies, select the gear on **Speakers** and choose the device. Short IDs distinguish identical names. Automatic selection keeps the active route. For new sessions it tries your preferred proxy, the last confirmed playing route, then the strongest available scan signal, breaking ties by proxy ID. A pinned proxy must be available.
4. Use the media player volume control before playback. On the **Media** page, select the speaker in the player list at the bottom and choose a file. Internet radio and other external sources cannot be played. For speech choose **Text-to-speech → Speak** in an automation, choose your TTS engine and select the player as output. Check that the proxy can reach Home Assistant's internal URL. To change speakers on the same adapter, stop the first one, then play on the other. The player’s `proxy` attribute shows which proxy it is connected through.
5. If the outcome is uncertain, restore connectivity to the original proxy and stop the session before trying again. Home Assistant shows no Stop button for this player. Open **Settings → Tools → Actions**, choose `media_player.media_stop`, select the player and run it. Older Home Assistant versions call this page **Developer tools**. Repeating a request can play audio twice.
6. If Bluadio reports that session records were lost, for example after restoring a backup, reconnect every proxy registered for that speaker. Playback is available once each proxy has been checked. If a proxy cannot be recovered, restore a Home Assistant backup made before this error first appeared, while the speaker was not playing. There is no option yet to discard an unreachable proxy.

With service 0.4.0 or later, use the progress bar to seek. If the proxy no longer holds that part of the track, choose a point closer to the current position. Changing tracks cancels pending seeks for the previous track. If the outcome is unclear, check the current track and position first. Service 0.4.0 can report a rejected seek as successful, so update both the proxy and the integration.

## Queue and announcements

Speaker discovery no longer sends pairing prompts. Open **Settings → Devices & services → Bluadio → Add speaker** to search and approve a speaker.

- Volume steps are 5%. Search defaults to playable audio in local HA media.
- For `media_player.play_media`, use `enqueue: replace` to start a list or `play` to play immediately and keep the list for previous/next navigation. Optional `extra` fields include `title`, `artist`, `album_name`, `playlist` and `thumb` (a /local/ image path).
- Update both components for `add` (append), `next` (insert after current), repeat, shuffle and automatic advance on normal completion. Clear playlist keeps the current track and disables repeat. Stop and reload discard the in-memory list.
- During playback, `tts.speak` or `announce: true` temporarily pauses music for up to 120 seconds. Paused music stays paused. Volume, mute, pause or resume interrupts speech. Stop or a new track cancels restoration.
- Choose Flat (default), Voice or Bass. If features are missing, update the active proxy. If playback stalls, check the proxy and next file, stop and select the desired track again.

## Maintenance

Before restoring a backup, shut down the original Home Assistant instance. Verify that all outputs have stopped. Power off any proxy you cannot check. Never run two instances from the same backup at once.

Back up Home Assistant before updating. Service updates require a standalone installation and a compatible release. Stop playback first. For an incompatible release, update the Home Assistant integration first.

Each proxy’s update entity shows the installed and latest service version and installs updates. If it has no **Install** button, the service is older than 0.3.1. Run `~/.local/bin/bluadio update` on the proxy once.

Services newer than 0.5.0 check for a new version every 6 hours. To check at once, run the `homeassistant.update_entity` action on the update entity. `last_checked` is the time of the last successful check (UTC). If `check_status` is `failed`, the last result is kept: check the proxy’s internet connection and run the action again. With service 0.5.0 or earlier it shows `unknown`.

Check the update entity’s `update_status` attribute. A result of `rolled_back` means the previous version was restored. For `failed` or `unknown`, reconnect the proxy and verify the installed version and the result on the host. When a previous request remains unresolved, the next install action only checks its result. Avoid repeated attempts until you confirm the outcome.

**To remove one device, open its device page and choose Delete from the device menu.** Deleting a group temporarily clears its HA devices and entities. Bluadio keeps the registrations and recreates the group. A custom group title may reset. If devices remain missing, stop playback and reload the integration.

Deleting a speaker stops its playback and removes its registration from every proxy. A proxy that is offline does so once it responds again. To remove a proxy, keep it switched on, stop playback, open the proxy’s device page and select **Delete**. Its speakers stay, and those without another proxy become unavailable until you add them again. For the last proxy remove the integration.

If a proxy has a new address or certificate, select **Reconfigure** on the integration and enter a new code from `bluadio enroll`. Speakers are kept. Each proxy device has a switch for the automatic speaker scan.

Before returning to 0.1.1 or earlier, back up Home Assistant. That version keeps playing your speakers but cannot rename or delete them on the integration page. After a future HACS installation, uninstall the files from HACS separately.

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
