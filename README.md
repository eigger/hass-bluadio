<!-- hass-standards:header:start -->
# Bluadio

Manage Bluetooth speakers through Bluadio proxies in Home Assistant.

**English** | [한국어](README.ko.md)

<!-- hass-standards:badges:start -->
[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5?style=flat)](#installation)
[![Home Assistant minimum](https://img.shields.io/badge/HA-%E2%89%A5%202026.6.4-41BDF5?style=flat)](hacs.json)
[![Tests](https://img.shields.io/github/actions/workflow/status/eigger/hass-bluadio/tests.yml?branch=main&style=flat&label=Tests)](https://github.com/eigger/hass-bluadio/actions/workflows/tests.yml)
[![Validate](https://img.shields.io/github/actions/workflow/status/eigger/hass-bluadio/validate.yml?branch=main&style=flat&label=Validate)](https://github.com/eigger/hass-bluadio/actions/workflows/validate.yml)
[![License](https://img.shields.io/github/license/eigger/hass-bluadio?style=flat)](LICENSE)
[![Downloads](https://img.shields.io/github/downloads/eigger/hass-bluadio/latest/total?style=flat&color=41BDF5&label=Downloads)](https://github.com/eigger/hass-bluadio/releases)
<!-- hass-standards:badges:end -->
<!-- hass-standards:header:end -->

## Installation

**Development preview.** No release is available yet. The HACS link below is for a future Custom repository release.

For local testing, copy `custom_components/bluadio` to the Home Assistant config directory under `custom_components`, then restart. Configure an internal Home Assistant URL. Under Settings → Devices & services → Add integration, select Bluadio. Enter the bridge address, SHA-256 fingerprint from its local installer and one-time code. If enrollment fails, verify the fingerprint locally and run `bluadio enroll` on the host. Never share the code or your HA storage.

To remove, delete the integration entry. If offline, run `bluadio revoke` locally. Remove the integration files and restart. The SBC service remains installed.

<!-- hass-standards:installation:start -->
[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=eigger&repository=hass-bluadio&category=integration)
<!-- hass-standards:installation:end -->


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
