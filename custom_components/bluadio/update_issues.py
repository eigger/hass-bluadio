"""Clear old update alerts. Current failures appear on the update entity."""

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
