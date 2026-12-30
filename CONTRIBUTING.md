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

## Local integration test · 로컬 연동 시험

The test uses a local [service](https://github.com/eigger/bluadio) checkout at `8da100ea29ed50ea93f7d9db4b63f289f20d2d1e`. The public repository was empty at verification time. With that source available, install it separately and put its CLI on PATH. Use only a trusted local ZIP built by the central packaging script. Omit BLUADIO_ZIP to test the checkout. This test uses three temporary loopback servers. It starts its own HA instance, so only the asyncio plugin is loaded. The main suite still uses the HA fixture plugin.

검증 당시 서비스 공개 저장소는 비어 있었습니다. 위 로컬 커밋을 확보한 경우 서비스 CLI를 별도 환경에 설치하고 PATH에 넣습니다. 아래 시험은 로컬 임시 서버 세 대와 HA를 직접 실행합니다. 실제 Bluetooth 연결은 하지 않습니다. 직접 만든 ZIP만 지정하세요. BLUADIO_ZIP을 생략하면 소스 트리를 시험합니다.

```sh
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 BLUADIO_ZIP=dist/bluadio.zip python -B -m pytest -p pytest_asyncio.plugin tools/test_live.py -k "not proxy"
```

## Proxy API · 프록시 API

Use an isolated, reviewed service checkout at `04a29688cbe6270d8da8d8ee28de52099ecaf73d` for the simulated radio test. The test imports the checkout's Fake backend and starts a loopback TLS server. Never point BLUADIO_SOURCE at untrusted code. Keep its PYTHONPATH separate from the older CLI test.

위 버전의 신뢰할 수 있는 서비스 소스 사본을 별도 경로에 준비합니다. 테스트에 포함된 모의 어댑터만 사용합니다. 기존 CLI 시험과 PYTHONPATH를 공유하지 않습니다.

```sh
export BLUADIO_SOURCE=/path/to/isolated/service-copy
target=$(mktemp -d)
python -m pip install --no-deps --target "$target" "$BLUADIO_SOURCE"
PYTHONPATH="$target" PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 BLUADIO_ZIP=dist/bluadio.zip python -B -m pytest -p pytest_asyncio.plugin tools/test_live.py -k proxy
```

## Pull requests · 변경 제안

Include the user impact, test evidence, service commit and rollback procedure. Use a separate PR for standards upgrades. Keep the v1 fixture pinned to a reviewed service commit. Report security issues privately.

사용자 영향, 검증 결과, 서비스 커밋, 복구 방법을 기재합니다. 표준 갱신은 별도 PR로 제출합니다. API 예시는 검토한 서비스 커밋에 고정하고 보안 문제는 비공개로 신고합니다.
