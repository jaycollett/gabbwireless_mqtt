# Changelog

## [1.0.0] - 2026-12-06

The integration now uses the Gabb cloud API, the one the MyGabb app talks to. Gabb has been moving devices off the older FiLIP service, and for moved accounts that service signs you in and then returns no devices. If your devices vanished on 0.4.x, this release brings them back.

### Changed

- All data comes from the Gabb cloud API. The FiLIP client is removed.
- Devices and entities are keyed on the Gabb id of the line. On upgrade, a device is kept in place (entity ids, history and customisations included) when Gabb still reports its old FiLIP device id for the line. A device already moved off FiLIP cannot be matched: its old entries are removed before the new ones are created, so nothing is duplicated and the new entities take over the old entity ids when the device name is the same. Customisations made to those old entities are not carried over.
- Your stored sign-in carries over. There is no need to remove and re-add the integration.
- The refresh token is kept in the config entry, so a restart of Home Assistant does not sign in again from scratch.
- The device name is the child's first and last name on the line. Model and device type come from the product name and SKU, and the phone number from the line.
- Online is on when the device is not shut down and its last location report is under 45 minutes old. The cloud API has no online flag.
- A device that is missing from Gabb's location response keeps its last known location. After three polls in a row without it, the entities fed by the location report go unavailable. Phone number, IMEI, device type and model stay available.
- Home Assistant asks for your password again only when Gabb's sign-in turns it down. Any other failure, a 403 included, is retried on the next poll.
- The diagnostics download is built from a short list of fields (product, plan, battery, charging, accuracy, how the location was obtained, and the age of the last report). It contains no names, numbers, ids, coordinates or timestamps.
- Setup now fails with a clear message when sign-in works but the account has no devices.
- The device tracker's attributes are now limited to how the location was obtained. The `battery_level` attribute is gone; use the battery sensor.

### After upgrading from 0.4.x

- If a device was recreated (see above) and its tracker was assigned to a person, add it back under **Settings → People**. Home Assistant removes a tracker from every person when its old entry is removed, and the person shows as unknown until you select the tracker again. A repair notice lists the trackers this applies to.

### Added

- GPS accuracy on the device tracker.
- Charging binary sensor.
- Speed sensor.
- Altitude and signal strength sensors, created disabled.

### Removed

- Firmware version sensor. The cloud API does not report firmware.
- The Docker MQTT publisher, its `gabb` package, tests, Dockerfile, and image build workflows. The last version of the publisher is the `v0.4.1` tag. The integration replaces it.

## [0.4.1] - 2026-06-12

- Bundled an integration icon (original artwork) in `custom_components/gabb_wireless/brand/`, served by Home Assistant's local brands proxy on HA 2026.3 and later. On older HA versions the integration works the same, just without the icon.
- HACS validation now runs without the brands exception.

## [0.4.0] - 2026-06-12

