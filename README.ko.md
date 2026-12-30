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

Home Assistant의 음악과 음성 안내를 블루투스 스피커 또는 유선 출력으로 재생합니다. 필요한 것은 다음과 같습니다.

- **Home Assistant:** 2026.8.0 이상. 프록시에서 접근할 수 있는 내부 URL을 설정합니다.
- **프록시:** 유선 출력 또는 Classic Bluetooth A2DP 어댑터가 있고 [Bluadio 서비스](https://github.com/eigger/bluadio/blob/main/README.ko.md)를 실행하는 별도 호스트. BLE 프록시는 스피커 음성을 전송할 수 없습니다.

MQTT, ESPHome, Music Assistant는 필요 없습니다.

**실제 기기는 한 가지 구성에서만 확인했습니다.** Raspberry Pi로 Divoom DitooPro를 페어링하고 소리를 재생했습니다. 다른 스피커, 여러 프록시, 장시간 재생은 모의 장치로만 시험했거나 아직 확인하지 못했습니다.

<a id="installation"></a>

## 설치

<!-- hass-standards:installation:start -->
[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=eigger&repository=hass-bluadio&category=integration)
<!-- hass-standards:installation:end -->

1. 오디오 장치에 [Bluadio 서비스](https://github.com/eigger/bluadio/blob/main/README.ko.md)를 설치하고 화면에 나온 주소, 지문, 코드를 준비합니다.
2. 위 버튼으로 HACS에 이 저장소를 추가하고 최신 버전을 다운로드합니다.
3. Home Assistant를 재시작합니다.

<a id="proxy-registration"></a>

## 프록시 등록

1. **설정 → 기기 및 서비스**로 갑니다. 자동 발견된 프록시는 주소로 표시되며 **추가**를 누릅니다. 없으면 **통합 구성 요소 추가 → Bluadio**를 선택하고 HTTPS 주소를 입력합니다.
2. 지문이 장치에 표시된 것과 같은지 확인하고 일회용 코드를 입력합니다. 코드나 HA 저장소를 공유하지 마세요.
3. 코드는 10분 동안 유효합니다. 실패하면 장치에서 `~/.local/bin/bluadio enroll`로 새 코드를 발급합니다.

프록시를 더 추가할 때는 자동 발견 카드나 Bluadio 통합 화면의 **프록시 추가**를 사용합니다. 모든 프록시는 통합 하나에서 관리합니다.

### 삭제한 프록시 다시 추가하기

1. 프록시 장치의 터미널에서 `~/.local/bin/bluadio enroll`을 실행해 새 일회용 코드를 발급합니다.
2. HA의 **설정 → 기기 및 서비스 → Bluadio → 프록시 추가**를 선택합니다. 통합 항목까지 삭제했다면 **통합 구성 요소 추가 → Bluadio**를 선택합니다.
3. 장치에 표시된 HTTPS 주소와 SHA-256 인증서 지문을 확인하고 새 코드를 입력합니다.
4. 이 프록시에 다시 연결할 스피커는 페어링 모드로 두고 **스피커 추가**에서 선택합니다. 기존 스피커가 목록에 있으면 **이 프록시로도 연결**을 선택합니다.

## 스피커 추가

**유선 출력**은 서비스와 통합을 모두 지원 버전으로 업데이트한 뒤 Bluadio → **스피커 추가**에서 USB DAC, AUX 또는 HDMI를 선택하고 **생성**을 누르세요. 출력마다 독립적인 미디어 플레이어가 생깁니다. 스피커 등록을 삭제해도 호스트 오디오 설정은 유지됩니다.

프록시에서 서비스 사용자로 `wpctl status`를 실행해 Audio → Sinks에 원하는 출력이 있는지 확인하세요. PipeWire가 별도 출력으로 제공하는 활성 프로필만 표시됩니다. 같은 출력의 여러 잭은 구분하지 못하며 AUX 케이블을 빼도 출력이 남을 수 있습니다. USB DAC는 같은 포트에 다시 꽂으면 출력 식별자가 유지되는 한 기존 플레이어가 복구됩니다. 재생은 직접 다시 시작하세요. 유선 출력은 모의 환경에서 검증했습니다.

**Bluetooth 스피커**

1. 스피커를 **페어링 모드**로 두고 휴대폰이나 TV와의 연결을 끊습니다.
2. Bluadio 통합 화면에서 **스피커 추가**를 선택합니다. 응답하는 모든 프록시가 최대 30초 동안 검색하며 발견한 스피커와 프록시에 이미 페어링된 스피커(**이미 페어링됨**)가 목록에 나옵니다. 목록이 보이지 않으면 페이지를 새로고침하거나 앱을 다시 실행합니다.
3. 검색 중이나 검색 후에 스피커를 고르고 **생성**을 누릅니다. **생성**이 페어링 승인이며 오디오 연결까지 확인해야 추가됩니다. 검색만으로는 연결하지 않습니다. **중지**해도 목록은 남고 **다시 검색**으로 한 번 더 찾습니다. 프록시는 페어링하지 않은 기기를 곧 잊으므로 오래 두지 마세요.

**스피커인지 미확인**으로 표시된 기기는 페어링하면서 확인하며, 소리를 재생할 수 없으면 추가하지 않습니다. PIN을 요구하는 스피커는 지원하지 않습니다.

## 재생

먼저 음량을 낮춥니다. **미디어** 화면 아래에서 스피커를 고르고 파일을 선택합니다. 음성 안내는 자동화에서 `tts.speak` 동작을 사용하고 미디어 플레이어로 스피커를 지정합니다. Home Assistant가 제공하는 미디어만 재생합니다. 인터넷 라디오 같은 외부 음원은 지원하지 않습니다.

- **정지:** HA 화면에는 정지 버튼이 없습니다. **설정 → 도구 → 액션**에서 해당 플레이어에 `media_player.media_stop`을 실행합니다.
- **결과가 불확실할 때:** 기존 프록시와 연결을 복구하고 정지한 뒤 다시 시도합니다. 같은 요청을 다시 보내면 중복 재생될 수 있습니다.
- **위치 이동:** 재생 막대를 사용합니다(서비스 0.4.0 이상). 프록시가 보관하지 않은 구간이면 현재 위치에 더 가까운 곳을 고릅니다.
- **재생 목록:** `media_player.play_media`의 `enqueue`로 `replace`는 새 목록 시작, `play`는 목록을 유지하고 지금 재생, `add`는 마지막에 추가, `next`는 현재 곡 뒤에 추가합니다. `extra`에는 `title`, `artist`, `album_name`, `playlist`, `thumb`(`/local/` 이미지)을 넣을 수 있습니다. 정지하거나 다시 불러오면 목록은 사라집니다.
- **서비스 0.5.0 이상:** `add`, `next`, 반복, 셔플, 자동 다음 곡, 사운드 모드(Flat, Voice, Bass), 음악을 잠시 멈추고 안내한 뒤 되돌리는 음성 안내(최대 120초)를 지원합니다. 일시정지한 곡은 그대로 둡니다. 음량·음소거·일시정지·재개는 안내를 중단하고, 정지나 다른 곡 선택은 원곡 복귀를 취소합니다.
- **같은 어댑터의 다른 스피커로 전환:** 먼저 정지한 뒤 다른 스피커에서 재생합니다.

### 출력 음질

스피커 기기 페이지의 **구성**에서 **Bluetooth 코덱 선호 설정** 또는 **유선 샘플레이트 및 PCM 형식**을 고르세요. 선택한 값은 다음 재생부터 적용됩니다. 프록시와 통합을 모두 업데이트하세요. 구형 프록시는 기존 방식으로 재생합니다.

- Bluetooth에서는 **음질 우선**으로 PipeWire의 음질 우선 또는 기본 A2DP 프로필을 요청하거나 코덱을 직접 선택합니다. 지원하지 않는 선택은 현재 프로필을 유지합니다. **자동**은 프로필을 변경하지 않습니다. 선택한 프로필은 같은 장치를 쓰는 다른 앱에도 영향을 줄 수 있습니다.
- USB DAC, AUX, HDMI에서는 MPV 출력 샘플레이트를 선택합니다. 원본과 다르면 변환이 발생하므로 기본값인 **자동**을 권장합니다. 높은 수치가 음질 향상을 보장하지 않습니다.

연결된 출력이 PipeWire에 보고한 항목만 선택할 수 있습니다. 유선에서는 샘플레이트만 지정하거나 같은 조건에서 지원하는 16·24·32비트 정수 또는 32비트 부동소수점 PCM 형식을 함께 지정할 수 있습니다. 자동만 보이면 해당 출력으로 재생을 시작한 뒤 잠시 기다리세요. 목록은 연결이 끊겨도 남지만 HA를 다시 시작하거나 통합을 다시 불러오면 다음 연결 때 다시 채워집니다. 저장한 값은 항상 유지됩니다.

**24비트 유선 출력**에서 3 B는 샘플당 3바이트(`S24LE`), 4 B는 4바이트에 유효 24비트를 담는 형식(`S24_32LE`)입니다. 둘 다 24비트입니다. MPV에서 32비트 정수로 전달하고 선택한 ALSA 출력에 24비트 형식을 임시 요청합니다. 장치가 32비트만 보고하면 24비트는 표시되지 않습니다.

다른 앱과 출력을 공유할 수 있으므로 형식 변경은 연결된 스트림이 없는 절전 상태에서만 시도합니다. `output_busy`이면 다른 재생을 정지하고 몇 초 후 다시 재생하세요. `format_failed`이면 자동을 선택하세요. 재생 시작 후 임시 설정을 복원합니다. 복원 실패가 표시되거나 시작 중 서비스가 강제 종료돼 형식이 고정됐다면 다른 재생도 정지한 뒤 해당 장치를 다시 연결하거나 PipeWire를 재시작하세요.

**출력 설정 일치 여부** 센서는 현재 곡의 요청과 관측값을 비교합니다. 예를 들어 96kHz를 요청했는데 48kHz가 관측되면 **불일치**입니다. 자동과 음질 우선은 특정 값이 정해지지 않아 별도로 표시합니다. 속성의 `configured`는 저장값, `requested`는 현재 곡의 요청값이며 `configured_comparison`과 `comparison`은 각각의 비교 결과입니다. 재생 중 변경한 설정은 다음 곡부터 적용됩니다. `fallback`이 `not_advertised`이면 재생 경로가 해당 조합을 보고하지 않았고, `profile_failed`이면 Bluetooth 프로필 변경 명령이 실패했습니다. 이때 같은 장치에서 기존 설정으로 재생을 시도합니다.

Bluetooth 스피커에서 음악을 재생하고 **설정 → 기기 및 서비스 → Bluadio → 해당 스피커 → 진단**을 여세요. **Bluetooth 지연 보고 지원**이 **지원 확인**이면 현재 연결에서 BlueZ가 지연값을 제공한 적이 있습니다. **Bluetooth 보고 지연**은 스피커가 보고한 현재 값(ms)입니다. 실제 소리가 들릴 때까지의 전체 시간과 다를 수 있습니다. 미확인이면 서비스와 통합을 모두 업데이트하고 재생 중 다시 확인하세요. 연결이 끊기거나 값이 없으면 지연은 알 수 없음으로 표시됩니다. 미확인만으로 미지원이라고 판단할 수 없습니다.

재생 중 기기 진단 센서에서 Bluetooth 코덱이나 유선 샘플레이트를 확인하세요. 속성에는 PipeWire 출력 노드가 보고한 샘플레이트(Hz), 채널 수, PCM 형식이 표시됩니다. 전송 비트레이트는 측정하지 않습니다. 정지하거나 정보가 없으면 알 수 없음으로 표시됩니다. 재생이 실패하면 자동으로 되돌리고 연결을 끊은 뒤 다시 재생하세요.

## Bluadio 작업

관리자는 **개발자 도구 → 작업**에서 Bluadio를 검색하고 기기 한 대를 선택합니다. 자동화에서는 아래처럼 HA 기기 ID를 지정합니다. 검색, 목록, 진단은 응답 변수가 필요합니다.

| 작업 | 기기 | 동작 |
| --- | --- | --- |
| `bluadio.scan` | 프록시 | 약 30초간 검색해 `candidates`를 반환합니다. |
| `bluadio.pair` | 프록시 | 이름과 주소 끝자리를 확인한 후 같은 프록시의 검색 결과에서 `candidate_id`를 입력합니다. 만료되면 다시 검색하세요. |
| `bluadio.list_speakers` | 프록시 | 등록된 `speakers`의 이름과 HA 기기 ID를 반환합니다. |
| `bluadio.diagnose` | 프록시 | `online`과 연결 시 버전, 어댑터 상태, 스피커 수 및 오류 코드를 반환합니다. |
| `bluadio.test` | 스피커 | 현재 음량으로 2초간 시험음을 요청합니다. 재생 중에는 알림 기능이 필요합니다. |
| `bluadio.remove` | 스피커 | **모든 프록시**에서 등록 삭제와 페어링 해제를 요청합니다. 오프라인 경로는 재연결 후 정리됩니다. 복구하려면 다시 등록하세요. |

```yaml
action: bluadio.scan
data:
  device_id: "YOUR_PROXY_DEVICE_ID"
response_variable: scan_result
```

## 관리

- **이름 변경·프록시 고정:** **스피커** 그룹의 톱니바퀴를 누르고 스피커를 고릅니다. 고정한 스피커는 그 프록시가 응답할 때만 재생됩니다. 같은 화면에서 선호 프록시를 정하거나 한 프록시의 연결만 제거할 수 있습니다.
- **블루투스 연결 유지:** 스피커 기기 페이지의 **구성**에 있는 스위치입니다. 기본 켜짐이라 대기 중에도 스피커가 꺼지지 않고 바로 재생됩니다. 다른 기기에 연결하려면 끄세요. 끄면 재생이 끝난 뒤 연결을 끊습니다. 서비스 0.9.0 이상에서는 전원을 켠 스피커가 스스로 연결해도 약 10~15초 동안 소리가 없으면 끊습니다. 다른 앱이 재생 중이면 그대로 둡니다. 다중 프록시 스피커는 프록시를 고정했을 때만 유지됩니다.
- **스피커의 프록시 확인·변경:** 프록시가 하나로 정해진 스피커는 기기 페이지에 그 프록시를 통해 연결된 것으로 표시됩니다. 프록시가 둘 이상이면 **구성**의 **프록시**에서 **자동**이나 특정 프록시를 고릅니다. 재생 중에는 바꿀 수 없습니다.
- **상태 확인:** 기기 페이지의 **진단**에서 봅니다. 스피커는 **블루투스 연결**(연결된 프록시는 `proxy` 속성)과 **마지막 오류**, 프록시는 **동작 상태**, **주소**, **블루투스 어댑터**, **사용 중인 스피커**를 보여 줍니다. 서비스 0.7.0 이하에서는 대기 중에 끈 스피커가 연결된 것으로 남을 수 있습니다.
- **다른 프록시로도 연결:** **스피커 추가**를 다시 선택하고 "이 프록시로도 연결"로 표시된 항목을 고릅니다. 사용 중인 프록시는 `proxy` 속성에 나옵니다.
- **주소나 인증서 변경:** 통합의 **재구성** 또는 **프록시** 그룹의 톱니바퀴에서 `~/.local/bin/bluadio enroll`이 보여 주는 현재 주소, 지문, 새 코드를 입력합니다. 스피커는 유지됩니다.

## 업데이트

1. HA를 백업하고 재생을 정지합니다.
2. HACS에서 통합을 업데이트하고 재시작합니다. 호환되지 않는 버전이 표시되면 이 단계를 먼저 진행합니다.
3. 각 프록시의 업데이트 엔티티에서 서비스를 업데이트합니다(독립 설치). 새 버전이 표시되는데 **설치** 버튼이 없으면 서비스가 0.3.1보다 오래된 것입니다. 프록시에서 `~/.local/bin/bluadio update`를 한 번 실행합니다.

새 서비스 버전을 바로 확인하려면(서비스 0.6.0 이상) 프록시 기기 페이지에서 **업데이트 확인**을 누릅니다. 자동화에서는 업데이트 엔티티에 `homeassistant.update_entity`를 실행해도 됩니다. `check_status`가 `failed`이면 프록시의 인터넷 연결을 확인합니다.

## 문제 해결

- **업데이트 결과:** `update_status`가 `rolled_back`이면 이전 버전으로 복구된 것입니다. `failed`나 `unknown`이면 다시 시도하기 전에 프록시 연결을 복구하고 장치에서 설치 버전과 결과를 확인합니다.
- **세션 기록 유실(Session records were lost, 백업 복원 후 등):** 해당 스피커에 등록된 프록시를 모두 다시 연결합니다. 복구할 수 없는 프록시가 있으면 이 오류가 처음 나오기 전, 스피커를 재생하지 않을 때 만든 백업을 복원합니다. 응답 없는 프록시를 제외하는 기능은 없습니다.
- **백업 복원:** 먼저 기존 HA를 종료하고 모든 출력이 멈췄는지 확인합니다. 확인할 수 없는 프록시는 전원을 끕니다. 같은 백업으로 두 HA를 동시에 실행하지 마세요.

## 제거

- **스피커:** 기기 페이지를 열고 기기 메뉴의 **삭제**를 선택합니다. 모든 프록시에서 등록을 지우며 HA가 만든 페어링도 함께 해제합니다(기존 OS 페어링은 유지합니다). 응답하지 않는 프록시는 다시 연결될 때 정리합니다.
- **프록시:** 이 프록시로 고정한 스피커는 먼저 고정을 해제합니다. 켜 둔 채 재생을 정지하고 기기 페이지에서 **삭제**를 선택합니다. 다른 프록시가 없는 스피커는 다시 추가할 때까지 사용할 수 없습니다. 마지막 프록시는 통합을 삭제합니다.
- **통합:** 통합 항목을 삭제한 뒤 HACS에서 제거하고 재시작합니다. 꺼져 있던 프록시에서는 `~/.local/bin/bluadio revoke`를 실행합니다. 서비스는 유지됩니다.

**프록시**나 **스피커** 그룹을 삭제해도 기기는 삭제되지 않습니다. 등록을 유지하고 그룹을 다시 만듭니다. 기기가 다시 나타나지 않으면 재생을 정지하고 통합을 다시 불러옵니다.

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
