"""The tank target's polled snapshot: acquisition time and unmodified values."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from pysensorlinx.sensorlinx import Temperature

from homeassistant.core import HomeAssistant
from homeassistant.util.unit_system import METRIC_SYSTEM

from custom_components.hbx_controls.coordinator import (
    ACQUIRED_KEY,
    HBXControlsDataUpdateCoordinator,
)
from custom_components.hbx_controls.number import HotTankTargetTemperature

from .conftest import MOCK_BUILDING_ID, MOCK_DEVICE_ID
from .test_coordinator import _make_mock_sensorlinx

T0 = datetime(2026, 12, 4, 23, 0, tzinfo=timezone.utc)


def _helper(min_f: float, max_f: float) -> AsyncMock:
    """A device helper whose every getter answers something plausible."""
    h = AsyncMock()
    values = {
        "get_temperatures": {}, "get_permanent_heat_demand": False,
        "get_permanent_cool_demand": False, "get_hvac_mode_priority": 0,
        "get_hot_tank_min_temp": Temperature(min_f, "F"),
        "get_hot_tank_max_temp": Temperature(max_f, "F"),
        "get_hot_tank_outdoor_reset": "off", "get_cold_tank_min_temp": 40.0,
        "get_cold_tank_max_temp": 55.0, "get_cold_tank_outdoor_reset": "off",
        "get_firmware_version": "1.0", "get_device_type": "ECO",
        "get_warm_weather_shutdown": "off", "get_cold_weather_shutdown": "off",
        "get_heatpump_stages_state": [], "get_backup_state": None,
        "get_stage_on_lag_time": 10, "get_stage_off_lag_time": 30,
        "get_rotate_cycles": "off", "get_rotate_time": "off",
        "get_off_staging": False, "get_backup_lag_time": 30,
        "get_backup_differential": 8.0, "get_hot_tank_differential": 4.0,
        "get_cold_tank_differential": 4.0, "get_backup_only_outdoor_temp": "off",
        "get_number_of_stages": 2, "get_backup_temp": "off",
        "get_wide_priority_differential": "off",
        "get_weather_shutdown_lag_time": 0, "get_two_stage_heat_pump": False,
        "get_heat_cool_switch_delay": 60, "get_backup_only_tank_temp": "off",
    }
    for name, value in values.items():
        setattr(h, name, AsyncMock(return_value=value))
    return h


class _Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


async def _poll(coordinator, helper, clock, request_s: float):
    """Run one poll; the device request takes request_s of clock time."""
    sl = _make_mock_sensorlinx(is_logged_in=True)
    devices = await sl.get_devices(MOCK_BUILDING_ID)

    async def slow_get_devices(*_a, **_k):
        clock.t += timedelta(seconds=request_s)
        return [dict(d) for d in devices]

    sl.get_devices = AsyncMock(side_effect=slow_get_devices)
    coordinator.sensorlinx = sl
    with patch("pysensorlinx.sensorlinx.SensorlinxDevice", return_value=helper), \
         patch("homeassistant.util.dt.utcnow", clock):
        data = await coordinator._async_update_data()
    coordinator.data = data
    return data


def _entity(hass, coordinator):
    hass.config.units = METRIC_SYSTEM
    device = coordinator.data["devices"][MOCK_DEVICE_ID]
    entity = HotTankTargetTemperature(coordinator, MOCK_DEVICE_ID, device, MOCK_BUILDING_ID)
    entity.hass = hass
    return entity


async def test_poll_straddling_a_deadline_is_dated_by_its_start(
    hass: HomeAssistant, mock_config_entry
):
    """A poll that starts before a deadline and completes after it is dated
    before the deadline: the acquisition time is taken when the device
    request starts, not when the poll completes."""
    coordinator = HBXControlsDataUpdateCoordinator(hass, mock_config_entry)
    clock = _Clock(T0)
    deadline = T0 + timedelta(seconds=30)
    await _poll(coordinator, _helper(82.0, 82.0), clock, request_s=90)

    snap = coordinator.data["devices"][MOCK_DEVICE_ID][ACQUIRED_KEY]
    assert snap["at"] == T0 < deadline
    assert coordinator.last_poll_ok == T0 + timedelta(seconds=90) > deadline
    attrs = _entity(hass, coordinator).extra_state_attributes
    assert attrs["data_acquired_at"] == T0.isoformat()
    assert (attrs["hot_tank_min_temp"], attrs["hot_tank_max_temp"]) == (27.8, 27.8)


async def test_optimistic_write_never_changes_the_snapshot(
    hass: HomeAssistant, mock_config_entry
):
    """A write shows at once in the state, but the attributes keep the
    polled values and their time until a poll reads the new ones."""
    coordinator = HBXControlsDataUpdateCoordinator(hass, mock_config_entry)
    coordinator.async_set_updated_data = lambda data: None
    clock = _Clock(T0)
    await _poll(coordinator, _helper(82.0, 82.0), clock, request_s=1)

    hot = Temperature(95.0, "F")
    coordinator.set_parameter_override(
        MOCK_DEVICE_ID,
        {"target_temperature_tank": 95.0, "hot_tank_min_temp": hot,
         "hot_tank_max_temp": hot},
    )
    entity = _entity(hass, coordinator)
    assert entity.native_value == 95.0               # optimistic state
    attrs = entity.extra_state_attributes
    assert (attrs["hot_tank_min_temp"], attrs["hot_tank_max_temp"]) == (27.8, 27.8)
    assert attrs["data_acquired_at"] == T0.isoformat()


async def test_poll_racing_an_override_reports_what_the_cloud_said(
    hass: HomeAssistant, mock_config_entry
):
    """A stale poll inside the override TTL: parameters keep the written
    value, the snapshot carries the cloud's (old) values with the new time."""
    coordinator = HBXControlsDataUpdateCoordinator(hass, mock_config_entry)
    coordinator.async_set_updated_data = lambda data: None
    clock = _Clock(T0)
    await _poll(coordinator, _helper(82.0, 82.0), clock, request_s=1)
    hot = Temperature(95.0, "F")
    coordinator.set_parameter_override(
        MOCK_DEVICE_ID, {"hot_tank_min_temp": hot, "hot_tank_max_temp": hot}
    )
    clock.t = T0 + timedelta(seconds=60)
    await _poll(coordinator, _helper(82.0, 95.0), clock, request_s=1)  # half applied

    device = coordinator.data["devices"][MOCK_DEVICE_ID]
    assert device["parameters"]["hot_tank_min_temp"] is hot     # override held
    attrs = _entity(hass, coordinator).extra_state_attributes
    assert (attrs["hot_tank_min_temp"], attrs["hot_tank_max_temp"]) == (27.8, 35.0)
    assert attrs["data_acquired_at"] == (T0 + timedelta(seconds=60)).isoformat()


