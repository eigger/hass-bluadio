"""Bridge version."""


async def test_version(hass, mock_config_entry):
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    (entity,) = hass.states.async_all("update")
    assert entity.attributes["installed_version"] == "0.1.0.dev0"
