# Bluadio HA 통합 작업 지시서

상대 작업표는 [bluadio/TASKS.md](../bluadio/TASKS.md)다. 중앙 표준과 실제 HA 테스트를 함께 적용한다.

[공통 원칙](AGENTS.md) · [설계와 인수 기준](DESIGN.md)

아래 번호 순으로 진행한다. S는 독립 서비스, H는 HA 통합이다. 체크는 작업을 수행하고 완료 근거를 기록한 후에만 한다. 독립 실행 가능한 다음 작업은 계속 진행하되, 선행 조건이 충족되지 않은 단계의 성공을 가정하지 않는다.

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
- [ ] entry.runtime_data, 저장소 마이그레이션, unload/reload와 구독 취소를 구현한다. 한 프록시 장애가 다른 플레이어를 중단시키지 않아야 한다.

진행 근거 — 서비스 248ed61의 예시를 8da100ea29ed50ea93f7d9db4b63f289f20d2d1e로 갱신했다. c13915d 재대조 시 fixture blob 6b151dca868c911d4a20bd72b62e1f40385dba4a 일치. 22개 조합의 전송 계층 모의 시험과 오류·snapshot·gap 시험을 분리했다. 실제 서비스 8da100e에는 enroll, state, events, session, discovery, media-origins만 등록됐다. 후속 04a2968에서 검색·임대·페어링·명령·스피커·요청 조회 경로가 추가됐다. 서비스 update GET/POST는 이 버전에 미등록이라 모의 검증만 가능하다. 계약 변경 없음. 3d8f784의 fixture blob도 동일하다.

완료 판단 — 모의 시험 기준. 첫 항목은 test_api와 test_stream_gap_epoch_and_unload, 둘째 항목은 test_simultaneous_discovery와 test_reauthenticate_and_remove_proxy로 확인했다. 실제 mDNS는 B01에서 확인한다. 셋째 항목은 저장소 마이그레이션·업그레이드 시험과, 한 프록시 장애 중 다른 플레이어의 재생 유지 시험이 없어 열어 둔다.

## H3. 스피커 관리

- [x] 자동 발견 알림, 수동 검색, 후보 만료·무시·복원, 별칭과 경로 선택 UI를 구현한다. 승인 전 호출 기록에 임대·페어링·재생이 없어야 한다.
- [x] 등록 잠금과 pending 복구, 경로 추가, 등록 취소, 이름 변경, 개별 삭제·전체 경로 삭제를 구현한다. 재등록 뒤 과거 요청이 새 경로에 적용되지 않아야 한다.
- [x] 실제 HA 기기 및 엔티티 레지스트리에서 device_key당 플레이어 하나, 이름과 프록시 변경 후 unique ID·entity_id 유지, 삭제 후 다른 스피커 동작을 검증한다.

진행 근거 — HA Options Flow에서 승인 전 GET 외 호출 없음, 승인 뒤 단일 플레이어 생성, 이름 변경 후 entity_id 유지 및 개별 삭제 시험. 다중 경로 승인 경합 방지, 취소된 pending 정리 검증. f183f19에서 무시·복원·만료, 특정 경로 제거, 오프라인 이름·삭제 재동기화 추가. 이후 페어링 진행 화면, 단계별 취소, 중단된 작업의 자동 복구, 재생 중 이름 변경을 추가했다.

완료 판단 — 실제 HA 레지스트리와 모의 서비스 기준. test_visibility_expiry_and_restart, test_pairing.py, test_manage, test_offline_edits, test_same_name_players_isolated, test_old_request_never_reaches_a_new_route와 프록시 세 대의 test_proxy로 확인했다. 실제 스피커 여러 대는 H5의 B01~B08에서 확인한다.

## H4. 재생과 관리 엔티티

- [ ] 단일 소유권 기록, 5초 갱신, 고정·자동 경로 선택, 시간 초과와 released 확인, 재시작 시 대조를 구현한다. 응답 유실 후 자동 중복 재생을 금지한다.
- [ ] media_player에서 미디어 소스·TTS URL 해석, 볼륨·음소거, 일시정지·정지·출력 전환과 오류를 처리한다. 재생 전 볼륨 변경만으로 Bluetooth 연결이 발생하지 않아야 한다.
- [ ] 권한과 기능이 있는 독립 서비스에만 update 엔티티를 노출한다. 유지보수·롤백·버전 비호환·업데이트 중 연결 단절을 확인한다. 영어·한국어 오류·복구 안내를 완성한다.

