# Changelog

## 0.20.2 · 2027-01-03

Consolidates simple device configuration options into a single **Device settings** form grouped by Home Assistant `section`s, including **Sendspin automatic switching** (collapsed by default when disabled), and applies the same unified layout to **Input devices** (`connection`, `controls`, `offline_disable` without audio-only options).

Dedicated multi-step or confirmation actions (`sendspin_pair`, `hid_controls`, `learn_start`, `assist_settings`, `choose_button`, `button_cleanup`, `remove_device`) remain in the device menu. When none apply, the intermediate menu is skipped and **Device settings** opens directly. **Back to device list** has been removed from the menu, and connection descriptions now clearly distinguish **Keep Bluetooth connected** (idle retention after playback) from **Automatic reconnection** (reconnecting after a drop).

단순 기기 설정 항목을 Home Assistant 구획(`section`)으로 묶은 단일 **기기 설정** 폼으로 통합하고, **Sendspin 자동 전환** 설정도 포함했습니다(꺼져 있을 때는 기본 접힘). **입력 장치**도 오디오 전용 항목을 제외한 동일한 구조(`connection`, `controls`, `offline_disable`)로 통일했습니다.

별도 단계나 확인 화면이 필요한 전용 작업(Sendspin 페어링, 키 및 버튼 설정, 버튼 학습, Assist 설정, 학습한 버튼 편집, 버튼 삭제 마무리, 장치 제거)만 메뉴에 남기며, 해당 항목이 없으면 중간 메뉴를 건너뛰고 바로 **기기 설정**으로 진입합니다. **장치 목록으로 돌아가기**를 제거했으며, **블루투스 연결 유지**(재생 종료 후 대기 유지)와 **자동 재연결**(연결 끊김 후 재연결)의 차이를 설명에 명확히 구분했습니다.

Back up Home Assistant first. To roll back, reinstall `0.20.1` in HACS and restart HA. Automated tests used simulated devices and the companion service test suite; real Home Assistant web UI rendering of collapsible sections and physical hardware interaction remain unverified.

먼저 HA를 백업하세요. 복구하려면 HACS에서 `0.20.1`을 다시 설치하고 HA를 재시작하세요. 자동 검사는 모의 장치와 상대 서비스 시험 모음으로 수행했으며, 실제 HA 웹 UI의 접힘 구획 렌더링과 실기기 상호작용은 아직 검증 전입니다.

## 0.20.1 · 2027-01-03

Removes the **Keep Bluetooth connected**, **Allow microphone capture**, and **Sync physical volume** switch entities and cleans up legacy entries from the entity registry on setup (the **Allow HID input** switch on audio devices is kept). All three settings are now managed during device registration and under **Audio devices → Configure → device** (`output`, `roles`, and `offline_settings` revocation).

Physical volume sync is now a persisted per-device option (off by default) that automatically applies across new playback leases and mid-lease reconnects when supported (both mpv and Sendspin). Enabling it also enables media button events if they are off; disabling media buttons turns it off. Unconfirmed transitions (`pending`) are never retried automatically until playback is stopped and restarted.

**Add audio device** now asks only for the proxy (skipping the prompt when only one online proxy is available) and lists wired outputs (Built-in AUX, HDMI, USB DAC) immediately alongside Bluetooth devices. Bluetooth scan errors do not hide available wired outputs, and adapter labels appear on Bluetooth rows only when two or more Bluetooth adapters are present.

**블루투스 연결 유지**, **마이크 수음 허용**, **물리 음량 동기화** 스위치 엔티티를 제거하고 설정 시 이전 설치의 레지스트리 항목을 정리합니다(오디오 장치의 **HID 입력 허용** 스위치는 유지). 세 설정 모두 기기 등록 화면과 **오디오 장치 → 구성 → 장치**(`output`, `roles`, 오프라인 해제)에서 관리할 수 있습니다.

물리 음량 동기화는 이제 기기별 영속 옵션(기본 꺼짐)으로 동작하며, 켜 두면 지원되는 새 재생 임대와 재연결(`connection_epoch` 변경) 시 자동으로 적용됩니다(mpv·Sendspin 모두 지원). 새로 켤 때 미디어 버튼 이벤트가 꺼져 있으면 함께 켜고, 미디어 버튼을 끄면 동기화도 꺼집니다. 전환 결과가 미확정(`pending`)이면 재생을 중지하고 새로 시작할 때까지 자동 재시도하지 않습니다.

**오디오 장치 추가**는 이제 프록시만 선택하며(온라인 프록시가 1대면 생략), 내장 AUX·HDMI·USB DAC 등 유선 출력이 Bluetooth 기기와 같은 목록에 즉시 표시됩니다. Bluetooth 검색 실패 시에도 유선 출력은 유지되며, Bluetooth 어댑터가 2개 이상일 때만 Bluetooth 행에 어댑터 이름을 표시합니다.

Back up Home Assistant first. To roll back, reinstall `0.20.0` in HACS and restart HA. Automated tests used simulated devices and the companion service test suite; the user confirmed Sendspin long-duration playback, hardware volume sync, and previous/next media button controls on real hardware. Multi-proxy, BLE+A2DP 60-minute coexistence, real microphone/Assist voice capture, and automatic physical volume sync re-activation on reconnect/new playback remain unverified on real hardware.

먼저 HA를 백업하세요. 복구하려면 HACS에서 `0.20.0`을 다시 설치하고 HA를 재시작하세요. 자동 검사는 모의 장치와 상대 서비스 시험 모음으로 수행했으며, Sendspin 실기기에서 장시간 재생·하드웨어 볼륨 동기화·이전/다음 곡 등 미디어 버튼 연동은 사용자가 확인했습니다. 다중 프록시, BLE+A2DP 60분 병행, 마이크/Assist 실제 음성, 재연결·새 재생 시 물리 음량 동기화 자동 재적용 동작은 아직 실기기 검증 전입니다.

## 0.20.0 · 2027-01-02

Supported Sendspin playback controls and approved media buttons affect the current group. Preemption defaults to off. Failed media button setting changes preserve previously approved events and volume readings unless you selected Off. Check the mode before resuming playback control.

Physical volume sync applies immediately for the current session. Lower the volume first. Bluadio no longer creates Repairs. Check the update entity for installation errors. New diagnostics show buffer duration, late Sendspin chunks, mpv cache pauses and the last error time.

지원되는 Sendspin 재생 제어와 승인된 물리 버튼은 현재 그룹에 적용됩니다. 선점은 기본으로 꺼져 있습니다. 미디어 버튼 설정 변경에 실패해도 사용 안 함을 선택하지 않았다면 기존 승인 이벤트와 음량 관측을 유지합니다. 재생 제어를 다시 사용하려면 버튼 모드를 확인하세요.

물리 음량 동기화는 현재 세션에 즉시 적용됩니다. 먼저 음량을 낮추세요. Bluadio는 수리 항목을 만들지 않으며 설치 오류는 업데이트 엔티티에 표시합니다. 진단에 재생 버퍼 잔량, Sendspin 지연 폐기 횟수, mpv 버퍼 대기 횟수와 마지막 오류 시각을 추가했습니다.

