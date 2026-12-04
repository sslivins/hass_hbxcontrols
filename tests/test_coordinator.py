"""Tests for the HBX Controls coordinator."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.hbx_controls.coordinator import HBXControlsDataUpdateCoordinator

from .conftest import (
    MOCK_BUILDING_ID,
    MOCK_DEVICE_ID,
    MOCK_PASSWORD,
    MOCK_USERNAME,
    make_config_entry_data,
)


# ---------------------------------------------------------------------------
# Helper to build a mock SensorlinxDevice + Sensorlinx
# ---------------------------------------------------------------------------


def _make_mock_sensorlinx(
    profile: dict | None = None,
    buildings: list[dict] | None = None,
    devices: list[dict] | None = None,
    is_logged_in: bool = False,
):
    """Return a mocked Sensorlinx object for coordinator tests."""
    mock = AsyncMock()
    # is_logged_in is a plain bool property on the real class; the
    # coordinator's lazy-login path checks it before calling login().
    # AsyncMock would otherwise return a truthy mock and skip login.
    mock.is_logged_in = is_logged_in
    mock.login = AsyncMock()
    mock.get_profile = AsyncMock(
        return_value=profile if profile is not None else {"username": MOCK_USERNAME}
    )
    mock.get_buildings = AsyncMock(
        return_value=buildings if buildings is not None
        else [{"id": MOCK_BUILDING_ID, "name": "Test Building"}]
    )
    mock.get_devices = AsyncMock(
        return_value=devices if devices is not None
        else [
            {
                "id": MOCK_DEVICE_ID,
                "syncCode": MOCK_DEVICE_ID,
                "name": "Test ECO",
                "deviceType": "ECO",
            }
        ]
    )
    mock.close = AsyncMock()
    return mock


# ---------------------------------------------------------------------------
# Initialization tests
# ---------------------------------------------------------------------------


async def test_coordinator_init(hass: HomeAssistant, mock_config_entry):
    """Test coordinator initializes with correct scan interval."""
    coordinator = HBXControlsDataUpdateCoordinator(hass, mock_config_entry)
    assert coordinator.update_interval.total_seconds() == 300


async def test_coordinator_custom_scan_interval(hass: HomeAssistant):
    """Test coordinator respects custom scan interval from config."""
    entry = MagicMock()
    entry.data = make_config_entry_data(scan_interval=120)
    entry.options = {}

    coordinator = HBXControlsDataUpdateCoordinator(hass, entry)
    assert coordinator.update_interval.total_seconds() == 120


# ---------------------------------------------------------------------------
# _async_update_data tests
# ---------------------------------------------------------------------------


async def test_update_data_success(hass: HomeAssistant, mock_config_entry):
    """Test a successful data update returns profile, buildings, and devices."""
    coordinator = HBXControlsDataUpdateCoordinator(hass, mock_config_entry)
    mock_sl = _make_mock_sensorlinx()
    coordinator.sensorlinx = mock_sl

    # Mock SensorlinxDevice to return minimal parameter data
    mock_device_helper = AsyncMock()
    mock_device_helper.get_temperatures = AsyncMock(return_value={})
    mock_device_helper.get_permanent_heat_demand = AsyncMock(return_value=False)
    mock_device_helper.get_permanent_cool_demand = AsyncMock(return_value=False)
    mock_device_helper.get_hvac_mode_priority = AsyncMock(return_value=0)
    mock_device_helper.get_hot_tank_min_temp = AsyncMock(return_value=100.0)
    mock_device_helper.get_hot_tank_max_temp = AsyncMock(return_value=140.0)
    mock_device_helper.get_hot_tank_outdoor_reset = AsyncMock(return_value="off")
    mock_device_helper.get_cold_tank_min_temp = AsyncMock(return_value=40.0)
    mock_device_helper.get_cold_tank_max_temp = AsyncMock(return_value=55.0)
    mock_device_helper.get_cold_tank_outdoor_reset = AsyncMock(return_value="off")
    mock_device_helper.get_firmware_version = AsyncMock(return_value="1.0")
    mock_device_helper.get_device_type = AsyncMock(return_value="ECO")
    mock_device_helper.get_warm_weather_shutdown = AsyncMock(return_value="off")
    mock_device_helper.get_cold_weather_shutdown = AsyncMock(return_value="off")
    mock_device_helper.get_heatpump_stages_state = AsyncMock(return_value=[])
    mock_device_helper.get_backup_state = AsyncMock(return_value=None)
    mock_device_helper.get_stage_on_lag_time = AsyncMock(return_value=10)
    mock_device_helper.get_stage_off_lag_time = AsyncMock(return_value=30)
    mock_device_helper.get_rotate_cycles = AsyncMock(return_value="off")
    mock_device_helper.get_rotate_time = AsyncMock(return_value="off")
    mock_device_helper.get_off_staging = AsyncMock(return_value=False)
    mock_device_helper.get_backup_lag_time = AsyncMock(return_value="off")
    mock_device_helper.get_backup_differential = AsyncMock(return_value="off")
    mock_device_helper.get_hot_tank_differential = AsyncMock(return_value=4.0)
    mock_device_helper.get_cold_tank_differential = AsyncMock(return_value=4.0)
    mock_device_helper.get_backup_only_outdoor_temp = AsyncMock(return_value="off")
    mock_device_helper.get_number_of_stages = AsyncMock(return_value=2)
    mock_device_helper.get_backup_temp = AsyncMock(return_value="off")
    mock_device_helper.get_wide_priority_differential = AsyncMock(return_value="off")
    mock_device_helper.get_weather_shutdown_lag_time = AsyncMock(return_value=0)
    mock_device_helper.get_two_stage_heat_pump = AsyncMock(return_value=False)
    mock_device_helper.get_heat_cool_switch_delay = AsyncMock(return_value=60)
    mock_device_helper.get_backup_only_tank_temp = AsyncMock(return_value="off")

    with patch(
        "pysensorlinx.sensorlinx.SensorlinxDevice",
        return_value=mock_device_helper,
    ):
        result = await coordinator._async_update_data()

    assert "profile" in result
    assert "buildings" in result
    assert "devices" in result
    assert MOCK_DEVICE_ID in result["devices"]
    assert "parameters" in result["devices"][MOCK_DEVICE_ID]

    mock_sl.login.assert_called_once_with(MOCK_USERNAME, MOCK_PASSWORD)
    mock_sl.get_profile.assert_called_once()
    mock_sl.get_buildings.assert_called_once()
    # a successful poll is time-stamped (target entity's last_poll)
    assert coordinator.last_poll_ok is not None


async def test_update_data_profile_none_is_transient(hass: HomeAssistant, mock_config_entry):
    """Test UpdateFailed (not ConfigEntryAuthFailed) is raised when profile is None.

    `pysensorlinx.get_profile()` returns None on transient failures
    (timeout, 5xx, network blip). Forcing reauth here would boot users
    out of the integration on every blip.
    """
    coordinator = HBXControlsDataUpdateCoordinator(hass, mock_config_entry)
    mock_sl = _make_mock_sensorlinx(profile=None)
    mock_sl.get_profile = AsyncMock(return_value=None)
    coordinator.sensorlinx = mock_sl

    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()


async def test_update_data_api_error(hass: HomeAssistant, mock_config_entry):
    """Test UpdateFailed is raised on API errors."""
    coordinator = HBXControlsDataUpdateCoordinator(hass, mock_config_entry)
    mock_sl = _make_mock_sensorlinx()
    mock_sl.login = AsyncMock(side_effect=Exception("Connection refused"))
    coordinator.sensorlinx = mock_sl

    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()
    assert coordinator.last_poll_ok is None   # a failed poll isn't current


async def test_update_data_no_buildings(hass: HomeAssistant, mock_config_entry):
    """Test update succeeds with no buildings (empty device list)."""
    coordinator = HBXControlsDataUpdateCoordinator(hass, mock_config_entry)
    mock_sl = _make_mock_sensorlinx(buildings=[])
    coordinator.sensorlinx = mock_sl

    result = await coordinator._async_update_data()

    assert result["devices"] == {}
    assert result["buildings"] == []


async def test_update_data_no_devices_in_building(hass: HomeAssistant, mock_config_entry):
    """Test update handles buildings with no devices."""
    coordinator = HBXControlsDataUpdateCoordinator(hass, mock_config_entry)
    mock_sl = _make_mock_sensorlinx(devices=[])
    mock_sl.get_devices = AsyncMock(return_value=[])
    coordinator.sensorlinx = mock_sl

    result = await coordinator._async_update_data()

    assert result["devices"] == {}


async def test_coordinator_shutdown(hass: HomeAssistant, mock_config_entry):
    """Test shutdown closes the sensorlinx connection."""
    coordinator = HBXControlsDataUpdateCoordinator(hass, mock_config_entry)
    mock_sl = _make_mock_sensorlinx()
    coordinator.sensorlinx = mock_sl

    await coordinator.async_shutdown()

    mock_sl.close.assert_called_once()


async def test_update_data_device_uses_sync_code(hass: HomeAssistant, mock_config_entry):
    """Test that device_id prefers syncCode over id."""
    coordinator = HBXControlsDataUpdateCoordinator(hass, mock_config_entry)
    devices = [{"id": "fallback_id", "syncCode": "SYNC123", "name": "Test"}]
    mock_sl = _make_mock_sensorlinx(devices=devices)
    coordinator.sensorlinx = mock_sl

    mock_device_helper = AsyncMock()
    mock_device_helper.get_temperatures = AsyncMock(return_value={})
    # Set all other methods to raise so they're silently skipped
    for attr in dir(mock_device_helper):
        if attr.startswith("get_") and attr != "get_temperatures":
            setattr(mock_device_helper, attr, AsyncMock(side_effect=Exception("skip")))

    with patch(
        "pysensorlinx.sensorlinx.SensorlinxDevice",
        return_value=mock_device_helper,
    ):
        result = await coordinator._async_update_data()

    # syncCode should be used as key
    assert "SYNC123" in result["devices"]
    assert "fallback_id" not in result["devices"]


async def test_update_data_device_falls_back_to_id(hass: HomeAssistant, mock_config_entry):
    """Test that device_id falls back to id when syncCode is missing."""
    coordinator = HBXControlsDataUpdateCoordinator(hass, mock_config_entry)
    devices = [{"id": "device_99", "name": "Test"}]
    mock_sl = _make_mock_sensorlinx(devices=devices)
    coordinator.sensorlinx = mock_sl

    mock_device_helper = AsyncMock()
    mock_device_helper.get_temperatures = AsyncMock(return_value={})
    for attr in dir(mock_device_helper):
        if attr.startswith("get_") and attr != "get_temperatures":
            setattr(mock_device_helper, attr, AsyncMock(side_effect=Exception("skip")))

    with patch(
        "pysensorlinx.sensorlinx.SensorlinxDevice",
        return_value=mock_device_helper,
    ):
        result = await coordinator._async_update_data()

    assert "device_99" in result["devices"]


# ---------------------------------------------------------------------------
# Login resilience tests (PR #login-resilience)
# ---------------------------------------------------------------------------


async def test_update_data_skips_login_when_already_logged_in(
    hass: HomeAssistant, mock_config_entry
):
    """Lazy login: subsequent polls should not re-authenticate."""
    coordinator = HBXControlsDataUpdateCoordinator(hass, mock_config_entry)
    mock_sl = _make_mock_sensorlinx(is_logged_in=True)
    coordinator.sensorlinx = mock_sl

    await coordinator._async_update_data()

    mock_sl.login.assert_not_called()
    mock_sl.get_profile.assert_called_once()


async def test_update_data_logs_in_when_not_authenticated(
    hass: HomeAssistant, mock_config_entry
):
    """First poll (or post-failure) must call login()."""
    coordinator = HBXControlsDataUpdateCoordinator(hass, mock_config_entry)
    mock_sl = _make_mock_sensorlinx(is_logged_in=False)
    coordinator.sensorlinx = mock_sl

    await coordinator._async_update_data()

    mock_sl.login.assert_called_once_with(MOCK_USERNAME, MOCK_PASSWORD)


async def test_update_data_invalid_credentials_triggers_reauth(
    hass: HomeAssistant, mock_config_entry
):
    """InvalidCredentialsError from login() must surface as ConfigEntryAuthFailed."""
    from pysensorlinx import InvalidCredentialsError

    coordinator = HBXControlsDataUpdateCoordinator(hass, mock_config_entry)
    mock_sl = _make_mock_sensorlinx()
    mock_sl.login = AsyncMock(side_effect=InvalidCredentialsError("bad password"))
    coordinator.sensorlinx = mock_sl

    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_update_data()


async def test_update_data_invalid_credentials_from_data_call(
    hass: HomeAssistant, mock_config_entry
):
    """A 401-driven InvalidCredentialsError mid-poll must also surface as auth-failed."""
    from pysensorlinx import InvalidCredentialsError

    coordinator = HBXControlsDataUpdateCoordinator(hass, mock_config_entry)
    mock_sl = _make_mock_sensorlinx(is_logged_in=True)
    mock_sl.get_profile = AsyncMock(side_effect=InvalidCredentialsError("token revoked"))
    coordinator.sensorlinx = mock_sl

    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_update_data()


async def test_update_data_login_timeout_is_transient(
    hass: HomeAssistant, mock_config_entry
):
    """LoginTimeoutError must become UpdateFailed (not ConfigEntryAuthFailed)."""
    from pysensorlinx import LoginTimeoutError

    coordinator = HBXControlsDataUpdateCoordinator(hass, mock_config_entry)
    mock_sl = _make_mock_sensorlinx()
    mock_sl.login = AsyncMock(side_effect=LoginTimeoutError("timed out"))
    coordinator.sensorlinx = mock_sl

    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()
    # Defensive close so the next cycle starts clean.
    mock_sl.close.assert_called_once()


async def test_update_data_login_error_is_transient(
    hass: HomeAssistant, mock_config_entry
):
    """LoginError (server 5xx etc.) must become UpdateFailed."""
    from pysensorlinx import LoginError

    coordinator = HBXControlsDataUpdateCoordinator(hass, mock_config_entry)
    mock_sl = _make_mock_sensorlinx()
    mock_sl.login = AsyncMock(side_effect=LoginError("502 bad gateway"))
    coordinator.sensorlinx = mock_sl

    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()
    mock_sl.close.assert_called_once()


async def test_update_data_recovers_on_next_cycle(
    hass: HomeAssistant, mock_config_entry
):
    """After a transient login failure, the next cycle should succeed."""
    from pysensorlinx import LoginTimeoutError

    coordinator = HBXControlsDataUpdateCoordinator(hass, mock_config_entry)
    mock_sl = _make_mock_sensorlinx()
    mock_sl.login = AsyncMock(side_effect=[LoginTimeoutError("t/o"), None])
    coordinator.sensorlinx = mock_sl

    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()

    # Second cycle: simulate library having cleaned up; not yet logged in.
    mock_sl.is_logged_in = False
    result = await coordinator._async_update_data()
    assert "profile" in result
    assert mock_sl.login.call_count == 2


# ---------------------------------------------------------------------------
# THM / ZON dispatch + via_device wiring (PR feat/thm-zon-beta)
# ---------------------------------------------------------------------------


async def test_thm_zon_dispatch_skips_eco_calls(
    hass: HomeAssistant, mock_config_entry
):
    """
    THM/ZON devices must use the new device_for() factory and skip the
    ECO-specific extractor entirely (no log spam, no useless API hits).
    Child THMs must point back at their parent ZON via via_device_id.
    """
    coordinator = HBXControlsDataUpdateCoordinator(hass, mock_config_entry)
    devices = [
        {
            "id": "thm-1", "syncCode": "THMABC", "name": "Garage",
            "deviceType": "THM", "firmVer": 1.22,
        },
        {
            "id": "zon-1", "syncCode": "ZONXYZ", "name": "AZON-0224",
            "deviceType": "ZON", "firmVer": 1.32,
            "thmInfo": ["THMABC", "", None],
        },
    ]
    mock_sl = _make_mock_sensorlinx(devices=devices)
    coordinator.sensorlinx = mock_sl

    from pysensorlinx import ThmDevice, ZonDevice

    thm_helper = AsyncMock(spec=ThmDevice)
    thm_helper.get_firmware_version = AsyncMock(return_value="1.22")
    thm_helper.get_thermostat_sync_codes = AsyncMock(
        side_effect=AttributeError("THM has no thermostat_sync_codes"),
    )

    zon_helper = AsyncMock(spec=ZonDevice)
    zon_helper.get_firmware_version = AsyncMock(return_value="1.32")
    zon_helper.get_thermostat_sync_codes = AsyncMock(return_value=["THMABC"])
    zon_helper.get_relays = AsyncMock(return_value=[False] * 16)
    zon_helper.get_relay_types = AsyncMock(return_value=[0] * 16)
    zon_helper.get_zone_id = AsyncMock(return_value=1)
    zon_helper.get_app_button = AsyncMock(return_value={})
    zon_helper.get_aux_setpoint = AsyncMock(return_value={})

    def _device_for(sl, building_id, dev):
        return zon_helper if (dev.get("deviceType") or "").upper() == "ZON" else thm_helper

    with patch(
        "custom_components.hbx_controls.coordinator.device_for",
        side_effect=_device_for,
    ):
        result = await coordinator._async_update_data()

    assert "THMABC" in result["devices"]
    assert "ZONXYZ" in result["devices"]

    thm = result["devices"]["THMABC"]
    zon = result["devices"]["ZONXYZ"]

    # via_device wiring: child THM points to parent ZON.
    assert thm.get("via_device_id") == "ZONXYZ"
    assert zon.get("via_device_id") is None

    # ECO-specific calls must NOT have been issued on either helper.
    assert not thm_helper.get_hot_tank_differential.called
    assert not thm_helper.get_dhw_state.called
    assert not zon_helper.get_hot_tank_differential.called

    # Diagnostic params populated regardless of device type.
    assert thm["parameters"]["device_type"] == "THM"
    assert zon["parameters"]["device_type"] == "ZON"
    assert zon["parameters"]["thermostat_sync_codes"] == ["THMABC"]


class _SimulatedNetworkError(Exception):
    """Stand-in for any non-auth runtime exception (TimeoutError,
    aiohttp.ClientError, JSONDecodeError, etc.) that pysensorlinx may
    surface when its broad-except path doesn't fire."""


