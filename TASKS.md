# Bluadio HA 통합 작업 지시서

상대 작업표는 [bluadio/TASKS.md](../bluadio/TASKS.md)다. 중앙 표준과 실제 HA 테스트를 함께 적용한다.

[공통 원칙](AGENTS.md) · [설계와 인수 기준](DESIGN.md)

아래 번호 순으로 진행한다. S는 독립 서비스, H는 HA 통합이다. 체크는 작업을 수행하고 완료 근거를 기록한 후에만 한다. 독립 실행 가능한 다음 작업은 계속 진행하되, 선행 조건이 충족되지 않은 단계의 성공을 가정하지 않는다.

## 개발 단계별 작업 기준

- 개발 중에는 현재 서비스와 통합으로 공동 검증한다. 과거 시험 기록은 보존하되 개발 버전별 조합 시험과 마이그레이션을 신규 작업의 완료 조건으로 두지 않는다. 설정 보존과 장애 복구는 계속 검증한다.
- 검토 중 권장 방안이 있으면 이유와 사용자 영향, 지금 적용할지 정식 출시 이후로 미룰지 제시한다.
- [ ] 첫 정식 릴리스에서 양쪽 API와 저장 형식의 기준을 기록하고 이후 지원 버전 간 호환성, 마이그레이션과 복원 시험 관리를 시작한다.

### 작업 모델과 리뷰 시점

[모델 선택 원칙](AGENTS.md)에 따라 기본 구현은 Sonnet 또는 Tera급 모델 하나가 맡는다. 독립 리뷰에는 Sol, Astra, Opus 등 가용한 모델 중 하나 또는 별도 담당자를 선정한다.

1. 작업 시작 시 단계 번호와 완료 조건, 관련 설계 절을 확인한다. 변경 중에는 영향받는 테스트부터 실행하고 병합·출시 전에는 해당 단계의 전체 검사를 수행한다.
2. 아래 대상은 관련 변경을 묶어 테스트 결과가 나온 뒤 병합 전에 독립 리뷰한다. 설계·동작이 같은 변경을 단계마다 재검토하지 않는다. 문구·배지·실행 동작에 영향 없는 생성 결과는 자체 검토한다.
3. 검토자에게 대상 SHA와 diff, 지켜야 할 조건, 관련 시험 결과와 미확인 질문만 전달한다. 검토자는 읽기 전용으로 파일·위치, 영향, 재현 조건과 누락된 시험을 짧게 보고한다. 근거가 부족할 때만 관련 범위를 넓힌다.
4. 구현자는 지적을 재현하고 수정하거나 채택하지 않은 이유를 기록한다. 수정 후 영향 검사를 다시 실행한다. 소유권·보안·호환성 등 핵심 동작이 바뀌면 변경분만 재검토한다. 필수 리뷰를 받을 수 없으면 해당 항목을 미검증으로 유지한다.

**독립 리뷰 대상** — GOV-05에 따라 큰 구조 개편, H1~H4의 HA 로딩·수명주기·액션 동작, H6의 공용 CI 실행 로직 변경에 적용한다. 프록시 소유권 전환, 인증과 등록 정보 마이그레이션도 검토한다. H8에서 최종 후보 SHA의 리뷰 근거를 ADOPTION_CHECKLIST.md와 대조한다.

기록 형식 — 단계 / 대상 SHA / 구현 모델 / 자체 또는 독립 리뷰와 선택 이유 / 검토자·모델 / 발견 사항과 조치 / 재시험 결과·링크 / 남은 위험. 같은 근거는 한 번만 기록하고 다른 단계에서 참조한다.

### 새 세션으로 이어가기

- 전환 전에 현재 작업표의 해당 단계 아래에 인수인계를 한 번 갱신한다. 형식은 **단계와 목표 / 기준 SHA와 미커밋 파일 / 결정과 이유 / 통과·실패·미실행 검사 및 근거 / 남은 위험 / 다음 한 가지 작업**이다. 커밋 전이면 SHA 대신 작업 폴더와 변경 범위를 쓴다.
- 새 세션에는 저장소 경로, 단계 번호, 인수인계 위치와 필요한 상대 프로젝트의 SHA만 우선 전달한다. 전체 대화나 긴 로그는 복사하지 않는다. 독립 리뷰라면 구현자의 결론 대신 검토할 조건과 증거를 전달한다.
- 새 세션은 공통 원칙과 해당 단계, 관련 설계 절을 읽고 실제 파일·브랜치·변경분을 확인한 뒤 이어 간다. 이전 세션과 같은 파일을 동시에 수정하지 않는다. 대상이 달라진 검사는 다시 실행한다.
- 자동으로 세션을 열 수 없는 환경에서는 복사 가능한 시작 문구를 남긴다. 예시로 “이 저장소의 AGENTS.md와 TASKS.md의 지정 단계 및 인수인계를 확인하고, 관련 DESIGN.md 절을 참고해 다음 미완료 작업부터 진행해줘.”를 사용하고 실제 경로와 단계 번호를 덧붙인다.

### 두 저장소의 작업 순서

| 순서 | 서비스 | HA 통합 | 다음 단계로 넘길 결과 |
|---|---|---|---|
| 1 | S0 | H0 | 첫 로컬 커밋 후 빈 GitHub 저장소 생성, 원격·기본 브랜치 확정 |
| 2 | S1 | H1 | 서비스 API 예시와 통합 기본 구조. H2부터 S1의 계약 사용 |
| 3 | S2~S4 | H2~H4 | 모의 환경에서 각각 구현. 실제 연동 전에 서비스·통합 후보 SHA 고정 |
| 4 | S5 | H5 | 양쪽 로컬 회귀 시험과 공통 B01~B08 결과 |
| 5 | S6 | H6 | 원격 CI/CD와 패키징 검증. 공개 권한 없이 시험 가능한 단계까지 진행 |
| 6 | S7 | H7 | 양언어 사용 안내, 실제 설치 경로와 버전 호환표 |
| 7 | S8 | H8 | 같은 후보 조합의 설치·연동·제거 검증 후 배포 승인 확인 |
| 8 | S9 | H9 | 첫 출시는 서비스 공개·재설치 확인 후 통합 공개·HACS 설치 확인 |
| 9 | S10 | H10 | 배포 후 공동 확인, 장애 대응과 완료 기록 |

각 행에서 양쪽 작업은 동시에 시작할 수 있다. 상대 단계 전체가 끝나길 기다리지 말고 다음 순서로 합류한다.

1. S1에서 API 예시를 넘기면 H2는 모의 서버로 시작한다. H4까지 실제 SBC가 없어도 진행한다.
2. S5와 H5는 각각 로컬 검사를 끝낸 뒤 같은 두 SHA로 공동 시험을 한 번 수행한다. 배포 패키지가 필요한 B07은 이때 시험용 번들로 확인하고 S8·H8에서 최종 후보로 다시 확인한다.
3. S8이 공개 전 번들을, H8이 후보 ZIP을 준비하면 같은 환경에서 함께 설치한다. S9·H9의 공개 결과를 후보 시험의 선행 조건으로 두지 않는다. 커밋이 바뀌면 영향받은 검사와 패키지 검증을 다시 수행한다.
4. S10과 H10은 H9 완료 후 동일한 공개본 결과를 공유한다. 한쪽만 공개됐다면 그 사실과 미완료 단계를 남기고 공동 배포 완료로 표시하지 않는다.

첫 원격 생성 시 이미 존재하는 저장소는 소유자·이력·브랜치를 확인하고 보존한다. GitHub에서 README·LICENSE·.gitignore를 중복 초기화하지 않는다. 로컬 작업과 외부 공개를 구분한다. 원격 생성·공개 범위·push·태그·릴리스는 각 작업에 대한 기존 사용자 승인 범위를 확인한다. 공개 전에는 실제 자산을 설치할 수 있다고 안내하지 않는다.

### 완료 근거 작성법

각 단계에 두 저장소의 대상 SHA, 명령이나 실행 링크, 설치 버전·장비, 기대값과 실측값, 실패·미검증 범위, 재시험 결과를 남긴다. PR이나 릴리스 기록에 근거가 있으면 링크한다. 하드웨어가 없을 때는 모의 시험까지 진행하고 실기기 항목은 열어 둔다. B01~B08의 원문은 설계 문서의 **두 프로젝트 공동 인수 시험** 절을 따른다. 보안 정보와 실제 장치 식별값은 남기지 않는다.

## H0. 저장소와 기준 확정

- [x] 사용자 변경과 기존 Git 이력을 확인한다. 신규라면 문서 3개와 최소 제외 규칙으로 첫 로컬 커밋을 만든다. 최초 push 전에 eigger/hass-bluadio 원격을 확인해 연결하고 push 후 기본 브랜치를 확인한다.
- [x] eigger/hass-repo-standards의 AGENTS.md, README, docs/adoption.md, docs/checklist.md와 templates/integration/USAGE.md를 읽는다. DESIGN 기준 v1.4.0의 resolved SHA를 검증하고 최신 기준과 차이를 확인한다. 대상 저장소의 공통 지침은 유지한다.
- [x] 도메인, 실제 URL, 권한, 라이선스, 버전 하한 검증 계획과 ZIP 첨부 가능 여부를 확인한다. 미확인 값은 임의 입력하지 않는다.

근거 — Git 이력 없는 문서 3개에서 890fc90 생성 후 사용자 승인으로 공개 origin 생성 및 main push. gh repo view로 eigger/hass-bluadio, ADMIN, main 확인. MIT 승인. immutable-releases API enabled=false로 첨부 가능 설정 확인, 실제 첨부는 H9. 중앙 5개 문서 및 chirp·catprinter 구조 참조. git ls-remote HEAD, v1.4.0 및 로컬 HEAD 모두 fea0ccb1a8457672a21750ed84c27fb1875742f5. manage_integration.py verify-release 성공.

## H1. HA 구조와 표준 채택 준비

- [x] custom_components/bluadio와 tests/components/bluadio를 구성한다. manifest, const, config_flow, api, coordinator, 플랫폼과 번역을 역할별로 배치한다. SBC 전용 라이브러리를 HA에 설치하지 않는다.
- [x] 중앙 도구의 변경 계획을 검토하고 공통 템플릿을 적용한다. .hass-standards.json, STANDARDS.md, ADOPTION_CHECKLIST.md에 기준, 근거, 미확인 항목을 기록한다. 필수 검증은 실제 완료 전 TODO로 유지한다.
- [x] HA와 pytest-homeassistant-custom-component의 호환 조합에서 최소 로딩 테스트를 작성한다. 런타임 요구사항과 테스트 환경을 분리한다.

근거 — 중앙 plan 검토 후 adopt apply, MIT 확인 후 README 재생성. WSL CPython 3.14.7에서 pytest 플러그인 0.13.340 / 0.13.375, HA 2026.6.4 / 2026.10.4 각각 python -m pytest 5 passed. habluetooth 최신 의존성의 recover_adapter 누락으로 초기 실패 후 HA constraints의 6.8.1 / 7.1.2로 고정. uv pip check 양쪽 성공. 최신 HA 2026.12.4와 플러그인 지원 상한은 다르며 별도 검증 필요. HA fixture와 모의 API 사용. 실제 서비스·장치 미검증.

## H2. API와 프록시 수명주기

- [x] S1 계약 fixture를 고정한다. 22개 HTTP 메서드·경로 조합, WebSocket 이벤트, 오류 매핑, 누락된 seq와 epoch 변경, 요청 조회, 재연결을 시험한다. CI가 상대 저장소의 변하는 기본 브랜치에 의존하지 않도록 한다.
- [x] Zeroconf와 수동 등록, 일회용 코드·지문 확인, 프록시 추가·제거·재인증을 구현한다. 동시 발견 시에도 entry 한 개와 bridge_id별 장치 한 개만 생성한다.
- [x] entry.runtime_data, 저장소 마이그레이션, unload/reload와 구독 취소를 구현한다. 한 프록시 장애가 다른 플레이어를 중단시키지 않아야 한다.

진행 근거 — 서비스 248ed61의 예시를 8da100ea29ed50ea93f7d9db4b63f289f20d2d1e로 갱신했다. c13915d 재대조 시 fixture blob 6b151dca868c911d4a20bd72b62e1f40385dba4a 일치. 22개 조합의 전송 계층 모의 시험과 오류·snapshot·gap 시험을 분리했다. 실제 서비스 8da100e에는 enroll, state, events, session, discovery, media-origins만 등록됐다. 후속 04a2968에서 검색·임대·페어링·명령·스피커·요청 조회 경로가 추가됐다. 서비스 update GET/POST는 이 버전에 미등록이라 모의 검증만 가능하다. 계약 변경 없음. 3d8f784의 fixture blob도 동일하다.

완료 판단 — 모의 시험 기준. 첫 항목은 test_api와 test_stream_gap_epoch_and_unload, 둘째 항목은 test_simultaneous_discovery와 test_reauthenticate_and_remove_proxy로 확인했다. 실제 mDNS는 B01에서 확인한다. 셋째 항목은 test_storage로 확인했다. 첫 저장 형식과 f183f19 형식의 업그레이드, 더 새로운 형식의 보존, 기록 유실과 과거 백업 복원, 오류·무응답 프록시가 있을 때 다른 플레이어의 갱신·제어·정지, 장애 중 재로드를 포함한다. 프로세스 전체 재시작과 실기기 장애는 포함하지 않는다.

## H3. 스피커 관리

- [x] 자동 발견 알림, 수동 검색, 후보 만료·무시·복원, 별칭과 경로 선택 UI를 구현한다. 승인 전 호출 기록에 임대·페어링·재생이 없어야 한다.
- [x] 등록 잠금과 pending 복구, 경로 추가, 등록 취소, 이름 변경, 개별 삭제·전체 경로 삭제를 구현한다. 재등록 뒤 과거 요청이 새 경로에 적용되지 않아야 한다.
- [x] 실제 HA 기기 및 엔티티 레지스트리에서 device_key당 플레이어 하나, 이름과 프록시 변경 후 unique ID·entity_id 유지, 삭제 후 다른 스피커 동작을 검증한다.

진행 근거 — HA Options Flow에서 승인 전 GET 외 호출 없음, 승인 뒤 단일 플레이어 생성, 이름 변경 후 entity_id 유지 및 개별 삭제 시험. 다중 경로 승인 경합 방지, 취소된 pending 정리 검증. f183f19에서 무시·복원·만료, 특정 경로 제거, 오프라인 이름·삭제 재동기화 추가. 이후 페어링 진행 화면, 단계별 취소, 중단된 작업의 자동 복구, 재생 중 이름 변경을 추가했다.

완료 판단 — 실제 HA 레지스트리와 모의 서비스 기준. test_visibility_expiry_and_restart, test_pairing.py, test_manage, test_offline_edits, test_same_name_players_isolated, test_old_request_never_reaches_a_new_route와 프록시 세 대의 test_proxy로 확인했다. 실제 스피커 여러 대는 H5의 B01~B08에서 확인한다.

## H4. 재생과 관리 엔티티

- [x] 단일 소유권 기록, 5초 갱신, 고정·자동 경로 선택, 시간 초과와 released 확인, 재시작 시 대조를 구현한다. 응답 유실 후 자동 중복 재생을 금지한다.
- [x] media_player에서 미디어 소스·TTS URL 해석, 볼륨·음소거, 일시정지·정지·출력 전환과 오류를 처리한다. 재생 전 볼륨 변경만으로 Bluetooth 연결이 발생하지 않아야 한다.
- [x] 권한과 기능이 있는 독립 서비스에만 update 엔티티를 노출한다. 유지보수·롤백·버전 비호환·업데이트 중 연결 단절을 확인한다. 영어·한국어 오류·복구 안내를 완성한다.

진행 근거 — 임대와 명령 식별자를 Store에 먼저 저장한다. 응답 유실·호출 취소·미확인 임대 재로드·업데이트 재요청 차단 및 음량만 바꿀 때 통신 없음 검증. 수동·자동 선택, 미디어 소스 해석과 재생 상태 대조 구현. 아래의 소프트웨어 시험으로 H4를 확인했다. 실기기 인수는 H5에 남긴다. 자동 경로 선택은 기존 소유자 유지 후 선호 프록시, 마지막 재생 확인 경로, 유효한 동일 장치·어댑터의 가장 강한 RSSI, ID 순을 적용한다. 페어링의 unknown은 임대 해제 확인 후 자동 정리한다(아래 리뷰 A). 새 요청 자동 재전송 금지 유지.

검증 대상 — 통합 `7431909`, 서비스 `0e08409`. HA 2026.6.4와 2026.10.4, Python 3.14에서 `uv pip check` 및 `python -m pytest tests/components/bluadio` 각 143 passed. Ruff 검사·포맷 통과. 중앙 v1.4.0 도구로 만든 개발 ZIP 15개 파일이 추적 파일과 일치했다. HA 두 버전과 2026.12.4에서 [확장 연동 시험](CONTRIBUTING.md) 각 4 passed.

- Linux 격리 환경의 TLS 프록시 3대와 모의 무선 출력 2대. 재생 전 음량·음소거 조작의 연결·임대 0회. HA `tts.speak` → eSpeak NG → HA HTTP → 서비스 fetch → MPV 무음 디코딩을 확인했다. 일시정지 중 임대를 갱신하고 재개 및 출력 전환 후 전체 연결 2회, 재생 1회, 동시 활성 임대 1개를 확인했다.
- 두 번째 재생을 서비스가 받은 뒤 응답과 HTTP 통신을 차단했다. 동일 명령 ID 조회 1회. 서비스 시계를 1시간 앞당겨 만료 후에도 HA가 새 출력을 시작하지 않고 복구 후 소유권을 정리했다. 전체 재생은 2회였다. 실제 1시간 연속 시험은 아니다.
- 임시 서명 번들로 HA 설치 동작, 유지보수와 서버 종료·재연결, 성공과 비정상 버전의 자동 롤백을 확인했다. 각 번들 다운로드 1회, 등록 정보·세대 보존. 서비스 159개 시험과 별도 `tools/audio_smoke.py`에서 전용 D-Bus, MPV, PipeWire, WirePlumber 가상 출력 측정 통과. 실물 A2DP, SBC 전원 장애와 운영 버전 교체는 미검증.
- 최초 macOS 서비스 시험은 Linux boot_id·glibc 부재로 실패했다. Linux에서 dbus-daemon 및 서비스 패키지 메타데이터를 갖춰 재시험했다. 초기 HA 시험의 HTTP 라우터 초기화 순서, 모의 장치·버전·등록 정보 가정 오류를 수정한 뒤 위 조합으로 다시 통과했다.
- GOV-05 — 구현 Codex, 독립 검토 별도 Codex 에이전트 h4review. 종료 처리와 `558abf5`의 마이그레이션, `dc52749..7431909` 재생·업데이트 검토. 확정 거절 뒤 설치 차단, 완료 표시 만료 후 미확정 회귀, 새 minor 저장본 덮어쓰기 위험을 수정했다. 조회 응답 종류·임대 대조와 복원 안내를 보강했다. 최종 재검토에서 차단 결함 없음.

## H5. HA와 서비스 연동 시험

- [x] 최소/current 각각에서 python -m pip check와 python -m pytest tests/components/bluadio를 수행한다. 실제 HA fixture로 설정·플랫폼·상태·action·unload를 시험한다. 대체 모듈만으로 통과 처리하지 않는다.
- [ ] S5와 양쪽 후보 SHA를 기록하고 B01~B08을 실행한다. 자동 발견부터 재생·삭제까지 HA UI에서 확인한다. TTS, 자동화와 프록시 세 대의 실제 요청 횟수를 기록한다.
- [ ] 확인한 최소 HA와 의존성 조합을 hacs.json 및 중앙 입력에 반영한다. 민감값 제거, 번역 키, 엔티티 기능 표시를 검토한다.

실행 근거 — 통합 a7ae684, 시험 도구 4eedce3, 서비스 8da100e. WSL Linux x86_64, CPython 3.14.7. H1의 두 환경에서 python -m pip check 성공, python -m pytest tests/components/bluadio 각 44 passed. HA 2026.12.4는 플러그인 상한을 넘어 독립 pytest 환경에서 pip check 및 아래 실연동 시험만 진행했다.

- [실연동 시험](tools/test_live.py) — 중앙 ZIP을 매번 빈 임시 HA에 풀어 임시 HTTPS 서비스 3개를 등록했다. 2026.6.4, 2026.10.4, 2026.12.4 모두 1 passed, 외부 의존성 경고 6건씩. 잘못된 지문 거부, entry 1개·장치 3개, 무권한 update와 미승인 player 0개, 재로드 및 제거 후 토큰 3개 폐기 확인. 서비스 tools/ha_smoke.py도 각 환경에서 snapshot, discovery.settings, 재시작 epoch 변경과 권한 폐기 통과. 실제 장치 및 B01~B08 전체 PASS 아님.
- GOV-05 — 구현 Codex, 독립 검토자 별도 Codex 에이전트 review. 인증·로딩·소유권과 CI 변경이라 독립 정적 검토. 4b50698의 등록 실패 토큰, 발견 중복, 장치 누락, gap 보완 후 38e705f 검토. pending 복구, 동시 승인, 명령 취소, 업데이트 중복 보완 후 3ac733e 재검토. 추가로 복구가 재생을 끊을 위험을 발견해 a7ae684에서 동일 페어링 임대만 해제하도록 수정, 회귀 시험 및 독립 재검토 완료. 4eedce3 중앙 갱신 도구 결과도 독립 검토. 전송 직전 중단으로 영구 unknown이 남는 경우 자동 복구는 보류.

