"""Confirm a first physical volume change for the current output only."""

from homeassistant.components.repairs import ConfirmRepairFlow

from .api import BridgeError


class VolumeConsent(ConfirmRepairFlow):
    """A form cannot authorize a later connection or playback session."""

    def __init__(self, switch):
        self.switch = switch
        self.approval = switch.pending_target if switch else None

    async def async_step_confirm(self, user_input=None):
        if not self.approval or self.switch.pending_target is not self.approval:
            return self.async_abort(reason="volume_changed")
        if user_input is None:
            return await super().async_step_confirm()
        try:
            await self.switch._change(True, approval=self.approval)
        except BridgeError:
            if (
                self.switch.pending_target is None
                or self.switch.pending_target is self.approval
            ):
                self.switch.clear_consent()
            return self.async_abort(reason="volume_changed")
        return self.async_create_entry(data={})


async def async_create_fix_flow(hass, issue_id, data):
    if not issue_id.startswith("volume_consent_") or not data:
        return ConfirmRepairFlow()
    entry = hass.config_entries.async_get_entry(data["entry"])
    sessions = getattr(entry, "runtime_data", None)
    switch = sessions.volume_switches.get(data["key"]) if sessions else None
    return VolumeConsent(switch if switch and switch.issue_id == issue_id else None)
