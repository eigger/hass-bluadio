"""Show service releases. Install them only on services that allow it."""

from uuid import uuid4

from homeassistant.components.update import UpdateEntity, UpdateEntityFeature
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import BridgeError
from .const import DOMAIN
from .registry import PROXY, group
from .update_issues import ERRORS, clear_failure


def eligible(bridge):
    return (
        bridge.last_update_success
        and bridge.data.get("deployment") == "standalone"
        and "self_update" in bridge.data.get("capabilities", [])
    )


async def async_setup_entry(hass, entry, async_add_entities):
    added = set()
    sessions = entry.runtime_data
    for bid in sessions.bridges:
        clear_failure(hass, bid)

    def discover():
        for bid, b in sessions.bridges.items():
            if not eligible(b):
                continue
            # The service shows terminal status for ten minutes, then reports idle.
            report = b.data.get("update") or {}
            previous = sessions.updates.get(bid)
            if (
                previous
                and previous == report.get("request_id")
                and report.get("status") in ("failed", "rolled_back", "succeeded")
                and b.data.get("service_version")
                and report.get("installed_version") == b.data.get("service_version")
                and not sessions.closed
            ):
                del sessions.updates[bid]
                entry.async_create_background_task(
                    hass, sessions.save(), "Bluadio update result"
                )
            if bid not in added and (sub := group(entry, PROXY)):
                added.add(bid)
                async_add_entities(
                    [Service(b, sessions)], config_subentry_id=sub.subentry_id
                )

    def restore():
        added.clear()
        discover()

    sessions.add_updates = restore
    for bridge in entry.runtime_data.bridges.values():
        entry.async_on_unload(bridge.async_add_listener(discover))
    discover()


