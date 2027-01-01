"""Keep one actionable update failure per proxy across refreshes and restarts."""

from hashlib import sha256

from homeassistant.components import persistent_notification
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN

ERRORS = (
    "download_failed",
    "insufficient_space",
    "signature_invalid",
    "checksum_mismatch",
    "restore_failed",
    "update_failed",
    "interrupted",
    "unsupported_platform",
    "manifest_invalid",
    "health_check_failed",
    "launch_failed",
    "data_incompatible",
)


def clear_failure(hass, bid):
    key = f"bluadio_update_{bid}"
    ir.async_delete_issue(hass, DOMAIN, key)
    persistent_notification.async_dismiss(hass, key)


def observe_result(sessions, bid, bridge, report):
    """Idle reports retain the journal error after the ten-minute display period."""
    rid = report.get("request_id")
    version = bridge.data.get("service_version")
    if (
        sessions.closed
        or bridge.update_stale
        or bid in sessions.removing
        or not version
        or report.get("installed_version") != version
        or not isinstance(rid, str)
        or not rid
    ):
        return
    hass = sessions.hass
    key = f"bluadio_update_{bid}"
    issue = ir.async_get(hass).async_get_issue(DOMAIN, key)
    status = report.get("status")
    code = report.get("error_code")
    fingerprint = sha256(rid.encode()).hexdigest()
    previous = (issue.data or {}).get("attempt") if issue else None
    manual_rollback = (
        status == "rolled_back" and "error_code" in report and code is None
    )
    if manual_rollback or (status in ("succeeded", "idle") and code is None):
        if (
            issue
            and previous != fingerprint
            and (status == "succeeded" or "error_code" in report)
        ):
            clear_failure(hass, bid)
        return
    if status not in ("failed", "rolled_back") and not (status == "idle" and code):
        return
    if previous == fingerprint:
        return
    if issue:
        clear_failure(hass, bid)
    code = code if code in ERRORS else "update_failed"
    proxy = sessions.proxy_name(bid)
    download = code == "download_failed"
    ir.async_create_issue(
        hass,
        DOMAIN,
        key,
        is_fixable=False,
        is_persistent=True,
        severity=ir.IssueSeverity.WARNING,
        data={"attempt": fingerprint},
        translation_key="download_failed" if download else "update_failed",
        translation_placeholders={"proxy": proxy, "code": code},
    )
    ko = hass.config.language == "ko"
    if download:
        hint = (
            "이전 다운로드가 실패했습니다. 프록시 인터넷 연결을 확인하고 업데이트 확인을 누른 뒤 표시된 버전을 확인하세요."
            if ko
            else "The previous download failed. Check the proxy network, check for updates and review the displayed version."
        )
    else:
        hint = (
            "프록시에서 설치 버전과 업데이트 결과를 확인하세요. 결과가 불확실하면 설치를 반복하지 마세요."
            if ko
            else "Check the installed version and update result on the proxy. Do not repeat an unconfirmed install."
        )
    persistent_notification.async_create(
        hass,
        f"{hint} ({code})",
        title=f"{proxy} · "
        + ("서비스 업데이트 실패" if ko else "Service update failed"),
        notification_id=key,
    )