추가 교차 시험 — 통합 73a4a94 ZIP, 서비스 04a29688cbe6270d8da8d8ee28de52099ecaf73d (f0371a1 계약 재확인). 실제 Control HTTPS와 SQLite, 서비스 tests/test_proxy.py의 Fake Bluetooth·오디오를 연결했다. HA 3버전 모두 test_proxy에서 승인 전 임대·페어링·재생 0회, 승인 후 pair 1회, 플레이어 1개, play_url 1회와 playing, 6초 뒤 ttl_s ≥ 12, 정지 후 미종료 임대 0개 통과. fixture의 powered는 실제 어댑터에서 생략 가능하므로 계약의 available로 대체. 초기 테스트 환경의 HA 인증 관리자 미초기화 수정. 두 버전을 함께 실행할 때 CLI가 다른 PYTHONPATH의 dbus_fast를 찾지 못해 실패했고, 분리 후 8da100e test_live도 세 환경 모두 재통과. [재현 명령](CONTRIBUTING.md). 실제 BlueZ·MPV·스피커 미사용.

### H5 공동 시험 기록

기준은 서비스 `0e08409`, 통합 `c052f24` 위의 이 PR 변경이다. HA 2026.6.4, 2026.10.4, 2026.12.4, CPython 3.14.8, Linux ARM64 컨테이너에서 실행했다. BlueZ와 오디오는 대역이며 실물 스피커는 사용하지 않았다. 상위 체크는 실기기 항목 때문에 유지한다.

- BLUADIO_H4=1 BLUADIO_H5=1로 tools/test_live.py — 세 버전에서 test_proxy 1 passed, 나머지 3 passed. 단위 시험 HA 2026.6.4와 2026.10.4 각 144 passed, uv pip check와 Ruff 통과.
- 프록시 세 대의 실제 요청 횟수(세 버전 동일) — 등록 3, 임대 9, 페어링 6, 명령 6, 재생 2, 연결 3, 세션 폐기 3.

| 시험 | 확인한 범위 | 남은 범위 |
|---|---|---|
| B01 | TXT 레코드와 HA의 Zeroconf 변환으로 등록. 두 승인 창을 동시에 제출해 성공 하나, 중단 하나, 페어링과 플레이어 각 하나 | 실제 LAN |
| B02 | 16초를 넘는 페어링 중 갱신 3회 이상과 임대 유지, 시험 시계를 앞당긴 만료 뒤 다른 프록시 연결 0회. 미확인 상태에서 전환을 시도하지는 않음 | 실제 무선 지연 |
| B03 | 명령 응답 유실 시 조회 1회, 재전송 0회 | 호스트 재부팅 |
| B04 | 재등록 뒤 과거 경로 삭제가 새 경로와 같은 프록시의 다른 스피커를 지우지 않음 | 실제 동명 기기 |
| B05 | 없음 | 두 어댑터 동시 출력과 동글 제거 |
| B06 | 자동화의 TTS 주소가 프록시에 전달됨. 시험이 서비스의 다운로드 코드로 그 주소를 받아 무음 디코딩함 | 실제 A2DP의 첫 음절과 끝음 |
| B07 | 임시 서명 번들의 업데이트 성공과 자동 롤백 | 실제 SBC와 전원 차단 |
| B08 | 한 대 차단 중 다른 프록시 유지, 재로드, 통합 제거 후 토큰 세 개 폐기 | 실제 장비 분실 |

- 실제 화면 — HA 2026.10.4에 모의 프록시 세 대를 mDNS로 광고하고 브라우저로 발견, 등록 두 건, 페어링 승인, 이름 변경, 자동화 TTS, 일시정지, 정지, 스피커 삭제, 통합 삭제를 따라갔다. 승인 전 페어링과 연결은 0회였고 이름을 바꿔도 entity_id는 유지됐다. 서비스 업데이트와 출력 전환 화면은 직접 누르지 않았다.
- 화면에서 찾은 문제 — 발견 카드 세 개의 이름이 같았고 스피커 관리의 프록시가 UUID로만 보였다. 둘 다 주소로 바꿨다. HA 화면에는 이 플레이어의 정지 버튼이 없고 불확실 상태에서는 버튼이 모두 사라져, 오류 메시지와 안내서에 media_player.media_stop 액션을 적었다.
- 독립 리뷰 — 구현에 참여하지 않은 Claude 검토자가 읽기 전용으로 PR 변경을 검토했다. 프록시 제거 중 통합이 다시 로드되면 AttributeError로 끝나 재로드가 빠지는 회귀 1건과 시험·기록의 부정확한 부분을 지적했다. 모두 고치고 회귀 시험을 추가했으며 같은 검토자가 변경분을 다시 확인해 병합 가능으로 판정했다. 프록시를 제거하는 순간 재로드가 이미 준비 단계면 빈 기기가 다시 나타날 수 있다. 이전부터 있던 동작이며 알려진 제한으로 남긴다.
- 배포용 ZIP — e7fd7b6에서 build_release_zip.py로 만들어 HA 2026.10.4에서 H4·H5 시험 4건 통과.
- HA 2027.8에서 제거될 device registry 조회를 통합 항목의 기기만 찾는 방식으로 바꿨다.
- 처음 실패한 원인 — 시험용 HA와 8123 포트 충돌, 서비스 패키지 정보 누락, HA가 시작 상태가 아니라 자동화가 동작하지 않음, 해제 기록을 저장하기 전에 확인한 시험. 모두 시험 쪽 문제로 고쳤다.

## H6. CI/CD와 표준 검증

- [x] 중앙 caller로 Validate, Standards, Tests, Release와 조건에 맞는 갱신 workflow를 구성한다. 중앙 기준 SHA와 실제 브랜치, ha 프로필, 최소/current requirements와 테스트 대상을 검토한다.
- [x] 중앙 checkout에서 python3 scripts/check_integration.py <대상 절대 경로>를 실제 경로로 실행한다. 템플릿 차이, actionlint, HACS와 Hassfest 결과를 확인한다. 실패나 생략은 구분해서 기록한다.
- [ ] 실제 PR과 기본 브랜치에서 필수 검사를 확인한다. HA 로딩·수명주기·동작 등 GOV-05 대상 변경은 독립 리뷰를 받고 근거를 남긴다.