Back up Home Assistant and update the proxy to 0.20.0 first. To roll back, reinstall 0.19.1 in HACS and restart HA. Tests used simulated devices.

먼저 HA를 백업하고 프록시를 0.20.0으로 업데이트하세요. 복구하려면 HACS에서 0.19.1을 다시 설치하고 HA를 재시작하세요. 새 기능은 모의 장치로 검증했습니다.

## 0.19.1 · 2027-01-02

Enabling Sendspin on an unpaired speaker now immediately opens the one-time pairing token screen (or finishes directly if already paired). The pairing dialog uses a standard progress step that advances automatically once pairing completes—via `paired` push events on `bluadio` `0.19.1` or `1.5s` fallback polling on `0.19.0`—without requiring a Submit click. Removes the cancel checkbox while keeping the 5-minute token active when closing the dialog for same-tab navigation to Music Assistant. Surfaces `paired` on the Sendspin diagnostic sensor and hides **Pair with Sendspin server** in the menu once paired. Update the proxy first and then the Home Assistant integration to `0.19.1`.

페어링되지 않은 스피커에서 Sendspin을 켜고 저장하면 즉시 일회용 페어링 토큰 화면으로 이동합니다(이미 페어링돼 있으면 바로 저장 완료). 페어링 진행 화면(`async_show_progress`)은 확인을 누르지 않아도 완료 시 자동으로 완료 화면으로 전환됩니다(`bluadio` `0.19.1`은 `paired` 푸시로 즉시, `0.19.0`은 1.5초 폴링 폴백). 취소 체크박스를 제거했으며 창을 닫아도 같은 탭에서 Music Assistant로 이동할 수 있도록 토큰은 5분간 유지됩니다. Sendspin 진단 센서에 `paired` 속성을 표시하고, 이미 페어링된 스피커는 메뉴에서 **Sendspin 서버와 페어링** 항목을 숨깁니다. 프록시부터 업데이트한 뒤 HA 통합을 `0.19.1`으로 업데이트하세요.

Back up Home Assistant first. To roll back, reinstall `0.19.0` in HACS and restart HA. Tested with simulated devices only; real browser UI rendering, physical speakers, and real Music Assistant remain unverified.

먼저 HA를 백업하세요. 복구하려면 HACS에서 `0.19.0`을 다시 설치하고 HA를 재시작하세요. 모의 장치로만 검증했으며 실제 브라우저 HA UI 렌더링, 실물 스피커, 실제 Music Assistant는 미검증입니다.

## 0.19.0 · 2027-01-02

Adds Sendspin server mDNS auto-discovery dropdown and confirmed manual URL lookup (`sendspin_discovery`), switches **Pair with Sendspin server** to one-click one-time `PAIRING_PSK` (`SP:...`, 5-minute expiry) token pairing that stays active when closing the Home Assistant dialog, and includes idle Sendspin level sync and software gain preservation from `#85`. Update the proxy first and then the Home Assistant integration to `0.19.0`.

**Sendspin 자동 전환** 설정에 mDNS 서버 자동 발견 드롭다운과 확인 기반 수동 주소 조회(`sendspin_discovery`)를 추가하고, **Sendspin 서버와 페어링**을 창을 닫아도 유지되는 일회용 `PAIRING_PSK`(`SP:...`, 5분 유효) 즉시 토큰 발급 방식으로 전환했습니다. `#85`의 대기 중 Sendspin 음량·음소거 동기화와 소프트웨어 이득 보존도 함께 포함됩니다. 프록시부터 업데이트한 뒤 HA 통합을 `0.19.0`으로 업데이트하세요.

Back up Home Assistant first. To roll back, reinstall `0.18.0` in HACS and restart HA. Tested with simulated devices only; physical speakers, LAN mDNS discovery, and real Music Assistant remain unverified.

먼저 HA를 백업하세요. 복구하려면 HACS에서 `0.18.0`을 다시 설치하고 HA를 재시작하세요. 모의 장치로만 검증했으며 실물 스피커, 실제 LAN mDNS 발견, 실제 Music Assistant는 미검증입니다.

## 0.18.0 · 2027-01-02

Adds optional Sendspin automatic switching between Bluadio and Sendspin (Music Assistant) playback, dynamic pairing from Home Assistant, and local announcements over Sendspin audio. Sendspin is disabled by default and never enables on upgrade. Update the proxy first and then the Home Assistant integration to 0.18.0.

Bluadio와 Sendspin(Music Assistant) 재생 사이의 선택적 자동 전환, HA에서의 동적 페어링, Sendspin 오디오 위 로컬 안내 재생을 추가했습니다. Sendspin은 기본적으로 꺼져 있으며 업데이트해도 자동으로 켜지지 않습니다. 프록시부터 업데이트한 뒤 HA 통합을 0.18.0으로 업데이트하세요.

Back up Home Assistant first. To roll back, reinstall 0.17.0 in HACS and restart HA. Tested with simulated devices only; physical speakers and real Music Assistant are unverified.

먼저 HA를 백업하세요. 복구하려면 HACS에서 0.17.0을 다시 설치하고 HA를 재시작하세요. 모의 장치로만 검증했으며 실물 스피커와 실제 Music Assistant는 미검증입니다.

## 0.17.0 · 2027-01-02

Use `media_player.play_media` with `announce: true` and `extra.announcement_mode: duck` to lower music during speech or chimes. Pausing remains the default. Update the proxy first and then the Home Assistant integration to 0.17.0. Older proxies retain their existing behavior.

`media_player.play_media`에 `announce: true`와 `extra.announcement_mode: duck`을 지정하면 안내 중 음악 볼륨을 낮춥니다. 기본값은 일시정지입니다. 프록시부터 업데이트한 뒤 HA 통합을 0.17.0으로 업데이트하세요. 구형 프록시는 기존 방식으로 동작합니다.

Back up Home Assistant first. To roll back, reinstall 0.16.3 in HACS and restart HA. See the usage guide for TTS and chime examples. Tested with simulated speakers only.

먼저 HA를 백업하세요. 복구하려면 HACS에서 0.16.3을 다시 설치하고 HA를 재시작하세요. 사용 가이드에 TTS와 알림음 예시가 있습니다. 실물 스피커는 미검증입니다.

## 0.16.3 · 2027-01-02

- Recover from interrupted microphone setup when the service confirms a missing request was cancelled. Update the Bluadio service first.
- Prevent ambiguous proxy names from routing audio to another proxy. Long labels are shortened. If an automation rejects an old name, check the intended proxy and select its current label.
- Back up Home Assistant before updating. To roll back, reinstall 0.16.2 in HACS and restart Home Assistant. Tested with simulated devices only.

- 마이크 설정 중 연결이 끊겨도 서비스가 미수신 요청의 취소를 확인하면 대기 상태를 해제합니다. Bluadio 서비스를 먼저 업데이트하세요.
- 프록시 이름이 겹쳐 다른 출력이 선택되는 문제를 수정하고 긴 이름은 줄여 표시합니다. 자동화에서 이전 이름이 거부되면 대상 프록시를 확인하고 현재 이름으로 다시 선택하세요.
- 업데이트 전 Home Assistant를 백업하세요. 복구하려면 HACS에서 0.16.2를 다시 설치하고 Home Assistant를 재시작하세요. 모의 장치로만 검증했습니다.