진행 근거 — 임대와 명령 식별자를 Store에 먼저 저장한다. 응답 유실·호출 취소·미확인 임대 재로드·업데이트 재요청 차단 및 음량만 바꿀 때 통신 없음 검증. 수동·자동 선택, 미디어 소스 해석과 재생 상태 대조 구현. 실제 TTS, 출력 전환, 갱신 시각·장기 장애, 롤백 미검증. 자동 경로 선택은 식별자 순이며 설계의 최근 성공·신호 품질 기준은 미구현. 페어링의 unknown은 임대 해제 확인 후 자동 정리한다(아래 리뷰 A). 새 요청 자동 재전송 금지 유지.

## H5. HA와 서비스 연동 시험

- [x] 최소/current 각각에서 python -m pip check와 python -m pytest tests/components/bluadio를 수행한다. 실제 HA fixture로 설정·플랫폼·상태·action·unload를 시험한다. 대체 모듈만으로 통과 처리하지 않는다.
- [ ] S5와 양쪽 후보 SHA를 기록하고 B01~B08을 실행한다. 자동 발견부터 재생·삭제까지 HA UI에서 확인한다. TTS, 자동화와 프록시 세 대의 실제 요청 횟수를 기록한다.
- [ ] 확인한 최소 HA와 의존성 조합을 hacs.json 및 중앙 입력에 반영한다. 민감값 제거, 번역 키, 엔티티 기능 표시를 검토한다.

실행 근거 — 통합 a7ae684, 시험 도구 4eedce3, 서비스 8da100e. WSL Linux x86_64, CPython 3.14.7. H1의 두 환경에서 python -m pip check 성공, python -m pytest tests/components/bluadio 각 44 passed. HA 2026.12.4는 플러그인 상한을 넘어 독립 pytest 환경에서 pip check 및 아래 실연동 시험만 진행했다.

- [실연동 시험](tools/test_live.py) — 중앙 ZIP을 매번 빈 임시 HA에 풀어 임시 HTTPS 서비스 3개를 등록했다. 2026.6.4, 2026.10.4, 2026.12.4 모두 1 passed, 외부 의존성 경고 6건씩. 잘못된 지문 거부, entry 1개·장치 3개, 무권한 update와 미승인 player 0개, 재로드 및 제거 후 토큰 3개 폐기 확인. 서비스 tools/ha_smoke.py도 각 환경에서 snapshot, discovery.settings, 재시작 epoch 변경과 권한 폐기 통과. 실제 장치 및 B01~B08 전체 PASS 아님.
- GOV-05 — 구현 Codex, 독립 검토자 별도 Codex 에이전트 review. 인증·로딩·소유권과 CI 변경이라 독립 정적 검토. 4b50698의 등록 실패 토큰, 발견 중복, 장치 누락, gap 보완 후 38e705f 검토. pending 복구, 동시 승인, 명령 취소, 업데이트 중복 보완 후 3ac733e 재검토. 추가로 복구가 재생을 끊을 위험을 발견해 a7ae684에서 동일 페어링 임대만 해제하도록 수정, 회귀 시험 및 독립 재검토 완료. 4eedce3 중앙 갱신 도구 결과도 독립 검토. 전송 직전 중단으로 영구 unknown이 남는 경우 자동 복구는 보류.

추가 교차 시험 — 통합 73a4a94 ZIP, 서비스 04a29688cbe6270d8da8d8ee28de52099ecaf73d (f0371a1 계약 재확인). 실제 Control HTTPS와 SQLite, 서비스 tests/test_proxy.py의 Fake Bluetooth·오디오를 연결했다. HA 3버전 모두 test_proxy에서 승인 전 임대·페어링·재생 0회, 승인 후 pair 1회, 플레이어 1개, play_url 1회와 playing, 6초 뒤 ttl_s ≥ 12, 정지 후 미종료 임대 0개 통과. fixture의 powered는 실제 어댑터에서 생략 가능하므로 계약의 available로 대체. 초기 테스트 환경의 HA 인증 관리자 미초기화 수정. 두 버전을 함께 실행할 때 CLI가 다른 PYTHONPATH의 dbus_fast를 찾지 못해 실패했고, 분리 후 8da100e test_live도 세 환경 모두 재통과. [재현 명령](CONTRIBUTING.md). 실제 BlueZ·MPV·스피커 미사용.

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

사전 검증 — build_release_zip.py로 a7ae684 및 73a4a94 개발 ZIP 생성, 루트 manifest와 번역·아이콘 등 추적 파일 14개 전체 바이트 일치. H5 설치 시험 참조. 태그가 없는 시험 ZIP이며 최종 후보 아님.

### 인수인계

