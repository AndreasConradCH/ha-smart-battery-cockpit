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

---

## 🚀 Planned – v1.2.0 (Device Library & Binary Battery Support)

- [ ] **1,600+ Device Battery Type Library**:
  - Integrate open-source `manufacturer + model` → `battery_type` & `battery_quantity` lookup (covering Aqara, Homematic, Shelly, Sonoff, IKEA, Hue, Tuya, Bosch, etc.) with proper attribution.
  - Show exact total cell count per battery type in the **Battery Inventory** tab (e.g. `12× CR2032`, `8× AA`, `4× CR2450`).
- [ ] **Seamless Battery Notes Coexistence**:
  - Automatically read `battery_type` and `battery_quantity` attributes when Battery Notes is installed.
  - Smart duplicate handling so original battery sensors and Battery Notes `*_battery_plus` sensors don't clutter the list twice.
- [ ] **Binary Battery Sensor Support (`device_class: battery`)**:
  - Fallback support for devices that only expose a `binary_sensor` (`battery_low` / `BATTERIE_LOW`, e.g. **Homematic Classic** & **Homematic-IP**) without a percentage sensor, paired with `OPERATING_VOLTAGE` where available.
  - *(Requested by `@MartyBr`)*

---

## 💡 Backlog / Ideas (v1.3.0+)

- [ ] **Sticky Header & Collapsible Stats Layout**: Fixed header/KPI bar with independently scrollable device table (matching Winti43 Cockpit UX).
- [ ] **Manual Battery Type Override in UI**: Click any device's battery type badge to override or customize it directly in SQLite.
- [ ] **CSV / JSON Export**: One-click export of swap logbook & battery inventory for backup or shopping lists.
- [ ] **Custom Low-Battery & Anomaly Thresholds** in Options Flow.
- [ ] **Multi-Language UI** (auto-detect HA frontend language: EN / DE / NL / FR).
- [ ] **Official HACS Default Repository Submission** (PR to `hacs/default`).
