"""Per-call announcement options for media_player.play_media."""

import voluptuous as vol

from .api import BridgeError


def whole_number(value):
    if type(value) is not int and (type(value) is not float or not value.is_integer()):
        raise vol.Invalid("Expected a whole number")
    return int(value)


_VALIDATE = vol.Schema(
    {
        "announcement_mode": vol.In(("pause", "duck")),
        "announcement_volume": vol.All(whole_number, vol.Range(min=0, max=100)),
        "duck_percent": vol.All(whole_number, vol.Range(min=0, max=100)),
        "fade_ms": vol.All(whole_number, vol.Range(min=0, max=2000)),
    },
    extra=vol.REMOVE_EXTRA,
)


def announcement_args(extra):
    """Translate HA percentages to proxy levels without storing them in the queue."""
    try:
        values = _VALIDATE(extra)
    except vol.Invalid as exc:
        raise BridgeError.translated("invalid_announcement_options") from exc
    args = {}
    if "announcement_volume" in values:
        args["announcement_volume"] = values["announcement_volume"] / 100
    if values.get("announcement_mode") == "duck":
        args.update(
            mode="duck",
            duck_ratio=values.get("duck_percent", 20) / 100,
            fade_ms=values.get("fade_ms", 300),
        )
    elif values.get("announcement_mode") == "pause" and "fade_ms" in values:
        args["fade_ms"] = values["fade_ms"]
    return args
