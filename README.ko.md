<!-- hass-standards:header:start -->
# Bluadio

Home Assistant에서 Bluadio 프록시를 통해 블루투스 스피커를 관리합니다.

[English](README.md) | **한국어**

<!-- hass-standards:badges:start -->
[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5?style=flat)](#installation)
[![Home Assistant minimum](https://img.shields.io/badge/HA-%E2%89%A5%202026.6.4-41BDF5?style=flat)](hacs.json)
[![Tests](https://img.shields.io/github/actions/workflow/status/eigger/hass-bluadio/tests.yml?branch=main&style=flat&label=Tests)](https://github.com/eigger/hass-bluadio/actions/workflows/tests.yml)
[![Validate](https://img.shields.io/github/actions/workflow/status/eigger/hass-bluadio/validate.yml?branch=main&style=flat&label=Validate)](https://github.com/eigger/hass-bluadio/actions/workflows/validate.yml)
[![License](https://img.shields.io/github/license/eigger/hass-bluadio?style=flat)](LICENSE)
[![Downloads](https://img.shields.io/github/downloads/eigger/hass-bluadio/latest/total?style=flat&color=41BDF5&label=Downloads)](https://github.com/eigger/hass-bluadio/releases)
<!-- hass-standards:badges:end -->
<!-- hass-standards:header:end -->

## 설치

**개발 중입니다.** 공개 릴리스가 없습니다. 아래 HACS 링크는 향후 Custom 저장소 설치용입니다.

로컬 시험은 HA 설정 폴더 아래에 `custom_components/bluadio`를 복사하고 재시작합니다. HA 내부 URL을 설정한 뒤 설정 → 기기 및 서비스 → 통합 구성요소 추가에서 Bluadio를 선택합니다. 브리지 주소, 설치 화면의 SHA-256 지문과 일회용 코드를 입력합니다. 실패하면 장치에서 지문을 확인하고 `bluadio enroll`로 새 코드를 발급합니다. 코드나 HA 저장소를 공유하지 마세요.

제거하려면 통합 항목을 삭제합니다. 연결할 수 없으면 장치에서 `bluadio revoke`를 실행합니다. 통합 파일을 삭제하고 재시작합니다. SBC 서비스는 유지됩니다.

<!-- hass-standards:installation:start -->
[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=eigger&repository=hass-bluadio&category=integration)
<!-- hass-standards:installation:end -->

<!-- README 작성 형식에 따라 고유 본문을 정리하고 기존 정보·예제·고지를 보존합니다. 이 주석은 적용 위치 표시입니다. -->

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