async def test_failed_poll_keeps_the_previous_snapshot_time(
    hass: HomeAssistant, mock_config_entry
):
    """A failed poll publishes nothing new, so the time doesn't advance."""
    import pytest
    from homeassistant.helpers.update_coordinator import UpdateFailed

    coordinator = HBXControlsDataUpdateCoordinator(hass, mock_config_entry)
    clock = _Clock(T0)
    await _poll(coordinator, _helper(82.0, 82.0), clock, request_s=1)
    coordinator.sensorlinx.get_profile = AsyncMock(side_effect=Exception("down"))
    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()
    attrs = _entity(hass, coordinator).extra_state_attributes
    assert attrs["data_acquired_at"] == T0.isoformat()


async def test_relays_come_with_the_poll_they_were_read_in(
    hass: HomeAssistant, mock_config_entry
):
    """The stage relays and the backup are published inside the target's
    snapshot, with that poll's data_acquired_at: a reader gets both from
    one state object, never a new time with an older relay entity."""
    coordinator = HBXControlsDataUpdateCoordinator(hass, mock_config_entry)
    coordinator.async_set_updated_data = lambda data: None
    clock = _Clock(T0)
    helper = _helper(82.0, 82.0)
    helper.get_heatpump_stages_state = AsyncMock(return_value=[
        {"title": "Stage 1", "activated": True, "enabled": True},
        {"title": "Stage 2", "activated": False, "enabled": True}])
    helper.get_backup_state = AsyncMock(
        return_value={"title": "Backup", "activated": False, "enabled": True})
    await _poll(coordinator, helper, clock, request_s=5)
    attrs = _entity(hass, coordinator).extra_state_attributes
    assert attrs["polled_relays"] == {
        "stage_1": True, "stage_2": False, "backup": False}
    assert attrs["data_acquired_at"] == T0.isoformat()

    clock.t = T0 + timedelta(seconds=60)
    helper.get_heatpump_stages_state = AsyncMock(return_value=[
        {"title": "Stage 1", "activated": True},
        {"title": "Stage 2", "activated": True}])
    helper.get_backup_state = AsyncMock(return_value={"activated": "?"})
    await _poll(coordinator, helper, clock, request_s=5)
    attrs = _entity(hass, coordinator).extra_state_attributes
    assert attrs["polled_relays"] == {
        "stage_1": True, "stage_2": True, "backup": None}
    assert attrs["data_acquired_at"] == (T0 + timedelta(seconds=60)).isoformat()


