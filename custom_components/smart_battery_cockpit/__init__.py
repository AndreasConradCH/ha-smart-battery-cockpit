"""Smart Battery Cockpit integration for Home Assistant."""

from __future__ import annotations

import logging
import os
from typing import Any

from homeassistant.components import frontend, panel_custom
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED, EVENT_STATE_CHANGED, Platform
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_time_change

from .const import (
    CONF_EXCLUDE_RECHARGEABLE,
    CONF_EXCLUDED_ENTITIES,
    CONF_JUMP_THRESHOLD,
    CONF_LOW_BATTERY_THRESHOLD,
    CONF_NOTIFY_LOW_BATTERY,
    CONF_NOTIFY_SERVICE,
    CONF_ROUNDTRIP_HOUR,
    CONF_SHOW_SIDEBAR,
    CONF_VOLTAGE_UNIT,
    DB_FILENAME,
    DEFAULT_EXCLUDE_RECHARGEABLE,
    DEFAULT_EXCLUDED_ENTITIES,
    DEFAULT_JUMP_THRESHOLD,
    DEFAULT_LOW_BATTERY_THRESHOLD,
    DEFAULT_MIN_NEW_LEVEL,
    DEFAULT_NOTIFY_LOW_BATTERY,
    DEFAULT_NOTIFY_SERVICE,
    DEFAULT_ROUNDTRIP_HOUR,
    DEFAULT_SHOW_SIDEBAR,
    DEFAULT_VOLTAGE_UNIT,
    DOMAIN,
    PANEL_ICON,
    PANEL_TITLE,
    PANEL_URL_PATH,
    SIGNAL_DATA_UPDATED,
    STATIC_URL_PATH,
)
from .database import (
    BatteryDatabase,
    infer_battery_type,
    is_rechargeable_device,
    parse_float,
)
from .websocket_api import async_register_websocket_api

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.SENSOR]

_NON_BATTERY_VOLTAGE_KEYWORDS = (
    "panel",
    "solar",
    "pv_",
    "_pv",
    "grid",
    "mains",
    "ac_",
    "_ac",
    "load_",
    "input_",
    "output_",
    "usb_",
    "charger_",
    "line_",
    "phase_",
)


def _voltage_entity_priority(entity_id: str) -> int:
    """Rank candidate voltage sensors on a device (higher = better battery voltage match, 0 = ignore)."""
    low = entity_id.lower()
    if "voltage" not in low and "spannung" not in low:
        return 0
    if any(kw in low for kw in _NON_BATTERY_VOLTAGE_KEYWORDS):
        return 0
    if "battery" in low or "batterie" in low or "batt" in low:
        return 3
    if "operating_voltage" in low:
        return 2
    return 1


