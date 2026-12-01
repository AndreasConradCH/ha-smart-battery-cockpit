# 🗺️ Smart Battery Cockpit – Roadmap & Backlog

Public feature backlog and release roadmap for **Smart Battery Cockpit**, shaped by real-world feedback from the Home Assistant Community.

---

## ✅ Released

### v1.0.0 – Initial Public Release
- Zero-YAML Home Assistant Custom Integration (Config Flow + Options Flow, EN/DE).
- SQLite-backed long-term battery lifecycle database (`smart_battery_cockpit.db`).
- Native HA Sidebar Panel with 90-day interactive SVG line charts (`%` + `mV` + green swap markers).
- Daily 03:00 round-trip snapshots, 7-day rolling drain rate, anomaly detection, and remaining-days forecast.
- Real-time swap detection with SQLite Baseline Glitch-Filter and actionable mobile push confirmations.

### v1.1.0 – Sensor Exclusion & Auto-Skip Disabled/Hidden Entities
- Automatic skipping & cleanup of disabled and hidden entities from HA's Entity Registry.
- Multi-select **Excluded Entities** picker in Integration Options (`Configure`).
- One-click **`🙈` Exclude** button per device row and **`Excluded`** tab with **`↩️ Restore`** in the Cockpit UI.
- *(Community feedback by `@rssorensen` & `@MartyBr`)*

### v1.2.0 – HA Theme Support, Editable Battery Types, Homematic Binary Sensors & Low-Battery Alerts
- **Native Home Assistant Theme Support**: Automatically follows Light Mode, Dark Mode, and custom HA themes via native HA CSS variables (`@mbutler`).
- **Editable Battery Types in Cockpit UI**: Click any device's battery type badge to pick from presets (`CR2032`, `CR2450`, `AA`, `AAA`, `C`, `D`, `9V`, `Li-Ion`) or enter a custom type, persisted in SQLite (`@santiniuk`).
- **Homematic Classic / Homematic-IP Binary Battery Support**: Fallback discovery for `binary_sensor` (`device_class: battery`, e.g. `LOWBAT`) paired with `operating_voltage`, rendered with `✅ OK` / `🪫 LOW` badges (`@MartyBr`).
- **Daily Low-Battery Summary Notifications**: Configurable low-battery threshold (`5–40%`) with optional daily push + persistent alert via your configured `notify_service` (`@santiniuk`).
- **Selectable Voltage Display Unit**: Choose `V`, `mV`, or `Both` in Integration Options — cleanly formatted without wrapping (`@santiniuk`).
- **Auto-Skip `life360` Phones & Battery Notes Attribute Pickup**: Reads `battery_type` / `battery_quantity` from Battery Notes automatically.
- **Glitch-Filter Hardening & Clean Sensor Naming**: Applied the 3-day SQLite baseline glitch-filter to round-trips as well and added proper `DeviceInfo` to the status sensor.

---

## 🚀 Planned – v1.3.0

- [ ] **1,600+ Device Battery Type Auto-Lookup Library**: Built-in `manufacturer + model` → `battery_type` & `battery_quantity` lookup with exact total cell counts in the Battery Inventory tab.
- [ ] **Sticky Header & Collapsible Stats Layout**: Fixed header/KPI bar with independently scrollable device table.
- [ ] **CSV / JSON Export**: One-click export of swap logbook & battery inventory.
- [ ] **Multi-Language UI** (auto-detect HA frontend language: EN / DE / NL / FR).
- [ ] **Official HACS Default Repository Submission** (PR to `hacs/default`).
