# Changelog

## Unreleased

- A failed pairing now says why: the speaker refused or did not answer, ran out of time or disappeared. Other failures show the error code, which is also written to the Home Assistant log.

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

## 미출시

- 페어링에 실패하면 이유를 알려 줍니다. 스피커가 거절했거나 응답하지 않은 경우, 시간이 초과된 경우, 스피커가 사라진 경우를 구분합니다. 그 밖의 실패는 오류 코드를 표시하고 Home Assistant 로그에도 남깁니다.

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
