"""Unapproved routes never create players."""


async def test_no_implicit_approval(hass, mock_config_entry):
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    assert not hass.states.async_all("media_player")
