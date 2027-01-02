# Using Bluadio

[Setup](README.md)

## Play

The queue supports repeat, shuffle and automatic advance. Sound modes are Flat (default), Voice and Bass.

- **Unclear result:** reconnect the original proxy and stop before trying again. Repeating a request can play audio twice.
- **Seek:** use the progress bar. If that part is no longer held, choose a point closer to the current position.
- **Queue:** `media_player.play_media` accepts `enqueue`: `replace` starts a new list, `play` plays now and keeps the list, `add` appends and `next` inserts after the current track. `extra` can hold `title`, `artist`, `album_name`, `playlist` and `thumb` (a `/local/` image). Stopping or reloading clears the list.
- **Announcements** pause music for up to 120 seconds. Paused music stays paused. Volume, mute, pause or resume interrupts speech. Stopping or selecting a new track cancels music resumption.
- **Switching speakers on one adapter:** stop the first, then play on the other.

## Output quality

On the speaker's device page, under **Configuration**, choose **Preferred Bluetooth codec** or **Preferred wired format**. Preferences apply on the next playback.

- For Bluetooth, **Prefer quality** requests the PipeWire quality profile or its default A2DP profile. You can also choose a codec. Automatic and unsupported selections leave the current profile unchanged. A profile change can affect other apps using that device.
- For USB DAC, AUX and HDMI, choose the MPV sample rate. Keep **Automatic** to avoid forcing conversion when the source rate differs. Higher rates do not guarantee better sound.

The selector lists options reported through PipeWire for connected outputs. For wired devices, choose a rate alone or a supported combination with 16-, 24- or 32-bit integer PCM or 32-bit floating-point PCM. If only Automatic appears, play through that device and wait briefly. The list stays after the speaker disconnects, but is forgotten until the next connection when Home Assistant restarts or the integration reloads. Your saved choice is always kept.

For **24-bit wired playback**, 3 B means three bytes per sample (`S24LE`), and 4 B means 24 valid bits in four bytes (`S24_32LE`). MPV delivers 32-bit integer samples to PipeWire. Bluadio temporarily requests the selected packing on the ALSA sink. Devices reporting only 32-bit formats do not offer a 24-bit choice.

Bluadio changes packing only on a suspended output without linked streams. For `output_busy`, stop other playback and wait a few seconds before playing again. For `format_failed`, choose Automatic. Bluadio restores the temporary setting once playback starts. If restoration fails or a forced shutdown leaves the format fixed, stop all playback before reconnecting the device or restarting PipeWire.

### Diagnostics

**Output setting comparison** compares the current track request with the observed output. For example, a 96 kHz request with a 48 kHz reading shows **Mismatch**. Automatic and Prefer quality have separate states because neither specifies an exact value. Attributes include the saved choice (`configured`), current track request (`requested`) and their respective comparisons (`configured_comparison` and `comparison`). Edits apply on next playback. A `fallback` of `not_advertised` means the playback route did not report support. `profile_failed` means the Bluetooth profile command failed. Playback then uses the same device with its existing settings.

Start playback and open **Settings → Devices & services → Bluadio → your Bluetooth speaker → Diagnostics**. **Bluetooth delay reporting** shows **Confirmed** once BlueZ exposes a value on this connection. **Reported Bluetooth delay** shows the current value in ms. It may differ from total acoustic latency. A disconnected speaker or missing value gives an unknown delay. Unconfirmed does not rule out support.

During playback, check the device diagnostic sensor for the Bluetooth codec or wired rate. Attributes show the PipeWire output rate in Hz, channel count and PCM format when available. Transmission bitrate is not measured. Missing or idle readings show as unknown. If playback fails, choose Automatic, disconnect and play again.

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