async def test_unreadable_relays_are_none_not_off(
    hass: HomeAssistant, mock_config_entry
):
    coordinator = HBXControlsDataUpdateCoordinator(hass, mock_config_entry)
    coordinator.async_set_updated_data = lambda data: None
    helper = _helper(82.0, 82.0)
    helper.get_heatpump_stages_state = AsyncMock(
        return_value=[{"title": "Stage 1", "activated": None},
                      {"title": "Stage 2", "activated": 2}])
    helper.get_backup_state = AsyncMock(side_effect=Exception("cloud"))
    await _poll(coordinator, helper, _Clock(T0), request_s=1)
    attrs = _entity(hass, coordinator).extra_state_attributes
    assert attrs["polled_relays"] == {
        "stage_1": None, "stage_2": None, "backup": None}


def test_acquired_time_is_unrecorded():
    assert "data_acquired_at" in HotTankTargetTemperature._unrecorded_attributes


def _writer_entities(hass, coordinator):
    from custom_components.hbx_controls.number import (
        HotTankMaxTemperature,
        HotTankMinTemperature,
    )
    device = coordinator.data["devices"][MOCK_DEVICE_ID]
    out = []
    for cls in (HotTankMinTemperature, HotTankMaxTemperature):
        e = cls(coordinator, MOCK_DEVICE_ID, device, MOCK_BUILDING_ID)
        e.hass = hass
        out.append(e)
    return out


async def _ready(hass, mock_config_entry):
    coordinator = HBXControlsDataUpdateCoordinator(hass, mock_config_entry)
    coordinator.async_set_updated_data = lambda data: None
    coordinator.async_request_refresh = AsyncMock()
    clock = _Clock(T0)
    await _poll(coordinator, _helper(82.0, 82.0), clock, request_s=1)
    return coordinator, clock, _entity(hass, coordinator)


async def test_write_records_are_stamped_before_the_request_with_outcome(
    hass: HomeAssistant, mock_config_entry
):
    """Each write is recorded per kind before the cloud request goes out
    (HA clock, so a later snapshot can be compared on one clock), in
    flight (ok None) until the request returns, then ok True/False."""
    import pytest

    coordinator, clock, entity = await _ready(hass, mock_config_entry)
    attrs = entity.extra_state_attributes
    assert (attrs["last_target_write"], attrs["target_write_seq"]) == ({}, 0)

    seen = []
    writer = AsyncMock()

    async def slow_min(_t):
        seen.append(entity.extra_state_attributes["last_target_write"])
        clock.t += timedelta(seconds=20)          # request in flight

    writer.set_hot_tank_min_temp = AsyncMock(side_effect=slow_min)
    writer.set_hot_tank_max_temp = AsyncMock(side_effect=RuntimeError("cloud"))
    clock.t = T0 + timedelta(seconds=100)
    t100, t120 = clock.t.isoformat(), (clock.t + timedelta(seconds=20)).isoformat()
    with patch("custom_components.hbx_controls.number.SensorlinxDevice",
               return_value=writer), \
         patch("homeassistant.util.dt.utcnow", clock):
        with pytest.raises(RuntimeError):
            await entity.async_set_native_value(95.0)
        # while MIN was in flight: target and min stamped, outcome unknown
        assert seen == [{
            "target": {"seq": 1, "written_at": t100, "kind": "target",
                       "value": 35.0, "ok": None},
            "min": {"seq": 2, "written_at": t100, "kind": "min",
                    "value": 35.0, "ok": None},
        }]
        attrs = entity.extra_state_attributes
        assert attrs["target_write_seq"] == 3
        assert attrs["last_target_write"] == {
            "target": {"seq": 1, "written_at": t100, "kind": "target",
                       "value": 35.0, "ok": False},
            "min": {"seq": 2, "written_at": t100, "kind": "min",
                    "value": 35.0, "ok": True},
            "max": {"seq": 3, "written_at": t120, "kind": "max",
                    "value": 35.0, "ok": False},
        }

        writer.set_hot_tank_min_temp = AsyncMock()
        writer.set_hot_tank_max_temp = AsyncMock()
        for i, other in enumerate(_writer_entities(hass, coordinator)):
            clock.t = T0 + timedelta(seconds=200 + i)
            await other.async_set_native_value(90.0)
            kind = ("min", "max")[i]
            attrs = entity.extra_state_attributes
            assert attrs["target_write_seq"] == 4 + i
            assert attrs["last_target_write"][kind] == {
                "seq": 4 + i, "written_at": clock.t.isoformat(), "kind": kind,
                "value": 32.2, "ok": True,
            }
        # a min/max write on its own doesn't touch the pair record
        assert attrs["last_target_write"]["target"]["seq"] == 1