@pytest.mark.parametrize(
    "scenario",
    [
        # (description, mutator)
        # Each mutator takes the mock_sl and breaks one thing transiently.
        pytest.param(
            ("get_profile returns None", lambda m: setattr(m, "get_profile", AsyncMock(return_value=None))),
            id="profile-none",
        ),
        pytest.param(
            ("get_profile returns empty dict", lambda m: setattr(m, "get_profile", AsyncMock(return_value={}))),
            id="profile-empty-dict",
        ),
        pytest.param(
            ("get_profile raises generic Exception",
             lambda m: setattr(m, "get_profile", AsyncMock(side_effect=_SimulatedNetworkError("boom")))),
            id="profile-network-error",
        ),
        pytest.param(
            ("get_profile raises TimeoutError",
             lambda m: setattr(m, "get_profile", AsyncMock(side_effect=TimeoutError("read timed out")))),
            id="profile-timeout",
        ),
        pytest.param(
            ("get_buildings raises generic Exception",
             lambda m: setattr(m, "get_buildings", AsyncMock(side_effect=_SimulatedNetworkError("502 bad gateway")))),
            id="buildings-network-error",
        ),
        pytest.param(
            ("login raises generic Exception",
             lambda m: setattr(m, "login", AsyncMock(side_effect=_SimulatedNetworkError("connection refused")))),
            id="login-connection-refused",
        ),
        pytest.param(
            ("login raises TimeoutError",
             lambda m: setattr(m, "login", AsyncMock(side_effect=TimeoutError("connect timed out")))),
            id="login-timeout-error",
        ),
    ],
)
async def test_transient_failures_never_trigger_reauth(
    hass: HomeAssistant, mock_config_entry, scenario
):
    """All transient backend failures must surface as UpdateFailed, never as
    ConfigEntryAuthFailed. ConfigEntryAuthFailed is reserved for actual
    credential rejection (covered by separate tests below).
    """
    description, mutate = scenario
    coordinator = HBXControlsDataUpdateCoordinator(hass, mock_config_entry)
    mock_sl = _make_mock_sensorlinx()
    mutate(mock_sl)
    coordinator.sensorlinx = mock_sl

    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()

    # Hard guarantee: whatever happened, it MUST NOT be a reauth trigger.
    # We assert this explicitly because pytest.raises(UpdateFailed) would
    # also accept ConfigEntryAuthFailed in the future if someone made it
    # a subclass — and HA''s reauth-flow contract depends on the exact
    # exception type, not just the name.
    try:
        await coordinator._async_update_data()
    except ConfigEntryAuthFailed as exc:  # pragma: no cover — regression
        pytest.fail(
            f"Scenario '{description}' raised ConfigEntryAuthFailed "
            f"({exc!r}); this would force users into the reauth flow on "
            f"a transient failure. Map it to UpdateFailed instead."
        )
    except UpdateFailed:
        pass
    except Exception:  # noqa: BLE001 — also fine, just shouldn''t be reauth
        pass