This release adds a native Home Assistant integration installable through HACS and trims the publisher codebase. The Docker MQTT publisher continues to work exactly as before; the integration is a new, independent way to use the project. Run one or the other, not both (you'd get duplicate devices).

### Added: Home Assistant integration (HACS)

- New custom integration under `custom_components/gabb_wireless/`. Install through HACS as a custom repository, then add it from Settings → Devices & services and sign in with your Gabb credentials. No MQTT broker or container required.
- UI config flow with credential validation, re-auth prompt on password change, and a configurable polling interval (default 300s, minimum 60s).
- Per device: GPS device tracker (with extra API fields as attributes), battery sensor with long-term statistics, last-GPS-fix timestamp, online connectivity sensor, and diagnostic sensors for phone number, IMEI, firmware, device type, and model.
- Self-contained async API client (aiohttp, zero pip dependencies). Diagnostics download redacts credentials, tokens, coordinates, phone numbers, IMEI, ICCID, and serial numbers.
- Devices added to your Gabb account appear in HA on the next poll without a restart.
- HACS metadata (`hacs.json`) and CI: hassfest + HACS validation (daily and on every PR), ruff + both test suites on PRs, a version-bump gate, and automatic GitHub releases from the manifest version. Creating a release also triggers the existing Docker image publish, so one version bump ships both channels.

### Publisher improvements

- Vendored `gabb` package trimmed from ~1,000 lines to a single minimal module (auth + `get_map`), with the upstream attribution and license kept. Request timeouts now apply to the map call too (previously missing).
- Login/refresh responses are status-checked, so bad credentials surface as HTTP 401/403 and trigger the publisher's re-login path instead of an opaque `KeyError`.
- Configuration moved into a frozen `Config` dataclass built in `main()`. The module no longer reads env vars (or exits) at import time, and the MQTT client is no longer a module-level global.
- Legacy (pre-0.3.0) discovery migration now follows HA's official `migrate_discovery` procedure: signal migration on the old topics, publish the device-based discovery, then clear the old topics. The previous order cleared first, which could drop entity customizations.
- Discovery components now include `default_entity_id` so fresh installs get the documented entity ids (e.g. `sensor.gabb_device_12345_batterylevel`). The deprecated `object_id` option is not used.
- Internal cleanup: discovery generator returns payloads keyed by device id (no more parsing ids back out of topic strings), `generate_mqtt_topics` no longer mutates its input, device ids handled as strings consistently.
- Test suite grew from 19 to 44 tests, including Gabb client auth/refresh tests and migration-ordering tests.

## [0.3.0] - 2026-05-20

A modernization release: HA MQTT discovery brought up to current standards, reliability hardened, and dev tooling added. Existing automations that reference `entity_id` continue to work (all `unique_id` values are byte-identical to 0.1.x). Read the breaking-changes section before upgrading.

### Breaking changes

Each item lists what changes and what (if anything) you should do.

#### 1. Display names and friendly names change

Entity IDs are preserved (e.g. `sensor.gabb_device_12345_batterylevel` still works in automations), but the **display / friendly names** change in two ways:

- Camel-cased field names are now correctly split. "Batterylevel" becomes "Battery Level", "Gpsdate" becomes "Gps Date", etc.
- `has_entity_name: true` is set on every entity, so HA automatically prepends the device name in the UI. Friendly name becomes "Gabb Device 12345 Battery Level" instead of just "Batterylevel".
- The device tracker's name is now `null`, so HA shows it as just "Gabb Device 12345" instead of "Gabb Device 12345 Gabb Device 12345".

**Mitigation:** automations that reference `entity_id` are unaffected. Automations that key off `friendly_name` or `state_attr(..., 'friendly_name')` may need their string match updated. Lovelace dashboards that hard-coded the old display name will need a refresh.

#### 2. MQTT discovery moved to device-based format

The publisher now sends one combined discovery payload per device at `homeassistant/device/gabb_device_<id>/config`. Old per-entity discovery topics are cleared with an empty retained payload on first startup of the new version.

**Mitigation:** automatic. `unique_id` and `device.identifiers` are unchanged, so HA's entity registry matches existing entities and keeps the same entity IDs. If you see duplicated entities after upgrade (rare), restart HA once to reconcile.

#### 3. Some fields move from "sensor" to "device tracker attribute"

To reduce HA entity-list clutter, only these fields are now exposed as individual sensors:

```
batteryLevel, latitude, longitude, gpsDate, online,
phoneNumber, imei, firmwareVersion, deviceType, model
```

Other fields from the Gabb API (e.g. `appBuild`, `iccid`, `serialNumber`, internal IDs) are still published, but as JSON attributes on the device_tracker rather than as standalone sensors.

**Mitigation:** if an automation referenced a removed sensor like `sensor.gabb_device_12345_appbuild`, change it to read the value as a tracker attribute:

```yaml
# Old
{{ states('sensor.gabb_device_12345_appbuild') }}

# New
{{ state_attr('device_tracker.gabb_device_12345', 'appBuild') }}
```

The data is unchanged. Only its presentation moved.

#### 4. Diagnostic entities move off the main device card

Identity fields (`imei`, `firmwareVersion`, `phoneNumber`, `appBuild`, `deviceType`, `iccid`, `serialNumber`, `mac`, `model`, `manufacturer`, `id`) are marked `entity_category: diagnostic`. They appear in the device's "Diagnostic" section in the HA UI instead of the main card.

**Mitigation:** entity IDs unchanged, so automations are unaffected. To put them back on a dashboard card, add them explicitly.

#### 5. Entities go "Unavailable" on stale data

Sensors now have `expire_after` set to `2 × refresh_interval`. When the publisher hasn't reported in for that long (container down, Gabb API outage, etc.), HA marks the entities Unavailable instead of leaving stuck-stale values. There is also a new availability topic and Last Will, so the entire device goes Unavailable when the publisher is offline.

**Mitigation:** generally desirable. If you have automations triggered by state changes, add `not in ['unavailable', 'unknown']` to the trigger condition or a `state` condition guarding the action.

### Added

- HA availability topic with Last Will Testament (`gabb_device/availability`). HA shows the device as Unavailable cleanly when the publisher dies.
- `origin` block in discovery payload (`name: gabbwireless_mqtt`, software version, repo URL). Easier troubleshooting from HA logs.
- `state_class: measurement` on battery level. Enables HA long-term statistics and history graphs.
- `source_type: gps` on the device tracker. Correct UI categorization.
- `has_entity_name: true` on every entity. Names follow HA conventions.
- `expire_after = 2 × refresh_interval` on non-diagnostic sensors.
- `REFRESH_SECONDS` env var. Set the poll interval directly in seconds (minimum 60).
- Heartbeat file `/tmp/gabb_heartbeat`. Touched after every successful iteration. The Dockerfile `HEALTHCHECK` verifies the file's mtime is within 90 minutes instead of doing a meaningless `import` check.
- MQTT_PORT auto-defaults to `8883` when `MQTT_TLS=true` and port is unset.
- Subscribed to `homeassistant/status`; on HA `online` birth message, the publisher republishes discovery so HA picks up everything cleanly after a restart.
- Pytest unit tests covering name humanization, timestamp normalization, sensor whitelisting, discovery payload invariants, and refresh-interval env-var resolution.

### Fixed

- Camel-case entity names collapsing to single-cap (e.g., "Batterylevel"). Now correctly split.
- `gpsDate` is normalized to RFC3339 with timezone before publishing so HA's `timestamp` device class accepts it.
- Discovery and state messages are now published with `retain=True`. HA no longer loses Gabb entities across a restart.
- Removed dead `weight` device class (Gabb devices don't report weight).

### Reliability

- `GabbClient` is now reused across iterations instead of fresh-login every poll. Reduces auth load and Gabb-side rate-limit risk.
- Discovery is published only when needed (on connect, on new device, or on HA `online` birth message) rather than every iteration.
- `get_map()` is retried with exponential backoff (0s, 5s, 20s) on transient errors before giving up to the next poll cycle.
- Manual `reconnect()` removed (it competed with paho-mqtt's internal loop). Configured `reconnect_delay_set(1, 120)` instead.
- `mqtt_client.publish()` return codes are now logged when non-success (queue full, not connected, etc.).
- Container exits with code 1 after 10 consecutive failed iterations. Docker/Kubernetes restart policy recovers from situations like expired credentials.
- Removed `PUBLISH_DELAY` artificial sleep. Each poll iteration is ~4 seconds faster.
- Replaced global `_shutdown` flag and `_sleep_interruptible` polling with a `threading.Event`. Cleaner shutdown.

### Changed

- `REFRESH_RATE=1..4` is still supported for backward compatibility. New deployments should use `REFRESH_SECONDS=<n>` instead.
- Transitive dependencies (`certifi`, `charset-normalizer`, `idna`, `urllib3`, `six`) pruned from `requirements.txt`. They still install via `requests` and `python-dateutil`. Reduces Dependabot noise.

### Dev / hygiene

- Dockerfile base image bumped to `python:3.13-slim`.
- Added `requirements-dev.txt` and pytest test suite under `tests/`. Run with `pip install -r requirements-dev.txt && pytest`.
- `__pycache__/` directories removed from the repo.
- README documents `MQTT_TLS`, `MQTT_CA_CERT`, `MQTT_TLS_INSECURE`, `REFRESH_SECONDS`, the heartbeat healthcheck, and the sensor whitelist breaking change.
- GitHub Actions pins moved to floating major tags (`actions/checkout@v6`, etc.).

### Verified invariants (for users with existing automations)

All of these are byte-identical to 0.1.x. If you have automations or templates that reference any of these, they continue to work without modification:

- Per-sensor `unique_id`: `gabb_device_<device_id>_<key>` (key in original camelCase)
- `last_updated` sensor `unique_id`: `gabb_device_<device_id>_last_updated`
- Device tracker `unique_id`: `gabb_device_<device_id>_tracker`
- Device identifiers: `["gabb_device_<device_id>"]`
- State topics: `gabb_device/<device_id>/<key>`, `gabb_device/<device_id>/location`, `gabb_device/<device_id>/last_updated`