근거 — [초안 PR #1](https://github.com/eigger/hass-bluadio/pull/1), f01b6bb의 [Tests](https://github.com/eigger/hass-bluadio/actions/runs/52642475212) · [Validate](https://github.com/eigger/hass-bluadio/actions/runs/52642475210) · [Standards](https://github.com/eigger/hass-bluadio/actions/runs/52642474881) 성공. 초기 SIM117, manifest 정렬, HACS 설명·주제·MIT·브랜드 실패 후 수정. 사용자 승인으로 main에는 LICENSE만 추가(dfbae55). 중앙 install_standards_updater.py 적용 결과 검토, check_integration.py와 중앙 SHA로 검증한 actionlint 1.7.12 통과. 외부 런타임 의존성 없음. main에는 workflow 미병합.

GitHub — hass-chirp·hass-catprinter 비교 후 PR 필수, 최신 main 기준 GitHub Actions 검사 7개, 선형 이력, 강제 push·삭제 차단. 기존 정책처럼 관리자 예외와 승인 수 0 유지. squash/rebase, 병합 후 브랜치 정리, 자동 병합 기능 허용. PR #1 자동 병합은 설정하지 않았다. Dependabot 알림·보안 수정과 비공개 신고 활성화. 중앙 저장소는 읽기 전용으로 GOV-04 현황 미수정.

## H7. 사용자·개발자 문서

- [x] 중앙 관리 영역을 렌더링해 영문과 한국어 README를 맞춘다. HACS Custom ZIP 배지, 설치 버튼, 최소 버전, 원격·기본 브랜치와 서비스 링크를 확인한다.
- [ ] 사용자 승인과 경로 추가, 이름 변경, TTS·재생, 업데이트와 제거 절차를 실제 UI에서 따라간다. 예제의 엔티티 ID와 사용자가 바꿀 값을 구분한다.
- [x] 양언어 개발 안내, LICENSE, CHANGELOG, 기여·보안 안내와 이슈 양식을 검토한다. 중앙 검사와 README 링크 검사를 다시 실행한다.

근거 — 중앙 렌더링과 양언어 사용자 안내, CONTRIBUTING, CHANGELOG, SECURITY, 이슈 양식 및 LICENSE 검토. 서비스 GitHub URL은 공개 상태지만 확인 당시 비어 있어 설치 가능하다고 표시하지 않았다.

## H8. HACS 배포 후보

- [ ] S8과 호환표와 후보 SHA를 고정한다. manifest.version, 예정 태그, hacs.json의 zip_release와 filename, 지원 하한을 대조한다. 중앙 패키징으로 생성한 후보 ZIP을 풀어 루트 파일과 누락·초과 파일을 확인한다.
- [ ] 깨끗한 HA에 후보를 설치하고 최소/current에서 연동 시험을 확인한다. 설정 보존과 복구를 시험한다. 실제 기본 브랜치의 동일 SHA에서 Tests 전체 실행과 Validate·Standards 성공을 확인한다.
- [ ] 채택 체크리스트의 필수 항목별 결과와 예외 근거를 검토한다. 중앙 현황은 GOV-04의 적용 조건과 별도 저장소 변경 권한을 확인해 처리한다. 배포 후 확인 항목은 미완료로 남긴다.

베타 0.1.0b1 준비 — 소유자가 H5 후 서명 없는 베타를 내고 실기기 미검증으로 표시하기로 결정했다. 실기기 항목이 남아 상위 체크와 정식 버전 조건은 유지한다. 실제 공개는 별도 승인 후 진행한다.

- 지원 하한을 HA 2026.7.0(플러그인 0.13.344, habluetooth 6.25.1)으로 올렸다. HA 2026.7.0에서 XSS [GHSA-wx4m-69m9-gx3m](https://github.com/advisories/GHSA-wx4m-69m9-gx3m)(GitHub critical, HA high)이 수정됐기 때문이며 2026.6.4의 비호환은 아니다.
- HA 2026.7.0, CPython 3.14.11, Linux ARM64 컨테이너 — uv pip check, 단위 144 passed, 중앙 ZIP으로 BLUADIO_H4=1 BLUADIO_H5=1 연동 시험 4 passed. 서비스 492cec1(0.1.0b1)과 모의 Bluetooth·오디오를 사용했다.
- 정식 버전이 없으면 HACS는 버전을 고르지 않은 설치에 기본 브랜치를 쓴다(HACS 소스 확인, 실제 화면 미확인). README에 버전 선택 단계를 적었다.

공개 기록 — 소유자 지시로 [0.1.0b1](https://github.com/eigger/hass-bluadio/releases/tag/0.1.0b1)(8364032)을 공개했고 공개 ZIP이 커밋 내용과 일치했다. 이어서 소유자가 정식 릴리스를 지시해 실행 코드 변경 없이 0.1.0을 준비한다. 서비스는 서명 없는 베타 v0.1.0b1이다. 실기기와 HACS 화면 설치는 미확인이므로 S9의 실기기 항목과 H9·H10 체크는 완료로 표시하지 않는다.

0.1.2 기록 — 소유자 지시로 스피커 추가(subentry), 페어링 실패 이유, 통신 유실 대응을 한 버전으로 묶었다(PR #13). HA 2026.7.0과 2026.10.4 단위 시험 각 226 passed, Ruff와 check_integration.py 통과. ZIP이 실제로 로드됐는지 확인하는 장치를 넣고 64da326의 ZIP으로 서비스 v0.1.2와 test_live, test_proxy 2회, test_proxy_update 2건 통과. 직전 e301380은 자동 검색과 겹친 수동 검색에서 스피커가 빠져 test_proxy가 실패했고 c7f33cb에서 고쳤다. 그 다음 CI(HA 2026.10.4)가 기기 등록부의 옛 API 사용으로 실패해 64da326에서 고쳤다. HA 2026.12.4는 시험 도구가 아직 지원하지 않아 단위 시험을 실행하지 못했다. 대신 HA 2026.12.4를 직접 실행해 0.1.1 형태로 되돌린 설정을 읽혔고, 스피커 기기와 엔티티가 같은 ID로 새 항목에 옮겨지고 재시작 뒤에도 유지되는 것을 확인했다. 서비스 v0.1.1과는 f05edff의 test_proxy 3회까지 통과했다. 그 전 test_live.py는 ZIP 대신 저장소 코드를 불러올 수 있었으므로, 이전 기록 중 ZIP을 설치해 시험했다는 부분은 근거가 되지 않는다. 모의 프록시 2대를 붙인 HA 2026.7.0 한국어 화면에서 0.1.1 설정 업데이트(이름, 엔티티 ID, 경로 유지), 추가, 이름 변경, 삭제를 확인했다. 실기기는 라즈베리파이의 bluetoothctl 직접 페어링만 성공했고, Bluadio를 통한 페어링은 bond_missing으로 실패한 기록이 있다. Bluadio의 실기기 페어링과 재생, HACS 화면 설치는 미확인이다.

0.1.3 기록 — 소유자가 미디어 화면에 스피커가 나오지 않는다고 알려 BROWSE_MEDIA를 추가하고 공개했다(PR #14). HA 2026.7.0과 2026.10.4 단위 시험 각 228 passed, 최종 ZIP으로 test_live, test_proxy 2회, test_proxy_update 2건 통과, HA 화면의 플레이어 목록 확인. 자체 리뷰만 했다.

실기기 기록(2026-12-30) — 소유자가 Raspberry Pi와 Divoom DitooPro로 스피커 등록과 소리 출력을 확인했다. 재생한 HA의 플레이어는 0.1.3의 기능 값(152077)과 playing 상태였다. 서비스 버전은 확인하지 못했다. 일시정지, 정지, 음량, 장애 복구, 여러 프록시·스피커와 장시간 재생은 실기기에서 확인하지 않았으므로 B01~B08과 H9·H10은 완료로 표시하지 않는다.

0.1.4 기록 — 구현 Claude Opus 5.6, 자체 리뷰만 함. 소유자의 HA 기록에서 첫 재생과 음량·일시중지 명령마다 unknown이 0.1~2초 나타난 것을 확인하고, 명령이 확인될 때까지 마지막 확인 상태를 유지하게 했다. 재생 위치와 길이를 표시하고, 업데이트 권한이 없는 프록시에도 업데이트 엔티티를 만든다. HA 2026.7.0과 현재 시험 버전에서 단위 시험 각 231개를 통과했다. 실제 스피커와 HA 화면에서는 확인하지 않았다.

H4 후속 · 탐색 경합과 결과 확인 / 479db44 기준 작업 폴더, 서비스 5e419a4 / Codex 구현, 액션과 소유권 경합을 별도 Codex 검토자가 독립 리뷰

- 잠금 획득과 상태 갱신 뒤 임대·곡을 재확인한다. 명령 전송 후 잠금을 풀고 같은 요청만 조회한다. 접수 유실 시에도 재전송하지 않는다.
- 독립 리뷰에서 조회 실패 시 원시 오류 노출, 취소 시 새 곡 정지 유도, 구버전 안내 누락을 지적했다. 각각 seek_failed, seek_changed, 양 언어 README로 반영하고 변경분 재검토에서 추가 지적이 없었다.
- HA 2026.8.0과 2026.10.4에서 pytest 각 236개 통과. 곡 교체, 갱신 중 소유자 변경, 접수·조회 유실, 결과 대기 중 취소를 모의 프록시로 검증했다. Ruff 검사·포맷, 서비스와 v1 fixture 일치 확인. 실제 HA 화면과 Bluetooth 출력은 이번 작업에서 미검증이다.

0.2.0 기록 — 구현 Claude Opus 5.6, 자체 리뷰만 함. 0.1.5(PR #17, 재등록 없는 서비스 업데이트)는 따로 공개하지 않았다. 구간 이동을 추가했다. 정지를 전원 버튼에 연결하는 안은 의미가 달라 소유자가 거절했다. HA 2027.8.0에서 없어지는 async_get_device를 async_get_device_by_identifier로 바꾸고, 이 함수가 처음 들어간 2026.8.0으로 지원 하한을 올렸다(소유자 승인). HA 2026.8.0(플러그인 0.13.354, habluetooth 6.26.5)과 2026.10.4에서 단위 시험 각 233개를 통과했다.

0.1.2 독립 리뷰(GOV-05) — 구현 Claude Opus 5.6 / 검토자 구현에 참여하지 않은 별도 Claude 에이전트. 1차 보류(11건: 예외 문구, 프록시 제거 중 페어링, 로드 전 삭제한 스피커의 부활 등), 두 수정(PR #11 보류, #12 가능) 검토 후 합친 브랜치 2차 보류(임대 종료 직전 갱신 폭주, 예전 후보 혼입). 모두 수정하고 3차 병합 가능, c7f33cb 변경분도 병합 가능. 남은 낮은 위험은 응답이 매번 5초 이상 걸리면 임대가 해제되는 것과, 후보 목록이 서비스의 후보 보관 시간 600초에 의존하는 것이다.

사전 검증 — build_release_zip.py로 a7ae684 및 73a4a94 개발 ZIP 생성, 루트 manifest와 번역·아이콘 등 추적 파일 14개 전체 바이트 일치. H5 설치 시험 참조. 태그가 없는 시험 ZIP이며 최종 후보 아님.

### 인수인계

- 단계와 목표 — H2~H4 모의 검증 보완과 독립 리뷰. PR #1 개발 브랜치에서 작업한다.
- 기준 — 통합 5de14d1(PR #1에 push), 서비스 3d8f784. 당시 미커밋이던 서비스의 재생 기능은 009bf2f로 커밋됐다. 계약 fixture는 67a1177까지 동일하다.
- 결정 — 페어링은 화면과 분리된 작업으로 실행하고 창을 닫을 때만 취소한다. HA 종료와 재로드는 취소로 보지 않고 저장한 job을 다음 로드에서 조회한다. 임대 해제가 확인된 뒤의 요청 404와 job unknown은 등록되지 않은 것으로 확정한다. 갱신이 끊긴 세션은 프록시 복귀 시 자동 해제하고, 결과가 불확실하지만 갱신 중인 재생은 사용자의 정지를 기다린다. 이전 runtime은 종료 후 저장할 수 없다.
- 5de14d1 이후 H2 변경 — 저장 형식 1.2와 마이그레이션, 시각 기반 세대, 기록에 없는 자기 임대의 회수, 유실 시 재생 보류. HA 2026.6.4 / 2026.10.4 단위 시험 각 105 passed. 두 버전과 2026.12.4에서 test_live, test_proxy(서비스 3d8f784) 통과. 서비스 67a1177과의 test_proxy는 2026.10.4에서 통과. 수정 14개를 하나씩 되돌리면 각각 시험이 실패한다. 독립 리뷰 통과. 이 변경의 원격 CI 결과는 PR #1에서 확인한다.
- 5de14d1 검사 — HA 2026.6.4 / 2026.10.4 단위 시험 각 88 passed. 두 버전과 2026.12.4에서 test_live, test_proxy 각 1 passed. ruff와 check_integration.py 통과. 5de14d1의 원격 [Tests](https://github.com/eigger/hass-bluadio/actions/runs/52652314658) · [Validate](https://github.com/eigger/hass-bluadio/actions/runs/52652314755) · [Standards](https://github.com/eigger/hass-bluadio/actions/runs/52652314320) 필수 검사 7개 성공. 같은 커밋의 개발 ZIP은 파일 15개가 소스와 일치하고, 세 버전에서 ZIP 설치 후 test_live, test_proxy 통과. 최종 후보 ZIP은 아니다.
- 남은 위험 — 세션 기록을 잃은 상태에서 등록된 프록시가 영구 고장이면 그 스피커는 재생할 수 없고, 응답 없는 프록시를 UI에서 제거할 수도 없다. 경로 제거와 재로드가 겹치면 HA에 경로가 남을 수 있으나 다시 제거하면 된다. 추가 경로 페어링이 미해결인 채 기존 경로의 재생이 끊기면 정지를 눌러야 한다. 서비스가 무선 작업을 격리한 동안에는 pending도 유지된다. 실물 스피커 출력과 실제 장시간 장애는 미검증. H4 모의 시험은 위 기록 참조.
- H4 후속(558abf5 기반) — media_player, options, registry, 번역·README와 회귀 시험 변경. 임대·세대·명령 번호가 맞는 playing 상태만 성공으로 저장한다. 이전 경로 ID는 재등록 후 우선하지 않는다. 최초 검사에서 다른 프록시의 maintenance 누락으로 두 환경 각 1건 실패 후 해당 경로 제외로 수정. HA 2026.6.4 / 2026.10.4에서 uv pip check 및 python -m pytest tests/components/bluadio 각 110 passed. 모의 TTS 해석 결과로 HTTPS 1회 명령 및 file URL 임대 전 거부 확인. 모의 프록시로 기본 5초 첫 갱신과 갱신 중 정지 확인. Ruff 검사·포맷 통과. 이번 변경의 실기기·원격 CI 미실행.
- H4 독립 리뷰(GOV-05) — 구현에 참여하지 않은 별도 검토자가 비정상 검색 후보 격리와 부분 삭제 후 선호 설정 정리를 지적했다. 두 건 수정 및 회귀 시험 추가 후 같은 검토자가 재검토해 추가 차단 결함 없음.
- 다음 한 가지 작업 — H5 공동 시험 기록의 남은 범위를 실기기에서 확인한다. 실기기 시험 및 서비스 공개 설치 확인 전에는 H9를 진행하지 않는다.

#### 독립 리뷰 기록 (GOV-05)

단계 H2~H4 / 대상 6e363b7..5de14d1(리뷰 당시 5de14d1은 미커밋) / 구현 및 수정 Claude Opus 5.6 / 소유권·수명주기 변경이라 독립 리뷰 / 검토자 구현에 참여하지 않은 별도 Claude 에이전트.

1. 1차 — 병합 보류. 중요 2(거절된 페어링의 영구 pending, 마지막 해제 중 취소 유실), 보통 5(로드 중 메뉴 경합, 이전 runtime의 기록, 해제 확인 지연, 긴 재로드, 재생 중 이름 변경 거부), 사소 1(메뉴 두 개의 경합). 8건 모두 수정.
2. 2차 — 병합 보류. 6건 해결, 2건 부분 해결. A 서비스 재시작 뒤 unknown, B 취소 직후 재로드, C 오프라인 로드 후 남은 재생 소유권, E 잘못된 응답을 수정. D 경로 제거와 재로드의 겹침은 멱등해 유지.
3. 3차 — 병합 가능, 차단 결함 없음. HA 2026.10.4와 3d8f784 추출본의 모의 Bluetooth로 자동 해제가 정상 재생을 끊는지 반복 시험.
4. 이후 자체 리뷰 — 3차의 비차단 지적인 HA 종료 시 취소 오인을 수정하고 시험 3개를 추가. 이 변경분은 독립 재검토하지 않았다.

단계 H2 / 대상 ba11d32 이후 저장 기록 변경(리뷰 당시 미커밋) / 구현 및 수정 Claude Opus 5.6 / 소유권 변경이라 독립 리뷰 / 검토자 구현에 참여하지 않은 별도 Claude 에이전트. 서비스 67a1177의 실제 API와 모의 Bluetooth로 재현 시험을 했다.

1. 1차 — 병합 가능, 차단 결함 없음. 같은 스냅샷으로 해제한 임대를 다시 회수하는 문제, 생성 요청이 도착하지 않은 초기 기록이 해제되지 않는 문제, 잘못된 형식의 임대, 시험 공백 3건을 수정. 영구 고장 프록시의 한계는 README에 기재. HA 시계가 실제보다 느리면 바로잡을 때까지 재생이 거절되는 점은 유지.
2. 2차 — 병합 가능, 차단 결함 없음. 지적 해결 확인. 선택 사항인 README의 백업 조건과 회귀 시험 1건은 이후 반영했고 자체 리뷰만 했다. f183f19나 5de14d1이 이미 다시 저장한 초기 기록은 막힌 채 남을 수 있으나 미공개 개발본에 한정된다.

수정별 되돌리기 시험으로 회귀 시험의 실효성을 확인했다. close()의 마지막 저장은 취소 즉시 저장과 겹치는 안전장치라 단독 제거로는 실패하지 않는다.

## H9. 릴리스와 HACS 설치

- [ ] 첫 출시에는 S9의 공개 설치 성공을 확인한다. 승인 범위 안에서 검증한 커밋의 태그와 GitHub Release를 발행한다. 중앙 Release는 published 이후 ZIP만 첨부하므로 job과 실제 자산을 모두 확인한다.
- [ ] 공개 bluadio.zip을 다시 내려받아 manifest와 파일별 내용을 후보와 비교한다. 자산 누락 시 불완전 상태로 표시한다. 기존 자산을 임의로 덮어쓰거나 태그를 이동하지 않는다.
- [ ] 새 HA에서 HACS Custom 저장소 추가, 설치, 재시작, 발견·등록과 첫 재생을 확인한다. Default 등재와 구별한다.

## H10. 공동 출시 확인

- [ ] S10과 현재 배포 후보로 업데이트·제거, 프록시 장애 격리, 다중 등록과 중복 방지를 확인한다. 사용자 관점에서 릴리스 노트와 설치 버튼을 다시 검토한다.
- [ ] 장애 시 이전 호환 버전 재설치와 백업 복원 절차를 제공한다. 첫 배포라면 안전한 제거를 안내한다. 결과를 릴리스와 채택 기록에 남기고 잔여 이슈를 구분한다.

## 구현 전 사전 시험 기록

범위는 Windows WSL2 Ubuntu x86_64의 런타임 동작이다. Bluadio·HA 구현과 실제 Bluetooth 기기는 사용하지 않았다. 프로젝트 인수 시험 전체의 PASS로 집계하지 않는다.

| 시험 | 조건 | 실측 및 설계 반영 |
|---|---|---|
| B05 일부 · 없는 출력 | MPV 0.41.0, PipeWire 1.6.2, WirePlumber 0.5.13 policy 프로필, 독립 D-Bus와 가상 스테레오 출력 A/B | 존재하지 않는 장치를 지정해도 기본 설정에서는 A에 채널 링크 2개가 생겼다. 아래 보호 설정에서는 0개였다. 링크가 없어도 프로세스가 살아 있으므로 연결 시간 제한이 필요하다. |
| B05 일부 · 재생 중 제거 | 무음 WAV 두 개를 각각 A와 B로 재생한 후 A를 제거하고 약 0.8초 뒤 pw-dump로 링크 수를 비교 | 기본값에서는 B가 2개에서 4개로 증가했다. 보호 설정에서는 B가 2개로 유지되고 A의 MPV만 종료됐다. A의 종료 코드는 0이었다. 짧은 순간의 오출력 여부는 연속 계측이 필요하다. |
| B06 일부 · HTTP/IPC | 실제 MPV 한 프로세스, 로컬 HTTP 서버, 무음 출력, JSON IPC로 네 요청 순차 실행 | 240ms WAV 자연 종료, HTTP 403 오류, 5초 WAV 재생 중 정지, 240ms WAV 재재생의 end-file 사유는 차례대로 eof, error, stop, eof였다. HTTP 코드 판정은 다운로드 계층에서 수행한다. |

### 출력 보호와 후속 시험

- MPV를 --no-config --ao=pipewire --audio-device=pipewire/대상노드로 실행했다. 보호 조건은 해당 자식 프로세스에만 PIPEWIRE_PROPS='{ node.dont-fallback=true node.dont-reconnect=true node.dont-move=true node.follow-default-target=false }'를 전달했다. 시험용으로 압축 해제한 WirePlumber 설정에서 Snap 권한 모듈을 비활성화했다. 운영 호스트의 전역 설정을 바꾸지 않는다. [WirePlumber 연결 정책](https://pipewire.pages.freedesktop.org/wireplumber/policies/linking.html)
- 프록시는 대상 어댑터·스피커와 실제 출력 링크를 대조한다. 대상 소멸 시 정상 종료 코드보다 노드 제거 신호를 우선해 sink_missing을 보고한다. 잘못된 대상이나 시간 초과 시 MPV를 종료한다. HA는 명령 접수나 프로세스 생존만으로 playing을 표시하지 않는다.
- 재시험은 같은 조건에서 보호 설정 유무를 각각 비교한다. 실제 Pi에서는 동글 제거 직후부터 그래프 변경을 연속 기록하고 다른 출력으로 넘어간 오디오가 없는지 확인한다. 위 결과는 실제 A2DP 동시 송신이나 TTS 첫 음절 보존을 입증하지 않는다.
- B01~B04와 B07~B08은 서비스와 HA 통합의 실행 코드가 생기는 즉시 모의 BlueZ·가짜 시계·응답 유실을 사용하는 자동 시험으로 시작한다. B05·B06의 전체 판정은 실제 장치와 HA를 연결한 뒤 내린다.

## 미디어 플레이어 확장
- [x] M1 기존 8개 기능 회귀, 볼륨 단계와 메타데이터
- [x] M2 HA 대기열 6개 기능과 프록시 정상 종료 연동
- [x] M3 안내 방송과 복원, 교체·정지 우선
- [x] M4 오디오 검색
- [x] M5 사운드 모드 및 양쪽 호환성 검사
- [ ] 실기기에서 연속 재생, 안내 중 정지, 출력 경로와 필터 검증
- [x] 스피커 발견 지속 알림과 타이머 제거. 통합 로드 시 기존 알림 정리. 후보 만료·무시 기록 보존·수동 검색 회귀 확인.

M1–M5 검증 기록
- HA 2026.8.0 및 2026.10.4의 모의 프록시 환경에서 각각 239개 통과. 검색 응답을 사전으로 가정한 새 테스트가 양쪽에서 실패하여 SearchMedia.result로 수정 후 전체 재실행.
- macOS에서 Linux 전용 /proc 및 D-Bus 등 환경 차이로 프록시 121개 실패, 오류 10개. Debian 13 ARM64 Python 3.14에서 curl 설치와 가상환경 PATH 설정 후 최종 316개 통과. mypy src 및 두 프로젝트 Ruff 검사·포맷 통과.
- 독립 리뷰 지적에 따라 구버전의 자동 대기열 제한, 다음 음원 해석 실패 처리, 안내 실패 시 복원과 음소거 우선 동작을 수정했다. 모의 프록시에서 정상 종료와 오류 구분, 안내 중 음소거, 기존 디코더 복원 확인.
- 실제 mpv·PipeWire 가상 출력에서 세 가지 필터 설정과 음성 안내 후 같은 디코더의 재생을 확인했다. 최초 컨테이너에서 자식 프로세스 회수 검사 시간 초과 후 tini 하위에서 audio_smoke.py 통과. 이후 대기 중인 안내도 취소하도록 프록시 명령 처리를 보완하고 단위 테스트를 재실행했다. 실제 Bluetooth·원격 CI·배포 환경은 미검증.

## 프록시와 스피커 그룹

- [x] HA 2026.8.0·2026.10.4의 config subentry, 기기 삭제 콜백, 레지스트리 이전을 확인했다. HA 프런트엔드 20260930.5에서 미소속 기기가 있을 때만 해당 행을 표시하고 supports_remove_device로 기기 삭제 메뉴를 제공함을 소스에서 확인했다.
- [x] 두 그룹을 만들고 기존 switch·update·media_player와 기기를 이전했다. 스피커 설정은 그룹에서 대상을 고른다. 프록시 추가·재등록은 기존 등록 검사를 공유한다. 한 기기만 삭제하는 경로는 HA WebSocket으로 확인했다. 마지막 프록시 제거는 기존과 같이 거절한다.
- [x] 그룹 삭제는 원격 등록 삭제로 처리하지 않는다. 현재 세션을 유지한 채 소속 기기와 엔티티를 다시 만든다. 구버전의 개별 삭제, 오프라인 정리와 미확정 페어링 취소를 구분했다.
- [x] 첫 회귀 시험에서 삭제 모의 코드가 HA의 기기 레지스트리 제거를 재현하지 못한 두 건과 언로드 상태에서 runtime을 참조한 한 건이 실패했다. 모의 삭제와 구버전 이전 조건을 수정하고 실제 HA 기기 삭제 시험을 추가했다. 독립 리뷰 지적에 따라 대기열과 완료 요청 ID를 세션으로 옮기고 같은 호스트의 프록시를 포트로 구분했다.
- [x] 모의 프록시와 HA 코어에서 python -m pytest -q tests/components/bluadio 실행. HA 2026.8.0과 2026.10.4 각각 247개 통과. 재생 중 그룹 삭제 후 같은 임대에서 정지 및 다음 곡 진행, 사용자 지정 기기 이름과 레지스트리 ID 보존, 그룹 이름과 기기 이름 분리 확인. Ruff 검사·포맷과 git diff --check 통과.
- [ ] 실사용 HA 화면에서 두 그룹의 표시와 삭제 메뉴를 확인하고 실기기 재생 중 복구를 검증한다. 이번 그룹 변경은 원격 CI 및 배포 전이다.

## 업데이트 확인과 정지 확인

- [x] 서비스의 확인 주기를 6시간으로 줄이고 첫 확인을 시작 후 5~30초로 앞당겼다. POST /v1/update/check, checked_at, check_error를 추가했다. 통합은 수동 새로고침에서 즉시 확인을 요청하고 last_checked와 check_status를 표시한다. 실패하면 이전 결과를 유지한다. 서비스 0.5.0 이하에는 새 요청을 보내지 않는다.
- [x] 소유자의 HA에서 0.5.0 업데이트 직후 알 수 없음이 표시되고, media_stop이 약 1초 늦은 연결 해제를 실패로 보고한 것을 확인했다. 정지는 종료 확인을 최대 10초 기다린다. 끝내 확인하지 못하면 소유권을 유지하고 기존 오류를 낸다.
- [ ] 두 변경을 설치한 실기기에서 HA 새로고침, GitHub 연결 실패 표시와 정지를 확인한다.

구현 Claude Opus 5.6, 구현에 참여하지 않은 별도 에이전트가 독립 리뷰했다. 차단 결함 없음. 지적에 따라 재생 목록이 끝날 때도 연결 해제를 기다리고, 상태를 읽지 못했을 때 호환성 문제로 안내하지 않게 했다. 이 두 보완은 자체 검토와 회귀 시험으로 확인했다. HA 시험은 모의 프록시, 서비스 시험은 Debian 컨테이너에서 실행했다.

## 검색 중 스피커 선택

- [x] **스피커 추가**를 한 화면으로 바꿨다. 발견하는 대로 목록에 넣고 검색 중 **생성**, 중지, 다시 검색을 지원한다. HA 2026.8.0에서 config subentry 폼의 사용자 정의 selector를 쓴다.
- [x] HA 최소·현재 버전의 모의 프록시 단위 시험과 Ruff, `node --check`. 스크립트는 가짜 hass를 붙인 headless Chrome에서 확인했다.
- [x] HA 2026.8.0과 2026.12.4의 실제 화면에서 모의 프록시로 확인했다. 검색 중 목록 추가, 검색 중 생성과 중지 후 생성, 중지 버튼의 Enter 키, 휴대폰 크기와 밝은·어두운 테마를 포함한다.
- [ ] 모바일 앱에서 목록을 확인하고 실기기로 페어링한다.

구현 Claude Sonnet 5.6, 구현에 참여하지 않은 별도 에이전트 Claude Opus 5.6이 독립 리뷰했다. 지적에 따라 승인할 때 화면에 보인 등록 상태를 기준으로 확인하고, 중지 버튼의 Enter가 생성을 실행하지 않게 했으며, 화면이 hass를 넘기지 않아도 목록이 나오게 했다. 재검토에서 남은 차단 결함은 없었다. 화면 시험에서 줄이 추가될 때 창이 밀려 다른 스피커가 눌리는 문제를 찾아 목록 높이를 고정했다.

## 허브 하나만 등록

- [x] 이미 설정된 상태의 사용자 추가를 중단하고 **프록시 추가**로 안내한다. 자동 발견은 기존 항목에 계속 추가한다. HA 최소·현재 버전 단위 시험과 HA 2026.12.4 화면의 안내 문구를 확인했다.
- [x] README를 설치부터 제거까지의 순서로 정리했다.
- [ ] 실제 네트워크의 자동 발견으로 두 번째 프록시를 추가한다.

구현 Claude Sonnet 5.6, 독립 리뷰 Claude Opus 5.6. 코드 결함 없음. README의 재등록, 설치 버튼, 업데이트 확인 안내는 지적대로 고쳤다.

## 페어링 해제 연동·기존 페어링 후보 표시·오디오 연결 확인

- [x] `registry.discard()`와 `Sessions.recover_pair()`가 `DELETE /v1/speakers/{id}`에 `params={"unpair": "true"}`를 보내도록 변경했다(서비스의 `owned` 보호로 기존 OS 페어링은 유지).
- [x] `Sessions.candidates()`에서 병합 시 `paired: True`를 유지하고 `SpeakerFlow.options()`에 ` · already paired` / ` · 이미 페어링됨` 표시를 추가했다.
- [x] 서비스 페어링 중 오디오 연결 실패(`disconnected`)를 `connect_failed`(`GONE` 포함)로 안내하고, 페어링 작업 폴링 제한을 45초에서 60초로 올려 서비스 커밋 [`3472a9e`](https://github.com/eigger/bluadio/commit/3472a9edc37d6e2cd7ac1ce4fceebe488352b9d1)의 55초 `pair_task` 제한과 맞췄다. `strings.json`·영어·한국어 번역, `DESIGN.md`, 양언어 README(표준 관리 영역 밖)를 함께 갱신했다.
- [x] Linux Docker(`python:3.14-slim`)에서 `pip check`, `pytest -q tests/components/bluadio` **290개 통과**, `ruff check`/`format`, `strings.json`·`translations/en.json` 일치 확인 통과.
- [x] 구현에 참여하지 않은 별도 검토자가 독립 리뷰 후 차단 지적 1건(`test_pairing.py:436` `Other.client.request`의 `params` 인자 누락)을 수정했고 한국어 문구·`DESIGN.md`를 보완해 재검토에서 `APPROVE`를 받았다.
- [ ] 실기기에서 스피커 삭제 시 자동 재접속 해제, 기존 페어링 스피커의 목록 표시·재등록, 오디오 연결 실패 안내를 확인한다.

## 종료된 임대 제어 오인 및 버퍼링 중 `unknown` 표시 수정

- [x] `Player.control()`이 최신 스냅샷(`observed_at > accepted_at`)이 있는 `accepted` 소유권에 대해 `sessions.reconcile()`을 먼저 수행해, 프록시가 이미 끝낸 임대로 `volume_set` 등이 들어가 `uncertain`(`unknown` + `Restore the previous bridge...`) 잠금을 거는 문제를 막았다.
- [x] `Player.state`에서 초기 연결/버퍼링 중(`_reported()`가 `None`) `volume_set`/`mute_set` 등으로 `command_seq`가 올라가도 `BUFFERING` 상태를 유지하도록 수정했다.
- [x] 서비스 커밋 [`f63370e`](https://github.com/eigger/bluadio/commit/f63370e428ab81d5967cee749c301e3b92dd5daa)(`DisconnectProfile` → `Device1.Disconnect()` 폴백)와 함께 사용한다.
- [x] Linux Docker(`python:3.14-slim`)에서 `pip check`, `pytest -q tests/components/bluadio` **292개 통과**, `ruff check`/`format` 통과.
- [x] 별도 검토자의 독립 리뷰에서 차단 결함 없이 `APPROVE`를 받았다.
- [ ] 실기기(`mooas_mbs5`)에서 재생 종료 후 볼륨 변경 및 버퍼링 중 볼륨 변경 시 상태를 확인한다.

## 어댑터 점유 시 `idle`/`busy` 유지 및 재시작 복구 보강

- [x] `Player.route(*, free=True)`로 용량 검사를 분리해 `Player.available`과 `_extended()`는 프록시·어댑터·경로 가용성을 기준으로 판단한다. 다른 스피커가 어댑터를 점유한 동안에는 `unavailable` 대신 `idle` + `attributes["busy"] = True`를 유지하고, 재생 시도 시 `POST /v1/leases` 없이 `adapter_busy` 오류를 낸다. 오프라인/어댑터 꺼짐/유지보수는 기존처럼 `unavailable` 및 `route` 오류다.
- [x] `Sessions.renew()`가 임대를 정상 해제(`release()`)하면 즉시 `bridge.async_update_listeners()`를 호출해 30초 폴링을 기다리지 않고 엔티티 상태를 `idle`로 갱신한다.
- [x] HA 재시작 보강: `Sessions.cleanup(..., wait=False)` 및 `close()`에서 `wait=True`로 호출해 정상 종료·재로드 시 느린 Bluetooth 연결 해제를 제한 시간(`confirm_timeout=10`, `close_timeout=15`) 안에서 확인한다.
- [x] 서비스 재시작 보강: `Player._reconcile_ended()`를 추출해 `control()`뿐 아니라 `async_select_sound_mode()`와 사용자 `_advance()`에서도 종료된 임대를 먼저 대조하고, `Client.events()` WebSocket 핸드셰이크에 10초 타임아웃(`ws_connect_timeout = 10`)을 둔다.
- [x] Linux Docker(`python:3.14-slim`, HA 2026.10.4)에서 `uv pip check`, `pytest -q tests/components/bluadio` **302개 통과**, `ruff check`/`format`, `strings.json`·`translations/en.json` 일치 및 `ko.json` 키 일치 통과.
- [x] 별도 검토자의 독립 리뷰에서 차단 결함 없이 `APPROVE`를 받았다(`cm.__aexit__` 예외 정보 전달, `watch()`의 `break` 시 `aclose()`, 추가 엣지 테스트는 비차단 메모로 유지).
- [ ] 실기기에서 어댑터 점유 중 다른 스피커 상태 표시, HA·서비스 재시작 후 복구를 확인한다.

## 업데이트 엔티티 진행률(`update_percentage`) 표시

- [x] `Service.update_percentage`를 구현해 `in_progress`(`pending`/`installing`) 동안 `report["progress"]`가 유효한 숫자(0..100, `bool`/`NaN` 제외)일 때 진행률을 표시하고, 미지원 구버전(0.6.0 이하)이나 유휴·종료 상태에서는 `None`을 반환한다.
- [x] `tests/components/bluadio/fixtures/v1.json`을 서비스 `tests/fixtures/v1.json`과 바이트 단위로 일치시켰다.
- [x] Linux Docker(`python:3.14-slim`, HA 2026.10.4)에서 `uv pip check`, `pytest -q tests/components/bluadio` **315개 통과**(직전 동시 실행 시 타이밍 테스트 1건 일시 실패 후 단독 재실행 통과), `ruff check`/`format` 통과.
- [x] 별도 검토자의 독립 리뷰에서 차단 결함 없이 `APPROVE`를 받았다(명시적 `null` 및 `inf`/`float` 경계 테스트 보강은 비차단 메모로 유지).
- [ ] 실기기에서 업데이트 엔티티 진행률 표시를 확인한다.

## 스피커별 블루투스 연결 유지(`keep_connected`) 및 프록시 자동 검색 스위치 제거

- [x] 서비스 커밋 [`d836752`](https://github.com/eigger/bluadio/commit/d83675274ea44ba0750e5c2c90758a1f66b8933b)(PR #30)에 맞춰 스피커별 **블루투스 연결 유지**(`keep_connected`, 기본 켜짐)를 **스피커 기기 페이지의 구성 스위치(`EntityCategory.CONFIG`, `group:speaker`)**와 **스피커 설정(⚙)** 양쪽에서 제공한다. 단일 경로이거나 해당 프록시로 고정한 경우에만 `keep_connected: true`를 보내며, 삭제·취소 시에는 `disconnect=true`로 강제 연결 해제한다.
- [x] 기존 프록시 자동 검색 스위치(`AutomaticScan`)를 제거하고 설정 시 엔티티 레지스트리에 남은 `bid + "-automatic-scan"` 엔티티를 정리한다.
- [x] `registry.mismatched_keep()`로 `synchronize()`와 `schedule_sync()`가 기존 스피커의 `keep_connected` 불일치를 자동 동기화하되, 원격 `name_revision > revision`인 경우 덮어쓰지 않고 구버전 서비스(필드 미포함)에는 불필요한 PATCH를 보내지 않는다. `sessions.recover_pair()`도 `"keep_connected": True` 기본값·취소 시 `disconnect=True`·신규 스위치 추가(`add_switch`)를 반영했다.
- [x] Linux Docker(`python:3.14-slim`)에서 `pip check`, `pytest -q tests/components/bluadio` **322개 통과**, `ruff check`/`format`, `strings.json`·`translations/en.json` 일치 확인 통과.
- [x] 별도 검토자의 독립 리뷰 1차 차단 지적 3건(`schedule_sync()` 자동 동기화 누락, 원격 최신 `name_revision` 덮어쓰기, 두 번째 경로 페어링 시 `keep_connected` 판정)과 스위치·문서 변경을 모두 반영했고 재검토에서 `APPROVE`를 받았다.
- [ ] 실기기에서 스피커 기기 페이지 스위치·스피커 설정 양방향 동기화, 유휴 시 절전 스피커 연결 유지, 기존 프록시 자동 검색 스위치 제거를 확인한다.

## 스피커의 프록시 표시·선택과 진단 센서

- [x] 프록시가 하나로 정해진 스피커에 `via_device_id`를 표시한다. 경로·고정 변경, 그룹 삭제 복구와 기존 설치에도 반영한다.
- [x] 경로가 둘 이상인 스피커에 프록시 선택 `select`를 추가하고 스피커 설정과 같은 값을 쓰게 했다. 재생·페어링 중에는 거절한다.
- [x] 스피커의 블루투스 연결·마지막 오류, 프록시의 동작 상태·주소·블루투스 어댑터·사용 중인 스피커 센서와 `icons.json`을 추가했다.
- [x] macOS에서 HA 2026.10.4와 2026.8.0 각각 `pytest -q tests/components/bluadio` **338개 통과**, `ruff check`/`format` 통과. 모의 프록시로만 확인했다.
- [x] 별도 검토자의 독립 리뷰 1차 차단 지적(다른 프록시에서 재생에 실패하면 마지막 오류가 없음으로 표시됨)과 비차단 4건을 반영했고 재검토에서 `APPROVE`를 받았다. 재검토의 비차단 제안(시도한 프록시가 응답하지 않으면 unknown)도 반영했다.
- [ ] 실기기에서 기기 페이지 표시, 프록시 변경, 대기 중 스피커 전원을 껐을 때 센서 변화를 확인한다.

## 유선 출력 등록

- [x] USB DAC, AUX, HDMI 후보 표시, 등록 복구 정보 저장, Bluetooth 전용 엔티티와 설정 제외. 독립 리뷰에서 확인한 프록시 간 식별자 충돌을 서비스에서 수정했다.
- [x] HA 모의 프록시에서 세 종류의 등록, 사용 불가 및 같은 엔티티 복귀를 검증했다. pytest 341개와 Ruff 통과.
- [ ] 실제 프록시에서 출력별 미디어 재생과 USB 재연결을 확인한다.

## 기기별 관리자 작업

- [x] 프록시 4개와 스피커 2개 작업, 기기 종류 및 권한 검사, 한·영 설명과 사용 예시를 추가했다. 1087d52 기준 변경분의 독립 리뷰에서 지적한 어댑터 오류 코드 누락을 수정했다.
- [x] HA 2026.8.0 및 2026.10.4에서 모의 프록시로 각각 343개 테스트 통과. Ruff 검사 및 포맷 통과. 지원 범위 밖인 2026.6.4에서 잘못 시작한 검사는 기존 via_device_id 미지원으로 실패해 중단했다.
- [ ] 실제 HA 화면의 기기 필터와 프록시에서 시험음 출력, 페어링 및 삭제를 확인한다.

## 출력별 음질 설정과 진단

- [x] HA 스피커 설정과 진단 센서, 프록시의 A2DP 프로필 선택과 유선 MPV 샘플레이트 요청, 구버전 호환, 한영 사용 설명을 반영했다. 독립 검토에서 발견한 aptX HD와 SBC-XQ 기본 프로필 표시명 매칭을 수정하고 회귀 시험을 추가했다.
- [x] Linux 컨테이너에서 프록시 pytest 366개, HA 테스트 환경에서 pytest 347개 통과. 출력 정보와 프로필 교체는 모의 시험이다.
- [ ] 실제 Bluetooth에서 코덱 전환과 재연결, USB DAC·AUX·HDMI에서 자동 및 지정 샘플레이트의 실제 출력, 재생 안정성과 센서 표시를 대조한다.

### 지원 목록 필터와 비교 센서

- [x] 연결된 경로가 보고한 코덱과 유선 샘플레이트·PCM 조합만 표시한다. 지원 목록이 없을 때 저장값을 보존하고, 재생 시 대상 경로에서 재확인한다. 독립 검토 의견을 반영해 자동만 보이는 경우의 복구 안내를 추가했다.
- [x] 요청값·저장값·관측값과 설정 일치 여부를 표시한다. Linux 컨테이너 프록시 367개, HA 349개 테스트 통과. 모의 프로필과 형식 조합, 지원 목록 소실, 불일치와 일치, 재생 중 설정 변경을 검증했다. 양쪽 Ruff 검사와 프록시 Linux 대상 mypy 통과.
- [ ] 실기기별 PipeWire 보고값 및 실제 출력 대조는 위 실기기 검증에 포함한다.

### 24비트 유선 출력

- [x] 24비트 3바이트와 4바이트 형식 지원, 설정 복원과 센서 비교를 추가했다. 독립 리뷰에 따라 재생 시작 전 중단 시 MPV를 먼저 종료하고 복원 결과를 다시 조회하도록 변경했다. Linux 프록시 371개, HA 351개 테스트 통과.
- [x] 격리한 Debian 컨테이너에서 MPV 0.40.0, PipeWire 1.4.2, WirePlumber 0.5.8로 확인했다. 형식별로 새 세션을 열고 api.alsa.pcm.sink 어댑터에 api.alsa.path="null", node.name=alsa_output.test, audio.rate=48000, audio.channels=2를 지정했다. USB Device 객체와 device.id만 시험용으로 주입했다. Playback에 6초 24비트 무음 WAV를 공급하고 48000/S24LE와 48000/S24_32LE 각각 ready 이후 pw-dump Format 및 output_audio 일치와 Props의 audio.format=UNKNOWN 복원을 확인했다.
- [ ] 물리 USB DAC, AUX, HDMI에서 지원 목록과 실제 출력 확인이 남았다. 가상 시험으로 물리 DAC의 유효 비트 수나 비트 단위 무변환은 확인할 수 없다.

### Bluetooth 스피커별 지연 진단

- [x] d62604d 기반 작업본 · Codex 자체 검토. 기존 기기의 읽기 전용 진단 센서 추가. HA 2026.10.4 전체 352건, 최소 지원 2026.8.0 관련 3건, 변경 Python 파일 Ruff 통과. 처음 사용한 2026.6.4 환경은 지원 범위 밖이며 기존 via_device_id 등록에서 실패했다.
- [ ] 두 프로젝트를 업데이트한 실제 기기에서 재생 중 doctor와 센서의 현재 지연을 비교한다.

## 스피커 설정의 엔티티 전환과 프록시 업데이트 표시

- [x] 코덱과 유선 형식을 select로 옮기고 스피커 설정에서 코덱, 유선 형식, 연결 유지를 뺐다. 저장값(`output_preference`, `keep_connected`)의 형식은 그대로다. 존재하지 않는 `mdi:bluetooth-check`를 교체하고 나머지 아이콘 이름을 MDI 목록과 대조했다.
- [x] 프록시 업데이트 확인 버튼을 추가했다. 업데이트 직후 첫 확인 전까지의 unknown과 95%에서 멈춘 진행률 표시를 고쳤다. 모의 프록시로만 확인했다. c4c1fd3 기반 작업본을 구현에 참여하지 않은 별도 에이전트가 독립 리뷰했다. 차단 지적은 없었고 페어링 중 코덱 선택이 응답 없이 기다리던 문제와 목록 유지 범위 설명을 고쳤다.
- [ ] 실제 HA 화면에서 select, 버튼, 아이콘과 다음 서비스 업데이트의 진행 표시를 확인한다.
- [ ] 연결 유지를 끈 스피커가 전원을 켤 때 스스로 연결한다. 2026-12-31 실기기 기록에서 재생 요청 없이 대기 중 연결된 것을 확인했다. 소리가 없으면 끊도록 bluadio를 수정했으며 실기기 확인이 남았다.

## BLE 프록시 선택 기능 구현과 병행 검증

- [x] 현행 코드 확인. Classic 검색은 단일 관찰자와 `bredr` 필터를 사용하며 기존 HA 통합에는 원격 BLE 스캐너 등록이 없다.
- [x] Linux Docker에서 `python -m pytest -q tests/test_bluez.py tests/test_audio.py` 69건 통과. macOS 최초 실행은 Linux boot_id 부재로 19건 실패했다. 현행 오디오 회귀 검사만 해당한다.
- [x] HA 2026.8.0 / habluetooth 6.26.5 및 HA 2026.10.4 / 7.1.2에서 임시 pytest 각 1건 통과. 테스트용 HA Bluetooth 관리자에 비연결 원격 스캐너를 등록하고 `test_play_and_lost_response`의 모의 `play_url` 응답을 보류한 동안 제조사 값 0~999의 광고를 순차 주입했다. 마지막 값 999, 연결 가능 목록 제외, 기존 재생 제어 단언 및 해제를 확인했다. Bluetooth 저장소와 매처는 모의 객체다. 실제 음향·무선·GATT·네트워크는 포함하지 않는다.
- [x] Raspberry Pi 3 Model B Rev 1.2, Linux 6.18.34+rpt-rpi-v8, BlueZ 5.82에서 내장 UART 컨트롤러 하나의 BR/EDR·LE 활성화와 동시 지원 비트를 확인했다.
- [x] 동일 어댑터 단기 실측. BLE 검색 후 이중 모드 스피커 표시 이름이 바뀌어 사용자가 동일 기기임을 확인했다. 승인한 A2DP 프로필에 연결하고 해당 PipeWire 노드 일련번호에만 pw-play로 저음량 440Hz 시험음을 보냈다. 2초 후 BlueZ D-Bus에서 Transport=le, DuplicateData=true로 검색했다. 10.79초간 출력 노드 running 10/10회, 장치 경로 24개에서 RSSI 변경 62건을 관측했다. 광고 원문·누락률, 청감, 장시간 안정성, 실제 Bluadio 경유 재생은 미검증이다.
- [x] 동일 컨트롤러에서 세 기능의 단기 병행 확인. HA 관측값의 connectable=false만으로 기기 연결 가능 여부를 판단하지 않고 실제 주소·제조사 코드와 btmon의 ADV_IND를 확인했다. 위 시험과 같은 재생·검색 중 별도 승인 BLE 기기에 연결했다. 검색 시작 후 12.22초 구간에서 연결 시점과 반복 관측 5회 모두 출력 running, 표준 GATT 특성 읽기 5/5회 성공(각 2바이트), 반복 구간에 RSSI 변경 39건을 관측했다. 종료 후 검색 꺼짐, 연결 0개, 기존 페어링 2개 유지 확인. 쓰기·알림·페어링은 시험하지 않았다.
- [x] 기능 협상(`ble_proxy` v1)·옵션 흐름(`BluadioOptionsFlow`, 기본 꺼짐, 어댑터 역할, 지원 스캔 모드 한정, 연결 별도 옵트인 및 주소 승인, 실험적 경고)과 원격 스캐너(`ble_compat.py`, `ble_scanner.py`) → 원격 Bleak/GATT(`ble_client.py`, 출처 고정·무재시도·무중복 쓰기) → 다중 프록시 조정·진단·복구(`ble_manager.py`, `sensor.py`, `services.py`, `strings.json`, `translations/en.json`, `translations/ko.json`)를 구현했다. `tests/components/bluadio/fixtures/v1.json` 계약을 `bluadio`와 바이트 단위로 일치시켰다.
- [x] HA 2026.10.4 / `habluetooth 7.1.2`와 최소 버전 HA 2026.8.0 / `habluetooth 6.26.5` 양쪽에서 `ruff format --check .`, `ruff check .`, `pytest -q tests/components/bluadio/` 검증을 실행해 통과했다(`ha-cur`: 391 passed in 34.13s, `ha-min`: 391 passed in 34.18s; `test_api.py`, `test_ble_scanner.py`, `test_ble_gatt.py`, `test_ble_coexistence.py` 포함). BTHome·iBeacon 광고 전달, 비연결 `connectable=false`, 로컬 컨트롤러 중복 방지, 구버전 혼용, Bluetooth 미설정 호환, 미승인 연결 0건, 중복 쓰기 0건, 출처 고정, 오프라인 해제 후 재접속 우선 적용, 토큰 폐기(401) 복구 안내, 진단 프라이버시를 모의 환경에서 확인했다.
- [x] ‘Bluetooth 프록시 사용’ 기본 꺼짐, 재생 중 켜기·끄기(재로드 없이 오디오 유지), 오프라인 해제 후 재접속 시 꺼짐 우선 적용, 진단 센서·`bluadio.diagnose` 주소/광고/비밀값 비노출을 구현하고 모의 시험했다.
- [x] 설치·옵션·승인·비활성화·복구·제거 안내를 `README.md`, `README.ko.md`, `GUIDE.md`, `GUIDE.ko.md`에 반영했다.
- [ ] **조합별 안정성 시험 (미검증)**: 승인된 실기기 환경(SSH 키 없음, 본 작업 범위 외)에서 A2DP 단독 기준선, BLE 단독 기준선, 별도 광고 송신기와 GATT 대상, 허용치, 60분 이상 병행 시험, 2.4GHz Wi-Fi 부하, 실제 음향 및 누락률·최대 공백·GATT 지연 실측이 남아 있다.
- [ ] **독립 리뷰 대기**: 구현에 참여하지 않은 별도 Codex 세션에서 변경분 및 검증 근거를 독립 검토해야 한다.
- [x] **독립 리뷰 결함 수정(PR #40 / #41, R01–R08)**:
  - R04: `ble.snapshot` 수신 시 `connections`와 `generation`으로 기존 `BluadioBleakClient` 연결을 즉시 재조정하고 누락/세대 불일치 시 연결 해제, `services_changed=True` 시 캐시 무효화 및 `mtu` 갱신을 수행했다(`test_r04_snapshot_reconciles_existing_connections`).
  - R07: `ServicesChanged` 이후와 `clear_cache()` 이후에도 이전 `BleakGATTCharacteristic`/`BleakGATTDescriptor` 객체 사용을 `BleakError`로 차단해 0 I/O를 보장했다(`test_r07_stale_gatt_objects_blocked_after_services_changed`).
  - R08: `.hass-standards.json`의 `readme.descriptions`를 현재 `README.md`/`README.ko.md` 헤더 설명과 일치시켜 `check_integration.py` Standards 검사를 통과시켰고 `test_r08_readme_descriptions_match_hass_standards` 회귀 테스트를 추가했다.
  - 검증 결과: `ruff format --check .`, `ruff check .`, `check_integration.py` 통과 (`ha-cur`: 394 passed in 34.51s, `ha-min`: 394 passed in 35.06s).
- [x] **2차 독립 리뷰 결함 수정(PR #41, R12)**:
  - R12: `BleProxyManager`에 단조 증가 `_client_seq`/`_client_registered_seq`와 브리지별 `_resync_seq`를 추가했다. `_resync_connections()` 요청 시작 시점 이후 생성된 신규 연결은 같은 세대의 지연된 이전 목록 응답(누락)으로 해제하지 않고, 더 최신 재동기화나 `ble.snapshot`이 먼저 반영된 경우 이전 응답을 폐기하도록 수정했다(`test_r12_delayed_resync_does_not_drop_newer_connection`).
  - 검증 결과: `ruff format --check .`, `ruff check .`, `check_integration.py .` 통과 (`ha-cur`: 395 passed in 35.65s, `ha-min`: 395 passed in 35.63s).
- [x] **3차 독립 리뷰 결함 수정(PR #41, R15)**:
  - R15: 서비스 재시작으로 `generation`이 `2 -> 1`로 초기화돼도 잔존 연결이 정리되도록 `BluadioBleakClient._epoch` 및 `BleProxyManager._bridge_epochs`를 추적해 `sync_bridge()` 초반(`_bt_ready()` 검사 이전)에서 `epoch` 변경 시 이전 연결을 즉시 해제한다. 또한 `_reconcile_connections()`의 `client._generation > generation` 건너뛰기를 제거하고, 새 WebSocket 연결의 최초 `ble.snapshot`을 `authoritative=True`로 재조정하되 R12의 `_client_registered_seq` 지연 응답 보호는 유지했다(`test_r15_service_restart_generation_reset_clears_stale_connections`).
  - 검증 결과: `ruff format --check .`, `ruff check .`, `check_integration.py .` 통과 (`ha-cur`: 396 passed in 34.59s, `ha-min`: 396 passed in 34.71s).
- [x] **4차 독립 리뷰 결함 수정(PR #41, R17)**:
  - R17: `BluadioBleakClient.connect()`에서 `POST /v1/ble/connections` 응답의 `"epoch"` 필드를 우선 저장하고, 없을 때만 기존 `bridge_epoch()`로 폴백해 구버전 호환성을 유지했다. `sync_bridge()`는 실제 `prev_epoch != epoch` 전환 시에만 이전 `epoch` 연결을 정리하도록 조정해 재시작 직후 상태 갱신 전 생성된 신규 연결을 보존하고 기존 R12·R15 보호를 유지했다(`test_r17_new_connection_before_state_refresh_survives_epoch_update`). `tests/components/bluadio/fixtures/v1.json`을 `bluadio`와 바이트 단위로 동기화했다.
  - 검증 결과: `cmp -s` fixture 일치, `ruff format --check .`, `ruff check .`, `check_integration.py .` 통과 (`ha-cur`: 397 passed in 34.81s, `ha-min`: 397 passed in 34.36s).
- [x] **일괄 리뷰 후속 수정(PR #40/#41 병합 이후 별도 PR, 항목 2·3·4·5)**:
  - 항목 2(GATT 연결 시간 정렬·취소·고아 정리): `BluadioBleakClient.connect()`가 `pair=True`일 때 `timeout_s>=30`, HTTP `timeout=timeout_s+5`로 맞추고 `services_resolved!=True` 또는 빈 서비스 목록(`services: []`) 시 즉시 연결 해제 후 실패한다. 응답 유실(`BridgeError.status is None`)·취소 시 `DELETE ble/requests/{request_id}`(구버전 404 시 `_resync_connections`)를 호출하고, `_reconcile_connections()`는 HA가 소유하지 않은 고아 원격 핸들을 중복 없이 정리한다.
  - 항목 3(승인된 주소/유형만 연결 가능 후보 포함): `can_connect()`가 비어 있지 않은 승인 목록을 요구하며, 연결 가능 어댑터에 승인 목록이 있으면 승인 주소·유형 전용 연결 가능 스캐너(`bluadio:{bid}:{aid}`)와 미승인 수신 전용 스캐너(`bluadio:{bid}:{aid}:rx`)를 분리 등록한다. 승인 목록이 비어 있거나 축소되면 즉시 연결 가능 후보 및 `_connectable_history`에서 제거한다. 실제 `habluetooth` `BluetoothManager`와 `HaBleakClientWrapper._async_get_best_available_backend_and_device()`에서 신호가 약한 승인 경로만 선택됨을 양 버전에서 검증했다.
  - 항목 4(검색 실패 표시와 복구): `sync_bridge()`가 `outcome_unknown` 등 어댑터 오류를 일반 갱신 때 지우지 않고, `ble_enabled=True`와 실제 `scan_mode in ("active", "passive")`·오류 없음을 구분해 정상 어댑터는 유지한 채 실패 어댑터만 스캐너를 해제하고 `adapter_errors`/`last_error`/`recovery_hint`에 표시한다. 복구 확인 후에만 `scanning`/`last_error=None`으로 전환된다.
  - 항목 5(순번 보호): 동일 세대에서 광고 순번이 역행할 때 `max(prev[1], seq)`로 커서를 보호해 불필요한 상태 재조회를 막았다.
  - 검증 결과: `cmp -s` fixture 일치, 수정된 BLE 파일 `ruff check`/`ruff format --check` 통과, `check_integration.py` 통과, `ha-cur`(HA 2026.10.4 / `habluetooth 7.1.2`): **402 passed in 35.57s**, `ha-min`(HA 2026.8.0 / `habluetooth 6.26.5`): **402 passed in 35.53s**. `check_ha.py`는 작업 공간에 없어 미실행.
  - 미검증 범위: 실제 BlueZ 재시작, 장시간(60분+) 공존, 실기기 쓰기·알림·페어링은 모의 검증과 구분하며 미검증으로 유지한다.
- [x] **독립 종합 리뷰 P1 차단 결함 수정(PR #42, P1-05~P1-06 + P2/P3)**:
  - P1-05: `_push_disable()`가 HTTP 401 및 미지원 구버전에서 `pending_disable`을 삭제하지 않고 `2xx` 확인 후에만 해제하며, `push_config()` 진행 중(`_pushing_config`)에는 자동 비활성화 덮어쓰기를 방지했다.
  - P1-06: `handle_event()`와 `BluadioRemoteScanner.on_advertisement()`가 서비스 광고별 `connectable is True`, HA 로컬 승인·주소 유형, `can_connect()`를 모두 만족할 때만 연결 가능 스캐너로 전달하고 나머지는 수신 전용(`:rx`)으로 유지한다.
  - P2: `can_connect()`가 `_last_ble_state`와 로컬 활성/진행 중 연결을 반영하고 `ble.connection` 이벤트에서 `_slots_free`를 즉시 갱신한다.
  - P3: `DESIGN.md`의 기존 BLE 미지원 문구와 `TASKS.md` 중첩 체크박스를 정리했다.
  - 검증 결과: `cmp -s` fixture 일치, 수정 BLE 파일 `ruff check`/`format --check`, `check_integration.py` 통과, `ha-cur`(HA 2026.10.4 / `habluetooth 7.1.2`) **404 passed**(`403 passed` + 수정된 `test_ble_coexistence.py` **6 passed**), `ha-min`(HA 2026.8.0 / `habluetooth 6.26.5`) **404 passed**(`403 passed` + `test_ble_coexistence.py` **6 passed**).
- [x] **2차 독립 리뷰 P1 차단 결함 수정(PR #42, R25)**:
  - R25: `BluadioRemoteScanner.forget_address()`와 `BleProxyManager._invalidate_connectable_address()`를 추가해 서비스 광고가 `connectable=False`로 전환되거나 HA 로컬 승인이 철회되면 기존 스캐너 캐시(`_previous_service_info`), `habluetooth` `_connectable_history`, 동일 출처의 `_all_history`를 즉시 무효화한다. 다른 정상 승인 연결 가능 스캐너가 동일 주소를 보고 있으면 `_connectable_history`를 최선 후보로 즉시 재시드해 경로 전환을 지연 없이 처리하고, 일시적 슬롯 부족은 승인 철회와 구분해 유지한다(`test_r25_connectable_true_to_false_invalidates_history_and_fails_over`).
  - 검증 결과: `cmp -s` fixture 일치, 수정 BLE 파일 `ruff check`/`format --check`, `check_integration.py` 통과, `ha-min`(HA 2026.8.0 / `habluetooth 6.26.5`) **405 passed in 34.51s**, `ha-cur`(HA 2026.10.4 / `habluetooth 7.1.2`) **405 passed in 35.33s**. 실기기·장시간 공존·실제 BlueZ 재시작은 여전히 미검증 범위다.

## BLE 프록시 어댑터 표시와 실기기 관측 (2026-12-31)

- [x] 광고는 수신하지만 HA Bluetooth 페이지에 어댑터가 없던 문제를 고쳤다. `async_register_scanner`에 출처 정보(`source_domain`, `source_config_entry_id` 등)를 넘기지 않은 것이 원인이다. HA는 통합 항목당 어댑터 항목을 하나만 유지하므로 여러 어댑터 중 하나만 표시한다. 옵션 해제와 통합 제거 시 항목을 지운다.
- [x] `DeviceInfo`의 딕셔너리식 접근을 제거했다(HA 2027.12 중단 예정).
- [x] 프록시가 꺼져 있어도 어댑터 설정을 저장하고, 승인 주소를 비울 수 있게 했다. 항목과 선택지에 한국어·영어 이름을 붙였다.
- [x] 별도 검토자의 독립 리뷰에서 나온 4건을 고쳤다. 역할만 바꿔 BLE를 껐을 때 남던 어댑터 항목, 어댑터가 여러 개일 때 첫 화면에서 꺼지지 않던 문제, 교체된 어댑터가 목록 자리를 차지하던 문제, 두 번째 화면을 다시 불러올 때의 오류다. 같은 검토자의 재리뷰에서 병합 가능 판정을 받았고, 추가로 나온 2건(다른 어댑터가 오프라인이거나 충돌할 때 꺼진 어댑터 항목이 남는 문제, 오프라인·빈 목록 보호 테스트 누락)도 고쳤다. 이 마지막 수정은 구현자의 자체 확인이다.
- [x] 모의 환경 HA 2026.8.0, 2026.10.4에서 각 421건 통과. 사용 중단 경고가 나오는 더 최신 HA와 실기기에서는 미확인.
- [ ] **실기기 병행 실패 관측.** 서비스 0.11.0, Pi 내장 어댑터, `dual`. BLE 검색 중 재생을 시작하고 약 40초 뒤 상태 조회가 실패했다. 16초 뒤 복구됐지만 재생은 끝나 있었고, 사용자는 진행률 미표시와 끊김을 보고했다. BLE를 끈 뒤 사용자는 정상이라고 보고했으나, 확인한 HA 기록의 재생은 약 19초 만에 탐색 조작과 함께 끝나 40초를 넘기지 않았다. 같은 날 09:10에는 BLE 없이 약 131초 재생했다. 서비스 로그에서 17:19:50 `Ended playback: Home Assistant stopped renewing it`를 확인했다. PID가 같아 서비스 재시작은 아니며, 임대 갱신이 약 15초 끊겨 재생이 종료됐다. Pi는 Wi-Fi로 연결돼 있다. 해당 구간 시스템 로그에 Wi-Fi 연결 해제, 메모리 부족, 전원 부족(`throttled=0x0`) 기록이 없다. 재생 전 스캔 중에는 `hci0: Frame reassembly failed (-84)`가 2회 있었다.
- [ ] **비교 측정(17:29:23부터 5분, 유선 PC에서 Pi로).** 스캔 중 17:29:40에 재생을 시작하자 17:29:45~17:30:36의 새 TCP 접속이 18회 모두 실패했다. Bluadio 포트와 SSH 포트가 함께 실패해 서비스만의 문제가 아니다. 같은 구간의 핑은 거의 도착했고(중앙값 약 45~60ms), 공유기 핑 손실은 없었다. 17:30:31에 프록시를 끄자 회복돼 이후 TCP 실패가 없었다. 프록시 없는 재생은 이 측정에서 약 15초뿐이라 비교 근거가 제한적이다. 단순 전파 손실로는 설명되지 않으며 근본 원인은 미확정이다.
- [ ] **유선랜 전환 관측(통합 0.10.0, 서비스 0.11.0).** Wi-Fi에서 유선랜으로 옮기자 재등록 없이 저장된 주소가 새 IP로 바뀌었다. 유선랜, Pi 내장 어댑터에서 스캔을 켠 채 19:16:10부터 재생해 19:19:23 확인 시점까지 3분 13초 동안 이어졌다. HA에 상태 변화, 오류, 광고 유실 기록이 없고 사용자는 소리와 진행률이 정상이라고 보고했다. 이전에 끊긴 약 40초는 넘겼다. Wi-Fi가 관여했음을 시사하지만 스피커와 스캔 조건을 맞춘 비교는 아니어서 원인은 미확정이다. 60분 시험과 GATT 연결은 미확인이다.
- [ ] 후속: 끊김 원인 확인과 수정, 진행률 미표시 확인(끊김에 따른 음원 수신 지연으로 추정), 실기기에서 어댑터 등록 확인. 그때까지 README에 프록시 사용 금지를 안내한다.

## HACS 검토 후속

- HA 공개 API로 스캐너 등록과 로컬 컨트롤러 충돌을 확인한다. 현재 연결 가능 기록이 해당 출처인 주소만 초기화하고 다음 스캐너 선택은 HA에 맡긴다.
- 독립 리뷰에서 승인 목록을 일부 줄인 뒤 HA가 철회된 주소를 복원하는 문제를 발견했다. 등록 해제 전에 자체 스캐너에서 철회된 주소를 제거했다. HA가 이 스캐너와 다른 스캐너를 각각 선택한 경우를 검증했고, 수정만 제거하면 두 버전에서 회귀 테스트가 실패했다.
- Python 3.14의 모의 환경에서 HA 2026.8.0과 2026.10.4 전체 테스트가 각각 변경 전 440건, 변경 후 444건 통과했다. 변경 파일 Ruff 검사와 포맷, 표준 v1.4.0의 check_integration.py 검사도 통과했다. 실기기 검증은 하지 않았다.

### BLE 프록시 설정 및 어댑터 표시 변경

- [x] 주소 입력 없이 전체 연결을 허용하는 옵션, 1~8개 슬롯(기본 1), 자동·활성·수동 스캔 및 짧은 HA 어댑터 식별자를 양쪽 프로젝트에 반영했다. 기존 설정을 읽을 때 주소 제한을 자동으로 풀지 않는다.
- [x] 독립 검토에서 발견한 동일 대상 중복 연결, 자동 모드 전환 시 스캐너 재등록, 오프라인 기존 항목 보존, 최초 수동 검색 지원 확인과 구버전 안내를 수정했다. 수정 후 자체 검토와 회귀 시험을 수행했다.
- [x] HA 2026.8.0 및 2026.10.4에서 각각 `python -m pytest -q tests/components/bluadio` 447건 통과. Linux 컨테이너에서 서비스 wheel을 설치하고 일반 사용자로 `python -m pytest -p no:cacheprovider -q` 472건 통과. 양쪽 변경 Python 파일 Ruff 검사와 포맷 검사, 서비스 `mypy --platform linux src` 통과.
- [ ] 실기기에서 BlueZ 수동 광고 수신, 자동 전환, 복수 GATT 연결과 A2DP 동시 재생 안정성 및 실제 HA 화면 표시를 확인한다.

## Bluetooth 장치 확장 (D1–D9, 계획)

[설계](DESIGN.md)의 D1–D9와 [상대 작업표](../bluadio/TASKS.md)의 같은 번호를 함께 진행한다. D1에서 계약을 먼저 맞추고 각 단계의 양쪽 구현 후 공동 검증한다. D4의 쓰기와 D9의 동일 헤드셋 전환은 검증 전까지 비활성화한다.

- [ ] **H-D1 등록과 계약** — 장치 추가·승인·제거 화면, 안정적인 기기 매핑과 스트림 복구를 구현한다. 공동 시험(S-D1) — 현재 서비스와 통합의 연동, 중복 등록, 재시작, 미확인 요청, 공유 연결 보호와 양쪽 v1 fixture 일치.
- [ ] **H-D2 배터리** — 지원 장치에만 표준 배터리 센서를 연결한다. 공동 시험(S-D2) — 0%, 100%, 미지원, 연결 해제·복구, 추가 연결 없음.
- [ ] **H-D3 AVRCP** — 세 모드와 기존 재생 큐를 연결한다. 공동 시험(S-D3) — 두 스피커, 발신 불명, HID 중복, 이벤트 전용과 단일 실행, 버튼 기능 해제 후 스피커 절전 복귀.
- [ ] **H-D4 볼륨** — 지원 경로에만 동기화 설정을 제공한다. 공동 시험(S-D4) — 미지원 장치, 반향, 음소거, 경로 전환 시 음량 급변 방지.
- [ ] **H-D5 HID** — 장치별 입력 스위치와 이벤트 엔티티를 추가한다. 공동 시험(S-D5) — Classic·BLE 키보드, 마우스 휠, 게임패드, 노드 교체, 미승인 입력 차단.
- [ ] **H-D6 버튼 학습** — 버튼 이름·동작 편집과 장치 트리거를 추가한다. 공동 시험(S-D6) — 짧게·길게·두 번 누르기, 끊김, 삭제 후 재전송과 입력 기록 없음.
- [ ] **H-D7 마이크** — 세션 클라이언트와 마이크 허용·수음 상태를 구현한다. 공동 시험(S-D7) — 별도 출력, 640바이트 프레임, 무단 구독, 음소거, 30초 제한, 단절 시 즉시 해제.
- [ ] **H-D8 Assist** — Assist 위성, 시작 버튼, HID 누르는 동안 말하기와 지정 응답 출력을 연결한다. 공동 시험(S-D8) — 실제 음성 명령과 응답, 인식 오류, 버튼 해제, 언로드 및 원음 미보존.
  - 모의 검증: Assist 프레임 전달, 출력 고정, 버튼 해제, 입력 실패 중단, VAD 정리, 응답 완료 확인 및 신규 임대 취소 정리를 시험했다. 학습 예약 경쟁 수정 전 전체 회귀는 HA 2026.8.0과 2026.10.4에서 각각 526건 통과, 4건 건너뜀(최소 환경 소켓 차단 경고 21건). 해당 수정 후 양 환경에서 Assist·HID 학습 회귀 각각 22건과 Ruff 검사·포맷 통과. 독립 검토에서 차단 결함 수정 확인. 실제 음성·실기기 공동 시험과 원음 미보존 실측은 미실행이므로 완료로 표시하지 않는다.
- [ ] **H-D9 공존과 복구** — 사용자 중단·소유권 변경을 확인하고 조건부 재개를 구현한다. 공동 시험(S-D9) — A2DP·HID·BLE 병행, HFP 전환 실패, 프록시 재시작, 다른 출력 유출 및 임의 재개 없음.
- [ ] 단계별로 자동 시험과 실기기 결과를 구분해 양쪽 SHA, 버전, 장치·어댑터 조합, 재현 절차와 미검증 범위를 기록한다. 기존 재생·BLE 회귀와 인증·권한·소유권·출력 격리 변경의 독립 리뷰를 마친다.
- [ ] 출시 전 한·영 설치 및 사용 문서에 지원 조건, 기본값, 첫 설정, 오류 복구, 업데이트·비활성화·제거와 기존 페어링 보존 절차를 반영한다. 진단 자료에서 개인 식별값·PIN·입력 내용·음성을 제외한다.

### D1–D9 추가 회귀 시험

- [ ] D1–D2 — 재생 중 다른 장치의 재연결 예약, 사용자의 연결 해제, 반복 단절과 BlueZ 조회 실패를 각각 재현한다. 이전 연결의 배터리 보고가 늦게 도착해도 새 연결의 0%를 보존한다.
- [ ] D3 — 두 장치의 상태 변경과 버튼 명령 순서를 뒤바꾼다. 재생 중인 장치가 하나여도 발신 근거가 없으면 이벤트와 제어가 모두 0건이어야 한다. 마지막 등록 해제 전후의 절전 동작을 비교한다.
- [ ] D4 — HA 볼륨 변경 직후 물리 버튼 조작, 음소거만 변경, 반향 지연과 순서 역전을 재현한다. 최종 표시가 장치와 일치하고 추가 쓰기가 없어야 한다.
- [ ] D7–D9 — 프로필 전환 직전·직후 취소, 유휴 정리와의 경합, 캡처 중 단절, A2DP 복구 실패, 복구 요청 중복을 시험한다. 캡처 잔류·다른 장치 출력·사용자 정지 후 재생이 없어야 한다.

### H-D0 계약 기준 고정 (공동 검증 대기)

- 서비스 `b4088d1` (`origin/feat/bluetooth-profile-recovery-d9`)의 `tests/fixtures/v1.json`을 통합의 같은 fixture에 바이트 단위로 복사했다. 기존 최상위 항목의 JSON 값은 동일하며 `devices` 항목만 추가됐다. 이 서비스 브랜치는 S-D1–D9 구현과 예시를 포함하지만 해당 작업의 공동 시험은 미완료다. 기준 브랜치 `origin/development`에는 해당 구현이 없으므로 배포된 기능으로 간주하지 않는다.
- 등록 예시는 스캔 후보·요청 ID와 작업 ID, 배터리만 승인된 기본값 및 자동 재연결 꺼짐을 보여준다. 목록·상세 식별자, 연결 해제 시 관측 무효화, 공유 페어링 보존을 예시 불변 조건으로 검사한다. fixture 검사만으로 서비스 동작이나 HA 지원을 증명하지 않는다.
- [ ] 양쪽의 현재 구현, 실제 서비스 연결 및 실기기 공동 검증을 각 H-D 단계에서 수행한다. 기능 협상 전에는 새 API를 호출하지 않는다. H-D0은 Sol 독립 리뷰에서 지적한 ID 대조를 보완하고 재승인받았다.
- 로컬 검증: WSL의 `~/.cache/hass-bluadio-375/bin/python -m pytest -q tests/components/bluadio/test_device_contract_fixture.py`와 `~/.cache/hass-bluadio-340/bin/python -m pytest -q tests/components/bluadio/test_device_contract_fixture.py` 각각 2건 통과. `~/.local/bin/uvx --offline ruff check`와 `ruff format --check`를 해당 테스트 파일에 실행해 통과했다. fixture 정합성 검사이며 실제 서비스 동작과 실기기 시험은 아직 수행하지 않았다.

### H-D1 진행 기록 (공동 실기기 검증 대기)

- 서비스 `b4088d1c17e9a3c593cf4b6692ffe2ac3a6cd91e` 계약에 맞춰 장치 검색·승인·PIN 표시·등록과 취소, 장치 연결 상태 및 연결·해제, 배터리 관측·재연결 설정, 명시적 등록 제거를 추가했다. 기존 스피커와 확인된 장치만 같은 HA 기기에 연결하고 이름을 보존한다. 오프라인 해제·제거는 저장 후 복구하며 불명확한 전송은 재전송하지 않고 요청을 조회한다. 공유 등록 제거는 사용자의 확인을 받은 뒤 `confirm_shared=true`, `unpair=false`로 요청한다. 프록시 또는 스피커 제거가 Bluetooth 등록을 방치하지 않도록 보호한다.
- 등록 성공 후 장치 이벤트 스트림을 새로 열어 최신 상태를 받고, 중복·순번 누락·연결 변경은 상태 복구로 처리한다. 미확인 정리는 15초 간격으로 조회한다. BLE 옵션 중복 8건은 HA-11 기준에 맞춰 문맥이 다른 영어 문구로 구분하고 원본과 영어 번역을 일치시켰다. 한국어 번역은 기존 문자열을 유지했다.
- 최종 변경 후 WSL의 HA 2026.8.0 환경에서 관련 HA fixture·계약·번역·아이콘 시험 **17건 통과**, 서비스 `b4088d1`의 HTTPS·SQLite와 모의 Bluetooth 백엔드를 이용한 HA 전송·등록 관리자 교차 시험 **1건 통과**(HA 2026.10.4). 이 교차 시험은 승인 전 연결·페어링 없음, 등록 응답 유실 후 조회, 연결·해제, 공유 제거 거절 및 확인 후 제거를 확인했다. 실제 Bluetooth·BlueZ·스피커는 사용하지 않았다. Ruff 검사 및 포맷 검사는 변경된 통합과 신규 시험 파일에서 통과했다. 변경 전 한·영 참조 검사는 Windows UTF-8 지정 환경에서 통과했으며, 이후 HA-11 기준에 맞춰 원본 참조를 문맥별 문구로 교체했다.
- 이전 중간 작업본의 HA 2026.8.0/2026.10.4 전체 시험은 각각 460건 통과했으나 이후 코드가 변경되어 최종 회귀 통과 근거가 아니다. 현재 작업본의 양쪽 전체 회귀는 CI에서 확인해야 한다. 실기기, 기존 서비스와 새 HA 및 새 서비스와 구 HA의 양방향 조합, 실제 HA 화면과 장시간 이벤트 복구는 미검증이며 H-D1 완료로 표시하지 않는다. 독립 리뷰는 별도 검토 결과를 확인한다.
- HA-11 후속 검증: `strings.json`과 `translations/en.json` 전체 JSON 값이 일치하며 원본에 참조를 사용하지 않는다. 관련 테스트는 HA 2026.8.0과 2026.10.4에서 각각 3건 통과했다(최소 버전의 소켓 차단 경고 2건). Ruff 검사·포맷과 `git diff --check` 통과.

### H-D2 배터리 진행 기록 (실기기·공동 회귀 대기)

- 프록시의 `battery` 기능과 장치의 확인된 배터리 기능 및 사용자 승인에 한해 표준 배터리 센서(측정값, %)를 생성한다. 0과 100을 포함한 마지막 측정값은 단절 중에도 표시하고 승인 철회 시 지운다. 기존 스피커 기기와 사용자 이름을 유지하며 등록 제거 시 센서도 정리한다. 중복 센서는 HA에서 비활성화할 수 있다.
- `battery.changed`를 연결 세대에 묶고 이전 세대 보고는 버린다. 세대를 알 수 없는 해제 보고나 잘못된 보고는 기존 값을 덮어쓰지 않고 새 스냅샷을 받는다. 배터리 측정만을 위한 연결·GATT 요청은 추가하지 않는다.
- HA 2026.8.0 및 2026.10.4 fixture에서 배터리·장치 스트림 시험 각각 15건 통과. 실제 서비스 `b4088d1c17e9a3c593cf4b6692ffe2ac3a6cd91e`의 HTTPS·SQLite와 모의 Bluetooth 백엔드를 사용하는 공동 시험에서 100%→0% 이벤트와 추가 연결 0건 확인(HA 2026.8.0 및 2026.10.4 각각 1건 통과). 변경 파일 Ruff 검사·포맷 통과. 실제 BlueZ·Bluetooth 장치, 장시간 단절·복구 및 HA 화면은 미검증이다. 전체 회귀는 CI와 공동 검증에서 확인하며 H-D2 완료로 표시하지 않는다.

### H-D3 AVRCP 진행 기록 (독립 리뷰·실기기 검증 대기)

- 미디어 버튼을 기본 꺼짐, 이벤트만, 재생 제어와 이벤트의 세 모드로 제공한다. 프록시 기능·장치 승인·연결 세대·발신 검증과 입력 경로를 모두 확인해 이벤트를 전달한다. 순번 중복과 누락은 버리거나 스냅샷을 다시 받으며 이전 버튼을 재전송하지 않는다. 발신 불명 사유는 연결 진단에 표시한다.
- 제어 모드는 확인된 스피커·프록시·현재 임대의 ID·세대·남은 시간과 기존 대기열을 잠금 안에서 다시 확인한다. 늦게 도착했거나 소유자·곡·사용자 의도가 바뀐 버튼은 실행하지 않는다. 오프라인 해제 시 로컬 처리를 먼저 끄고 프록시 복귀 후 승인 기능을 해제한다. 자동화에서 같은 동작을 처리하면 이벤트만 쓰도록 한·영 안내를 추가했다.
- HA 2026.8.0/2026.10.4 fixture에서 AVRCP·장치 흐름·배터리·플레이어 관련 시험 각각 27건 통과. 서비스 `b4088d1c17e9a3c593cf4b6692ffe2ac3a6cd91e`의 HTTPS·SQLite와 모의 Bluetooth를 연결한 교차 시험 각각 1건 통과: 발신 불명 명령 0건, 확인된 명령 1건, 버튼 기능 해제 후 AVRCP 등록 해제를 확인했다. 실제 두 스피커·HID·절전, HA 화면과 장시간 공존은 미검증이며 전체 회귀와 독립 리뷰가 필요하다. H-D3은 완료로 표시하지 않는다.
- 독립 리뷰 후 수정: 주소 해석과 명령 저장 대기 중 승인이 철회되면 임대를 새로 얻거나 명령을 보내지 않고 예약한 명령 순번도 되돌린다. 검증된 취득·갱신 응답의 보수적인 런타임 임대 기한을 사용해 정상 갱신 중 오래된 상태 조회가 제어를 잘못 막지 않도록 했다. 이벤트 플랫폼 계약을 `test_event.py`에서 별도로 검증한다. 수정 후 관련 시험은 HA 2026.8.0/2026.10.4 각각 31건, 모의 Bluetooth 교차 시험 각각 1건 통과. 재검토와 전체 CI 및 실기기 확인은 남아 있다.

### H-D4 물리 음량 관측 진행 기록 (쓰기·실기기 검증 대기)

- AVRCP 기능과 사용자 승인이 확인된 연결에서만 물리 장치 음량(%)과 음소거 진단을 별도로 표시한다. 연결 세대가 다른 늦은 보고는 버리고, 세대를 알 수 없는 보고는 새 스냅샷으로 복구한다. 음소거만 바뀐 보고도 반영하며 기존의 같은 연결에서 확인된 음량을 보존한다. HA 플레이어 음량이나 다른 프록시의 값을 바꾸지 않고 보고값을 쓰기 명령으로 되돌려 보내지 않는다.
- 실기기에서 검증된 쓰기 경로가 없으므로 서비스가 쓰기 가능을 광고해도 동기화 스위치나 물리 음량 쓰기를 활성화하지 않는다. 사용 조건과 HA 플레이어 음량과의 차이를 한·영 안내에 기록했다.
- HA 2026.8.0과 2026.10.4에서 센서·AVRCP 관련 fixture 시험 각각 23건, 서비스 `b4088d1c17e9a3c593cf4b6692ffe2ac3a6cd91e`의 HTTPS·SQLite와 모의 Bluetooth 교차 시험 각각 1건 통과. 음소거만 바뀌는 보고, 0·100%, 이전 연결 보고, 반향 보고, 프록시 분리와 HA 플레이어 음량 유지 및 추가 무선 쓰기 0건을 확인했다. 실제 장치의 음량·절전·동기화, 경로 전환과 장시간 공존은 미검증이다. 전체 회귀와 독립 리뷰가 필요하며 H-D4 완료로 표시하지 않는다.

### H-D5 승인된 HID 입력 진행 기록 (독립 리뷰·실기기 검증 대기)

- 지원 장치에서 사용자가 최대 64개 입력을 명시적으로 승인하고 별도 기본 꺼짐 HID 스위치를 켠 경우에만 해당 장치·프록시·연결 세대의 입력을 전달한다. 포인터 좌표는 허용하지 않고 게임패드 축은 확인된 게임패드에서만 받는다. AVRCP가 미디어 키를 담당하면 HID 중복을 차단한다. 오프라인 해제는 로컬 전달을 즉시 중단하고 기존 정리 요청을 보존하며 프록시 복귀 후 처리한다.
- 이벤트 엔티티에는 동작만 표시하고 입력 코드·값은 저장하거나 복원하지 않는다. 상세 `bluadio_hid_input` 버스 이벤트는 Recorder가 없거나 해당 이벤트 유형을 제외할 때만 전달한다. 다른 이벤트 수신기·자동화가 저장할 수 있다는 점과 Recorder 설정을 한·영 안내에 명시했다. 프록시 진단에는 입력 코드·값을 넣지 않는다. 현재 서비스 `b4088d1`에는 `key_kp1` 등 숫자 키패드 코드가 없어 해당 입력은 미지원이다.
- HA 2026.8.0/2026.10.4 fixture에서 HID·이벤트·스위치·AVRCP 및 관련 흐름 각각 37건 통과. 서비스 `b4088d1c17e9a3c593cf4b6692ffe2ac3a6cd91e`의 HTTPS·SQLite와 모의 Bluetooth/HID 백엔드 교차 시험은 각 HA 버전에서 Classic·BLE UUID 조합 2건 통과. 미승인 키·AVRCP 중복 차단, 승인 키·휠·게임패드 축, 모의 노드 단절·복구 및 HID 해제 시 추가 연결 없음 확인. 실제 Classic/BLE 장치·키패드·evdev 권한과 장시간 동작, 실제 HA 화면은 미검증이며 전체 CI와 독립 리뷰가 필요하다. H-D5는 완료로 표시하지 않는다.
- 독립 리뷰 후속: 프록시에 접수되지 않은 것으로 확인된 정리 거절은 사용자가 HID 해제를 다시 요청하면 기존 배터리·재연결·AVRCP 해제 의도를 보존해 새 요청으로 처리한다. 결과가 불명확한 제출은 반복하지 않는다. HID 승인 장치 선택에 짧은 ID를 추가하고 승인 화면에서 선택한 대상을 다시 표시한다. 변경 후 HA 2026.8.0/2026.10.4 관련 시험 각각 12건과 모의 Classic·BLE 교차 시험 각각 2건 통과. 재검토 및 실기기 확인은 남아 있다.

### H-D6 버튼 학습 진행 기록 (독립 리뷰·실기기 검증 대기)

- 요청자 전용 인증 스트림에서 하나의 키·버튼을 감지하고 연결 세대와 순번을 확인한다. 취소·연결 변경 시 감지를 폐기하며, 확인 전 일반 입력 이벤트나 저장소에 넣지 않는다. 확인한 이름과 동작만 안정적인 ID로 저장하고 이름 변경 시 ID를 유지한다. 삭제 시 로컬 권한을 먼저 회수하며 프록시 설정을 갱신한다. 장치 트리거는 승인된 동작만 직접 전달하고 원시 입력을 자동화 이벤트 버스에 게시하지 않는다.
- HA 2026.8.0/2026.10.4에서 학습·장치 트리거·HID·번역 시험 각각 21건 통과. 이 중 서비스 `b4088d1c17e9a3c593cf4b6692ffe2ac3a6cd91e`와 모의 Classic/BLE HID 교차 시험이 각 2건이다. Ruff 검사와 포맷 검사 통과. 실제 장치, HA 화면, 장시간 연결 및 전체 회귀는 미검증이며 독립 리뷰가 필요하다. H-D6은 완료로 표시하지 않는다.
- 독립 리뷰 후속으로 트리거 구독을 HA 수명 동안 보존하고 로드 전에 연결할 수 있게 했다. 학습 승인 시 네트워크와 저장 대기 전후에 장치 세대와 HID 동의를 재확인하고 AVRCP 소유 미디어 키를 거절한다. 학습 설정 전송 후 확인이 불가능해지거나 삭제 후 프록시 정리가 미확인인 경우 로컬 차단과 정리 대기를 보존하고 사용자가 상태 확인을 재개할 수 있다. 재검토는 대기 중이다.

### H-D7 마이크 세션 진행 기록 (독립 리뷰·실기기 검증 대기)

- 장치별 기본 꺼짐 마이크 권한 스위치와 실제 수음 센서를 추가했다. 권한만으로 수음하지 않으며 `audio_input.started` 확인 전 또는 연결 단절 시 수음 여부를 추측하지 않는다. 해제·장치 제거·연결 상실·언로드 시 로컬 전달을 중단하고 프록시 정리를 시도한다. 오프라인 정리는 기존 장치 기능 해제 대기열에 남는다.
- 단일 소유 세션은 별도 출력 식별자와 장치·연결 세대, 명시적 권한을 확인하고 30초 및 640바이트 PCM 프레임으로 제한한다. 일회용 토큰과 음성은 저장하지 않고 응답 미확인 시 요청을 재전송하지 않는다. 재시작 후 요청 조회로 확인한 세션만 종료한다. Assist UI·음성 인식은 H-D8 범위다.
- HA 2026.8.0/2026.10.4에서 관련 플랫폼·장치·HID 회귀와 마이크 시험 각각 45건 통과. 서비스 `b4088d1c17e9a3c593cf4b6692ffe2ac3a6cd91e`와 모의 HFP 소스 교차 시험 각 1건에서 프레임 전달·세션 종료·무단 스트림 차단을 확인했다. Ruff 검사와 포맷 검사 통과. 실기기, 실제 음성·Assist, 장시간 운용과 전체 CI는 미검증이며 독립 리뷰가 필요하다. H-D7은 완료로 표시하지 않는다.
- 독립 리뷰 후속으로 프라이머리 프록시의 연결·권한 변경을 즉시 캡처 중단에 연결했다. 프록시가 구버전이거나 권한이 없으면 정리 요청을 보류하고 대기를 유지하며 복구 후 확인한다. 비정상 종료나 텍스트·오류 프레임은 내용을 노출하지 않는 오류로 처리하고 엔티티 아이콘을 추가했다. 재검토가 필요하다.

### H-D9 유휴 헤드셋 전환과 H-D4 쓰기 진행 기록 (독립 리뷰·실기기 검증 대기)

- Assist 설정에서 같은 헤드셋을 지정할 때 전환 동의를 받고 프록시 장치 설정을 갱신한다. 현재는 해당 출력 임대가 없는 상태에서만 캡처하며, 종료 후 같은 연결 세대와 A2DP 출력 복구를 확인하고 원래 지정한 출력으로만 응답한다. 대기 중 사용자 재생 의도가 바뀌면 응답하지 않는다. 복구 실패 시 지원 장치에 명시적 복구 버튼을 제공하며 결과 불명 요청은 원래 ID를 조회하고 다시 보내지 않는다.
- 물리 음량은 장치별 사용자 검증 동의와 프록시의 쓰기 지원, AVRCP 승인, 현재 연결·임대를 모두 확인해야 활성화한다. 현재 물리값으로 제어축을 선택해 이득을 바꾸지 않고, 이후 개별 쓰기의 결과와 물리 보고를 확인한다. 결과가 불명확하거나 연결이 바뀌면 같은 임대에서 추가 쓰기를 막고 재생 중지 후 다시 시작하도록 안내한다. 음소거는 기존 플레이어 제어를 유지한다.
- HA 2026.10.4 환경에서 전체 시험 최초 실행은 512건 통과, 21건 실패였다. 누락 의존성과 아이콘을 수정한 뒤 실패분 17건 통과, macOS에서 모의 부팅 ID를 제공하고 서비스 61994f6을 설치한 뒤 나머지 모의 HTTPS·SQLite 서비스 시험 4건 통과했다. 이후 관련 시험 55건 통과(서비스의 모의 캡처·프로필 전환 포함); 최종 음량 상태 확인 조건 변경 후 해당 단위 시험 3건 및 Ruff 검사·포맷, `git diff --check` 통과. 새 물리 쓰기 경로의 서비스 교차 시험, 최소 HA 버전, 실제 Bluetooth 장치와 장시간 공존은 미검증이다.
- 활성 곡은 아직 전환하지 않는다. 서비스 61994f6은 활성 임대를 점유로 취급하고 `player.py`의 출력 링크 소실 검사가 일시정지된 원곡도 종료하므로, 임대·원곡과 위치를 안전하게 보존하는 서비스 작업 및 양쪽 회귀 검증이 필요하다. D4와 D9는 완료로 표시하지 않는다.
- 후속 서비스 교차 시험: 서비스 61994f6의 실제 `Proxy`·`DeviceManager`·SQLite와 모의 Bluetooth 쓰기를 HA 음량 제어에 연결했다. 물리 제어축 선택 시 쓰기 0건, 0.5 명령의 장치 쓰기 1건(원시값 64), MPV 이득 유지 및 원래 축 복귀를 확인했다. HTTPS 전송과 실제 장치는 이 시험에 포함하지 않는다.

### H-D9 활성 유한 곡 연동 진행 기록 (독립 리뷰·실기기 대기)

- 호환 서비스의 `finite_headset_resume`과 승인된 동일 헤드셋에만 유한 원본 보존을 요청한다. 현재 임대·세대·곡 요청·명령 순번과 사용자 의도를 확인해 일시정지 및 전환 성공을 조회하고, 그 증명으로 한 번만 캡처한다. 원래 연결·출력 복구를 확인한 다음 `finite_finish`의 응답 완료를 조회한다. 이미 일시정지된 곡은 재개하지 않으며 중간 제어·오류·미확인 시 원래 요청을 다시 실행하지 않는다. 구서비스와 미지원·미수신 곡은 활성 전환하지 않는다.
- HA 2026.10.4 관련 시험 52건 통과(서비스 모의 교차 시험 포함), 이후 조회 중 사용자 제어 경합 시험 1건 통과. 서비스 `a0c976c`(61994f6 기반) 관련 Linux 시험 132건과 후속 경계 시험, 최종 유한 경로 시험 14건 및 가상 MPV·PipeWire 출력 시험을 통과했다. 실제 Bluetooth 장치·HFP 전환, 최소 HA, 장시간 공존과 독립 리뷰는 미검증이며 H-D9 완료로 표시하지 않는다.
- 독립 리뷰 P2 후속: 서비스 `973f649`의 준비 상태를 전환 직전 새로 읽어 지원되지 않거나 아직 완전히 수신되지 않은 곡에는 일시정지 명령을 보내지 않는다. 조회 중 사용자 정지 의도가 바뀐 경우도 차단한다. 해당 HA 경계 시험 1건과 서비스 교차 시험 1건 통과. 동일 원본을 가상 출력에서 두 번 복원한 서비스 시험은 상대 작업표에 기록했다. 실제 장치와 전체 회귀는 이번 수정에서 실행하지 않았다.

## 장치 등록 3그룹 개편 (0.13.0)

- [x] 기존 `codex/hd9-hd4` 미커밋 작업본(29개 파일)을 `main`(`ee094ae`, 0.12.1) 기준 새 브랜치 `feat/device-registration-overhaul`로 이식했다. `0.12.0`~`0.12.1`의 수리(Repairs) 오류 표시(`clear_failure`), 물리 음량 읽기 보호(`apply_volume_readback`), `issues` 번역 및 `test_candidates.py` 안정화 수정을 모두 보존했다.
- [x] 하위 항목(subentry)을 `proxy`(프록시) / `audio`(오디오 장치) / `input`(입력 장치) 3그룹으로 재편하고, `AudioFlow`/`InputFlow` 실시간 검색 목록·명시적 승인(`speaker`/`features`/`display_pin`)·역할 활성화·`manage` 재구성 메뉴·기기 페이지 삭제 일원화를 완료했다.
- [x] `0.12.x -> 0.13.0` 마이그레이션 보완: `registry.py`의 `MEMBERS`에 출력 음질·지연 센서 4종을 추가하고, `DEVICE_MEMBERS` 16종을 정의해 `link()`가 스피커와 연결된 Bluetooth 엔티티를 기기 이동 전에 함께 옮기며 `link_device()`가 단독 기기를 이동한 뒤 레거시 `group:speaker`/`group:bluetooth_device`를 제거하도록 했다. `group` 미기록 단독 마이크·Assist 장치는 `audio` 그룹에 보존한다. `sessions.py`의 `process_device_removal()`이 `DEVICE_MEMBERS` 전체를 정리하고 `button.py`가 `input` 장치에 `-device-restore-output`을 만들지 않도록 했다.
- [x] `hass-repo-standards` v1.4.0 `HA-11` 준수를 위해 `SpeakerFlow`를 순수 믹스인으로 분리하고 `AudioFlow(SpeakerFlow, ConfigSubentryFlow)` / `InputFlow(AudioFlow)`로 정리했으며, `input` 번역 키 누락을 막는 AST 검증 테스트를 추가했다.
- [x] 버전(`0.13.0`) 및 문서(`README.md`, `README.ko.md`, `GUIDE.md`, `GUIDE.ko.md`, `DESIGN.md`, `CHANGELOG.md`)를 갱신했다.
- [x] 로컬 검증(모의 환경, macOS arm64 Python 3.14.5): HA `2026.10.4` **565 passed, 6 skipped**(41.70s), HA `2026.8.0` **565 passed, 6 skipped**(41.56s), `check_integration.py` 통과, `ruff check .`·`ruff format --check .`·`git diff --check`·`node --check` 통과. `strings.json == translations/en.json` 및 `ko.json` 키 일치 확인.
- [ ] 미검증 범위: `BLUADIO_TEST_SERVICE` 기반 `*_live.py` 서비스 교차 시험(6건 건너뜀), 원격 CI, 실제 HA 화면 UI, 실물 Bluetooth·HID·헤드셋 전환.
- [x] 독립 리뷰(GOV-05): 대상 SHA `f826154` / 구현·이식 Gemini / 읽기 전용 독립 검토(구현 미참여 별도 `gov05_reviewer` 서브에이전트, `pro`) / 결과: **`APPROVE` (차단 결함 0건, 비차단 지적 7건)** — 마이그레이션 순서·그룹 삭제 안전성·명시적 승인·오프라인/미확인 삭제·`audio`/`input` 분리·`0.12.1` 수정 보존·개인정보 보호 모두 통과. 비차단 후속 항목(레거시 `group` 누락 장치의 `accepts()`/`pending_requests()`/엔티티 가드, 빈 HID 승인 시 `settings_unknown` 메시지, 동시 승인 실패 문구, 문서·`input.approve` 문구 불일치, `registry.py` 가드·`test_subentries.py` 변수명, 추가 경계 시험)은 후속 보강으로 남김. 셸 없는 검토 환경이므로 테스트·검증 명령은 재실행하지 않음.

## 2027-01-01 공동 검토 및 0.12.0 후보

기준은 HA f149afa와 서비스 15aa045, 대응 서비스 후보는 2c8837c(0.14.0)이다. 이전 체크박스는 당시 인수 조건을 보존한다. H-D1–D9는 양쪽 구현과 모의 연동이 있으며 실기기 인수는 별도다.

- [x] P1 음량 조회 중 도착한 물리 버튼·음소거 보고를 보존한다. 장치 삭제, 제어 축 변경과 스트림 교체는 미확인 처리하고 쓰기를 반복하지 않는다. Assist 준비 중 PTT 해제, 결과 불명인 전환을 조회하는 동안 소유자 변경을 회귀 시험한다.
- [x] P2 양쪽 저장소에서 HA 두 버전과 상대 main의 교차 시험을 추가했다. 기존 설치본이 섞이지 않도록 소스 경로를 확인한다. 최소 HA의 BlueZ 소켓 경고 21건은 시험에서 로컬 D-Bus 접속을 모의 처리해 해소했다.
- [x] P3 진단에 서비스 버전·지원 기능·상태 조회 시간·BLE 집계·장치별 지원과 활성 상태·복구 필요 여부를 추가했다. 주소, 원음, 키 입력, 미디어와 임의 오류 본문은 수집하지 않는다. 한·영 안내에 기능별 호환성, 복구와 비활성화 방법을 반영했다.
- [x] 중앙 저장소 PR #95(6ea1c64)에 목록·통계·채택 진행 상태를 반영했다. 전체 표준 채택 판정과는 별개다. 구현에 참여하지 않은 검토자가 발견한 장치 삭제 경합과 audio_output 진단 누락을 수정했다.
- [ ] LAN 전환 후 사용자가 병행 재생이 크게 좋아졌다고 보고했다. 이전 Wi-Fi 중단 사례는 유지한다. 동일 장치·음원으로 BLE 끔/자동/활성, GATT 수별로 재생 진행률과 상태 응답 지연·광고 누락을 비교한다. 장시간 안정성과 원인은 미확정이다.
- [ ] 실제 HA 화면·첫 등록·업데이트와 복원, D1–D9 실장치의 복수 발신자, 물리 음량, HFP 전환·취소와 수음 종료, 원래 출력 복귀 및 사용자 정지 의도를 확인한다.
- WSL Ubuntu Python 3.14 및 HA 2026.8.0·2026.10.4에서 BLUADIO_TEST_SERVICE를 지정한 전체 시험은 최초 각각 550건 통과했다. 독립 검토 후 삭제 경합 시험 추가 시 최소 환경 551건 통과, 기준 환경 550건 통과·1건 실패였다. 검색 종료 콜백이 등록 변경 시험의 구독 뒤에 실행될 수 있어 구독 전에 HA 대기 작업을 마치도록 수정했다. 등록 변경에 따른 페어링 금지 검사는 유지했다. 최종 조합은 아래 CI에서 확인한다.

[최소·기준 HA](https://github.com/eigger/hass-bluadio/actions/workflows/tests.yml) · [서비스 교차 검증](https://github.com/eigger/hass-bluadio/actions/workflows/cross_test.yml)

- 최종 WSL 회귀 시험은 서비스 2c8837c와 통합 d350bd8로 두 HA 환경에서 각각 551건 전부 통과했다. 생략과 경고는 없었다. CI-01 지적에 따라 교차 시험 파일명을 cross_test.yml로 변경하고 중앙 검사기를 통과했다. 서비스 v0.14.0의 공개 파일 6개를 다시 받아 서명 및 두 아키텍처 체크섬을 검증했다.

## 2027-01-01 HA 0.12.1 후속

- [x] HA 0.12.0 배포 ZIP 40개 파일을 태그 b161e10과 바이트 단위로 대조했다. 서비스 0.13.0과 기존 기능 5건 및 미지원 기능 차단 1건이 두 HA 환경에서 통과했다.
- [x] 서비스 0.11.0에서 0.13.0 다운로드 실패 후 0.14.0 조회가 성공해도 설치 기능이 누락되는 사례를 재현했다. 기존 latest 경로의 이전 ARM64 파일은 404였고 실제 실패 당시 네트워크 원인은 미확정이다. 격리 환경에서 0.11.0 소스로 0.14.0 서명과 ARM64·x86_64 다운로드 및 해시 검증을 통과했다.
- [x] 확정된 다운로드 실패에 한해 성공한 조회와 사용자 선택 후 설치를 허용한다. 대상·이전 요청·재생 상태가 바뀌거나 결과가 불확실하면 전송하지 않는다. 이전 실패를 알림·수리 항목에 남기고 원격 오류 원문을 노출하지 않는다. 버튼·업데이트 61건을 HA 2026.10.4에서 확인했다. 실제 사용자 장치 설치는 실행하지 않았다.
- [x] 서비스 79e1afe의 테스트 선택 action을 고정하고 README 계약 시험을 문서 변경에 연결했다. 상대 저장소 SHA, PR 번호·기준 SHA, 동일 트리와 실제 시험 성공을 확인한 경우에만 병합 중복 검사를 생략한다. 검증이 불확실하면 전체 실행한다. 릴리스 ZIP·서명 검사는 유지한다.
- 독립 검토 결과에 따라 오류 코드 없는 수동 롤백을 정상 복구로 구분했다. 서비스 6167972 병합에서 Python 세 조합·교차 시험 두 조합·가상 오디오가 PR 통과 근거로 실제 생략된 것을 확인했다.

### 0.14.0 · 입력 장치 등록, 연결 진단과 이동량

- [x] 신규 입력 장치 자동 재연결과 유형별 허용 기본값, 제외·추가 목록과 한영 선택지, 페어링 자동 확인과 대기 중 닫기 취소, 연결 결과 조회와 그룹 복원 후 개별 삭제 알림. 기기 등록을 제거하는 동작은 변경하지 않았다.
- [x] 서비스 0.15.0(5c50828)과 상대 이동량 계약을 맞췄다. 기본 제외, 간격 100~5000ms, 장치·권한·연결 세대와 값 검증, Recorder 상세 이벤트 차단을 유지한다.
- [x] 독립 검토에서 확인한 비활성 HID 유형·권한 표시, 조회 중 창 닫기, 제외 목록 보존, 유형 미확인 장치의 선택과 그룹 복원 알림 시점을 보완했다. 서비스는 구독·큐 초기화 수정과 별도 회귀 시험을 포함한다.
- [x] HA 2026.8.0 및 2026.10.4 각각 pytest 566건 통과, 서비스 교차 시험 6건씩 로컬 건너뜀. Ruff 검사와 포맷 통과. 모의 HA·프록시로 진행했으며 실제 HA 화면과 실물 마우스 절전 복귀 및 이벤트는 미검증이다.

### 0.15.0 · 승인된 입력 속성과 선택적 페어링 제거

- [x] 신규 입력 장치의 유형별 기본 허용과 기존 제외 목록을 유지한다. 별도 표시 스위치 없이 양쪽이 승인한 모든 HID 코드가 control에 표시된다. 허용 취소와 연결 세대 변경 시 이전 상세값을 지운다. HA 복구 파일과 자동화 추적 노출을 안내했다.
- [x] 독립 장치 구성에 등록 삭제와 선택적 페어링 제거를 추가했다. 일반 기기 삭제는 유지한다. 독립 검토에서 확인한 지연 결과 알림과 외부 재페어링 시 소유권 기록 주의를 반영했다.
- [x] HA 2026.8.0, 2026.10.4에서 서비스 5c50828 모의 무선 연동 6건 포함 각각 578건 통과. 이후 지원 코드 94개를 하나씩 검증하도록 보강한 HID 시험도 양쪽 8건씩 통과했다. Ruff 검사와 포맷 통과. 기존 설치본의 HP Z5000 재페어링 및 release 수신만 실기기에서 확인했고 새 UI와 속성, 선택적 삭제는 모의 검증이다.

### 미출시 · 기기 구성과 입력 이벤트

- [x] 오디오·입력 장치 설정에서 이전 단계 선택란을 제거하고 목록 이동 메뉴와 삭제 확인 화면을 유지했다. 신규 입력 장치 등록 시 빈 제외 목록에서 차단할 입력만 선택하며 기존 비활성 설정은 보존한다.
- [x] 연결 단절 중 배터리, 물리 음량·음소거, 입력 이벤트를 유지한다. test_device_battery, test_physical_volume, test_hid에서 단절, 재연결, 승인 철회와 복구 버튼·동기화 스위치 표시 조건을 모의 검증했다.
- [x] 입력 이벤트 기본 ID 전환, 키·버튼 누름의 로그북 기록과 노출 안내, 물리 음량 최초 동의 및 출력 복구 표시를 반영했다. 독립 리뷰에서 확인한 학습 동작 재허용, 복구 버튼 등록 경쟁, 제거된 스위치의 미완료 동의 무효화를 보완했다.
- [x] HA 2026.8.0은 581건, 2026.10.4는 일반 575건과 별도 연동 6건 통과. 연동은 서비스 5c50828과 모의 무선 장치를 사용했다. 마지막 삭제 확인 간소화 후 관련 38건을 양쪽에서 다시 통과했다. Ruff 검사·포맷 및 git diff --check 통과. 실물 장치, HA 브라우저 화면과 실제 로그북 보존은 미검증이다.

### PR #70 이후 표준 HID 키 확장

- 양쪽 표준 키 표와 승인 한도, 장치 응답 및 등록 흐름을 변경했다. 기존 설정은 자동으로 확장하지 않는다. 마우스 이동과 게임패드 아날로그 축은 신규 기본 승인에서 제외했다.
- WSL 모의 환경에서 서비스 소스를 연결한 HA 전체 581건, 서비스 HID·장치·AVRCP·API 48건 통과. 독립 검토에서 발견한 새 키 수신 차단과 구버전 유형 선택 누락을 수정했다. 실기기 미검증.
- 후속 구성 화면 변경으로 마우스·트랙볼 이동량 토글과 게임패드 아날로그 축 다중 선택을 분리했다. 모의 환경에서 저장·다시 열기·해제 및 방향 패드 유지 등 관련 테스트 22건 통과.
- 최종 검증 환경은 WSL Ubuntu, Python 3.14.7, Home Assistant 2026.10.4, 서비스 0.15.0 소스 기준이다. 서비스 변경분을 반영한 Linux 소스 사본에서 `PYTHONPATH=src python -m pytest -q` 583건 통과, `mypy src` 통과. 양쪽 Ruff 0.17.8 검사와 포맷 확인 통과.
- `BLUADIO_TEST_SERVICE`와 `PYTHONPATH`를 상대 서비스 경로로 지정해 `python -m pytest -q tests/components/bluadio/*_live.py` 실행. 양쪽 변경본, 기존 HA + 새 서비스, 새 HA + 기존 서비스에서 각 6건 통과. 기존 서비스 소스 사본에 패키지 메타데이터가 없어 처음 4건이 실패했고 해당 사본을 패키지로 설치한 뒤 재검증했다. 모의 Bluetooth 백엔드를 사용했다.
- 최종 독립 검토에서 최초 등록 시 유형 미확인 게임패드의 방향 패드 승인 누락을 수정했다. 축 이벤트는 확인된 게임패드에서만 처리한다.

## 기기 삭제와 페어링 유지 메뉴

- [x] 기기 페이지에서 독립 Bluetooth 장치를 삭제하면 페어링 해제도 요청한다. 구성에는 **페어링 유지하고 장치만 삭제** 메뉴만 제공한다. 프록시의 소유권 및 공유 여부 판정과 대기 중인 요청의 선택을 보존한다.
- [x] 독립 리뷰에서 확인한 이전 Bluetooth 식별자 경로를 차단하고 스피커 페이지로 안내한다. 한영 설정 문구와 사용 설명을 갱신했다.
- [x] WSL 모의 HA 전체 검사 575건 통과, 6건 건너뜀. 이후 메뉴 일치 검사 추가 후 test_device_flow.py 12건 통과. Ruff 검사 및 포맷 통과. 실기기 페어링 해제와 브라우저 표시는 미검증.

## 프록시 이름 구분

- [x] 프록시 기기와 설정·재등록 목록에 어댑터 이름을 표시하고 사용자 이름과 기기 ID를 유지한다. 추가 화면의 중복 표시를 방지했다.
- [x] WSL 모의 HA 전체 578건 통과, 6건 건너뜀. Ruff 검사와 포맷 확인 통과. 실기기와 브라우저 확인은 미실시.
- [x] 스피커 기기 페이지의 프록시 목록과 현재 선택에 어댑터 이름 적용. 기존 기본 이름으로 보낸 선택 명령은 대상이 명확할 때 처리한다. WSL 모의 HA 주소·그룹·선택·스피커 연결 검사 89건과 Ruff 통과. 실기기 미검증.

## 복구 안정화 및 확장 작업표

검토 기준은 hass-bluadio 64eab8c와 bluadio 46d9e74다. [설계](DESIGN.md#복구-안정화와-확장-방향)에 따른 후속 작업이다.

### 우선 수정

- [ ] P1 공동 — 전송 전 종료, 생성 중 조회 404, 응답 유실, 지연 도착과 재시작을 재현한다. 중복 생성과 수음 잔류 없이 복구되는지 현재 조합에서 검증한다.
- [ ] P1 HA — audio_input_pending을 확정 응답으로만 정리하고 대기 시간·사유·복구 절차를 표시한다. 요청·장치 불일치 시 임의 해제를 금지한다.
- [ ] P1 HA — A의 이전 기본명을 B가 사용하면 자동화가 경로를 바꾸지 않는지 확인한다. 명확한 이전 이름은 호환하고 ID 기반 선택 액션을 검토한다.
- [ ] P2 HA — 120자 어댑터명 두 개로 261자 상태를 재현한다. 255자 경계, 동일 접두사, 사용자 이름과 자동 선택값 충돌을 시험한다.
- [ ] P2 HA — 진단에 현재 지원 기능과 미지원 사유, 업데이트 순서를 표시한다.

### 후속 기능 후보

- [ ] 1단계 — 진단과 입력 트리거를 기존 API로 검증하고 고빈도 입력 시 지연과 Recorder 부하를 측정한다. HID 기본 승인은 변경하지 않는다.
- [ ] 2단계 — 장치별 연결 정책과 알림 방송을 공동 설계한다. 음량 복귀, 중첩 알림, 사용자 정지와 외부 앱 재생을 시험한다.
- [ ] 3단계 — 출력별 DSP 격리, Music Assistant 호환성과 그룹 일부 실패를 각각 검증한다.
- [ ] 4단계 — 멀티룸 지연 측정, Bluetooth 수신기 공존 시험, 독립 음성 위성의 수음 종료 시험 후 채택 여부를 결정한다.

### 공동 검증과 출시 판단

- [ ] 양쪽 후보 SHA와 HA 최소·현재 지원 버전을 기록한다. 모의 시험과 실기기 결과를 구분하고 복구 계약 변경은 독립 리뷰를 거친다.
- [ ] 실기기에서 72시간 재생과 연결·해제 100회를 시험한다. LAN에서 BLE 끔·자동·활성 및 GATT 연결 수별 끊김, 광고 누락, 응답 지연과 자원 사용량을 비교한다.
- [ ] 망 단절, 양쪽 개별 재시작, 프록시 장애 전환, 삭제 중 단절, 어댑터 재열거, HFP 전환 전후 취소와 A2DP 복귀를 시험한다. 중복 재생, 승인 외 출력, 수음 잔류, 사용자 정지 후 재개는 각각 0건이어야 한다.
- [ ] 실제 HA 화면에서 설치·등록부터 기존 설정 이전, 업데이트 실패·복원, 제거까지 확인한다. 장치와 버전, 실패 및 미검증 범위를 기록한다.

### 복구 및 프록시 선택 수정 검증

대상은 hass-bluadio 4b425e1과 bluadio c2deaf6이다. GPT-6 Codex 구현 및 자체 검사 후 별도 GPT-6 검토자가 두 저장소의 변경분을 독립 리뷰했다. 검토에서 지적한 이전 어댑터명과 삭제된 경로의 이름 재사용, 생성 중 취소 경합, 전환 실패와 재시작을 보완하고 재검토했다.

- [x] 미수신 요청의 취소 응답을 요청 ID·장치·상태로 검증했다. 기존 서비스에서는 조회 404만으로 해제하지 않는다. 프록시 이름 충돌, 삭제된 경로의 과거 어댑터명과 255자 제한을 모의 HA에서 확인했다.
- [x] WSL Python 3.14, HA 2026.10.4에서 BLUADIO_TEST_SERVICE와 서비스 src 경로를 지정하고 `python -m pytest -q tests/components/bluadio` 실행, 590건 통과. HA 2026.8.0에서 선택 및 마이크 관련 29건 통과. Ruff 검사와 포맷 확인 통과.
- [ ] HA 2026.12.4는 전용 환경에 테스트 플러그인이 없고 공개 플러그인 0.13.375가 내부 logger API와 호환되지 않아 pytest 수집 실패. 변경 모듈 직접 로드로 이름 충돌, 길이 제한과 미수신 취소만 확인했다.
- [x] 모의 마이크 연동 시험 test_audio_input_live.py는 새 조합 외에 이전 HA 통합 b879402와 새 서비스, 새 통합과 이전 서비스 a4a4f1b에서도 각각 통과했다.
- [ ] 실물 헤드셋·프록시와 브라우저, 실제 망 단절 및 전원 중단은 미검증이다. 진단 화면과 고정 ID 액션은 후속 과제다.

## 자동화별 알림 재생 방식

- [x] 기본 일시정지 유지, `media_player.play_media`의 `extra`에서 덕킹과 볼륨·전환 시간을 요청별로 지정. 스피커 설정에 저장하지 않으며 구형 프록시와 호환. 독립 리뷰 후 출력 재설정과 연속 안내 복원 문제를 프록시에서 수정했다.
- [x] HA 현재 환경에서 상대 저장소를 지정해 교차 시험 6개 포함 pytest 580개 통과. Ruff 검사와 포맷 확인 완료.
- [ ] 실제 Bluetooth 및 유선 스피커에서 전환과 음량 확인.

## H-SS — Sendspin 자동 전환 (모의 검증 완료, 실기기 검증 대기)

- [x] H-SS1 / S-SS1 — `source`/`source_request_id`/세대 영속 저장, `adopt()`/`confirmed()` 보존, 단일 승인 서버(`ws://`/`wss://` URL 검증) 및 스피커별 단일 승인 경로 UI(`BluadioOptionsFlow`, `AudioFlow.sendspin_settings`), 진단 센서(`SendspinStatus`)·Allowlist 진단, 구버전 미지원 시 `/v1/sendspin/*` 호출 0건, 양쪽 `v1.json` 바이트 일치를 구현·모의 시험했다.
- [x] H-SS2 / S-SS2 — 스피커별 잠금 직렬화, 조건부 전환(`Sessions.handoff()`, 409 거절 시 기존 갱신 복구·`ttl_s==0` 처리·드레인 폴링), 양방향 선점 기본 꺼짐, 전환 성공 시 mpv 큐·영수증 무효화, 링크 유실/실패 시 자동 복구 금지, 비동기 시작 요청 처리(WS 루프 비차단), 만료 요청 사전 거절을 구현·모의 시험했다.
- [ ] H-SS3 / S-SS3 — Sendspin 재생 상태·메타데이터 표시(모호한 `stopped` 추정 금지 및 단절 시 메타데이터 정리), 개별 음량·음소거 제어, `next`/`previous`/`sound_mode`/`assist`/물리 AVRCP 버튼 차단은 모의 시험 완료. 실제 MA + 실물 Bluetooth 확인이 남아 있다.
- [ ] H-SS4 / S-SS4 — TTS(`announce=True`) 기본 차단, 비순환 단일 대상 MA 위임 검증(서명/토큰 URL·프록시 출처·`group`/`universal` 차단·`MEDIA_ANNOUNCE` 지원 확인)은 모의 시험 완료. 실제 MA 혼합·위임 실측이 남아 있다. 한·영 README·GUIDE를 갱신했다.

### H-SS 검증 및 독립 리뷰 (GOV-05)

- **대상:** `feat/sendspin` 브랜치 미커밋 작업본 (`main` 대비 `371aac2` 기준, 상대 서비스 `cfce786` 위 작업본). 구현: Gemini Neon / Execution.
- **독립 리뷰:** 구현에 참여하지 않은 읽기 전용 별도 서브에이전트(`GOV-05 Sendspin Reviewer`, `pro`)가 양쪽 저장소 변경분 검토. 1차 `REQUEST_CHANGES` 중 HA 차단 3건 및 비차단 항목 조치:
  5. MA 위임 시 서명/프록시 URL 차단(`_is_bluadio_only_url`)과 `group`/`universal` 차단·`unavailable`/`unknown`·`group_members`·`MEDIA_ANNOUNCE` 기능 검증 추가 및 회귀 시험.
  6. Sendspin 재생 중 `async_play_assist`, `_advance`(`next`/`previous`), `async_select_sound_mode` 차단(기존 `SimpleNamespace` 시험 호환 유지) 및 회귀 시험.
  7. `handle_start_requested()`의 `BridgeError.code` 안전한 `getattr` 접근.
  비차단 보완: WS 루프 비차단 시작 태스크 디스패치, 만료/리드타임 사전 검사, 활성화 실패 시 설정 롤백, `config_flow` URL 검증 강화, `sessions.py` `ttl_s==0` 및 `pending` 폴링 보강, `device_flow.py` 죽은 코드 제거.
- **재검증 (Linux Docker `python:3.14-slim`, 상대 서비스 소스 `/svc` + `BLUADIO_TEST_SERVICE=/svc`):**
  - `check_integration.py` 통과, `v1.json` 바이트 일치(`cmp -s`).
  - 현재 HA (`requirements_test.txt`, HA 2026.10.4): `pip check`, `ruff check`, `ruff format --check`, `pytest -q tests/components/bluadio` **606 passed in 50.34s**.
  - 최소 HA (`requirements_test_min.txt`, HA 2026.8.0): `pip check`, `pytest -q tests/components/bluadio` **606 passed in 46.69s**.
- **미검증 범위:** 실제 HA 브라우저 화면, 실제 MA 서버 및 실물 Bluetooth 스피커 연동, 장시간 공존, 원격 CI/배포. 원격 push·배포 미실시.

### PR #80 독립 리뷰 조치 (H-R1..H-R4, S-R3)

- **H-R1 (정지/AVRCP 경쟁 상태):** `async_media_stop`과 `avrcp_command`가 잠금 획득 뒤 소유자·임대 ID·세대·소스를 재확인해 대기 중 새로 승인된 Sendspin 임대를 해제하지 않도록 수정했다.
- **H-R2 (MA 안내 방송 대상 검증):** `_validate_ma_target`에서 엔티티 레지스트리 플랫폼(`music_assistant`/`mass`), `unique_id`와 Sendspin `client_id` 일치, 승인 서버 `server_id` 일치, 단일/빈 `group_members`, 비그룹, `supported_features` 정수 및 `PLAY_MEDIA | MEDIA_ANNOUNCE` 지원을 필수화하고 등록 시 저장한 `ma_announce_binding`을 실행 시 재검증한다.
- **H-R3 (URL 사전 검증 및 경로 고정):** HA가 Sendspin을 선점하기 전에 선점 허용 여부·미디어 URL·고정 경로를 먼저 검증하고, `_start()`에 `pinned_route`와 `resolved_url`을 전달해 다른 프록시로 자동 전환되지 않도록 고정했다.
- **H-R4 (원자적 설정 이전 및 상태 표시):** `set_speaker_config`가 기존 프록시 비활성화 확인 후 새 프록시를 활성화하며, 활성화 실패 시 롤백하고 비활성화 미확인 시 `bool` 반환(`False` → `deferred`) 및 `SendspinStatus`의 `pending_disable` 상태(EN/KO 번역 동기화)로 정직하게 보고한다.
- **S-R3 (HA 측 정렬):** `handle_start_requested`에서도 `mpv -> sendspin` 선점 시 `group_scope == "single"`을 확인한다.
- **검증 (Linux Docker `python:3.14-slim`, 상대 서비스 `/svc` + `BLUADIO_TEST_SERVICE=/svc`):**
  - `check_integration.py`, `v1.json`·`strings.json`/`translations/en.json` 일치성, `git diff --check` 통과.
  - 현재 HA (`requirements_test.txt`): `pip check`, `ruff check`, `ruff format --check`(변경 5개 파일), `pytest -q tests/components/bluadio` **611 passed in 50.73s**.
  - 최소 HA (`requirements_test_min.txt`): `pip check`, `pytest -q tests/components/bluadio` **611 passed in 47.48s**.
- **미검증 범위:** 실제 HA 브라우저 화면, 실제 MA 서버 및 실물 Bluetooth 스피커 연동, 장시간 공존.

### PR #80 2차 독립 리뷰 조치 (H-R5, H-R6)

- **H-R5 (실제 프로토콜 Client ID 및 서버 증명):** `_validate_ma_target()`이 내부 SQLite UUID(`client_id`)가 아닌 실제 Sendspin wire ID(`protocol_client_id`, `identity.peer_id`)만 허용하고 `connected_to_server is True`를 요구한다. 또한 MA 엔티티 속성 또는 config entry(`data`/`options`/`unique_id`)에서 승인 서버 `server_id`의 긍정적 일치가 확인되지 않으면 위임을 차단한다.
- **H-R6 (응답 유실 시 설정 정합성 복구):** `set_server_config()`/`set_speaker_config()`에서 4xx 외 불확정 실패 시 `GET /v1/sendspin/config`로 실제 상태를 조회한다. 이미 적용된 경우 롤백하지 않고 완료로 처리하며, 확인 불가 시 `pending_apply`(또는 `pending_disable`)를 기록해 `SendspinStatus` 센서(EN/KO 번역 동기화)에 `pending_apply`(`적용 대기`)를 표시하고 `sync_bridge()`에서 재정합한다. 경로 이전 중 기존 프록시 비활성화가 불확정하면 새 프록시를 활성화하지 않는다.
- **검증 (Linux Docker `python:3.14-slim`, 상대 서비스 `/svc` + `BLUADIO_TEST_SERVICE=/svc`):**
  - `check_integration.py`, `v1.json`·`strings.json`/`translations/en.json` 일치성, `git diff --check` 통과.
  - 현재 HA (`requirements_test.txt`): `pip check`, `ruff check`, `ruff format --check`(변경 3개 파일), `pytest -q tests/components/bluadio` **612 passed in 51.85s**.
  - 최소 HA (`requirements_test_min.txt`): `pip check`, `pytest -q tests/components/bluadio` **612 passed in 51.08s**.
- **미검증 범위:** 실제 HA 브라우저 화면, 실제 MA 서버 및 실물 Bluetooth 스피커 연동, 장시간 공존.

### PR #80 3차 독립 리뷰 조치 (H-R7, H-R8)

- **H-R7 (미확정 비활성화 경로 보호):** `pending_speaker_disable`에 스피커별 미확정 비활성화 프록시 목록을 영속 저장한다. 별도 호출·재시작 이후에도 신규 프록시 활성화 전에 모든 미확정 이전 경로의 비활성화 확인을 선행하며, 확인 실패 시 새 프록시에 `PUT`을 보내지 않고 거절한다. `sync_bridge()`로 복구 후에만 새 경로 활성화가 허용된다.
- **H-R8 (`config_revision` 기반 설정 정합성 판별):** 모든 `PUT /v1/sendspin/config`에 고유 `config_revision`(UUID)을 부여·저장하고 `_config_matches_payload()`에서 `GET` 응답의 `config_revision` 일치를 필수화했다. 서버 ID·스피커 설정이 동일한 URL 단독 변경 응답 유실 시에도 기존 설정을 적용 성공으로 오판하지 않고 롤백 또는 `pending_apply`로 유지한다.
- **검증 (Linux Docker `python:3.14-slim`, 상대 서비스 `/svc` + `BLUADIO_TEST_SERVICE=/svc`):**
  - `check_integration.py`, `v1.json`·`strings.json`/`translations/en.json` 일치성, `git diff --check` 통과.
  - 현재 HA (`requirements_test.txt`): `pip check`, `ruff check`, `ruff format --check`(변경 3개 파일), `pytest -q tests/components/bluadio` **614 passed in 50.77s**.
  - 최소 HA (`requirements_test_min.txt`): `pip check`, `pytest -q tests/components/bluadio` **614 passed in 50.10s**.
- **후속 범위:** `S-R11`(부분 `stream/clear`의 PipeWire 미래 프레임 회수), 실시간 동기화·자연 종료·포맷 변경, 실제 HA 화면·MA 페어링·TTS·Bluetooth 실측.

### PR #80 4차 독립 리뷰 조치 (H-R9, S-R12)

- **H-R9 (설정 변경·동기화 직렬화 및 세대 보호):** `SendspinManager`에 `_config_lock`과 `_config_epoch`를 도입해 `set_server_config`/`set_speaker_config`/`cleanup_speaker`/`cleanup_proxy`/`sync_bridge`를 직렬화했다. `sync_bridge`가 네트워크 응답 후에도 `_config_epoch`와 `revisions[bridge_id]`가 최신인지 재검증해, 이전 동기화가 뒤늦게 해제된 프록시를 재활성화하거나 새 작업의 `pending` 기록을 지우지 못하게 차단했다.
- **S-R12 (HA 측 완료 상태 검증):** `_push_bridge_config()`와 `_config_matches_payload()` 모두에서 `config_status == "applied"`와 `config_revision` 일치를 요구해, `draining`/`applying`/`failed` 상태에서는 비활성화 완료로 인정하거나 다음 프록시를 활성화하지 않는다. 양쪽 `v1.json`을 동기화했다.
- **검증 (Linux Docker `python:3.14-slim`, 상대 서비스 `/svc` + `BLUADIO_TEST_SERVICE=/svc`):**
  - `check_integration.py`, `v1.json`·`strings.json`/`translations/en.json` 일치성, `git diff --check` 통과.
  - 현재 HA (`requirements_test.txt`): `pip check`, `ruff check`, `ruff format --check`(변경 3개 파일), `pytest -q tests/components/bluadio` **616 passed in 50.01s**.
  - 최소 HA (`requirements_test_min.txt`): `pip check`, `pytest -q tests/components/bluadio` **616 passed in 49.45s**.
- **후속 범위:** `S-R11`(부분 `stream/clear`의 PipeWire 미래 프레임 회수), 실시간 동기화·자연 종료·포맷 변경, 실제 HA 화면·MA 페어링·TTS·Bluetooth 실측.

### PR #80 5차 독립 리뷰 조치 (H-R10)

- **H-R10 (설정 적용 응답 계약 강화):** `_config_matches_payload()`에서 `config_status == "applied"`, `enabled`, `config_revision` 필드를 모두 필수 검사하고, `_push_bridge_config()`가 빈 `{}` 또는 불완전한 PUT 응답을 `sendspin_apply_failed`로 거절하도록 수정했다. 회귀 시험 `test_incomplete_put_and_get_config_responses_rejected`를 추가하고 기존 모의 PUT 응답 2건도 `_echo_config(body)`로 맞췄다.
- **검증 (Linux Docker `python:3.14-slim`, 상대 서비스 `/svc` + `BLUADIO_TEST_SERVICE=/svc`):**
  - `check_integration.py`, `v1.json`·`strings.json`/`translations/en.json` 일치성, `git diff --check` 통과.
  - 현재 HA (`requirements_test.txt`): `pip check`, `ruff check`, `ruff format --check`(변경 2개 파일), `pytest -q tests/components/bluadio` **617 passed in 52.20s**.
  - 최소 HA (`requirements_test_min.txt`): `pip check`, `pytest -q tests/components/bluadio` **617 passed in 47.99s**.
- **후속 범위:** `S-R11`(부분 `stream/clear`의 PipeWire 미래 프레임 회수), 실시간 동기화·자연 종료·포맷 변경, 실제 HA 화면·MA 페어링·TTS·Bluetooth 실측. 원격 `Bluadio cross tests`는 서비스 PR #71(`main`) 병합 후 재실행해야 한다.

### Sendspin 재생 수명 주기 교차 시험과 양쪽 구현 검토

- [x] 서비스 PR #72(`115e9ca`)와 HA `ad71693` 기반 작업본에서 자연 종료 시 마지막 청크 처리 후 idle, 48→44.1kHz 전환 중 동일 임대·재생 유지, 시각 동기화 상실 시 오류·출력 종료를 확인했다. HA Sessions의 실제 갱신 주기만 0.15초로 줄여 종료 후 소유권, 저장 기록, 갱신 작업, 기한 정리를 확인했다. 실제 HTTPS와 WebSocket, HA Player 상태 속성을 사용하고 서버 시계·오디오·무선 장치는 모의 구현을 사용했다.
- WSL에서 `BLUADIO_TEST_SERVICE=../bluadio PYTHONPATH=.:../bluadio/src python -m pytest tests/components/bluadio/test_sendspin*.py -q` 실행. HA 2026.8.0과 2026.10.4 각각 28건 통과. 서비스 origin/main(`bf9c3c7`) 대조 실행에서는 기존 교차 시험 1건 통과, 새 3건 실패. 원격 교차 시험은 서비스 main을 사용하므로 #72 반영 후 재확인한다.
- [x] 임시 진단에서 재현한 순번 누락, 전용 채널 단절 후 준비 상태 유지, 이전 곡 제목 잔존을 수정했다. 교차 시험에 구독자 추가, 각 채널 단절·복귀, 소유권 불확실·메타데이터 소실·자연 종료 시 진행률 정리를 포함했다. 동일한 곡 정보가 반복되어도 HA의 진행 시각을 변경하지 않는다.
- [x] 서비스 재연결 오류 해제와 시작 거절 후 참여 불가 전파를 검증했다. 양쪽 공개 API는 유지했다. 서비스 후속 변경까지 반영한 작업본이 필요하다. 원격 교차 시험은 상대 저장소 main을 사용한다.
- [x] 양방향 선점 검토. [Sendspin 규격 10.21](https://github.com/Sendspin/spec#1021-server--client-groupupdate)의 그룹 ID·이름·재생 상태와 aiosendspin 14.0.2 모델만으로 구성원 수를 검증할 수 없다. HA의 MA 엔티티 정보는 관측 후 바뀔 수 있다. 현재 단일 대상 증명이 없으면 자동 선점과 그룹 제어를 차단한다. 향후 서버에서 대상과 그룹 변경 여부를 실행 순간에 확인할 수 있을 때 조건부 전환을 검토한다.
- [ ] 실제 HA 화면, MA 페어링·그룹 동작·안내 방송, PipeWire·Bluetooth 장시간 동기화와 출력 경로는 미검증이다.

검증은 WSL의 양쪽 로컬 작업본으로 진행했다. MA 서버·무선 장치·오디오 출력은 모의 구현이다.

- 서비스 Python 3.14.7, aiosendspin 14.0.2에서 `python -m pytest -q` 628건 통과(Sendspin 38건 포함). `ruff check src tests`, `ruff format --check src tests`, `mypy src` 통과.
- HA 2026.8.0과 2026.10.4에서 `BLUADIO_TEST_SERVICE=../bluadio PYTHONPATH=.:../bluadio/src python -m pytest -q tests/components/bluadio` 각각 627건 통과(Sendspin 교차 시험 11건 포함). `ruff check custom_components tests`, `ruff format --check custom_components tests` 통과.
- 독립 정적 리뷰에서 이전 거절 보고와 신규 시작 간 경합, 상태 보고 대기 상한 누락을 발견해 수정했다. 재검토에서 추가 차단 결함은 발견되지 않았다.

### Sendspin 동적 코드 페어링

- [x] 오디오 전용 페어링 화면과 결과 메시지를 세 언어 파일에서 검사한다. 비활성화 시 같은 경로의 유효한 안내 방송 연결은 보존하며 재활성화 때 다시 검증한다. 최소·현재 HA에서 번역 키 검사와 안내 방송 연결 회귀 시험 각각 2건 통과.
- [ ] 실제 Music Assistant와 HA 화면에서의 최초 페어링, Bluetooth 출력은 미검증이다.

### Sendspin 로컬 안내와 상태 표시

- [x] 안내 요청은 장치 잠금 대기 전 임대와 스트림을 고정하고 URL 해석 후 다시 검사한다. 안내 응답 대기 중 음소거가 통과하는지, 소유권 재확인·URL 해석 중 대상이 바뀌면 요청을 취소하는지 시험했다.
- [x] 두 프로젝트의 변경을 함께 사용해 HA 2026.8.0 및 2026.10.4에서 각각 `BLUADIO_TEST_SERVICE=../bluadio PYTHONPATH=.:../bluadio/src python -m pytest -q tests/components/bluadio` 636건 통과. Sendspin 교차 시험 13건에는 실제 HTTP를 통한 초기화 취소, 지연 요청 거절, 안내 시간 초과 응답이 포함된다. Ruff 검사·포맷과 양쪽 v1 예제 일치 확인. 별도 검토자가 안내 수명과 소유권을 재검토했다.
- [ ] 서비스 main 55c0d88과의 대조 시험에서는 Sendspin 교차 시험 11건 통과, 신규 2건 실패. 서비스 변경 반영 후 main 상대 교차 CI를 재실행한다.
- [ ] 실제 Music Assistant와 Bluetooth 스피커에서 안내 혼합 및 음소거, 지연을 확인한다.

### Sendspin 재생 시작과 음량 동기화

- [x] 44.1/48kHz 초기 버퍼, 대기·재생 중 음량과 음소거, 연결 세대 검증, 물리 음량 전환과 에코 억제를 반영했다. 독립 검토에서 지적된 필드별 갱신과 동일 음량 재쓰기 문제를 수정했다. 최종 선별 시험에서 Linux 서비스 10건과 HA 통합·교차 시험 7건이 통과했다. Bluetooth와 출력은 모의 환경이다.
- [ ] 업데이트한 양쪽 구성에서 실제 Music Assistant 재생 시작과 연속 출력, 물리 버튼 및 두 플레이어 간 음량 반영을 확인한다.
- HA 2026.10.4, Python 3.14와 두 수정본에서 `BLUADIO_TEST_SERVICE=../bluadio PYTHONPATH=.:../bluadio/src python -m pytest -q tests/components/bluadio/test_{sendspin,sendspin_live,volume_sync}.py -k 'live_idle_volume or live_artwork_and_volume or axis_selection or start_preemption_group'` 7건 통과. 이후 서비스만 실기기에서 조정했다. 실제 HA 통합은 기존 버전으로 유지했다.


### PR #89 · 0.20.0 재생 제어 및 진단

- [x] 그룹·연결·임대가 바뀐 제어와 대기 중 정지가 새 재생에 도달하지 않게 했다. 그룹 반복·셔플은 로컬 대기열에 반영하지 않는다. 그룹에서 HA로 전환할 때도 대상 ID를 전달한다.
- [x] 리페어 생성과 업데이트 실패 알림을 제거하고 이전 항목을 정리한다. 미디어 버튼 설정 실패 시 기존 승인 관측은 유지한다. 음량 동기화 요청 실패 후에도 물리 버튼 이벤트와 기기 음량 센서가 갱신되는 경로를 모의 검증했다.
- [x] 스피커별 버퍼 시간·지연 폐기·캐시 대기와 기기별 마지막 오류 시각을 추가했다. 독립 리뷰에서 확인한 오류 시각 누락, 이전 오류 재기록, Bluetooth 기기를 스피커로 연결할 때의 중복을 수정했다.
- [x] WSL Python 3.14, HA 2026.10.4에서 두 PR의 교차 테스트를 포함한 644건과 Ruff 검사를 통과했다. 2027-01-02 사용자는 기존 환경에서 Sendspin으로 약 한 시간 연속 재생 중 별다른 문제가 없었다고 보고했다. 2027-01-03 사용자는 Sendspin 실기기에서 장시간 재생, 하드웨어 볼륨 조절 동기화, 이전/다음 곡 등 미디어 버튼 연동 동작을 확인했다고 보고했다. 다중 프록시, 마이크/Assist, BLE+A2DP 60분 병행, 변경 버전(물리 음량 동기화 자동 재적용 포함)의 실기기 검증은 남아 있다.