async def test_only_invalid_credentials_at_login_triggers_reauth(
    hass: HomeAssistant, mock_config_entry
):
    """Pin the positive case: InvalidCredentialsError at login DOES trigger
    reauth. Paired with the transient-failures regression guard above so
    we''ve got both directions covered.
    """
    from pysensorlinx import InvalidCredentialsError

    coordinator = HBXControlsDataUpdateCoordinator(hass, mock_config_entry)
    mock_sl = _make_mock_sensorlinx(is_logged_in=False)
    mock_sl.login = AsyncMock(side_effect=InvalidCredentialsError("bad password"))
    coordinator.sensorlinx = mock_sl

    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_update_data()


async def test_only_invalid_credentials_mid_session_triggers_reauth(
    hass: HomeAssistant, mock_config_entry
):
    """Pin the positive case: a 401 surfaced as InvalidCredentialsError
    from get_profile (token revoked) DOES trigger reauth.
    """
    from pysensorlinx import InvalidCredentialsError

    coordinator = HBXControlsDataUpdateCoordinator(hass, mock_config_entry)
    mock_sl = _make_mock_sensorlinx(is_logged_in=True)
    mock_sl.get_profile = AsyncMock(side_effect=InvalidCredentialsError("token revoked"))
    coordinator.sensorlinx = mock_sl

    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_update_data()
