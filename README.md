<!-- hass-standards:header:start -->
# Bluadio

Manage Bluetooth speakers through Bluadio proxies in Home Assistant.

**English** | [한국어](README.ko.md)

<!-- hass-standards:badges:start -->
[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5?style=flat)](#installation)
[![Home Assistant minimum](https://img.shields.io/badge/HA-%E2%89%A5%202026.7.0-41BDF5?style=flat)](hacs.json)
[![Tests](https://img.shields.io/github/actions/workflow/status/eigger/hass-bluadio/tests.yml?branch=main&style=flat&label=Tests)](https://github.com/eigger/hass-bluadio/actions/workflows/tests.yml)
[![Validate](https://img.shields.io/github/actions/workflow/status/eigger/hass-bluadio/validate.yml?branch=main&style=flat&label=Validate)](https://github.com/eigger/hass-bluadio/actions/workflows/validate.yml)
[![License](https://img.shields.io/github/license/eigger/hass-bluadio?style=flat)](LICENSE)
[![Downloads](https://img.shields.io/github/downloads/eigger/hass-bluadio/latest/total?style=flat&color=41BDF5&label=Downloads)](https://github.com/eigger/hass-bluadio/releases)
<!-- hass-standards:badges:end -->
<!-- hass-standards:header:end -->

## Installation

**Not yet tested on real hardware.** Playback through a physical Bluetooth speaker and Raspberry Pi hosts are unverified.

1. Install the [Bluadio service](https://github.com/eigger/bluadio#first-run) on the audio host, which needs 64-bit ARM with Debian 13, Raspberry Pi OS 13, Ubuntu 24.04 or newer. Keep the address, fingerprint and code it shows.
2. Add this repository to HACS with the button below and download the latest version.
3. Restart Home Assistant.

To test local sources instead, copy `custom_components/bluadio` to the Home Assistant config directory under `custom_components`, then restart.

Configure an internal Home Assistant URL. Under Settings → Devices & services → Add integration, select Bluadio. Enter the bridge address, SHA-256 fingerprint from its local installer and one-time code. If enrollment fails, verify the fingerprint locally and run `bluadio enroll` on the host. Never share the code or your HA storage.

To remove, delete the integration entry. If offline, run `bluadio revoke` locally. Remove the integration files and restart. The SBC service remains installed.

<!-- hass-standards:installation:start -->
[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=eigger&repository=hass-bluadio&category=integration)
<!-- hass-standards:installation:end -->


## Before pairing

Use Home Assistant 2026.7.0 or newer and a separate [Bluadio service](https://github.com/eigger/bluadio) on a host with a Classic Bluetooth A2DP adapter. A BLE proxy cannot send speaker audio. No MQTT, ESPHome or Music Assistant configuration is needed. We tested HTTPS integration and virtual speakers with service 0.1.0b1. Physical Bluetooth output remains unverified.

## Register and manage speakers

1. Discovered proxies are listed by address. Select **Add** on the right one or enter its HTTPS address manually. Verify its fingerprint locally. Repeat for each proxy. All proxies share one integration entry.
2. Put the speaker in pairing mode. Open **Configure → Scan now**, select a proxy and return to **Approve pairing**. Check the name, address suffix and adapter. Submitting the selection authorizes pairing. Scanning alone does not. Some speakers do not say what they are before pairing. They are marked **not confirmed as a speaker** and checked while pairing. If the device cannot play audio, no speaker is added.
3. To add another route, approve the same speaker through another proxy. Under **Manage speaker**, rename it or select a proxy. Automatic selection keeps the active route. For new sessions it tries your preferred proxy, the last confirmed playing route, then the strongest available scan signal, breaking ties by proxy ID. Set preference to `auto` to clear it. A pinned proxy must be available.
4. Use the media player volume control before playback. For speech choose **Text-to-speech → Speak** in an automation, choose your TTS engine and select the player as output. Check that the proxy can reach Home Assistant's internal URL. To change speakers on the same adapter, select **Configure → Switch output**. Once playback stops, Bluadio connects the selected speaker. Choose media again to start playback.
5. If the outcome is uncertain, restore connectivity to the original proxy and stop the session before trying again. Home Assistant shows no Stop button for this player. Open **Settings → Tools → Actions**, choose `media_player.media_stop`, select the player and run it. Older Home Assistant versions call this page **Developer tools**. Repeating a request can play audio twice.
6. If Bluadio reports that session records were lost, for example after restoring a backup, reconnect every proxy registered for that speaker. Playback is available once each proxy has been checked. If a proxy cannot be recovered, restore a Home Assistant backup made before this error first appeared, while the speaker was not playing. There is no option yet to discard an unreachable proxy.

## Maintenance

Before restoring a backup, shut down the original Home Assistant instance. Verify that all outputs have stopped. Power off any proxy you cannot check. Never run two instances from the same backup at once.

Back up Home Assistant before updating. Service updates require a standalone installation, update permission and a compatible release. To allow service updates from Home Assistant, run `~/.local/bin/bluadio enroll --allow-update` on the host and use that code to enroll. If the proxy is already registered, select **Configure → Reauthenticate or remove proxy** and enter the new code on the reauthentication card. Service 0.1.0b1 cannot update itself. Stop playback first. For an incompatible release, update the Home Assistant integration first.

Check the update entity’s `update_status` attribute. A result of `rolled_back` means the previous version was restored. For `failed` or `unknown`, reconnect the proxy and verify the installed version and the result on the host. When a previous request remains unresolved, the next install action only checks its result. Avoid repeated attempts until you confirm the outcome.

Use **Manage speaker → Remove speaker and all routes** to remove one player. Removing a proxy requires clearing its routes. For the last proxy remove the integration. Then remove the files from HACS separately.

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