## 0.16.2 · 2027-01-02

- Show Bluetooth adapter names on proxy devices and in proxy settings, re-registration and speaker proxy lists. User-defined names take precedence. Update automations that compare the selector state with an old label.
- Deleting a standalone Bluetooth device from its Home Assistant page now also requests removal of the pairing created by Bluadio. To keep it, choose **Delete device but keep pairing** in device configuration. External and potentially shared pairings are preserved.

## 0.16.1 · 2027-01-01

- Skip the action picker when editing devices. New input devices accept all standard inputs by default. Select only the ones to exclude.
- Battery, physical volume, mute and approved input events retain the last reading during disconnects. Check the connection sensor before relying on a reading.
- Output recovery and physical volume sync appear when usable. Customized entities keep their settings. Tested with simulated devices. Back up Home Assistant before updating. To roll back, reinstall 0.16.0 through HACS and restart Home Assistant.

- 기기 설정에서 동작 선택 단계를 없앴습니다. 새 입력 장치는 기본으로 표준 입력 전체를 허용하며 등록할 때 제외할 키만 선택할 수 있습니다.
- 연결이 끊겨도 배터리, 물리 음량·음소거와 승인된 입력 이벤트의 마지막 값을 표시합니다. 현재 연결 여부는 연결 센서에서 확인하세요.
- 원래 출력 복구와 물리 음량 동기화는 사용할 수 있을 때 표시합니다. 사용자 설정은 유지합니다. 모의 장치로 검증했습니다. 업데이트 전 Home Assistant를 백업하세요. 되돌리려면 HACS에서 0.16.0을 다시 설치하고 Home Assistant를 재시작하세요.

## 0.16.0 · 2027-01-01

- Update the Bluadio service to 0.16.0 for 626 standard keys and buttons without the 64-control limit. Existing approvals stay unchanged. New input devices enable keys on save. Configure mouse movement and gamepad analog axes separately. Both start off.
- Approved presses appear in HA Activity. Avoid keyboards used for passwords. Check automations for the new default `_input_event` suffix. Device settings now include back navigation. Confirm physical volume sync in Repairs on first use. Output recovery appears when needed.
- Back up HA before upgrading. To roll back, clear expanded approvals and reinstall 0.15.0 through HACS. Tested with simulated Bluetooth devices only.

- Bluadio 서비스도 0.16.0으로 업데이트하면 64개 제한 없이 표준 키와 버튼 626개를 지원합니다. 기존 승인은 유지됩니다. 마우스 이동량 토글과 게임패드 아날로그 축 다중 선택은 기본으로 꺼져 있습니다.

- 장치 메뉴와 설정 폼에 이전 단계 이동을 추가했습니다. 전용 입력 장치는 별도 HID 스위치 없이 등록 설정을 저장하면 입력을 받습니다. 오디오 장치의 선택적 HID 권한은 유지합니다.
- **업데이트 전 확인** — 허용한 키와 버튼 누름이 HA 로그북에 기록됩니다. 민감한 키보드는 등록 해제하세요. **입력 이벤트** 기본 ID가 `_input_event`로 바뀌므로 자동화 참조를 확인하세요.
- 물리 음량 동기화의 첫 확인은 수리 화면에서 진행합니다. 출력 복구 버튼은 복구가 필요할 때 표시합니다.
- 업데이트 전에 HA를 백업하세요. 복구하려면 확장된 승인을 해제하고 HACS에서 0.15.0을 다시 설치하세요. 모의 Bluetooth 환경에서 검증했으며 실기기는 미확인입니다.

## 0.15.0 · 2027-01-01

- **Approved input** now identifies each allowed key or button in `control` alongside `event_type`. Left and right clicks report `btn_left` and `btn_right`. Wheel, axis and optional relative motion events include `value`. Existing exclusions are preserved.
- **Privacy:** Review approved keys before upgrading. Key codes can reveal passwords and appear in Home Assistant state, restore snapshots, automation traces and connected apps. Disable HID input on sensitive keyboards. Recorder protection for the separate `bluadio_hid_input` event remains in place.
- For standalone Bluetooth devices, open **Configure → device → Delete device** to optionally remove pairing. The default keeps pairing. Leave the option off if you paired again outside Bluadio. Back up HA before updating. To roll back, reinstall 0.14.0 through HACS. Removed pairings require pairing again.

**승인된 입력**의 `control` 속성에서 허용한 키와 버튼을 구분합니다. 왼쪽 클릭은 `btn_left`, 오른쪽 클릭은 `btn_right`입니다. 휠·축·선택한 상대 이동량은 `value`로 확인합니다. 기존 제외 목록은 유지합니다.

**개인정보 주의** — 업데이트 전에 허용 목록을 확인하세요. 키 코드로 비밀번호를 유추할 수 있으며 HA 상태, 복구 파일, 자동화 추적과 연결된 앱에 남을 수 있습니다. 민감한 키보드에서는 HID 입력을 끄세요. 별도 상세 이벤트의 Recorder 보호는 유지됩니다.

독립 Bluetooth 장치는 **구성 → 장치 선택 → 장치 삭제**에서 페어링 제거를 선택할 수 있습니다. 기본값은 유지입니다. 등록 후 외부에서 다시 페어링했다면 선택하지 마세요. 업데이트 전 HA를 백업하세요. 복구하려면 HACS에서 0.14.0을 다시 설치하세요. 제거한 페어링은 다시 등록해야 합니다.

## 0.14.0 · 2027-01-01

- New input devices default to automatic reconnection and all standard controls for their device type. Review exclusions before saving, especially for keyboards that may send sensitive keys. Saved approvals are preserved. Pairing checks progress automatically and closing while waiting requests cancellation.
- Mouse and trackball movement stays off by default. Add it in **Input exclusions and additions** with service 0.15.0. The default interval is 250 ms (100–5000 ms). Check the Recorder exclusion in the guide for event details.
- Translated control labels, connection diagnostics and a notification explaining individual device removal after group restoration. Back up HA before updating. To roll back, disable movement, reinstall 0.13.0 via HACS and restore your backup if needed.

새 입력 장치는 자동 재연결과 장치 종류에 맞는 기본 입력을 미리 선택합니다. 키보드는 민감한 키 입력이 포함될 수 있으니 저장 전에 제외할 입력을 확인하세요. 기존 승인 목록은 유지합니다. 페어링 상태를 자동 확인하고 대기 중 창을 닫으면 취소를 요청합니다.

마우스·트랙볼 이동량은 기본 제외됩니다. 서비스 0.15.0에서 **입력 제외 및 추가**로 켤 수 있습니다. 기본 250ms, 범위 100~5000ms입니다. 상세값은 사용 안내서의 Recorder 제외 설정을 확인하세요. 입력 이름을 번역하고 연결 진단과 그룹 복원 후 개별 삭제 알림을 추가했습니다. 업데이트 전 HA를 백업하세요. 복구 시 이동량을 해제하고 HACS에서 0.13.0을 다시 설치한 뒤 필요하면 백업을 복원하세요.