class Service(CoordinatorEntity, UpdateEntity):
    _attr_has_entity_name = True
    _attr_name = None

    def __init__(self, bridge, sessions):
        super().__init__(bridge)
        self.sessions = sessions
        self._attr_unique_id = bridge.bridge_id
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, bridge.bridge_id)})
        self.installing = False

    @property
    def available(self):
        return eligible(self.coordinator)

    async def async_update(self):
        """Home Assistant calls this only when the user asks for a refresh."""
        if self.enabled and self.available and "checked_at" in self.report:
            await self.coordinator.check_release()
        else:
            await super().async_update()

    @property
    def installed_version(self):
        return self.coordinator.data.get("service_version")

    @property
    def report(self):
        return self.coordinator.data.get("update") or {}

    @property
    def latest_version(self):
        report = self.report
        majors = report.get("supported_api_majors")
        version = report.get("latest_version")
        if (
            self.installed_version
            and report.get("installed_version") == self.installed_version
            and report.get("deployment") == "standalone"
            and isinstance(majors, list)
            and any(type(m) is int and m == 1 for m in majors)
            and isinstance(version, str)
            and version
        ):
            return version
        # A restarted service knows no release until its first check. Right after an
        # update, what is installed now is the release it offered before.
        if (
            self.installed_version
            and self.installed_version == self.coordinator.last_offer
        ):
            return self.installed_version
        return None

    @property
    def update_status(self):
        """Do not attribute a different host-side job to our saved request."""
        report = self.report
        previous = self.sessions.updates.get(self.coordinator.bridge_id)
        if (
            self.coordinator.update_stale
            or not self.installed_version
            or report.get("installed_version") != self.installed_version
        ):
            return "unknown"
        if previous and report.get("request_id") != previous:
            return "unknown"
        status = report.get("status")
        if status in ("pending", "installing", "failed", "rolled_back", "succeeded"):
            return status
        return "idle" if status == "idle" and not previous else "unknown"

    @property
    def extra_state_attributes(self):
        return {
            "update_status": self.update_status,
            "last_update_error": self.last_update_error,
            "last_checked": self.report.get("checked_at"),
            "check_status": self.coordinator.check_status,
        }

    @property
    def last_update_error(self):
        """Only expose recognized error codes, never a remote error message."""
        code = self.report.get("error_code")
        if self.update_status in ("failed", "rolled_back", "idle") and code in ERRORS:
            return code
        return None

    def _install_window(self):
        """A completed download failure never reached the binary switch."""
        report = self.report
        return report.get("status") == "idle" or (
            report.get("status") == "failed"
            and report.get("error_code") == "download_failed"
            and isinstance(report.get("request_id"), str)
            and bool(report["request_id"])
            and self.coordinator.check_status == "ok"
            and report.get("installed_version") == self.installed_version
        )

    @property
    def in_progress(self):
        return self.update_status in ("pending", "installing")

    @property
    def update_percentage(self):
        if not self.in_progress:
            return None
        progress = self.report.get("progress")
        # At 95 the service has prepared everything and only swaps and restarts. It
        # cannot measure that, so show activity instead of a number that stands still.
        if type(progress) in (int, float) and 0 <= progress < 95:
            return progress
        return None

    @property
    def release_summary(self):
        ko = self.coordinator.hass.config.language == "ko"
        if (
            self.update_status == "failed"
            and self.last_update_error == "download_failed"
        ):
            if (
                self._install_window()
                and self.coordinator.can_update
                and self.latest_version
            ):
                return (
                    "이전 다운로드가 실패했습니다. 프록시 인터넷 연결을 확인하고 재생을 정지한 뒤 표시된 버전을 설치하세요."
                    if ko
                    else "The previous download failed. Check the proxy network, stop playback and install the displayed version."
                )
            return (
                "이전 다운로드가 실패했습니다. 프록시 연결을 확인하고 업데이트 확인을 누르세요."
                if ko
                else "The previous download failed. Check the proxy connection and check for updates."
            )
        if self.update_status == "rolled_back":
            if "error_code" in self.report and self.report["error_code"] is None:
                return (
                    "요청한 이전 버전으로 복구했습니다."
                    if ko
                    else "Rolled back to the requested version."
                )
            return (
                "이전 버전으로 복구됐습니다. 프록시에서 실패 원인을 확인하세요."
                if ko
                else "Rolled back. Check the failure on the proxy before retrying."
            )
        if self.update_status == "failed" or (
            self.update_status == "unknown" and not self.coordinator.update_stale
        ):
            return (
                "프록시에서 업데이트 결과와 설치 버전을 확인하세요."
                if ko
                else "Check the update result and installed version on the proxy."
            )
        if (
            self.report.get("latest_version")
            and not self.latest_version
            and not self.coordinator.update_stale
        ):
            return (
                "설치 버전을 확인하고 호환되는 HA 통합을 먼저 설치하세요."
                if ko
                else "Check installed versions and install a compatible HA integration first."
            )
        if self.coordinator.check_status == "failed":
            return (
                "최신 버전을 확인하지 못해 마지막 결과를 유지합니다. "
                "프록시의 인터넷 연결을 확인하고 새로고침하세요."
                if ko
                else "Could not check for a new version. The last result is kept. "
                "Check the proxy's internet connection, then refresh."
            )
        if (
            not self.coordinator.can_update
            and self.latest_version
            and self.version_is_newer(self.latest_version, self.installed_version)
        ):
            return (
                "프록시에서 bluadio update를 한 번 실행하세요. "
                "다음부터는 여기서 설치할 수 있습니다."
                if ko
                else "Run bluadio update on the proxy once. "
                "Later updates can be installed from here."
            )
        return None

    @property
    def supported_features(self):
        features = UpdateEntityFeature.PROGRESS
        if (
            self.coordinator.can_update
            and not self.coordinator.update_stale
            and self.latest_version
            and self._install_window()
        ):
            features |= UpdateEntityFeature.INSTALL
        return features

    def can_install(self, version):
        b = self.coordinator
        return (
            self.available
            and b.can_update
            and not b.update_stale
            and not self.sessions.closed
            and self.latest_version == version
            and version
            and self.version_is_newer(version, self.installed_version)
            and not b.data.get("maintenance", True)
            and not b.data["leases"]
            and not self.sessions.owners
            and self._install_window()
        )

    async def async_install(self, version, backup, **kwargs):
        b = self.coordinator
        target = self.latest_version if version is None else version
        if backup or self.installing or not self.can_install(target):
            raise BridgeError.translated("update_blocked")
        self.installing = True
        try:
            previous = self.sessions.updates.get(b.bridge_id)
            if previous:
                try:
                    result = await b.client.lookup(previous)
                except BridgeError:
                    raise BridgeError.translated("update_review") from None
                if (
                    result
                    and self.sessions.updates.get(b.bridge_id) == previous
                    and result.get("kind") == "update"
                    and result.get("status")
                    in ("failed", "cancelled", "succeeded", "rolled_back")
                ):
                    del self.sessions.updates[b.bridge_id]
                    await self.sessions.save()
                await b.async_refresh()
                raise BridgeError.translated("update_review")
            # A newer release can replace the cached asset under releases/latest.
            # A check is read-only. Never install a different version implicitly.
            prior_id = self.report.get("request_id")
            if self.report.get("checked_at"):
                await b.check_release()
                if (
                    b.check_status != "ok"
                    or self.report.get("request_id") != prior_id
                    or not self.can_install(target)
                    or self.sessions.updates.get(b.bridge_id)
                ):
                    raise BridgeError.translated("update_refresh")
            request_id = str(uuid4())
            self.sessions.updates[b.bridge_id] = request_id
            await self.sessions.save()
            # The offer or playback state may change while storage is busy.
            if (
                not self.can_install(target)
                or self.report.get("request_id") != prior_id
            ):
                del self.sessions.updates[b.bridge_id]
                await self.sessions.save()
                raise BridgeError.translated("update_blocked")
            try:
                receipt = await b.client.request(
                    "POST", "update", {"version": target, "request_id": request_id}
                )
            except BridgeError as err:
                if err.update_rejected:
                    self.sessions.updates.pop(b.bridge_id, None)
                    await self.sessions.save()
                    raise BridgeError.translated("update_blocked") from None
                raise BridgeError.translated("update_review") from None
            if not receipt or receipt.get("request_id") != request_id:
                raise BridgeError.translated("update_review")
            await b.async_refresh()
            if (
                not b.last_update_success
                or self.report.get("request_id") != request_id
                or self.update_status not in ("pending", "installing", "succeeded")
            ):
                raise BridgeError.translated("update_review")
        finally:
            self.installing = False