- **Rename or pin:** select the gear on **Audio devices** and choose the device. A pinned speaker plays only while that proxy responds. The same screen sets a preferred proxy or removes one proxy's connection.
- **Keep Bluetooth connected:** a switch under **Configuration** on the speaker's device page. It is on by default so idle speakers stay awake and respond faster; turn it off to use the speaker with other devices. When off, Bluadio disconnects after playback. Bluadio also disconnects a speaker that connects by itself when switched on, after about 10 to 15 seconds without sound. It stays connected while another app plays. Speakers on several proxies stay connected only when pinned to one.
- **See or change a speaker's proxy:** if only one proxy can play a speaker, its device page shows it as connected through that proxy. With two or more, choose **Automatic** or one proxy under **Configuration → Proxy**. It cannot be changed during playback.
- **Identify a proxy** — The device list includes the Bluetooth adapter name, for example `Bluadio 12345678 - pi`. Proxy settings and re-registration lists also show the address. The speaker’s proxy selector uses the same name. A fixed proxy persists across playback sessions. Update automations that compare the selector state to the old name. A custom device name takes precedence.
- **Check the state:** see **Diagnostic** on the device page. Speakers show **Bluetooth connection** (the `proxy` attribute names the proxy) and **Last error**. Proxies show **Status**, **Address**, **Bluetooth adapter** and **Speaker in use**.
- **Use another proxy too:** select **Add audio device** again and choose the entry that says it also connects the existing speaker. The `proxy` attribute shows the proxy in use.
- **New address:** when a proxy registered by IP address moves, for example from Wi-Fi to Ethernet, the integration finds it on the local network, verifies its certificate and ID, and saves the new address. While the registered address still answers, it is kept, so stop playback and turn Wi-Fi off once Ethernet works. Playback that is running during the move may stop. Start it again yourself. A registered host name is never replaced. If discovery (mDNS) cannot reach Home Assistant, for example across VLANs, use **Reconfigure** as below.
- **New certificate or undiscovered address:** select **Reconfigure** on the integration, or the gear on **Proxies**, and enter the current address, fingerprint and new code shown by `~/.local/bin/bluadio enroll`. Speakers are kept.

### Add a deleted proxy again

1. Run `~/.local/bin/bluadio enroll` in a terminal on the proxy to get a new one-time code.
2. In HA, select **Settings → Devices & services → Bluadio → Add proxy**. If you deleted the integration entry too, select **Add integration → Bluadio**.
3. Verify the HTTPS address and SHA-256 certificate fingerprint against the proxy’s output and enter the new code.
4. To reconnect a speaker through this proxy, put it in pairing mode and select **Add audio device**. For an existing speaker, choose the option to connect it through this proxy too.

## Maintenance

Back up Home Assistant and stop playback. HACS manages the integration. Restart Home Assistant after installation. Each proxy has a separate update entity and a **Check for updates** button.

## Bluetooth proxy (optional, experimental)

Open **Settings → Devices & services → Bluadio → Configure** to manage optional Home Assistant Bluetooth proxy support per Bluadio proxy.

