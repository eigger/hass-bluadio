<!-- hass-standards:header:start -->
# Bluadio

Bluadio 프록시를 통해 Home Assistant의 음악과 음성 안내를 블루투스 스피커나 유선 출력으로 재생합니다.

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

개발 중에는 Bluadio 서비스를 먼저 업데이트한 뒤 Home Assistant 통합을 업데이트하세요. 이 문서는 현재 기능을 기준으로 합니다. 버전별 호환성과 마이그레이션은 첫 정식 릴리스부터 관리합니다.

## 준비 사항

- **Home Assistant:** 2026.8.0 이상. 프록시에서 접근할 수 있는 내부 URL을 설정합니다.
- **프록시:** 유선 출력 또는 Classic Bluetooth A2DP 어댑터가 있고 [Bluadio 서비스](https://github.com/eigger/bluadio/blob/main/README.ko.md)를 실행하는 별도 호스트. BLE 프록시는 스피커 음성을 전송할 수 없습니다.
- **네트워크:** 프록시는 가능하면 유선랜으로 연결하세요. 라즈베리 파이 같은 보드는 Wi-Fi와 Bluetooth가 칩 하나를 함께 쓰므로 Wi-Fi에서는 재생이 멈추거나 끊길 수 있습니다. Wi-Fi를 써야 한다면 5GHz를 권장합니다.

<a id="installation"></a>

## 설치

<!-- hass-standards:installation:start -->
[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=eigger&repository=hass-bluadio&category=integration)
<!-- hass-standards:installation:end -->

1. 오디오 장치에 [Bluadio 서비스](https://github.com/eigger/bluadio/blob/main/README.ko.md)를 설치하고 화면에 나온 주소, 지문, 코드를 준비합니다.
2. 위 버튼으로 HACS에 이 저장소를 추가하고 Bluadio를 다운로드합니다.
3. Home Assistant를 재시작합니다.

<a id="proxy-registration"></a>

## 프록시 등록

1. **설정 → 기기 및 서비스**로 갑니다. 자동 발견된 프록시는 ID와 주소로 표시되며 **추가**를 누릅니다. 없으면 **통합 구성 요소 추가 → Bluadio**를 선택하고 HTTPS 주소를 입력합니다.
2. 지문이 장치에 표시된 것과 같은지 확인하고 일회용 코드를 입력합니다. 코드나 HA 저장소를 공유하지 마세요.
3. 코드는 10분 동안 유효합니다. 실패하면 장치에서 `~/.local/bin/bluadio enroll`로 새 코드를 발급합니다.

프록시를 더 추가할 때는 자동 발견 카드나 Bluadio 통합 화면의 **프록시 추가**를 사용합니다. 모든 프록시는 통합 하나에서 관리합니다.

## 오디오·입력 장치 추가

장치는 **프록시**, **오디오 장치**, **입력 장치** 세 그룹으로 나뉩니다.

- **오디오 장치** — 스피커, 헤드셋, 마이크, 유선 출력(USB DAC, AUX, HDMI)은 **오디오 장치 추가**를 선택합니다. Bluetooth 장치는 페어링 모드로 두고 실시간 검색 목록에서 선택한 뒤 **스피커로 사용**, **Bluetooth 기능 추가** 또는 둘 다 승인합니다. 유선 출력과 오디오 전용 프록시는 확인 후 바로 등록됩니다. 유선 출력이 목록에 없으면 프록시에서 `wpctl status`를 실행해 **Audio → Sinks**를 확인합니다.
- **입력 장치** — 마우스, 트랙볼, 키보드, 리모컨, 게임패드, 미디어 제어 장치는 **입력 장치 추가**를 선택합니다. 등록 후 입력 설정에서 제외할 키만 선택하고 저장하세요. 키보드 입력에는 비밀번호가 포함될 수 있습니다. 이동량은 기본 제외됩니다.

이전 등록이 진행 중이면 해당 흐름을 다시 열어 **이전 등록 확인**을 선택하세요. 역할, 키 및 버튼 설정, 버튼 학습, Assist 설정은 **오디오 장치** 또는 **입력 장치** 그룹의 톱니바퀴(**구성**)에서 관리합니다. 기기 페이지의 **삭제**는 Bluadio가 만든 페어링도 함께 해제합니다. 독립 Bluetooth 장치의 페어링을 남기려면 **구성 → 장치 선택 → 페어링 유지하고 장치만 삭제**를 선택하세요.

## 재생

먼저 음량을 낮춥니다. **미디어** 화면 아래에서 스피커를 고르고 파일을 선택합니다. 음성 안내는 자동화에서 `tts.speak` 동작을 사용하고 미디어 플레이어로 스피커를 지정합니다. Home Assistant가 제공하는 미디어만 재생합니다. 인터넷 라디오 같은 외부 음원은 지원하지 않습니다.

재생을 정지하려면 **개발자 도구 → 작업**에서 해당 플레이어에 `media_player.media_stop`을 실행합니다.

**결과가 불확실할 때:** 기존 프록시와 연결을 복구하고 정지한 뒤 다시 시도합니다. 같은 요청을 다시 보내면 중복 재생될 수 있습니다.

[재생 설정 · 음질 · 자동화 · 문제 해결](GUIDE.ko.md)

## 선택 기능: Bluetooth 프록시 (실험적)

> [!WARNING]
> **Wi-Fi로 연결한 프록시에서는 Bluetooth 프록시를 사용하지 마세요.** Wi-Fi로 연결하고 내장 Bluetooth를 쓰는 라즈베리 파이에서, 스캔 중 재생하면 네트워크 접속이 막혀 약 40초 만에 재생이 끊기는 문제를 확인했습니다. 원인은 조사 중입니다. 대신 유선랜을 사용하세요. 같은 라즈베리 파이를 유선랜으로 바꾸자 스캔 중에도 3분 넘게 끊김 없이 재생됐습니다. 이후에도 LAN 전환으로 크게 개선됐다는 사용자 관찰이 있습니다. 장시간 안정성은 미확인입니다. 재생이 끊기면 **구성**에서 끄고 다시 재생하세요.

**설정 → 기기 및 서비스 → Bluadio → 구성**에서 프록시별로 **Bluetooth 프록시 사용**을 켤 수 있습니다(신규·기존 설치 모두 기본 **꺼짐**). 어댑터별 역할(오디오 전용, BLE 전용, 함께 사용, 사용 안 함), 스캔 모드(자동·활성·수동), 주소 등록 없는 전체 BLE 연결 허용 여부와 연결 슬롯 수(1~8개, 기본 1개)을 관리합니다. 옵션을 끄면 재생을 중단하지 않고 원격 스캐너 등록과 서비스 소유 BLE 작업만 정리합니다.

[개발 및 검증](CONTRIBUTING.md) · [보안](SECURITY.md) · [변경 기록](CHANGELOG.md) · [GitHub 후원](https://github.com/sponsors/eigger)

## 헤드셋 Assist와 물리 음량

같은 헤드셋으로 Assist를 사용하려면 Assist 설정에서 헤드셋 프로필 전환을 명시적으로 허용합니다. 호환 프록시에서는 완전히 수신된 8 MiB 이하의 탐색 가능한 곡을 일시정지했다가 응답 후 복원할 수 있습니다. 사용자가 이미 일시정지한 곡은 그대로 둡니다. 그 외의 곡은 먼저 재생을 중지해야 합니다. 전환에 실패해 플레이어가 일시정지 상태로 남으면 직접 재개하거나 재생을 중지한 뒤 Assist를 다시 시작하세요. 출력 복구에 실패하면 원래 헤드셋을 다시 연결하고 사용할 수 있는 경우 **원래 출력 복구**를 누른 뒤 직접 재생하세요. 복구 요청의 결과를 확인하지 못했다면 다시 요청하기 전에 프록시 상태를 확인합니다.

**오디오 장치 → 구성 → 장치 → 기기 설정 → 음량 · 버튼 · 입력**에서 **물리 음량 동기화**를 켤 수 있습니다(기본 꺼짐). 켜 두면 지원되는 활성 Bluetooth 출력이 연결되거나 재생이 시작될 때마다(재연결·새 세션 포함) 자동으로 장치 음량 제어를 적용합니다. 낮은 음량에서 시작하세요. 제어 전환 자체는 현재 이득을 유지하며 음소거는 플레이어에서 별도로 제어합니다. 변경 결과를 확인하지 못한 경우 재생을 중지한 뒤 새 세션을 시작하세요. Sendspin에서 하드웨어 볼륨 동기화와 미디어 버튼 연동은 사용자가 실기기로 확인했으며, 재연결·새 재생 시 자동 재적용 동작은 아직 실기기 재검증 전입니다.

**입력 장치**는 등록 설정을 저장하면 표준 키·버튼과 방향 패드, 휠 입력을 받습니다. **키 및 버튼 설정**에서 제외할 입력을 지정하세요. 마우스·트랙볼 이동량과 게임패드 아날로그 축은 따로 켭니다. **허용한 키와 버튼을 누르면 HA 로그북에 기록됩니다.** 비밀번호 입력에 쓰는 키보드는 연결하지 마세요. [기능별 설정과 진단](GUIDE.ko.md#기능별-설정과-진단)

## 선택 기능: Sendspin 자동 전환

Sendspin은 프록시와 Home Assistant 모두에서 **기본 꺼짐**이며 업데이트 시 자동으로 켜지지 않습니다. 지원 프록시의 **구성 → Sendspin 자동 전환**에서 승인할 서버를 설정합니다. `sendspin_discovery`를 지원하는 프록시는 `_sendspin-server._tcp.local.`로 서버(IP·포트·경로·서버 ID)를 자동 발견해 선택 목록으로 표시하며, 수동으로 `ws://<IP>:8927/sendspin` 주소만 입력해 서버 ID를 조회·확인할 수도 있습니다. 그다음 **오디오 장치 → 구성 → 장치 → 기기 설정 → Sendspin 자동 전환**에서 스피커별 단일 수신 경로를 지정합니다. 대기 중인 서버 연결은 재생 임대를 잡지 않습니다. Sendspin 재생 중 재생/일시정지/정지 등 제어는 지원되는 경우 현재 그룹에 전달하며, 개별 음량·음소거와 앨범 아트는 해당 스피커에만 적용됩니다. `sendspin_local_announce`를 지원하는 프록시에서는 Sendspin 재생 중 로컬 TTS·알림음을 음악 자동 덕킹 및 복구와 함께 재생합니다(`extra.announcement_mode: pause`를 지정하면 안내 중 음악을 음소거합니다). 출력 지연은 BlueZ A2DP 보고 지연을 우선 사용하고(미보고 시 유선 25ms / Bluetooth 50ms 추정), Sendspin 진단 센서 속성으로 표시됩니다. 비활성화하거나 제거해도 기존 Bluetooth 페어링과 Music Assistant 엔티티는 유지됩니다.

승인된 Sendspin 수신기가 연결되어 준비된 상태에서는 대기 중에도 HA와 Music Assistant 간에 개별 음량과 음소거 변경이 전달됩니다. 기본 음량은 재생 소프트웨어에서 조절합니다. 스피커 버튼과 자동으로 연동하려면 음량을 낮춘 뒤 **기기 설정**의 **음량 · 버튼 · 입력**에서 **물리 음량 동기화**를 켜세요. 음소거는 소프트웨어에서 유지됩니다. `buffer_overflow`가 반복되면 재생을 멈추고 프록시를 업데이트한 뒤 서버가 다시 연결되면 재생하세요. Bluetooth 페어링은 유지하세요.

안내 중 스피커를 음소거하면 안내도 종료됩니다. 음소거를 풀어도 중단된 안내는 다시 재생되지 않습니다. 재생이 바뀌어 안내가 취소되면 현재 출력과 재생 상태를 확인한 뒤 필요한 경우에만 새로 요청하세요.

페어링되지 않은 스피커에서 Sendspin을 켜고 저장하면 즉시 일회용 페어링 토큰(`SP:...`, 5분 유효) 화면으로 이동합니다(이미 페어링돼 있으면 바로 저장 완료로 끝납니다). 미페어링 상태라면 오디오 메뉴의 **Sendspin 서버와 페어링**에서 언제든 다시 열 수 있습니다. 토큰을 복사해 Music Assistant의 스피커 페어링 화면에 붙여넣으면, 확인을 누르지 않아도 페어링 성공 시 자동으로 완료 화면으로 전환됩니다(최신 프록시는 푸시 이벤트로 즉시, 구형 프록시는 상태 조회로 감지). 취소 체크박스는 없으며, 같은 탭에서 이동해도 토큰이 5분간 유지되므로 Home Assistant 창을 닫아도 됩니다. 승인된 서버에 연결된 동안 Sendspin 진단 센서에 `paired` 속성이 표시됩니다. 페어링 완료·만료·연결 해제 즉시 프록시는 토큰을 폐기합니다. 오프라인에서 Sendspin을 껐다면 프록시를 다시 연결하고 설정이 동기화된 뒤 제거하세요.

선점은 기본으로 꺼져 있습니다. 그룹 제어는 다른 스피커에도 영향을 줄 수 있습니다. 수동으로 소스를 바꾸려면 기존 앱에서 재생을 정지하고 스피커가 유휴 상태가 된 뒤 다른 앱에서 시작하세요. FLAC/Opus 코덱과 Sendspin Source는 보류 중입니다. Sendspin 실기기에서 장시간 재생이 문제없이 동작했고, 하드웨어 볼륨 동기화 및 이전/다음 곡 등 미디어 버튼 연동 동작도 사용자가 확인했습니다. 다중 프록시, BLE+A2DP 60분 병행, 마이크/Assist, 그리고 이번 자동 물리 음량 동기화 재적용 동작은 아직 실기기 검증 전입니다. 시작 요청이 거절되면 Home Assistant와 프록시의 연결을 확인하고 준비 상태로 돌아온 뒤 다시 시작하세요.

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