class SmartBatteryManager:
    """Coordinates Home Assistant state collection, SQLite persistence, and notifications."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        db_path = hass.config.path(DB_FILENAME)
        self.db = BatteryDatabase(db_path)
        self._unsubs: list[Any] = []
        self._suppress_reload = False

    @property
    def notify_service(self) -> str:
        return self.entry.options.get(CONF_NOTIFY_SERVICE, DEFAULT_NOTIFY_SERVICE)

    @property
    def roundtrip_hour(self) -> int:
        return int(self.entry.options.get(CONF_ROUNDTRIP_HOUR, DEFAULT_ROUNDTRIP_HOUR))

    @property
    def jump_threshold(self) -> float:
        return float(self.entry.options.get(CONF_JUMP_THRESHOLD, DEFAULT_JUMP_THRESHOLD))

    @property
    def exclude_rechargeable(self) -> bool:
        return bool(
            self.entry.options.get(CONF_EXCLUDE_RECHARGEABLE, DEFAULT_EXCLUDE_RECHARGEABLE)
        )

    @property
    def excluded_entities(self) -> set[str]:
        return set(self.entry.options.get(CONF_EXCLUDED_ENTITIES, DEFAULT_EXCLUDED_ENTITIES))

    @property
    def low_battery_threshold(self) -> float:
        return float(
            self.entry.options.get(CONF_LOW_BATTERY_THRESHOLD, DEFAULT_LOW_BATTERY_THRESHOLD)
        )

    @property
    def notify_low_battery(self) -> bool:
        return bool(
            self.entry.options.get(CONF_NOTIFY_LOW_BATTERY, DEFAULT_NOTIFY_LOW_BATTERY)
        )

    @property
    def voltage_unit(self) -> str:
        return str(self.entry.options.get(CONF_VOLTAGE_UNIT, DEFAULT_VOLTAGE_UNIT))

    def _collect_snapshots(self) -> list[dict[str, Any]]:
        """Collect all battery percentage sensors and matching voltage/area/device metadata."""
        ent_reg = er.async_get(self.hass)
        dev_reg = dr.async_get(self.hass)
        area_reg = ar.async_get(self.hass)

        # Index voltage and battery-type entities by device_id (preferring explicit battery_voltage over panel/grid voltage)
        volt_by_dev: dict[str, tuple[int, str]] = {}
        type_by_dev: dict[str, str] = {}
        for entity_entry in ent_reg.entities.values():
            if not entity_entry.device_id or entity_entry.disabled:
                continue
            eid = entity_entry.entity_id
            if not eid.startswith("sensor."):
                continue
            low_eid = eid.lower()
            v_prio = _voltage_entity_priority(low_eid)
            if v_prio > 0:
                prev = volt_by_dev.get(entity_entry.device_id)
                if prev is None or v_prio > prev[0]:
                    volt_by_dev[entity_entry.device_id] = (v_prio, eid)
            elif "battery_type" in low_eid or "batterietyp" in low_eid:
                type_by_dev[entity_entry.device_id] = eid

        excluded = self.excluded_entities
        seen_device_ids: set[str] = set()
        snapshots: list[dict[str, Any]] = []
        for state in self.hass.states.async_all("sensor"):
            eid = state.entity_id
            if eid in excluded:
                continue

            attrs = state.attributes
            dc = attrs.get("device_class")
            unit = attrs.get("unit_of_measurement")
            if not (
                dc == "battery"
                or (unit == "%" and ("battery" in eid or "batterie" in eid))
            ):
                continue

            e_entry = ent_reg.async_get(eid)
            if e_entry and (e_entry.disabled or e_entry.hidden_by is not None):
                continue
            dev_id = e_entry.device_id if e_entry else None
            if dev_id:
                seen_device_ids.add(dev_id)
            dev = dev_reg.async_get(dev_id) if dev_id else None
            platform = e_entry.platform if e_entry else ""

            raw_fn = attrs.get("friendly_name", eid)
            clean_fn = (
                raw_fn.replace(" Batterie", "")
                .replace(" Battery", "")
                .replace(" battery", "")
                .replace(" batterie", "")
                .strip()
            )
            dev_name = (dev.name_by_user or dev.name) if dev else clean_fn
            mfg = (dev.manufacturer or "") if dev else ""
            model = (dev.model or "") if dev else ""

            if self.exclude_rechargeable and is_rechargeable_device(
                eid, dev_name, mfg, model, platform
            ):
                continue

            area_id = (e_entry.area_id if e_entry else None) or (
                dev.area_id if dev else None
            )
            area = area_reg.async_get_area(area_id) if area_id else None
            room = area.name if area else "Home"

            volt_pair = volt_by_dev.get(dev_id) if dev_id else None
            volt_eid = volt_pair[1] if volt_pair else None
            volt_mv = None
            if volt_eid:
                v_state = self.hass.states.get(volt_eid)
                if v_state:
                    v_raw = parse_float(v_state.state)
                    v_unit = v_state.attributes.get("unit_of_measurement", "mV")
                    if v_raw is not None:
                        volt_mv = v_raw * 1000.0 if v_unit == "V" else v_raw

            # Pick up explicit battery type from Battery Notes attributes or sibling battery_type sensor
            explicit_type = None
            bn_type = attrs.get("battery_type")
            bn_qty = attrs.get("battery_quantity")
            if bn_type and str(bn_type) not in ("unknown", "unavailable", "None", ""):
                explicit_type = f"{bn_qty}× {bn_type}" if bn_qty else str(bn_type)
            else:
                type_eid = type_by_dev.get(dev_id) if dev_id else None
                if type_eid:
                    t_state = self.hass.states.get(type_eid)
                    if t_state:
                        explicit_type = t_state.state

            btype = infer_battery_type(eid, model, mfg, explicit_type)
            pct = parse_float(state.state)

            snapshots.append(
                {
                    "entity_id": eid,
                    "friendly_name": dev_name,
                    "room": room,
                    "manufacturer": mfg,
                    "model": model,
                    "battery_type": btype,
                    "voltage_entity_id": volt_eid,
                    "battery_pct": pct,
                    "voltage_mv": volt_mv,
                    "is_binary": False,
                }
            )

        # Fallback: binary_sensor (device_class == "battery", e.g. Homematic Classic LOWBAT)
        # Only included when the device does not already have a percentage battery sensor.
        for state in self.hass.states.async_all("binary_sensor"):
            eid = state.entity_id
            if eid in excluded:
                continue
            attrs = state.attributes
            if attrs.get("device_class") != "battery":
                continue

            e_entry = ent_reg.async_get(eid)
            if e_entry and (e_entry.disabled or e_entry.hidden_by is not None):
                continue
            dev_id = e_entry.device_id if e_entry else None
            if dev_id and dev_id in seen_device_ids:
                continue
            dev = dev_reg.async_get(dev_id) if dev_id else None
            platform = e_entry.platform if e_entry else ""

            raw_fn = attrs.get("friendly_name", eid)
            clean_fn = (
                raw_fn.replace(" Battery", "")
                .replace(" Batterie", "")
                .replace(" battery", "")
                .replace(" batterie", "")
                .strip()
            )
            dev_name = (dev.name_by_user or dev.name) if dev else clean_fn
            mfg = (dev.manufacturer or "") if dev else ""
            model = (dev.model or attrs.get("model") or "") if dev else str(attrs.get("model") or "")

            if self.exclude_rechargeable and is_rechargeable_device(
                eid, dev_name, mfg, model, platform
            ):
                continue

            area_id = (e_entry.area_id if e_entry else None) or (
                dev.area_id if dev else None
            )
            area = area_reg.async_get_area(area_id) if area_id else None
            room = area.name if area else "Home"

            volt_pair = volt_by_dev.get(dev_id) if dev_id else None
            volt_eid = volt_pair[1] if volt_pair else None
            volt_mv = None
            if volt_eid:
                v_state = self.hass.states.get(volt_eid)
                if v_state:
                    v_raw = parse_float(v_state.state)
                    v_unit = v_state.attributes.get("unit_of_measurement", "mV")
                    if v_raw is not None:
                        volt_mv = v_raw * 1000.0 if v_unit == "V" else v_raw

            explicit_type = None
            type_eid = type_by_dev.get(dev_id) if dev_id else None
            if type_eid:
                t_state = self.hass.states.get(type_eid)
                if t_state:
                    explicit_type = t_state.state

            btype = infer_battery_type(eid, model, mfg, explicit_type)
            if state.state == "on":
                pct = 10.0  # Low battery
            elif state.state == "off":
                pct = 100.0  # Normal / OK
            else:
                pct = None

            snapshots.append(
                {
                    "entity_id": eid,
                    "friendly_name": dev_name,
                    "room": room,
                    "manufacturer": mfg,
                    "model": model,
                    "battery_type": btype,
                    "voltage_entity_id": volt_eid,
                    "battery_pct": pct,
                    "voltage_mv": volt_mv,
                    "is_binary": True,
                }
            )

        return snapshots

    def _get_removable_entity_ids(self) -> set[str]:
        """Return entity_ids that are explicitly excluded, disabled, hidden, or deleted from HA."""
        ent_reg = er.async_get(self.hass)
        removable = set(self.excluded_entities)
        for entity_entry in ent_reg.entities.values():
            if entity_entry.disabled or entity_entry.hidden_by is not None:
                removable.add(entity_entry.entity_id)
        return removable

    async def async_run_roundtrip(self, _now: Any = None, *, notify_low: bool = False) -> None:
        """Run daily round-trip snapshot and notify on newly detected jumps & low batteries."""
        snapshots = self._collect_snapshots()
        removable = self._get_removable_entity_ids()
        jumps = await self.hass.async_add_executor_job(
            self.db.sync_devices_and_roundtrip,
            snapshots,
            self.jump_threshold,
            True,
            removable,
        )
        for jump in jumps:
            await self.async_send_swap_question(jump)
        if notify_low and self.notify_low_battery:
            await self.async_send_low_battery_alert()
        async_dispatcher_send(self.hass, SIGNAL_DATA_UPDATED)

    async def _async_scheduled_roundtrip(self, _now: Any = None) -> None:
        """Daily scheduled round-trip callback (includes low-battery summary notification)."""
        await self.async_run_roundtrip(_now, notify_low=True)

    async def async_send_low_battery_alert(self) -> None:
        """Send a consolidated low-battery alert for all devices at or below the threshold."""
        data = await self.async_get_data()
        low = [
            d
            for d in data.get("devices", [])
            if d.get("last_level") is not None
            and d["last_level"] <= self.low_battery_threshold
        ]
        if not low:
            return

        lines = []
        for d in low[:12]:
            lvl_str = "LOW" if d.get("is_binary") else f"{round(d['last_level'])}%"
            lines.append(f"- {d['friendly_name']} ({lvl_str}, {d.get('battery_type', 'Battery')})")
        if len(low) > 12:
            lines.append(f"... and {len(low) - 12} more")
        title = f"🪫 {len(low)} Low Battery Alert{'s' if len(low) > 1 else ''}"
        summary_text = "\n".join(lines)

        await self.hass.services.async_call(
            "persistent_notification",
            "create",
            {
                "notification_id": "sbc_low_battery_summary",
                "title": title,
                "message": f"{summary_text}\n\nOpen **[Battery Cockpit](/{PANEL_URL_PATH})** for details.",
            },
            blocking=False,
        )

        if self.notify_service and "." in self.notify_service:
            domain, service = self.notify_service.split(".", 1)
            try:
                await self.hass.services.async_call(
                    domain,
                    service,
                    {
                        "title": title,
                        "message": summary_text,
                        "data": {"tag": "sbc_low_battery_summary"},
                    },
                    blocking=False,
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Could not send low-battery alert via %s: %s", self.notify_service, err)

    async def async_get_data(self) -> dict[str, Any]:
        """Return full dashboard data from SQLite, including options metadata."""
        data = await self.hass.async_add_executor_job(
            self.db.get_dashboard_data, self.low_battery_threshold
        )
        data["excluded_entities"] = sorted(self.excluded_entities)
        data["voltage_unit"] = self.voltage_unit
        data["low_battery_threshold"] = self.low_battery_threshold
        return data

    async def async_set_battery_type(self, entity_id: str, battery_type: str) -> None:
        """Save a custom battery type override for a device."""
        await self.hass.async_add_executor_job(
            self.db.set_custom_battery_type, entity_id, battery_type
        )
        async_dispatcher_send(self.hass, SIGNAL_DATA_UPDATED)

    async def async_set_custom_name(self, entity_id: str, custom_name: str) -> None:
        """Save or clear a custom display name override for a device."""
        fallback_name: str | None = None
        if not (custom_name or "").strip():
            # Restore original Home Assistant device/entity name immediately
            for snap in self._collect_snapshots():
                if snap["entity_id"] == entity_id:
                    fallback_name = snap["friendly_name"]
                    break
            if not fallback_name:
                st = self.hass.states.get(entity_id)
                if st:
                    fallback_name = st.name
        await self.hass.async_add_executor_job(
            self.db.set_custom_name, entity_id, custom_name, fallback_name
        )
        async_dispatcher_send(self.hass, SIGNAL_DATA_UPDATED)

    async def async_reset_device_history(self, entity_id: str, mode: str = "voltage") -> None:
        """Reset stored voltage or full chart history for a device in SQLite."""
        await self.hass.async_add_executor_job(
            self.db.reset_device_history, entity_id, mode
        )
        async_dispatcher_send(self.hass, SIGNAL_DATA_UPDATED)

    async def async_exclude_entity(self, entity_id: str) -> None:
        """Add an entity_id to excluded_entities in entry options and resync SQLite."""
        current = set(self.excluded_entities)
        current.add(entity_id)
        new_options = {**self.entry.options, CONF_EXCLUDED_ENTITIES: sorted(current)}
        self._suppress_reload = True
        try:
            self.hass.config_entries.async_update_entry(self.entry, options=new_options)
        finally:
            self._suppress_reload = False
        await self._dismiss_persistent_notification(entity_id)
        await self.async_run_roundtrip()

    async def async_restore_entity(self, entity_id: str) -> None:
        """Remove an entity_id from excluded_entities in entry options and resync SQLite."""
        current = set(self.excluded_entities)
        current.discard(entity_id)
        new_options = {**self.entry.options, CONF_EXCLUDED_ENTITIES: sorted(current)}
        self._suppress_reload = True
        try:
            self.hass.config_entries.async_update_entry(self.entry, options=new_options)
        finally:
            self._suppress_reload = False
        await self.async_run_roundtrip()

    async def async_confirm_swap(
        self,
        entity_id: str,
        old_val: float | None = None,
        new_val: float | None = None,
        notes: str = "Confirmed battery replacement",
    ) -> None:
        """Confirm swap, dismiss notifications, and refresh sensor."""
        await self.hass.async_add_executor_job(
            self.db.confirm_swap, entity_id, old_val, new_val, notes
        )
        await self._dismiss_persistent_notification(entity_id)
        async_dispatcher_send(self.hass, SIGNAL_DATA_UPDATED)

    async def async_dismiss_swap(self, entity_id: str) -> None:
        """Dismiss swap question and clear notification."""
        await self.hass.async_add_executor_job(self.db.dismiss_swap, entity_id)
        await self._dismiss_persistent_notification(entity_id)
        async_dispatcher_send(self.hass, SIGNAL_DATA_UPDATED)

    async def async_send_swap_question(self, info: dict[str, Any]) -> None:
        """Send persistent notification and optional actionable mobile push."""
        eid = info["entity_id"]
        fn = info["friendly_name"]
        btype = info["battery_type"]
        old_pct = round(info["old_pct"])
        new_pct = round(info["new_pct"])
        notif_id = f"sbc_swap_{eid.replace('sensor.', '')}"
        title = f"🔋 Battery swap detected: {fn}"

        await self.hass.services.async_call(
            "persistent_notification",
            "create",
            {
                "notification_id": notif_id,
                "title": title,
                "message": (
                    f"**{fn}** (`{eid}`, *{btype}*) jumped from **{old_pct}%** to **{new_pct}%**.\n\n"
                    f"Open **[Battery Cockpit](/{PANEL_URL_PATH})** to confirm or dismiss."
                ),
            },
            blocking=False,
        )

        if self.notify_service and "." in self.notify_service:
            domain, service = self.notify_service.split(".", 1)
            try:
                await self.hass.services.async_call(
                    domain,
                    service,
                    {
                        "title": title,
                        "message": f"Level jumped from {old_pct}% to {new_pct}% ({btype}). Did you replace the battery?",
                        "data": {
                            "tag": notif_id,
                            "actions": [
                                {
                                    "action": f"SBC_CONFIRM|{eid}|{old_pct}|{new_pct}",
                                    "title": "✅ Yes, replaced",
                                },
                                {
                                    "action": f"SBC_DISMISS|{eid}",
                                    "title": "❌ No, false alarm",
                                },
                            ],
                        },
                    },
                    blocking=False,
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Could not send mobile notification via %s: %s", self.notify_service, err)

    async def _dismiss_persistent_notification(self, entity_id: str) -> None:
        notif_id = f"sbc_swap_{entity_id.replace('sensor.', '')}"
        await self.hass.services.async_call(
            "persistent_notification",
            "dismiss",
            {"notification_id": notif_id},
            blocking=False,
        )

    @callback
    def _handle_state_changed(self, event: Event) -> None:
        """Detect rapid upward jumps on battery sensors in real time."""
        eid: str = event.data.get("entity_id", "")
        if not eid.startswith("sensor.") or eid in self.excluded_entities:
            return
        e_entry = er.async_get(self.hass).async_get(eid)
        if e_entry and (e_entry.disabled or e_entry.hidden_by is not None):
            return
        new_state = event.data.get("new_state")
        old_state = event.data.get("old_state")
        if new_state is None or old_state is None:
            return
        if new_state.attributes.get("device_class") != "battery":
            return

        old_val = parse_float(old_state.state)
        new_val = parse_float(new_state.state)
        if old_val is None or new_val is None:
            return

        if (
            0 <= old_val < 75.0
            and new_val >= DEFAULT_MIN_NEW_LEVEL
            and (new_val - old_val) >= self.jump_threshold
        ):
            self.hass.async_create_task(self._process_jump(eid, old_val, new_val))

    async def _process_jump(self, entity_id: str, old_val: float, new_val: float) -> None:
        jump = await self.hass.async_add_executor_job(
            self.db.check_and_flag_jump, entity_id, old_val, new_val
        )
        if jump:
            await self.async_send_swap_question(jump)
            async_dispatcher_send(self.hass, SIGNAL_DATA_UPDATED)

    @callback
    def _handle_mobile_action(self, event: Event) -> None:
        """Process [Yes, replaced] / [No, false alarm] taps from mobile app notifications."""
        action: str = event.data.get("action", "")
        if not (action.startswith("SBC_CONFIRM|") or action.startswith("SBC_DISMISS|")):
            return
        parts = action.split("|")
        cmd = parts[0]
        eid = parts[1] if len(parts) > 1 else ""
        if not eid:
            return
        if cmd == "SBC_CONFIRM":
            old_pct = parse_float(parts[2]) if len(parts) > 2 else None
            new_pct = parse_float(parts[3]) if len(parts) > 3 else 100.0
            self.hass.async_create_task(
                self.async_confirm_swap(eid, old_val=old_pct, new_val=new_pct)
            )
        elif cmd == "SBC_DISMISS":
            self.hass.async_create_task(self.async_dismiss_swap(eid))

    async def async_start(self) -> None:
        """Start listeners and daily scheduler."""
        self._unsubs.append(
            async_track_time_change(
                self.hass,
                self._async_scheduled_roundtrip,
                hour=self.roundtrip_hour,
                minute=0,
                second=0,
            )
        )
        self._unsubs.append(
            self.hass.bus.async_listen(EVENT_STATE_CHANGED, self._handle_state_changed)
        )
        self._unsubs.append(
            self.hass.bus.async_listen(
                "mobile_app_notification_action", self._handle_mobile_action
            )
        )
        # Run initial sync only after Home Assistant has fully started (so MQTT/Zigbee2MQTT entities are loaded)
        if self.hass.is_running:
            await self.async_run_roundtrip()
        else:
            @callback
            def _on_ha_started(_event: Event) -> None:
                self._unsubs.append(
                    async_call_later(
                        self.hass,
                        15,
                        lambda _now: self.hass.async_create_task(self.async_run_roundtrip()),
                    )
                )

            self._unsubs.append(
                self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, _on_ha_started)
            )

    def stop(self) -> None:
        """Unsubscribe all listeners."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Smart Battery Cockpit from a config entry."""
    hass.data.setdefault(DOMAIN, {})
    manager = SmartBatteryManager(hass, entry)
    hass.data[DOMAIN]["manager"] = manager

    async_register_websocket_api(hass)

    # Register static frontend bundle once
    if not hass.data[DOMAIN].get("static_registered"):
        frontend_dir = os.path.join(os.path.dirname(__file__), "frontend")
        await hass.http.async_register_static_paths(
            [StaticPathConfig(STATIC_URL_PATH, frontend_dir, cache_headers=False)]
        )
        hass.data[DOMAIN]["static_registered"] = True

    # Register native sidebar panel if enabled
    show_sidebar = entry.options.get(CONF_SHOW_SIDEBAR, DEFAULT_SHOW_SIDEBAR)
    if show_sidebar:
        await panel_custom.async_register_panel(
            hass,
            webcomponent_name="smart-battery-cockpit-panel",
            frontend_url_path=PANEL_URL_PATH,
            sidebar_title=PANEL_TITLE,
            sidebar_icon=PANEL_ICON,
            module_url=f"{STATIC_URL_PATH}/smart-battery-cockpit-panel.js?v=1.3.2",
            embed_iframe=False,
            require_admin=False,
        )

    await manager.async_start()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))
    return True


async def _async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload config entry when options change."""
    manager: SmartBatteryManager | None = hass.data.get(DOMAIN, {}).get("manager")
    if manager and manager._suppress_reload:
        return
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    manager: SmartBatteryManager | None = hass.data.get(DOMAIN, {}).pop("manager", None)
    if manager:
        manager.stop()
    frontend.async_remove_panel(hass, PANEL_URL_PATH)
    return unload_ok