- 단계와 목표 — H2~H4 모의 검증 보완과 독립 리뷰. PR #1 개발 브랜치에서 작업한다.
- 기준 — 통합 5de14d1(PR #1에 push), 서비스 3d8f784. 서비스 작업 폴더에는 별도 미커밋 변경이 있어 이 시험에 포함하지 않았다. 커밋되면 연동 시험을 다시 실행한다.
- 결정 — 페어링은 화면과 분리된 작업으로 실행하고 창을 닫을 때만 취소한다. HA 종료와 재로드는 취소로 보지 않고 저장한 job을 다음 로드에서 조회한다. 임대 해제가 확인된 뒤의 요청 404와 job unknown은 등록되지 않은 것으로 확정한다. 갱신이 끊긴 세션은 프록시 복귀 시 자동 해제하고, 결과가 불확실하지만 갱신 중인 재생은 사용자의 정지를 기다린다. 이전 runtime은 종료 후 저장할 수 없다.
- 검사 — HA 2026.6.4 / 2026.10.4 단위 시험 각 88 passed. 두 버전과 2026.12.4에서 test_live, test_proxy 각 1 passed. ruff와 check_integration.py 통과. 5de14d1의 원격 [Tests](https://github.com/eigger/hass-bluadio/actions/runs/52652314658) · [Validate](https://github.com/eigger/hass-bluadio/actions/runs/52652314755) · [Standards](https://github.com/eigger/hass-bluadio/actions/runs/52652314320) 필수 검사 7개 성공. 같은 커밋의 개발 ZIP은 파일 15개가 소스와 일치하고, 세 버전에서 ZIP 설치 후 test_live, test_proxy 통과. 최종 후보 ZIP은 아니다.
- 남은 위험 — 경로 제거와 재로드가 겹치면 HA에 경로가 남을 수 있으나 다시 제거하면 된다. 추가 경로 페어링이 미해결인 채 기존 경로의 재생이 끊기면 정지를 눌러야 한다. 서비스가 무선 작업을 격리한 동안에는 pending도 유지된다. 실제 TTS·출력 전환·장기 장애와 실기기 미검증.
- 다음 한 가지 작업 — H2의 저장소 마이그레이션과 프록시 장애 격리 시험. 이어서 H4의 자동 경로 선택 기준을 구현한다. 실기기 시험 및 서비스 공개 설치 확인 전에는 H9를 진행하지 않는다.

#### 독립 리뷰 기록 (GOV-05)

단계 H2~H4 / 대상 6e363b7..5de14d1(리뷰 당시 5de14d1은 미커밋) / 구현 및 수정 Claude Opus 5.6 / 소유권·수명주기 변경이라 독립 리뷰 / 검토자 구현에 참여하지 않은 별도 Claude 에이전트.

1. 1차 — 병합 보류. 중요 2(거절된 페어링의 영구 pending, 마지막 해제 중 취소 유실), 보통 5(로드 중 메뉴 경합, 이전 runtime의 기록, 해제 확인 지연, 긴 재로드, 재생 중 이름 변경 거부), 사소 1(메뉴 두 개의 경합). 8건 모두 수정.
2. 2차 — 병합 보류. 6건 해결, 2건 부분 해결. A 서비스 재시작 뒤 unknown, B 취소 직후 재로드, C 오프라인 로드 후 남은 재생 소유권, E 잘못된 응답을 수정. D 경로 제거와 재로드의 겹침은 멱등해 유지.
3. 3차 — 병합 가능, 차단 결함 없음. HA 2026.10.4와 3d8f784 추출본의 모의 Bluetooth로 자동 해제가 정상 재생을 끊는지 반복 시험.
4. 이후 자체 리뷰 — 3차의 비차단 지적인 HA 종료 시 취소 오인을 수정하고 시험 3개를 추가. 이 변경분은 독립 재검토하지 않았다.

수정별 되돌리기 시험으로 회귀 시험의 실효성을 확인했다. close()의 마지막 저장은 취소 즉시 저장과 겹치는 안전장치라 단독 제거로는 실패하지 않는다.

## H9. 릴리스와 HACS 설치

- [ ] 첫 출시에는 S9의 공개 설치 성공을 확인한다. 승인 범위 안에서 검증한 커밋의 태그와 GitHub Release를 발행한다. 중앙 Release는 published 이후 ZIP만 첨부하므로 job과 실제 자산을 모두 확인한다.
- [ ] 공개 bluadio.zip을 다시 내려받아 manifest와 파일별 내용을 후보와 비교한다. 자산 누락 시 불완전 상태로 표시한다. 기존 자산을 임의로 덮어쓰거나 태그를 이동하지 않는다.
- [ ] 새 HA에서 HACS Custom 저장소 추가, 설치, 재시작, 발견·등록과 첫 재생을 확인한다. Default 등재와 구별한다.

## H10. 공동 출시 확인

- [ ] S10과 공개 버전 조합으로 업데이트·제거, 프록시 장애 격리, 다중 등록과 중복 방지를 확인한다. 사용자 관점에서 릴리스 노트와 설치 버튼을 다시 검토한다.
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
