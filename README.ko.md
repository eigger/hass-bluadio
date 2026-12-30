<!-- hass-standards:header:start -->
# Bluadio

Home Assistant에서 Bluadio 프록시를 통해 블루투스 스피커를 관리합니다.

[English](README.md) | **한국어**

<!-- hass-standards:badges:start -->
[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5?style=flat)](#installation)
[![Home Assistant minimum](https://img.shields.io/badge/HA-%E2%89%A5%202026.8.0-41BDF5?style=flat)](hacs.json)
[![Tests](https://img.shields.io/github/actions/workflow/status/eigger/hass-bluadio/tests.yml?branch=main&style=flat&label=Tests)](https://github.com/eigger/hass-bluadio/actions/workflows/tests.yml)
[![Validate](https://img.shields.io/github/actions/workflow/status/eigger/hass-bluadio/validate.yml?branch=main&style=flat&label=Validate)](https://github.com/eigger/hass-bluadio/actions/workflows/validate.yml)
[![License](https://img.shields.io/github/license/eigger/hass-bluadio?style=flat)](LICENSE)
[![Downloads](https://img.shields.io/github/downloads/eigger/hass-bluadio/latest/total?style=flat&color=41BDF5&label=Downloads)](https://github.com/eigger/hass-bluadio/releases)
<!-- hass-standards:badges:end -->
<!-- hass-standards:header:end -->

<a id="installation"></a>

## 설치

**실제 기기는 한 가지 구성에서만 확인했습니다.** Raspberry Pi로 Divoom DitooPro를 페어링하고 소리를 재생했습니다. 다른 스피커, 여러 프록시, 장시간 재생은 모의 장치로만 시험했거나 아직 확인하지 못했습니다.

1. 오디오 장치에 [Bluadio 서비스](https://github.com/eigger/bluadio/blob/main/README.ko.md)를 설치하고 화면에 나온 주소, 지문, 코드를 준비합니다.
2. 아래 버튼으로 HACS에 이 저장소를 추가하고 최신 버전을 다운로드합니다.
3. Home Assistant를 재시작합니다.

로컬 소스를 시험하려면 HA 설정 폴더 아래에 `custom_components/bluadio`를 복사하고 재시작합니다.

HA 내부 URL을 설정한 뒤 설정 → 기기 및 서비스 → 통합 구성요소 추가에서 Bluadio를 선택합니다. 브리지 주소, 설치 화면의 SHA-256 지문과 일회용 코드를 입력합니다. 실패하면 장치에서 지문을 확인하고 `bluadio enroll`로 새 코드를 발급합니다. 코드나 HA 저장소를 공유하지 마세요.

제거하려면 통합 항목을 삭제합니다. 연결할 수 없으면 장치에서 `bluadio revoke`를 실행합니다. 통합 파일을 삭제하고 재시작합니다. SBC 서비스는 유지됩니다.

<!-- hass-standards:installation:start -->
[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=eigger&repository=hass-bluadio&category=integration)
<!-- hass-standards:installation:end -->


## 페어링 전 준비

Home Assistant 2026.8.0 이상과 Classic Bluetooth A2DP 어댑터가 있는 별도 호스트의 [Bluadio 서비스](https://github.com/eigger/bluadio)가 필요합니다. BLE 프록시는 스피커 음성을 전송할 수 없습니다. MQTT, ESPHome, Music Assistant 설정은 필요 없습니다. 서비스 0.1.0b1에서 HTTPS 연동과 가상 스피커 재생을 시험했습니다. 실제 Bluetooth 출력은 아직 검증하지 않았습니다.

## 스피커 등록과 관리

**프록시**와 **스피커** 두 그룹에서 기기를 관리합니다. 프록시는 지정한 이름이나 주소로 표시하고 **프록시** 그룹의 톱니바퀴에서 다시 등록할 수 있습니다. 업데이트 전 HA를 백업하세요. 기존 기기와 엔티티는 자동으로 옮깁니다.

1. 자동 발견된 프록시는 주소로 구분합니다. 해당 카드에서 **추가**를 누르거나 HTTPS 주소를 직접 입력합니다. 현장 설치 화면에서 지문을 확인합니다. 프록시를 추가해도 통합 항목 하나에서 관리합니다.
2. 스피커를 페어링 모드로 바꾸고 휴대폰이나 TV와의 연결을 끊습니다. **설정 → 기기 및 서비스 → Bluadio**에서 **스피커 추가**를 선택합니다. 응답하는 모든 프록시에서 최대 30초 동안 한꺼번에 검색하며, 발견한 스피커는 바로 목록에 나옵니다. 이름과 주소 끝자리를 보고 고른 뒤 **생성**을 누르세요. 검색 중에도, 검색이 끝난 뒤에도 됩니다. **생성**이 페어링 승인이며 검색만으로는 연결하지 않습니다. **중지**하면 새로 발견한 것을 더 넣지 않고 목록을 유지하며(프록시의 검색은 30초 안에 끝납니다), **다시 검색**으로 한 번 더 찾습니다. 프록시는 페어링하지 않은 기기를 곧 잊으므로 오래 두지 마세요. 찾지 못하면 이유가 나옵니다. 설치나 업데이트 뒤 목록이 보이지 않으면 페이지를 새로고침하거나 앱을 다시 실행하세요. 페어링 전에는 종류를 알리지 않는 스피커도 있어 **스피커인지 미확인**으로 표시하고 페어링하면서 확인합니다. 소리를 재생할 수 없는 기기면 스피커를 추가하지 않습니다.
3. 같은 스피커를 다른 프록시로도 연결하려면 **스피커 추가**에서 "이 프록시로도 연결"로 표시된 항목을 고릅니다. 이름을 바꾸거나 프록시를 고정하거나 일부 프록시 연결을 제거하려면 **스피커** 그룹의 톱니바퀴를 누르고 스피커를 고릅니다. 이름이 같으면 괄호 안의 짧은 ID로 구분합니다. 자동 모드는 재생 중인 경로를 유지합니다. 새 재생에서는 사용 가능한 경로 중 선호 프록시, 마지막으로 재생을 확인한 경로, 검색 신호가 강한 경로 순으로 선택합니다. 신호가 없거나 같으면 프록시 ID 순으로 결정합니다. 고정 모드는 지정한 프록시가 필요합니다.
4. 재생 전에 미디어 플레이어의 음량을 낮춥니다. **미디어** 화면 아래의 플레이어 목록에서 스피커를 고르고 파일을 선택합니다. 인터넷 라디오 같은 외부 음원은 재생할 수 없습니다. 음성 안내는 자동화에서 `tts.speak` 동작을 선택하고 음성 엔진과 출력 플레이어를 지정합니다. 프록시에서 HA 내부 URL에 접근할 수 있어야 합니다. 같은 어댑터의 다른 스피커로 바꾸려면 재생 중인 스피커를 정지하고 새 스피커에서 재생하세요. 지금 연결된 프록시는 플레이어의 `proxy` 속성에 나옵니다.
5. 명령 결과가 불확실할 때는 기존 프록시와 연결을 복구한 뒤 정지합니다. HA 화면에는 정지 버튼이 없습니다. **설정 → 도구 → 액션**에서 `media_player.media_stop`을 고르고 해당 플레이어를 지정해 실행합니다. 이전 HA 버전에서는 이 화면 이름이 **개발자 도구**입니다. 같은 요청을 다시 보내면 중복 재생될 수 있습니다.
6. 백업 복원 등으로 세션 기록이 유실됐다는 오류(Session records were lost)가 나오면 해당 스피커에 등록된 프록시를 모두 다시 연결합니다. 각 프록시를 확인한 뒤 재생할 수 있습니다. 복구할 수 없는 프록시가 있으면 이 오류가 처음 나오기 전, 해당 스피커를 재생하지 않을 때 만든 HA 백업을 복원하세요. 응답 없는 프록시를 강제로 제외하는 기능은 아직 없습니다.

서비스 0.4.0부터 재생 막대에서 위치를 바꿀 수 있습니다. 프록시가 보관한 구간 밖이면 현재 위치에 더 가까운 곳을 선택하세요. 곡이 바뀌면 이전 곡의 이동 요청은 취소됩니다. 결과가 불확실하면 현재 곡과 위치를 먼저 확인하세요. 서비스 0.4.0은 이동 실패도 성공으로 보고할 수 있으므로 통합과 프록시를 함께 업데이트하세요.

## 재생 목록과 음성 안내

스피커를 발견해도 페어링 알림은 보내지 않습니다. **설정 → 기기 및 서비스 → Bluadio → 스피커 추가**에서 직접 검색하고 승인하세요.

- 볼륨 버튼은 5%씩 조절합니다. 검색은 기본적으로 HA 로컬 미디어에서 재생 가능한 오디오를 찾습니다.
- `media_player.play_media`의 `enqueue`를 `replace`로 설정하면 새 목록을 시작합니다. `play`는 기존 목록을 유지하고 지금 재생합니다. 이렇게 추가한 곡은 이전·다음 곡으로 이동할 수 있습니다. `extra`에 `title`, `artist`, `album_name`, `playlist`, `thumb`을 지정할 수 있습니다. 표지는 HA의 /local/ 아래 이미지 경로만 사용하세요.
- 양쪽을 업데이트하면 `add`는 마지막에, `next`는 현재 곡 바로 뒤에 추가합니다. 정상 종료 시 같은 프록시에서 이어 재생합니다. 반복과 셔플을 지원합니다. 목록 지우기는 현재 곡을 유지하고 반복을 끕니다. 정지·통합 재로드 시 목록은 사라집니다.
- 재생 중 `tts.speak` 또는 `announce: true` 요청은 원곡을 일시정지하고 최대 120초 동안 안내합니다. 일시정지한 곡은 그대로 둡니다. 음량·음소거·일시정지·재개 명령은 안내를 중단합니다. 정지하거나 다른 곡을 선택하면 원곡으로 돌아가지 않습니다.
- 사운드 모드는 Flat(기본), Voice(말소리 강조), Bass(상대적으로 저음 강조)입니다. 확장 기능이 보이지 않으면 현재 프록시를 업데이트하세요. 자동 전환이 멈추면 프록시 연결과 다음 파일을 확인하고, 정지 후 원하는 곡을 다시 선택하세요.

## 유지 관리

백업 복원 전에 기존 HA를 종료하고 모든 프록시의 출력이 멈췄는지 확인하세요. 확인할 수 없는 프록시는 전원을 끄세요. 같은 백업으로 두 HA를 동시에 실행하지 마세요.

업데이트 전 HA를 백업합니다. 서비스 업데이트는 독립 설치와 호환 버전이 필요합니다. 먼저 재생을 중지하세요. 호환되지 않는 버전이 표시되면 HA 통합을 먼저 업데이트하세요.

프록시의 업데이트 엔티티에서 설치된 버전과 최신 버전을 확인하고 바로 설치합니다. **설치** 버튼이 없으면 서비스가 0.3.1보다 이전 버전입니다. 프록시에서 `~/.local/bin/bluadio update`를 한 번 실행하세요.

0.5.0보다 새로운 서비스는 6시간마다 새 버전을 확인합니다. 바로 확인하려면 **설정 → 도구 → 액션**에서 `homeassistant.update_entity`를 고르고 업데이트 엔티티를 지정해 실행하세요. `last_checked`는 마지막으로 확인에 성공한 시각(UTC)입니다. `check_status`가 `failed`이면 이전 결과를 유지한 상태입니다. 프록시의 인터넷 연결을 확인하고 다시 실행하세요. 서비스 0.5.0 이하에서는 `unknown`으로 표시됩니다.

업데이트 엔티티의 `update_status`가 `rolled_back`이면 이전 버전으로 복구된 상태입니다. `failed`나 `unknown`이면 프록시 연결을 복구하고 설치 버전과 작업 결과를 확인하세요. 이전 요청이 미확정이면 다음 설치 동작은 결과만 조회합니다. 결과가 확인될 때까지 반복 요청하지 마세요.

**개별 삭제는 그룹 안에서 해당 기기를 열고 기기 메뉴의 삭제를 선택하세요.** 그룹 메뉴에서 삭제하면 HA가 소속 기기와 엔티티를 일시적으로 지웁니다. Bluadio는 등록을 유지하고 그룹을 다시 만듭니다. 그룹에 직접 붙인 이름은 초기화될 수 있습니다. 목록이 복구되지 않으면 재생을 정지하고 통합을 다시 불러오세요.

스피커 한 대를 기기 화면에서 삭제하면 해당 스피커의 재생을 멈추고 모든 프록시에서 그 스피커의 등록을 지웁니다. 응답하지 않는 프록시는 다시 연결될 때 정리합니다. 프록시를 제거하려면 프록시를 켜 두고 재생을 정지한 뒤 프록시의 기기 화면에서 **삭제**를 선택합니다. 스피커는 남으며, 다른 프록시가 없는 스피커는 다시 추가할 때까지 사용할 수 없습니다. 마지막 프록시는 통합을 삭제합니다.

프록시의 주소나 인증서가 바뀌면 통합의 **재구성**에서 `bluadio enroll`로 발급한 새 코드를 입력합니다. 스피커는 유지됩니다. 스피커 자동 검색은 프록시 기기의 스위치로 켜고 끕니다.

0.1.1 이하로 되돌리기 전에 HA를 백업하세요. 이전 버전에서도 스피커는 재생되지만, 통합 화면에서 이름을 바꾸거나 삭제한 내용은 적용되지 않습니다. 향후 HACS 설치본에서는 HACS 파일도 따로 제거합니다.

[개발 및 검증](CONTRIBUTING.md) · [보안](SECURITY.md) · [변경 기록](CHANGELOG.md) · [GitHub 후원](https://github.com/sponsors/eigger)

<!-- hass-standards:support:start -->
## 지원

- [Issues](https://github.com/eigger/hass-bluadio/issues): 버그를 신고하거나 기능을 요청하세요.
<!-- hass-standards:support:end -->

<!-- hass-standards:related-projects:start -->
<!-- hass-standards:related-projects:end -->

<!-- hass-standards:license:start -->
## 라이선스

[MIT License](LICENSE) 라이선스로 배포됩니다.
<!-- hass-standards:license:end -->