async def test_failed_restore_after_a_raise_leaves_no_normal_ack(
    hass: HomeAssistant, mock_config_entry
):
    """Raise to 35 accepted, then a restore to 27.8 rejected on MIN: the
    records say so per kind - no field carries an accepted 27.8."""
    import pytest

    coordinator, clock, entity = await _ready(hass, mock_config_entry)
    writer = AsyncMock()
    with patch("custom_components.hbx_controls.number.SensorlinxDevice",
               return_value=writer), \
         patch("homeassistant.util.dt.utcnow", clock):
        await entity.async_set_native_value(95.0)          # seq 1-3, ok
        writer.set_hot_tank_min_temp = AsyncMock(side_effect=RuntimeError("409"))
        clock.t = T0 + timedelta(seconds=60)
        with pytest.raises(RuntimeError):
            await entity.async_set_native_value(82.0)      # seq 4-5, failed
    w = entity.extra_state_attributes["last_target_write"]
    assert (w["target"]["seq"], w["target"]["value"], w["target"]["ok"]) == (4, 27.8, False)
    assert (w["min"]["seq"], w["min"]["value"], w["min"]["ok"]) == (5, 27.8, False)
    assert (w["max"]["seq"], w["max"]["value"], w["max"]["ok"]) == (3, 35.0, True)
    assert writer.set_hot_tank_max_temp.await_count == 1   # not attempted again


async def test_late_outcome_of_an_older_write_is_ignored(
    hass: HomeAssistant, mock_config_entry
):
    coordinator, clock, entity = await _ready(hass, mock_config_entry)
    with patch("homeassistant.util.dt.utcnow", clock):
        old = coordinator.begin_tank_write(MOCK_DEVICE_ID, "min", Temperature(95.0, "F"))
        new = coordinator.begin_tank_write(MOCK_DEVICE_ID, "min", Temperature(82.0, "F"))
        coordinator.end_tank_write(MOCK_DEVICE_ID, "min", old, True)
    rec = entity.extra_state_attributes["last_target_write"]["min"]
    assert (rec["seq"], rec["value"], rec["ok"]) == (new, 27.8, None)


async def test_write_records_are_per_device_and_survive_polls(
    hass: HomeAssistant, mock_config_entry
):
    coordinator = HBXControlsDataUpdateCoordinator(hass, mock_config_entry)
    clock = _Clock(T0)
    with patch("homeassistant.util.dt.utcnow", clock):
        coordinator.begin_tank_write("other-device", "min", Temperature(95.0, "F"))
    await _poll(coordinator, _helper(82.0, 82.0), clock, request_s=1)
    attrs = _entity(hass, coordinator).extra_state_attributes
    assert (attrs["last_target_write"], attrs["target_write_seq"]) == ({}, 0)
    stamp = clock.t
    with patch("homeassistant.util.dt.utcnow", clock):
        seq = coordinator.begin_tank_write(MOCK_DEVICE_ID, "max", Temperature(82.0, "F"))
        coordinator.end_tank_write(MOCK_DEVICE_ID, "max", seq, True)
    clock.t = T0 + timedelta(seconds=60)
    await _poll(coordinator, _helper(82.0, 82.0), clock, request_s=1)
    attrs = _entity(hass, coordinator).extra_state_attributes
    assert attrs["last_target_write"]["max"]["written_at"] == stamp.isoformat()
    assert attrs["last_target_write"]["max"]["ok"] is True
    assert attrs["target_write_seq"] == 1