## 0.13.0 · 2027-01-01

- Reorganize subentry groups into **Proxies**, **Audio devices** (speakers, headsets, microphones and wired outputs) and **Input devices** (standalone HID and media-control devices). Existing `0.12.x` `Speakers` and `Bluetooth devices` groups migrate automatically while preserving device IDs, user-assigned names, `entity_id` and `unique_id` values. Legacy standalone microphone/Assist devices stay under **Audio devices**.
- Unify **Add audio device** and **Add input device** on the live scan picker with explicit adapter selection when multiple paths are available, approval (`Use as speaker`, `Add Bluetooth features`, optional PIN display), pending registration resume, and per-role activation after registration. Audio-only proxies keep the multi-proxy live scan list.
- Move device management (output settings, roles, HID controls, button learning, editing/cleanup, Assist setup and connection settings) into the gear icon (**Configure**) of **Audio devices** and **Input devices**. Remove the separate flow-based delete menu and use Home Assistant’s device **Delete** action instead. Deleting an audio output removes linked Bluetooth registrations first after confirming cleanup; input-only devices exclude microphone, Assist and output-recovery entities.
- Ensure device removal cleans up every Bluetooth entity suffix (including microphone, capture, Assist, restore-output and physical-volume switches).
- Preserve all `0.12.1` manual update recovery, Repairs reporting and physical-volume readback safeguards. Back up Home Assistant before updating; to revert, reinstall `0.12.1` through HACS and restore the backup if needed.

하위 항목을 **프록시**, **오디오 장치**(스피커·헤드셋·마이크·유선 출력), **입력 장치**(독립 HID·미디어 제어 장치) 세 그룹으로 재편했습니다. 기존 `0.12.x`의 **스피커**·**Bluetooth 장치** 그룹은 기기 ID, 사용자 지정 이름, `entity_id`, `unique_id`를 유지한 채 자동 이전됩니다. 기존 단독 마이크·Assist 장치는 **오디오 장치** 그룹에 남습니다.

- **오디오 장치 추가**와 **입력 장치 추가**를 실시간 검색 목록으로 통합하고, 경로가 둘 이상일 때 어댑터 선택, 명시적 승인(**스피커로 사용**, **Bluetooth 기능 추가**, 선택적 PIN 표시), 진행 중 등록 확인, 등록 직후 역할 활성화 단계를 추가했습니다. 오디오 전용 구버전 프록시는 기존 다중 프록시 검색을 유지합니다.
- 출력 설정, 역할, HID 입력 승인, 버튼 학습·편집·정리, Assist 설정, 연결 설정을 **오디오 장치**·**입력 장치** 그룹의 톱니바퀴(**구성**) 메뉴로 모았습니다. 별도의 제거 흐름 메뉴를 없애고 HA 기기 페이지의 **삭제**로 일원화했습니다. 출력 기기를 삭제할 때는 연결된 Bluetooth 등록을 먼저 확인 삭제하며, 입력 장치에는 마이크·Assist·원래 출력 복구 엔티티를 만들지 않습니다.
- 장치 삭제 시 마이크, 수음 상태, Assist, 출력 복구, 물리 음량 스위치를 포함한 모든 Bluetooth 엔티티를 정리하도록 보완했습니다.
- `0.12.1`의 수동 업데이트 복구, 수리(Repairs) 오류 표시, 물리 음량 읽기 보호를 유지합니다. 업데이트 전 HA를 백업하고 되돌리려면 HACS에서 `0.12.1`을 다시 설치한 뒤 필요 시 백업을 복원하세요.

## 0.12.1 · 2027-01-01

- Restore the Home Assistant install button after a confirmed proxy download failure and a successful release check. Checking never starts an installation. The integration verifies the selected version again before installing. If the version changes, review it and choose Install again.
- Report proxy update failures through Notifications and Repairs. A new release check does not dismiss a previous failure. Check the proxy network after a download failure and stop playback before installing. Do not repeat an unconfirmed installation.
- Update the **Bluadio integration** through HACS and restart Home Assistant. Existing service installations do not need to be replaced for this fix.

서비스 다운로드가 실패한 뒤 업데이트 확인에 성공하면 HA에서 설치 버튼을 다시 사용할 수 있습니다. 설치 직전 버전이 바뀌면 요청을 중단합니다. 이전 실패는 알림과 수리 화면에 남습니다. HACS에서 **Bluadio 통합**을 업데이트한 뒤 HA를 재시작하세요. 이 수정에 서비스 재설치는 필요하지 않습니다.

## 0.12.0 · 2027-01-01

- Update Bluadio to 0.14.0 first, then update this integration through HACS and restart Home Assistant. Existing pairings and BLE address restrictions are preserved.
- Register approved Bluetooth devices and use battery reporting, AVRCP controls, HID events, button learning and optional physical volume control. Start at low volume.
- Configure an approved microphone and Assist pipeline. Same-headset switching is opt-in. Only fully received seekable tracks up to 8 MiB can resume after confirmed output recovery and a successful response.
- Download diagnostics to check service capabilities, state request latency and BLE activity. Ethernet improved playback in a user report. Physical headset switching, volume behavior and prolonged BLE coexistence remain unverified.
- If playback stalls, turn off the BLE proxy. If headset recovery fails, reconnect the original output and check its status before retrying. Back up Home Assistant before updating. To revert, reinstall 0.11.0 through HACS and restore the backup if necessary.

서비스를 0.14.0으로 먼저 업데이트하고 HACS에서 통합을 업데이트한 뒤 HA를 재시작하세요. 장치 등록, 배터리, 미디어 버튼, HID 버튼 학습, 물리 음량, 마이크와 Assist를 지원합니다. 같은 헤드셋 전환은 별도 허용이 필요합니다. 재생 중인 곡은 완전히 수신된 8 MiB 이하의 탐색 가능한 음원만 복구 대상입니다. LAN 전환 후 개선이 관찰됐으며 장시간 BLE 병행과 실제 헤드셋·음량 동작은 미검증입니다. 끊기면 BLE 프록시를 끄고 원래 출력을 확인하세요. 업데이트 전 HA를 백업하고 필요한 경우 HACS에서 0.11.0을 다시 설치한 뒤 백업을 복원하세요.


## 0.11.0 · 2026-12-31

- Update both Bluadio v0.12.0 and hass-bluadio 0.11.0 for the new BLE settings. Automatic scanning listens passively when supported and briefly switches to active scanning on Home Assistant requests. Otherwise it uses active scanning.
- Home Assistant now shows short `BA-…` adapter identifiers. These are not Bluetooth addresses.
- Choose 1–8 BLE connection slots per adapter (default 1). Allowing connections to all BLE devices requires an explicit choice. Updating preserves existing address restrictions.
- The BLE proxy stays off by default. Multiple connections are experimental. Use Ethernet for the proxy. Wi-Fi with built-in Bluetooth on Raspberry Pi can interrupt playback. If playback stalls, disable the BLE proxy and restart playback.