- **Default off:** Both new and existing installations keep **Use Bluetooth proxy** turned off. Bluadio services without `ble_proxy` or Home Assistant instances without the Bluetooth integration continue to run audio playback normally.
- **Adapter roles & scan modes:** Choose **Audio only** (default), **BLE only**, **Audio and BLE** (experimental), or **Do not use this adapter**. The choices are saved while the proxy is off and apply once it is on. **Scan mode** defaults to **Automatic**. It listens passively and switches to active scanning when Home Assistant requests it. Without passive support it stays active. **Active** requests extra data. **Passive** listens only, may miss details and requires BlueZ advertisement monitor support.
- **Advertisement-only vs connectable:** Without connection permission enabled, the remote scanner registers with `connectable=false` so BTHome, iBeacon, and similar integrations receive advertisements without allowing GATT connections.
- Update both the service and integration, then enable **Allow connections to all BLE devices** for GATT without address registration. Leave it off for advertisements only. Set **Connection slots** to 1–8 per adapter (default 1). Multiple connections are experimental. Reduce to 1 if playback stalls. Upgrading alone keeps legacy restrictions. Choose whether to allow all when saving settings again. HA displays a short `BA-…` identifier for the adapter. It is not a hardware address.
- **Bluetooth page:** The adapter appears under **Settings → Devices & services → Bluetooth** as `Bluadio …`. Home Assistant shows one adapter per integration entry, so with several proxy adapters only one is listed, but all of them receive. Turning the proxy off removes the entry.
- **Local controller deduplication:** If Home Assistant already manages the same physical adapter locally, Bluadio skips registering it remotely and reports `local_conflict`.
- **Disable & recovery:** Turning **Use Bluetooth proxy** off immediately blocks new BLE requests, unregisters remote scanners, and sends disable to the proxy without stopping or restarting audio playback. If the proxy is offline, `pending_disable` is saved locally and applied first on reconnect. The **Bluetooth proxy** diagnostic sensor and `bluadio.diagnose` expose sanitized metrics (`last_advertisement_age_s`, `dropped_advertisements`, `slots_total`, `slots_free`, `active_connections`, `connect_failures`, `last_error`, `recovery_hint`) without raw MAC addresses, advertisement payloads, or tokens.
- **Known problem:** Do not use the proxy over Wi-Fi. Use Ethernet, where over three minutes of playback worked. Longer use is not yet verified. On a Raspberry Pi with Wi-Fi and built-in Bluetooth, playback stopped after about 40 seconds while scanning. See the warning in the [README](README.md#optional-bluetooth-proxy-experimental).
- **Unverified combinations:** 60-minute real-hardware coexistence testing has not been completed in this release. Treat **Audio and BLE** as experimental and turn it off if you observe audio stutter or disconnects.

## Troubleshooting

Run `wpctl status` as the service user on the proxy and check Audio → Sinks. Only active profiles with distinct PipeWire outputs appear. Jacks sharing an output cannot be selected separately, and unplugging an AUX cable may leave the output visible. Reconnect a USB DAC to the same port to restore the existing player if the output identity is unchanged. Restart playback manually. Wired outputs have been tested with simulated devices.

- **If only Skip is shown**, distinguish the HACS integration from the update entity on the proxy device. Check the proxy network after a failed download and press **Check for updates**. Review the offered version, stop playback and choose **Install**. Checking does not install anything. If the version changes during confirmation, review the new offer before selecting it again.
- **Failure history** appears in Notifications and **Settings → System → Repairs**. The service can return to idle after about ten minutes while retaining the previous error. In that case `last_update_error` refers to the earlier attempt. A successful release check does not clear the repair. Confirmation of a later successful installation clears it. Do not repeat an unconfirmed install.
- **Update result:** `rolled_back` in `update_status` means the previous version was restored. For `failed` or `unknown`, reconnect the proxy and check the installed version and result on the host before trying again.
- **Session records were lost** (for example after restoring a backup): reconnect every proxy registered for the speaker. If one cannot be recovered, restore a backup made before the error first appeared, while the speaker was not playing. An unreachable proxy cannot be skipped.
- **Restoring a backup:** first shut down the original Home Assistant and confirm all outputs have stopped; power off any proxy you cannot check. Never run two instances from the same backup.

## Remove

- **Audio or input device:** open its device page and select **Delete** from the device menu. Deleting an audio output removes linked Bluetooth registrations first (if confirmed) and then removes and unpairs the output on every proxy if Home Assistant created the pairing (pre-existing OS pairings are kept); offline proxies are cleaned when they respond again. Deleting a standalone Bluetooth device also removes its Bluadio pairing unless it may be shared. External pairings are kept.
- **Proxy:** unpin speakers from it first. Keep it on, stop playback, and select **Delete** on its device page. Speakers without another proxy stay unavailable until added again. For the last proxy, remove the integration.
- **Integration:** delete the integration entry, then remove it in HACS and restart. If a proxy was offline, run `~/.local/bin/bluadio revoke` on it. The service stays installed.

Deleting a **Proxies**, **Audio devices** or **Input devices** group does not delete devices: the registrations are kept and the group is created again. If devices stay missing, stop playback and reload the integration.

## Hardware testing

**Tested on real hardware with one setup:** a Divoom DitooPro was paired and played audio through a Raspberry Pi. Other speakers, several proxies and long-running playback have only been tested with simulated devices or not at all.

### Bluetooth device registration (experimental)

This requires a proxy that advertises `bluetooth_devices` and grants control access. Devices are separated into **Audio devices** (speakers, headsets, microphones and wired outputs) and **Input devices** (standalone HID and media-control devices). Open **Add audio device** or **Add input device** on the integration; when more than one proxy/adapter path is available, choose the adapter first, then put the device in pairing mode. Select the device from the live scan list to review approval options (**Use as speaker**, **Add Bluetooth features** for audio devices, and optional **Display PIN**). Registration allows pairing and battery observation. Progress is checked automatically. If a code appears, enter it on the Bluetooth keyboard and continue. Bluadio does not save the PIN. Closing while waiting requests cancellation. Completed registrations are kept.

If a previous registration is still pending, reopen the matching flow (**Add audio device** or **Add input device**) and choose **Check a previous registration** to check it after a restart or connection loss. If its outcome cannot be confirmed, restore the same proxy and check again; do not repeat pairing. A confirmed failure can be acknowledged after checking the device and proxy. An unknown outcome remains pending for investigation. Connection status and explicit connect/disconnect buttons are provided for registered devices; shared activity can prevent disconnection. Use the gear icon (**Configure**) on **Audio devices** or **Input devices** and select the device to change output settings, roles, connection settings (battery observation, automatic reconnection, media-button mode), HID controls, learned buttons or Assist settings. While offline, you can queue battery observation, automatic reconnection or media-button disable; enabling features requires the proxy to be online.

Removing a group restores it and shows individual removal instructions in HA notifications. To remove a Bluetooth device registration, open its device page and select **Delete** from the device menu. If the proxy is offline or cleanup is unconfirmed, removal stays pending and the HA device is kept until deletion is confirmed; restore the proxy and try again.

To keep a standalone Bluetooth pairing, choose **Input devices or Audio devices → Configure → device → Delete device but keep pairing**. Use this menu if you paired again outside Bluadio. Devices linked to a speaker are removed with it from its device page. Check HA notifications for the unpairing result.

When deleting an audio output that also has linked Bluetooth features, Bluadio removes the linked Bluetooth registration first after confirming cleanup and rejects deletion if pending registrations or unlinked records remain. A request with an unconfirmed result remains pending and is checked by request ID rather than resent. Support depends on proxy version; test results below do not establish support for a particular adapter or device.

The battery sensor appears only when the proxy and the device report battery support and battery observation is approved. It shows a percentage, including 0%, and keeps the last reading during a disconnect. Check the connection sensor for current status. Battery observation uses existing reports and does not open a separate connection. If another integration already provides the same sensor, you can disable either entity in Home Assistant.

Media buttons default to **Off**. For a supported and approved device, choose **Events only** to use the Media buttons event entity in automations, or **Playback control and events** to also control the existing playback queue. Use events only if your automation already performs the same playback action, to avoid duplicates. Commands are withheld when the source, active speaker or playback lease cannot be verified. The connection diagnostic reports the attribution and reason. If the proxy is offline, queue media-button disable in device settings; local event delivery stops immediately and the proxy setting is cleared when it returns.

When media buttons are enabled and a supported device reports physical volume, Bluadio shows separate diagnostic physical-volume and mute entities. They reflect the device report, which can differ from the Home Assistant player volume. Volume, mute and approved input events keep their last values while disconnected. These values do not authorize commands or replay events. The integration does not restore cached readings or key details after restart. Lower the volume and start playback on a supported output. **Sync physical volume** appears when that output accepts volume changes. Turn it on to request sync. Confirm first use in **Settings → System → Repairs**. Changing the connection or output invalidates the request. Sync defaults to off for each new session. If the headset fails to switch back after microphone capture ends, press **Restore output** when it appears and resume playback manually.

### HID input (experimental)

Close the dialog to discard unsaved edits. From the device menu, select **Back to device list**. Closing the dialog does not undo commands already sent.

When registering an input device, add only unwanted controls to **Inputs to exclude**. Leave it empty to allow all standard keys, buttons, the D-pad and wheel. Mouse and trackball movement and analog gamepad axes start off. Use **Input devices → Configure → device → Keys and buttons** to enable movement or individual axes, or exclude keys. Existing approvals and disabled states are preserved. Exclude all inputs and clear additions to stop forwarding. Never register a keyboard used to enter passwords. For **Audio devices**, select **Keys and buttons** and enable the HID switch.

Automatic reconnection is preselected for new input devices. Change it in connection settings for existing devices. After a manual disconnect, use **Connect** to resume. Check `reconnect_policy` and `reconnect_state` on the connection sensor. If `action_pending` is true, check the proxy before issuing another command. With HID disabled, suggestions may use the device name and the permission field does not verify access.

**Mouse and trackball movement** is off by default. Turn on **Send mouse movement** and set **Movement interval** (250 ms by default, range 100–5000 ms). Windows with zero net movement on both axes produce no event. Look for `control=rel_motion`, `action=move`, and relative device counts in `value.dx` and `value.dy`. Positive values represent right and down. Screen coordinates and pixel distances are unavailable. Check the Recorder settings below.

Under **Gamepad analog inputs**, select any combination of X, Y, Z, RX, RY and RZ and save. Stick and trigger assignments vary by device. Clear the selection to stop analog input while keeping D-pad and button settings.

Filter **Activity** by **Input event** to see each allowed key or button press. Release, repeat, pointer, wheel and axis updates generate no additional log entries. HA recording filters and retention apply. A sequence of keys can reveal passwords. Do not register sensitive keyboards.

Matching default IDs change from `event.<device>_approved_input` to `event.<device>_input_event` if available. Check direct references in automations and dashboards. Custom IDs are preserved.

In **Developer tools → States**, find **Input event**. Read the action in `event_type`, the input in `control` (left `btn_left`, right `btn_right`, wheel `rel_wheel`), and motion, wheel or axis data in `value`. All approved key codes such as `key_f1` appear by default. Controls excluded under **Keys and buttons** produce no events. Displayed values can remain in HA restore snapshots, automation traces and external apps. Excluding keys does not erase earlier records.

This automation reads the triggering state so a subsequent event cannot overwrite the left press. Replace both entity IDs.

```yaml
triggers:
  - trigger: state
    entity_id: event.my_mouse_input_event
    to: null
conditions:
  - condition: template
    value_template: >-
      {{ trigger.to_state is not none
         and trigger.to_state.attributes.get('event_type') == 'press'
         and trigger.to_state.attributes.get('control') == 'btn_left' }}
actions:
  - action: light.toggle
    target:
      entity_id: light.desk
```

To receive the approved control and value, listen for the `bluadio_hid_input` event filtered by that entity ID. Bluadio sends these details only if Recorder is absent or excludes this event type. With Recorder enabled, add the following to its existing configuration and restart Home Assistant; otherwise details are withheld. The connection diagnostic’s `hid_detail_events_blocked` attribute indicates this condition. Other event listeners and automations can still receive or store the data; approve keyboard controls only when you trust them. Bluadio does not log input contents, and the entity does not restore the last control or value.

```yaml
recorder:
  exclude:
    event_types:
      - bluadio_hid_input
```

If input is unavailable, check the device connection and the proxy’s per-device HID permissions; do not grant broad access to all input devices. Media keys assigned to AVRCP are suppressed from HID to prevent duplicate delivery.

To learn a button, save input settings first, then open **Configure** on **Audio devices** or **Input devices**, select the device and choose **Learn a button**. Press one supported key or button within 15 seconds; check the detected control, name it and approve the short, long or double actions you need. Closing the dialog cancels learning. Use **Edit learned buttons** to rename, change actions or delete a button; deletion requires the proxy online. If proxy cleanup remains pending, restore the proxy and choose **Finish button deletion** to check and complete it. Automations can select the named device trigger. Renaming keeps its identifier. The integration does not publish the captured input to the general event bus or keep an input history. A proxy or connection interruption discards the capture; retry explicitly after reconnecting. Actual hardware and the HA user interface remain unverified.

### Microphone permission (experimental)

On a supported connected device, **Allow microphone capture** is off by default. Turning it on grants permission only; it does not start recording. **Microphone capturing** turns on only when the proxy confirms the capture source opened. If the proxy connection is lost, its state becomes unavailable until confirmed again. Turning permission off stops local delivery immediately and queues proxy cleanup if needed. Restore the proxy if cleanup remains pending. To use Assist, configure a working Home Assistant Assist pipeline and a Bluadio output with a fixed proxy route. Use a separate output by default. See below for same-headset requirements. In the Bluetooth device settings choose **Configure Assist**, select the microphone, output and pipeline, and optionally select an approved HID button. Enable microphone permission, then press **Start Assist** or hold the selected HID button while speaking. Releasing the HID button ends capture. Capture is limited to 30 seconds; the integration does not save audio or recognition text. Your selected speech provider may send audio outside your network: check its privacy settings. If Assist is unavailable, check the microphone permission, connection, pipeline, and pinned output; reconnect the proxy if cleanup is pending. If response completion cannot be confirmed, Assist remains busy; reconnect the output proxy and stop the output manually if needed. Hardware and actual voice use remain unverified.

## Feature settings and diagnostics

Proxy options use IDs to distinguish names that overlap another proxy’s former default or adapter label. Long labels are shortened. If an automation rejects an old name, verify the proxy and adapter in speaker settings and select the current option again.

If a microphone request loses its connection, reconnect the original proxy. With `audio_input_cancel_missing`, the integration blocks late execution of an unreceived request before clearing it. Requests in progress remain under observation. If recovery stalls, update the service first. Avoid repeating capture requests or deleting stored data.

| Feature | Requirements and settings |
|---|---|
| BLE scanning and connection slots | Set up Bluetooth in HA and enable **Use Bluetooth proxy** on the selected adapter. It starts off. |
| Battery and physical volume | The device must report each value. Test the buttons at low volume and check the reported level before enabling synchronization. |
| Input device triggers | New input devices allow standard keys, buttons, the D-pad and wheel by default. Choose exclusions in **Keys and buttons**. |
| Mouse or trackball movement and analog gamepad axes | These start off. Enable movement or individual axes as needed. |
| Same-headset Assist during playback | Approve microphone capture and profile switching separately. Automatic resumption requires proxy support and a ready track. |

Update the service first, then the HA integration. Keep existing pairings. Availability depends on proxy and device support and user approval.

**Assist playback recovery** requires a fully received, seekable track of up to 8 MiB. Only previously playing tracks resume after a successful response. Stop other sources first. If recovery fails, reconnect the original headset and check status before requesting recovery. Never repeat an unconfirmed command.

To retire a device, disable microphone and HID permissions and remove its registration.

Download diagnostics from the HA integration entry menu. Check each proxy’s version, capabilities, last successful state request duration (ms), BLE connection failures and dropped advertisements, device capabilities, enabled features and recovery status. A user reported substantially smoother playback after switching to Ethernet. If playback stalls, compare the same track with BLE off and automatic scanning enabled. Request duration does not measure audio delay.
