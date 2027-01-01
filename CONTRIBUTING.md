# Development · 개발

Use Linux with Python 3.14. Run each requirements file in a fresh virtual environment. The fixture plugin pins Home Assistant. The two Bluetooth pins come from the corresponding Core constraints and apply only to tests.

Linux의 Python 3.14에서 두 환경을 분리합니다. 최소 환경은 아래 명령의 requirements_test.txt를 requirements_test_min.txt로 바꿉니다. 실제 HA를 로드하고 서비스 통신만 대체합니다.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements_test.txt -r requirements_lint.txt
python -m pip check
python -m pytest tests/components/bluadio
ruff check custom_components tests tools
ruff format --check custom_components tests tools
```

To try the checkout in your own Home Assistant, copy `custom_components/bluadio` into `custom_components` in the config directory and restart.

직접 사용하는 HA에서 현재 소스를 시험하려면 설정 폴더의 `custom_components` 아래에 `custom_components/bluadio`를 복사하고 재시작합니다.

## Local integration test · 로컬 연동 시험

Use an isolated Linux environment without host Bluetooth or audio devices. The full H4 suite uses the service at [0e08409](https://github.com/eigger/bluadio/commit/0e084096b86de65b51b32463008ddff98a0e628d), including its test fixtures. Use trusted local sources and a development ZIP built by the central packaging script. The updater tests run temporary fixture programs on a simulated host. Keep the CLI in a separate environment on PATH. Run the command below in a Python 3.14 HA environment with pytest, pytest-asyncio and the TTS and FFmpeg dependencies pinned by that HA version. Install OpenSSL, eSpeak NG, FFmpeg and MPV in the container.

호스트의 Bluetooth·오디오 장치를 연결하지 않은 격리된 Linux에서 실행합니다. 서비스 `0e08409`의 시험 코드와 임시 프로그램을 사용하므로 신뢰할 수 있는 사본과 중앙 도구로 만든 개발 ZIP을 지정하세요. 별도 환경에 설치한 서비스 CLI를 PATH에 넣습니다. Python 3.14 HA 환경에는 pytest, pytest-asyncio와 해당 HA의 tts·ffmpeg 매니페스트가 지정한 패키지가 필요합니다. 컨테이너에 OpenSSL, eSpeak NG, FFmpeg, MPV를 설치하세요.

```sh
export BLUADIO_SOURCE=/path/to/isolated/service-copy
target=$(mktemp -d)
python -m pip install --no-deps --target "$target" "$BLUADIO_SOURCE"
PYTHONPATH="$target" PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 BLUADIO_H4=1 BLUADIO_H5=1 \
  BLUADIO_ZIP=dist/bluadio.zip python -B -m pytest -p pytest_asyncio.plugin tools/test_live.py
```

BLUADIO_H5 adds discovery records, two approvals submitted at once, pairing longer than a lease, an automation that speaks, and request counts per proxy. It needs a network interface for mDNS and a free port 8123. An internal container network is enough. Omit BLUADIO_ZIP to test the checkout. Omit BLUADIO_H4 for the basic CLI and simulated radio tests. The extended suite uses local TLS proxies, the HA speech endpoint and MPV’s null output. To measure virtual outputs separately, follow the service’s audio smoke test instructions.

BLUADIO_H5는 발견 정보, 동시 승인 두 건, 임대보다 긴 페어링, 음성 자동화와 프록시별 요청 횟수를 추가로 확인합니다. mDNS용 네트워크 인터페이스와 비어 있는 8123 포트가 필요하며 외부와 차단된 컨테이너 네트워크면 충분합니다. BLUADIO_ZIP을 생략하면 현재 소스에서 시험합니다. BLUADIO_H4를 생략하면 기본 CLI·모의 무선 시험만 실행합니다. 확장 시험은 로컬 TLS 프록시, HA 음성 엔드포인트와 MPV의 무음 출력을 사용합니다. 가상 출력 측정은 서비스 저장소의 오디오 시험 안내를 따릅니다.

## Pull requests · 변경 제안

Include the user impact, test evidence, service commit and rollback procedure. Use a separate PR for standards upgrades. Keep the v1 fixture pinned to a reviewed service commit. Report security issues privately.

사용자 영향, 검증 결과, 서비스 커밋, 복구 방법을 기재합니다. 표준 갱신은 별도 PR로 제출합니다. API 예시는 검토한 서비스 커밋에 고정하고 보안 문제는 비공개로 신고합니다.

## Cross-project tests

Use a fresh HA test environment with either requirements_test.txt or requirements_test_min.txt. With both checkouts side by side, run the following from hass-bluadio. The tests use simulated hardware. The workflows in both repositories record the two revisions and exercise the other project's main branch.

```sh
python -m pip install ../bluadio
BLUADIO_TEST_SERVICE="$(cd ../bluadio && pwd)" python -m pytest -q tests/components/bluadio/*_live.py
```

Set the same variable for the complete suite to include the six integration tests. Verify the loaded service comes from the requested source tree before comparing results.

For documentation changes the shared HA workflow retains the README contract. Cross tests use the service repository's pinned test_scope action. A successful PR can cover a merge only when the job, PR base, resulting tree and counterpart commit match. For a manual full run, use **Bluadio cross tests → Run workflow**. Release builds are independent.