- 새 BLE 설정을 사용하려면 Bluadio v0.12.0과 hass-bluadio 0.11.0을 함께 업데이트하세요. 자동 스캔은 수동 스캔이 지원되면 평소에는 광고만 듣고 Home Assistant 요청 시 잠시 활성 스캔합니다. 수동 스캔이 지원되지 않으면 활성 스캔합니다.
- Home Assistant에서 어댑터를 짧은 `BA-…` 식별자로 표시합니다. 이 값은 Bluetooth 주소가 아닙니다.
- 어댑터별 BLE 연결 슬롯을 1~8개로 설정할 수 있습니다. 기본값은 1개입니다. 모든 BLE 기기 연결은 직접 허용해야 하며 업데이트해도 기존 주소 제한은 유지됩니다.
- BLE 프록시는 기본 꺼짐이며 다중 연결은 실험적입니다. 프록시는 유선랜을 권장합니다. 라즈베리 파이에서 Wi-Fi와 내장 Bluetooth를 함께 쓰면 재생이 끊길 수 있습니다. 끊기면 BLE 프록시를 끄고 다시 재생하세요.

## 0.10.1 · 2026-12-31

- The Bluetooth proxy now uses Home Assistant’s public Bluetooth APIs. When a route becomes unavailable, Home Assistant chooses the next scanner. This may take until the next advertisement.
- Removing a device from the approval list now prevents its old connection route from returning when the scanner registers again.
- **Known issue:** Scanning can still interrupt playback on Raspberry Pi systems using Wi-Fi and built-in Bluetooth. Keep **Use Bluetooth proxy** off for now.
- Tested with simulated devices on Home Assistant 2026.8.0 and 2026.10.4. Physical adapters were not tested.

- Bluetooth 프록시가 Home Assistant의 공개 Bluetooth API를 사용합니다. 연결 경로를 사용할 수 없게 되면 Home Assistant가 다음 스캐너를 선택합니다. 다음 광고를 받을 때까지 기다려야 할 수 있습니다.
- 승인 목록에서 기기를 제거한 뒤 스캐너가 다시 등록될 때 해당 기기의 이전 연결 경로가 복원되는 문제를 수정했습니다.
- **알려진 문제** — Wi-Fi와 내장 Bluetooth를 쓰는 라즈베리 파이에서 스캔 중 재생이 끊길 수 있습니다. 당분간 **Bluetooth 프록시 사용**을 꺼 두세요.
- Home Assistant 2026.8.0과 2026.10.4에서 모의 기기로 검증했습니다. 실물 어댑터는 시험하지 않았습니다.

## 0.10.0 · 2026-12-31

- Follow a proxy to its new IP address, for example from Wi-Fi to Ethernet, without registering it again. The new address is used only when the registered one stops answering and the pinned certificate and proxy ID match. Stop playback before moving a proxy, because it may end during the move.
- Name proxies by their ID, such as **Bluadio 1a2b3c4d**, instead of their IP address. Forms show the address next to the name. Names you gave and existing entity IDs do not change.
- **Check your automations:** for proxies without a name of your own, the options of a speaker's proxy select and the `proxy` attribute now show the new name instead of the IP address.
- **Known problem:** Do not use the Bluetooth proxy for now. On a Raspberry Pi with Wi-Fi and built-in Bluetooth, playback stops after about 40 seconds while scanning. Keep **Use Bluetooth proxy** off.
- Tested with simulated proxies against Home Assistant 2026.8.0 and 2026.10.4. Moving a real proxy from Wi-Fi to Ethernet is not yet verified. If the address does not change by itself, use **Reconfigure**.

- 프록시의 IP 주소가 Wi-Fi에서 유선랜으로 바뀌는 등 달라져도 다시 등록하지 않고 따라갑니다. 등록된 주소가 응답하지 않고, 고정한 인증서와 프록시 ID가 일치할 때만 새 주소를 사용합니다. 옮기는 동안 재생이 끝날 수 있으니 먼저 재생을 멈추세요.
- 프록시 이름을 IP 주소 대신 **Bluadio 1a2b3c4d**처럼 ID로 표시합니다. 설정 화면에는 주소를 함께 보여 줍니다. 직접 붙인 이름과 기존 엔티티 ID는 바뀌지 않습니다.
- **자동화 확인:** 이름을 직접 붙이지 않은 프록시는 스피커의 프록시 선택 항목과 `proxy` 속성이 IP 주소 대신 새 이름으로 바뀝니다.
- **알려진 문제:** Bluetooth 프록시는 당분간 사용하지 마세요. Wi-Fi와 내장 Bluetooth를 쓰는 라즈베리 파이에서 스캔 중 재생하면 약 40초 만에 끊깁니다. **Bluetooth 프록시 사용**을 끈 상태로 두세요.
- Home Assistant 2026.8.0과 2026.10.4에서 모의 프록시로 검증했습니다. 실제 프록시를 Wi-Fi에서 유선랜으로 옮기는 시험은 아직 하지 않았습니다. 주소가 자동으로 바뀌지 않으면 **재구성**을 이용하세요.

## 0.9.1 · 2026-12-31

- List the Bluadio adapter on Home Assistant's Bluetooth page when the Bluetooth proxy is on. Home Assistant shows one adapter per integration entry, so with several proxy adapters only one is listed; all of them keep receiving.
- Save the Bluetooth proxy settings while the proxy is off, let the approved addresses be cleared, and show readable, translated names for every setting.
- Stop using dictionary access on device information, which stops working in Home Assistant 2027.12.
- **Known problem:** Do not use the Bluetooth proxy for now. On a Raspberry Pi with Wi-Fi and built-in Bluetooth, playback stops after about 40 seconds while scanning. This release does not fix it. Keep **Use Bluetooth proxy** off.
- Tested with simulated proxies against Home Assistant 2026.8.0 and 2026.10.4. The adapter entry and the new settings form are not yet verified on a real installation.

- Bluetooth 프록시를 켜면 Home Assistant의 Bluetooth 페이지에 Bluadio 어댑터를 표시합니다. Home Assistant는 통합 항목당 어댑터를 하나만 표시하므로 프록시 어댑터가 여러 개면 하나만 보입니다. 수신은 모두 계속됩니다.
- Bluetooth 프록시가 꺼져 있어도 나머지 설정을 저장하고, 승인 주소를 모두 지울 수 있게 했습니다. 모든 항목을 알아보기 쉬운 한국어 이름으로 표시합니다.
- Home Assistant 2027.12부터 동작하지 않는 기기 정보의 딕셔너리식 접근을 제거했습니다.
- **알려진 문제:** Bluetooth 프록시는 당분간 사용하지 마세요. Wi-Fi와 내장 Bluetooth를 쓰는 라즈베리 파이에서 스캔 중 재생하면 약 40초 만에 끊깁니다. 이번 버전에서는 고치지 않았습니다. **Bluetooth 프록시 사용**을 끈 상태로 두세요.
- Home Assistant 2026.8.0과 2026.10.4에서 모의 프록시로 검증했습니다. 어댑터 표시와 새 설정 화면은 실제 설치 환경에서 아직 확인하지 않았습니다.

