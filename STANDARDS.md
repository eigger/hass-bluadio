# 적용한 공통 규칙

- 표준: https://github.com/eigger/hass-repo-standards/tree/v1.4.0
- 참조 커밋 SHA: fea0ccb1a8457672a21750ed84c27fb1875742f5
- Standards release: v1.4.0
- Resolved standards SHA: fea0ccb1a8457672a21750ed84c27fb1875742f5
- 채택일: 2026-12-30 UTC · PR #1 검증 중
- profile: integration / ha (실제 HA fixture·통합 로딩 필수)
- 적용 점검표: [ADOPTION_CHECKLIST.md](ADOPTION_CHECKLIST.md)
- 중앙 현황표: https://github.com/eigger/hass-repo-standards/blob/main/docs/adoption-status.md
- 구현·검증 담당 / 자체·독립 리뷰 방식·선택 근거: Codex 구현, GOV-05 독립 검토자 review · TASKS.md H2~H6
- 중앙 현황 갱신일: 미등록
- 실제 기본 브랜치: main
- 테스트 경로: tests/components/bluadio/
- 변경 전 지원 최소 HA / 선언 근거: 신규 통합
- 적용 후 지원 최소 HA: 2026.7.0 (hacs.json)
- current HA 테스트 환경: 2026.10.4 / Python 3.14.7 / 0.13.375, 최신 2026.12.4 별도 실연동
- 최소 HA 검증 환경: 2026.7.0 / Python 3.14.7 / 0.13.344
- 최소 package 검증: N/A · 외부 런타임 requirements 없음
- imagespec DOC-08 해당 여부 / 예제 계약 검증: N/A · imagespec 미사용
- imagespec 공용 Tests/updater standards-ref: N/A

## 예외

| 규칙 ID / 검사 예외 ID | 대상 경로·허용 범위 | 이유·영향·대안 | 승인자·일자·실제 승인 근거 | 담당자 | 재검토 조건 |
|---|---|---|---|---|---|

없음

중앙 README 공통 영역·테스트 기본 파일·공용 CI는 의무 템플릿입니다. 임의 차이는 먼저 중앙 템플릿 수정·검증 또는 사용자 명시적 승인을 거친 뒤 적용합니다. 승인 요청은 에이전트가 수행하며 CI는 기록을 검사할 뿐 승인 대기 절차를 갖지 않습니다. 자동 검사 예외는 `.hass-standards.json`의 `exceptions`에 위 승인 근거·허용 범위를 연결합니다. 기존 승인 범위 내라면 재승인하지 않으며 새 기준과 충돌해 기존 승인으로 판단할 수 없는 경우만 확인합니다.