## 0.9.0 · 2026-12-31

- Add optional Home Assistant Bluetooth proxy support in integration options (off by default). Requires [Bluadio 0.11.0](https://github.com/eigger/bluadio/releases/tag/v0.11.0); older services continue audio playback unchanged.
- Configure per-adapter roles and supported scan modes, opt in separately to GATT connections, and route only approved addresses/address types with service `connectable=true` to the connectable scanner (unapproved or revoked advertisements stay receive-only and immediately clear stale connectable paths).
- Include a remote Bleak/GATT client with source pinning, no duplicate mutating writes, aligned connect/cancel timeouts, offline disable precedence across reconnect/401, per-adapter scan error diagnostics with recovery hints, and no raw addresses, advertisement payloads, or secrets in diagnostics.
- Tested with simulated proxies against Home Assistant 2026.8.0 (`habluetooth 6.26.5`) and 2026.10.4 (`habluetooth 7.1.2`). Long-run coexistence and physical GATT writes, notifications, and pairing are not yet verified.

- 통합 옵션에 선택적 Home Assistant Bluetooth 프록시 기능을 추가합니다(기본 꺼짐). [Bluadio 0.11.0](https://github.com/eigger/bluadio/releases/tag/v0.11.0)이 필요하며, 구버전 서비스에서도 오디오 재생은 그대로 유지됩니다.
- 어댑터별 역할과 지원 스캔 모드를 선택하고, GATT 연결을 별도로 허용하며, HA 로컬 승인과 서비스의 `connectable=true`를 모두 만족하는 주소·유형만 연결 가능 경로로 등록합니다(미승인·철회 광고는 수신 전용으로 유지하며 기존 연결 가능 이력을 즉시 무효화합니다).
- 출처 고정, 변경 작업 중복 실행 방지, 연결 시간 한도·취소 정렬, 재접속·401 이후 오프라인 비활성화 우선 적용, 어댑터별 검색 오류 진단·복구 안내를 포함하며 진단에는 원시 주소·광고 원문·비밀값을 노출하지 않습니다.
- Home Assistant 2026.8.0(`habluetooth 6.26.5`) 및 2026.10.4(`habluetooth 7.1.2`)에서 모의 프록시로 검증했습니다. 장시간 공존과 실기기 GATT 쓰기·알림·페어링은 아직 확인하지 않았습니다.

## 0.8.0 · 2026-12-31

- Choose the Bluetooth codec or wired format with a select on the speaker's device page. Saved choices are kept. The list stays available after a speaker disconnects, until Home Assistant restarts or the integration reloads.
- **Speaker settings** no longer repeats the codec, wired format and **Keep Bluetooth connected**. Use the entities under **Configuration**.
- Add a **Check for updates** button to proxies with service 0.6.0 or later.
- Show a proxy as up to date right after an update instead of **Unknown** until its first release check.
- Show ongoing activity instead of a progress bar stuck at 95% while a proxy swaps versions and restarts.
- Fix the missing icon of **Bluetooth delay reporting**.

- Bluetooth 코덱과 유선 형식을 스피커 기기 페이지의 선택 엔티티로 바꿉니다. 저장한 값은 유지됩니다. 목록은 스피커 연결이 끊겨도 HA를 다시 시작하거나 통합을 다시 불러오기 전까지 남습니다.
- **스피커 설정**에서 코덱, 유선 형식, **블루투스 연결 유지**를 뺐습니다. **구성**의 엔티티를 사용하세요.
- 서비스 0.6.0 이상인 프록시에 **업데이트 확인** 버튼을 추가했습니다.
- 프록시 업데이트 직후 첫 버전 확인 전까지 **알 수 없음**으로 표시되던 문제를 고쳤습니다. 바로 최신 버전으로 표시합니다.
- 프록시가 버전을 교체하고 재시작하는 동안 95%에서 멈춰 보이던 진행률을 진행 중 표시로 바꿨습니다.
- **Bluetooth 지연 보고 지원** 아이콘이 나오지 않던 문제를 고쳤습니다.

## 0.7.0 · 2026-12-31

- Add USB DAC, AUX and HDMI speakers, per-speaker audio preferences and diagnostics comparing requested and actual output.
- Add six actions to scan, pair, list speakers, diagnose, test and remove.
- With Bluadio 0.8.0, Bluetooth speaker diagnostics show whether delay reporting was observed and the current reported delay in ms. Older services show unconfirmed reporting and an unknown delay.

- USB DAC, AUX, HDMI 스피커를 추가하고 스피커별 음질 설정과 실제 출력을 비교할 수 있습니다.
- 검색, 페어링, 스피커 목록 조회, 진단, 테스트, 제거 액션을 추가했습니다.
- Bluadio 0.8.0과 함께 사용하면 Bluetooth 스피커별 진단에서 지연 보고 지원 여부와 현재 보고값(ms)을 확인할 수 있습니다. 이전 서비스에서는 지원 여부가 미확인으로 표시됩니다.

## 0.6.0 · 2026-12-31

- Show a speaker as connected through its proxy on the device page when only one proxy can play it. Speakers on two or more proxies get a **Proxy** select under **Configuration** to choose Automatic or one proxy. It matches Speaker settings and cannot be changed during playback or pairing.
- Add diagnostic sensors. Speakers: **Bluetooth connection** (the `proxy` attribute names the proxy) and **Last error**. Proxies: **Status**, **Address**, **Bluetooth adapter** and **Speaker in use**. With service 0.7.0 or older, a speaker switched off while idle may still appear connected; update the service to 0.7.1.
- Add icons, including clearer ones for **Keep Bluetooth connected**.

- 재생할 수 있는 프록시가 하나인 스피커는 기기 페이지에 그 프록시를 통해 연결된 것으로 표시합니다. 프록시가 둘 이상이면 **구성**의 **프록시**에서 자동이나 특정 프록시를 고를 수 있습니다. 스피커 설정과 같은 값이며 재생·페어링 중에는 바꿀 수 없습니다.
- 진단 센서를 추가했습니다. 스피커는 **블루투스 연결**(연결된 프록시는 `proxy` 속성)과 **마지막 오류**, 프록시는 **동작 상태**, **주소**, **블루투스 어댑터**, **사용 중인 스피커**입니다. 서비스 0.7.0 이하에서는 대기 중에 끈 스피커가 연결된 것으로 남을 수 있으니 0.7.1로 업데이트하세요.
- **블루투스 연결 유지**를 포함해 상태에 맞는 아이콘을 추가했습니다.

## 0.5.0 · 2026-12-30

- Add per-speaker **Keep Bluetooth connected** (default on) both as a **Configuration** switch on each speaker's device page and in **Speaker settings**, synced automatically across both views. Single-proxy or pinned multi-proxy speakers stay connected while idle (requires Bluadio service 0.7.0 or newer; older services continue to work).
- Force Bluetooth disconnect (`disconnect=true`) on speaker deletion and cancelled pairing recovery.
- Remove the proxy **Automatic speaker scan** switch and clean up legacy `*-automatic-scan` switch entities on setup.

- 스피커별 **블루투스 연결 유지**(기본 켜짐)를 스피커 기기 페이지의 **구성** 스위치와 **스피커 설정** 양쪽에 추가했으며 두 화면이 자동으로 동기화됩니다. 단일 프록시 또는 고정된 다중 프록시 스피커는 대기 중에도 연결을 유지합니다(Bluadio 서비스 0.7.0 이상 필요, 구버전 서비스도 계속 동작).
- 스피커 삭제 및 페어링 취소 복구 시 `disconnect=true`로 강제 연결 해제합니다.
- 프록시 **스피커 자동 검색** 스위치를 제거하고 설정 시 기존 `*-automatic-scan` 엔티티를 정리합니다.

## 0.4.1 · 2026-12-30

- Show `idle` with `busy: true` instead of `unavailable` when another speaker is using the same proxy's Bluetooth adapter, and report a clear `adapter_busy` error on playback attempts without sending a lease request. Multi-proxy setups automatically route to a free proxy.
- Reconcile ended leases before `control()`, `select_sound_mode()`, and user queue skips so a service restart or ended session does not leave the player stuck in `unknown`. Keep `buffering` when changing volume or mute before the first proxy report.
- Refresh entity state immediately when a lease renewal ends and releases cleanly, wait for slow disconnects during graceful Home Assistant reload/shutdown, and bound WebSocket handshake waits to 10 seconds.
- Unpair Home Assistant-owned Bluetooth bonds when deleting a speaker, label already-paired speakers in **Add speaker**, and handle pairing audio connection failures clearly (60-second poll limit).
- Show live service update progress percentage (`update_percentage`) while an update is pending or installing (requires Bluadio service 0.6.1 or newer; older services continue to show `None`).

- 같은 프록시의 Bluetooth 어댑터를 다른 스피커가 사용 중일 때 `unavailable` 대신 `idle`과 `busy: true`로 표시하고, 재생 시도 시 임대 요청 없이 `adapter_busy` 오류를 안내합니다. 프록시가 여러 대면 비어 있는 프록시로 자동 선택합니다.
- 서비스 재시작이나 이미 종료된 세션을 `control()`, `select_sound_mode()`, 사용자 곡 이동 전에 먼저 대조해 `unknown` 고착을 방지하고, 첫 프록시 보고 전 볼륨·음소거 변경 시 `buffering` 상태를 유지합니다.
- 임대 갱신 종료로 정상 해제될 때 엔티티 상태를 즉시 갱신하고, HA 정상 종료·재로드 시 느린 연결 해제를 대기하며, WebSocket 연결 핸드셰이크를 10초로 제한합니다.
- 스피커 삭제 시 HA가 생성한 페어링을 해제하고, **스피커 추가**에 이미 페어링된 스피커를 표시하며, 오디오 연결 실패 안내와 폴링 제한(60초)을 맞췄습니다.
- 서비스 업데이트 진행 중 진행률(`update_percentage`)을 표시합니다(Bluadio 서비스 0.6.1 이상 필요, 구버전은 `None`).

## 0.4.0 · 2026-12-30

- Only one Bluadio hub can be added. **Add integration** now points you to **Add proxy** on the Bluadio integration page. Discovered proxies still join the existing integration.
- Fix discovery of other proxies after one discovered proxy was ignored.
- **Add speaker** is one screen. The scan starts at once, each speaker appears as soon as it is found, and you can choose one and select **Create** during the scan. **Stop** and **Scan again** are on the same screen. Reload the Home Assistant page or restart the app after updating.
- Stopping now waits up to 10 seconds for the speaker to disconnect. It no longer reports **Output termination is unconfirmed** when that takes more than a moment. The same applies when a queue ends.
- Refreshing the update entity now checks GitHub for a new Bluadio service at once. This needs a service newer than 0.5.0, which also checks every 6 hours on its own.
- The update entity shows the last successful check in `last_checked` and its result in `check_status`. If a check fails, the last known version stays visible.

## 0.3.0 · 2026-12-30

- Group proxies and speakers separately. Existing devices migrate automatically. To delete one device, open its device page. Back up Home Assistant before updating.
- Add queue controls, local audio search, track details and volume steps. Remove speaker discovery prompts. Manual pairing remains available.
- Update the proxy to 0.5.0 for automatic advance, repeat, shuffle, announcements that restore music and sound modes.
- Keep seeks on their original track and check the proxy’s command result without resending a lost request.

## 0.2.0 · 2026-12-30

- Move within a track with the progress bar. This needs Bluadio service 0.4.0. If the proxy does not hold that part of a very long file, a message says so and playback continues.
- Requires Home Assistant 2026.8.0. This replaces a function that Home Assistant 2027.8.0 removes and ends the warning about it in the log.

## 0.1.5 · 2026-12-30

- Service updates can be installed from the update entity without registering the proxy again. This needs Bluadio service 0.3.1. Update an older service once with `bluadio update` on the proxy.

## 0.1.4 · 2026-12-30

- The player no longer turns **Unknown** for a moment after every command. It keeps its last confirmed state, and shows **Buffering** for a new track, until the proxy answers. A command without an answer still shows **Unknown**.
- A finished track shows **Idle** at once instead of **Unknown**.
- Show playback position and duration. This needs Bluadio service 0.3.0 on the proxy. The duration of some files appears only once they have been received completely.
- Every standalone proxy now has an update entity with its installed and latest service version. Earlier versions hid it unless the proxy was registered with update permission. Installing from Home Assistant still needs that permission, and the entity says how to grant it.

## 0.1.3 · 2026-12-30

- Speakers can now be chosen as the player on the **Media** page and browse Home Assistant's audio files and text-to-speech. Earlier versions did not appear there.
- Choosing internet radio or another external source now says that it is not supported. Proxies only fetch media from Home Assistant.

## 0.1.2 · 2026-12-30

- **Add speaker** on the integration page replaces the Configure menu. Guidance, scan, choice and pairing now happen in one dialog, on all proxies at once. If nothing is found, it says why and scans again.
- Speakers are listed on the integration page next to the proxies, not below them. Existing speakers keep their names, entity IDs and settings.
- The Configure menu is gone. Rename, pin a proxy or drop a proxy with the gear next to the speaker, and remove it with **Delete**. Register a proxy again with **Reconfigure** on the integration. Remove a proxy on its device page; its speakers stay. Automatic scanning is a switch on the proxy.
- Removed without a replacement: ignoring devices, cancelling an old pairing and switching output. Found speakers are only announced until the first one is added, unfinished pairings are cleaned up automatically, and output changes by stopping one speaker and playing on another. Devices you ignored earlier stay silent and can still be added.
- Deleting a speaker stops its playback and removes it from every proxy, including proxies that are offline at the time.
- Before returning to 0.1.1 or earlier, back up Home Assistant. Speakers keep working there, but renaming or deleting them on the integration page has no effect until you update again.
- **Add speaker** always scans first, so an old find cannot be chosen after the proxy has forgotten it.
- A failed pairing now says why: the speaker refused or did not answer, ran out of time or disappeared. Other failures show the error code, which is also written to the Home Assistant log.
- One late or lost reply from the proxy no longer stops playback or cancels a pairing. Home Assistant tries again until the 15-second lease ends.

## 0.1.1 · 2026-12-30

- Speakers that do not announce their audio profile before pairing now appear when approving a pairing, marked as not confirmed. Earlier versions hid them. Devices that turn out not to play audio are reported as such.
- A device found by several scans is listed once per adapter, and a choice stays valid when a new scan finishes.
- Scanning and approving now say when the proxy has no usable Bluetooth adapter, for example because it is off.

## 0.1.0 · 2026-12-30

- First release, with the same code as 0.1.0b1. Not yet tested on real hardware. Requires Home Assistant 2026.7.0, which fixes a cross-site scripting vulnerability in Home Assistant ([GHSA-wx4m-69m9-gx3m](https://github.com/advisories/GHSA-wx4m-69m9-gx3m)), and Bluadio service 0.1.0b1.

- Added certificate-pinned enrollment and multiple proxy devices under one HA entry.
- Added speaker approval, route selection, media controls and service update checks.
- Added a pairing progress screen. Closing it cancels the job. Rejected or interrupted pairings now resolve without blocking other speakers.
- Reloading waits at most about 15 seconds for running operations. Speakers can be renamed during playback.
- Upgrades keep earlier session and pairing records. If those records are lost or restored from an old backup, playback works again after every proxy registered for the speaker has reconnected. Records from a newer version are left unchanged.
- Added English and Korean setup flows, HACS packaging and Home Assistant tests.
- Automatic routing now uses a preferred proxy, last confirmed route and fresh signal measurements. Active playback stays on its original route.
- Update entities check installed versions and API compatibility, report rollback and preserve unresolved requests through restarts.
- Linux tests exercised speech streaming, output switching, lost command receipts and signed test upgrades. Physical Bluetooth and production upgrade acceptance remain open.
- Discovered proxies and speaker routes are now labelled by address. Recovery messages name the media_player.media_stop action, because Home Assistant shows no Stop button for these players.

## 0.1.2 · 2026-12-30

- 구성 메뉴 대신 통합 화면의 **스피커 추가**를 사용합니다. 안내와 검색, 선택, 페어링을 한 창에서 진행하며 모든 프록시에서 한꺼번에 검색합니다. 찾지 못하면 이유를 알리고 다시 검색할 수 있습니다.
- 스피커를 프록시 아래가 아니라 통합 화면에 나란히 표시합니다. 기존 스피커의 이름, 엔티티 ID, 설정은 유지됩니다.
- 구성 메뉴를 없앴습니다. 스피커 옆 톱니바퀴에서 이름을 바꾸거나 프록시를 고정하거나 일부 연결을 제거하고, **삭제**로 스피커를 제거합니다. 프록시는 통합의 **재구성**에서 다시 등록하고 기기 화면에서 삭제합니다. 프록시를 삭제해도 스피커는 남습니다. 자동 검색은 프록시의 스위치로 바뀌었습니다.
- 대체 기능 없이 없앤 항목은 기기 무시, 이전 페어링 취소, 출력 전환입니다. 발견 알림은 첫 스피커를 추가할 때까지만 표시합니다. 끝나지 않은 페어링은 자동으로 정리합니다. 출력은 한 스피커를 정지하고 다른 스피커에서 재생해 바꿉니다. 전에 무시한 기기는 계속 알리지 않으며 언제든 추가할 수 있습니다.
- 스피커를 삭제하면 재생을 멈추고 모든 프록시에서 등록을 지웁니다. 꺼져 있던 프록시는 다시 연결될 때 정리합니다.
- 0.1.1 이하로 되돌리기 전에 HA를 백업하세요. 스피커는 계속 동작하지만 통합 화면에서 이름을 바꾸거나 삭제한 내용은 다시 업데이트할 때까지 적용되지 않습니다.
- **스피커 추가**는 항상 새로 검색한 뒤 고르게 합니다. 프록시가 이미 잊은 예전 결과를 골라 실패하는 일을 막습니다.
- 페어링에 실패하면 이유를 알려 줍니다. 스피커가 거절했거나 응답하지 않은 경우, 시간이 초과된 경우, 스피커가 사라진 경우를 구분합니다. 그 밖의 실패는 오류 코드를 표시하고 Home Assistant 로그에도 남깁니다.
- 프록시의 응답이 한 번 늦거나 끊겨도 재생이 멈추거나 페어링이 취소되지 않습니다. Home Assistant가 15초 임대가 끝날 때까지 다시 시도합니다.

## 0.1.1 · 2026-12-30

- 페어링 전에 오디오 기능을 알리지 않는 스피커도 승인 목록에 미확인 표시와 함께 나옵니다. 이전에는 숨겨졌습니다. 소리를 재생할 수 없는 기기로 판명되면 이유를 알립니다.
- 여러 번 검색된 기기를 어댑터마다 한 번만 표시하고, 새 검색이 끝나도 선택을 유지합니다.
- 프록시의 Bluetooth 어댑터를 사용할 수 없으면(꺼짐 등) 검색과 승인 화면에서 알립니다.

## 0.1.0 · 2026-12-30

- 첫 정식 버전이며 코드는 0.1.0b1과 같습니다. 실제 기기에서 검증하지 않았습니다. 교차 사이트 스크립팅 취약점([GHSA-wx4m-69m9-gx3m](https://github.com/advisories/GHSA-wx4m-69m9-gx3m))이 수정된 Home Assistant 2026.7.0 이상과 Bluadio 서비스 0.1.0b1이 필요합니다.

- 인증서 지문을 확인해 프록시 여러 대를 통합 항목 하나에 등록합니다.
- 스피커 승인과 경로 선택, 미디어 제어, 서비스 업데이트 확인 기능을 추가했습니다.
- 페어링 진행 화면을 추가했습니다. 창을 닫으면 작업을 취소합니다. 거절되거나 중단된 페어링이 다른 스피커를 막지 않도록 자동으로 정리합니다.
- 재로드할 때 진행 중인 작업을 최대 약 15초 기다립니다. 재생 중에도 스피커 이름을 바꿀 수 있습니다.
- 업데이트해도 이전 세션과 페어링 기록을 유지합니다. 기록이 유실되거나 오래된 백업으로 복원해도 해당 스피커의 프록시가 모두 다시 연결되면 재생할 수 있습니다. 더 새로운 버전의 기록은 변경하지 않습니다.
- 영문·한국어 설정 화면과 HACS 패키징, HA 테스트를 추가했습니다.
- 발견된 프록시와 스피커 경로를 주소로 표시합니다. HA 화면에 정지 버튼이 없어 복구 안내에 media_player.media_stop 액션을 적었습니다.
- 실제 Bluetooth 출력과 실제 SBC의 서비스 업데이트 인수 시험은 남아 있습니다.
