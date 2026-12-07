# Session Knowledge

Accumulated working knowledge for this repo. Read before making architectural decisions. Update when you learn something non-obvious; correct entries that turn out to be wrong. Dates matter, check staleness.

## What this repo is (2026-12-06)

A Home Assistant custom integration for Gabb Wireless kids' watches and phones, at `custom_components/gabb_wireless/`, distributed via HACS. Since 1.0.0 it talks to the Gabb cloud API (`*.gabbcloud.com`), the one the MyGabb app uses.

- `api.py`: self-contained async aiohttp client (zero pip requirements, that's deliberate, keep it that way).
- `models.py`: `GabbDevice`, one line from `devices/full` joined with its newest record from `get-all`, keyed on `gabb_id`.
- `coordinator.py`: polls `get-all` every interval, `devices/full` at startup and hourly, and applies the three-miss rule.
- `migration.py`: removes or rekeys registry entries left by 0.4.x. `match_legacy_devices` is the single place that decides whether an old device maps to a new one.
- Config entry versions: 1.x is a 0.4.x entry; `async_migrate_entry` takes it to 2.1 offline (credentials untouched); `async_setup_entry` runs the registry migration after the first successful poll and then sets 2.2, so it runs once and a failed sign-in leaves the registry alone until reauth. New entries start at 2.2.
- The rotated refresh token is stored in `entry.data["refresh_token"]`. That updates the entry every 15 minutes or so, which is why the update listener reloads only when the options changed.
- Config flow + reauth + options (poll interval). Platforms: device_tracker, sensor, binary_sensor.
- Tests in `tests_integration/` (need `pytest-homeassistant-custom-component`, run with `--asyncio-mode=auto`). The JSON under `tests_integration/fixtures/` mirrors the live response shapes with made-up values.

Until 0.4.1 the repo also shipped a Docker MQTT publisher (`gabb_mqtt_publisher.py` + `gabb/` package) and both paths used the older Smartcom FiLIP API at `api.myfilip.com`. Both were removed in 1.0.0. The publisher's last version is the `v0.4.1` tag; its GHCR image is no longer rebuilt.

## Gabb cloud API (verified live 2026-12-06)

The API is undocumented. Everything here was confirmed against a live account and against the official MyGabb Android app (2.14.0).

- **Sign in:** `POST https://gabbid.gabbcloud.com/v3/device/login/parent` with `{"username", "password"}`. Returns `access_token`, `refresh_token` and an `account` object. Wrong credentials are HTTP 422 with `result: "Invalid username or password"`. `email` in place of `username` is also 422.
- **Refresh:** `POST https://gabbid.gabbcloud.com/v3/device/login/refresh` with `{"token": <refresh token>}`. A bad token is 401.
- **Tokens:** both are JWTs. Access lasts 900 s, refresh 30 days, and a refresh rotates both. Superseded tokens keep working until they expire, so concurrent refreshes do no harm.
- **Lines:** `GET https://gabbid.gabbcloud.com/v3/device/account/devices/full` returns `{"lines": [...]}`, one per child device: `gabb_id`, `first_name`, `last_name`, `username`, `device_id`, `line_id`, `imei` (int), `mdn` (phone number, int), `sku`, `productName`, `status`, `exclude_smartcom`, `smartcom_device_id`.
- **Locations:** `GET https://location.gabbcloud.com/api/location/get-all` returns a list: `gabb_id`, `latitude`, `longitude`, `accuracy`, `altitude`, `speed`, `battery_level`, `plugged_in`, `shutdown`, `signal_strength`, `timestamp` (epoch ms as a string), `created_at`, `updated_at`, `imei` (string), `source`, `location_technology`, `reason`.
- **Auth on data calls:** only `Authorization: Bearer <access token>` is checked (401 without it).
- **Not present anywhere:** firmware version and an online flag. Online is derived from `shutdown` and the age of the report.
- **Safe zones** exist at `GET https://location.gabbcloud.com/api/safezone/all` (`{"status", "results": [...]}`) and are not used yet.
- The sign-in response and the access token's claims include the account's security PIN. Never log or store those bodies.

Corrections to what the other public client (kbroadbent/home-assistant-gabb) assumes:

- Its refresh body `{"refresh_token": ...}` is rejected with 401 "Refresh token is missing", so it signs in again every 15 minutes.
- The static client token it sends on sign-in and the `api-key` it sends to the location service are not checked. Sign-in and `get-all` both return 200 with a bogus value or none. We ship neither.
- The User-Agent is not checked. We send `gabb_wireless-homeassistant/<version>`.
- It polls with `?force=true`. The official app does the same on its home screen and uses a separate `POST /api/location/refreshLocation/{gabbId}` for an explicit locate. We send no `force` parameter. What `force=true` does to a live device was never observed, because the test watch was powered off.

**The FiLIP service is empty for moved accounts.** On 2026-12-06 `POST api.myfilip.com/v2/sso/gabb` still returned 200 for the test account, and `GET /v2/map` returned `Devices: []` and `SafeZones: []`. The one line on that account has `exclude_smartcom: true` and `smartcom_device_id: null`. This is the cause of issue #30 (sign-in works, no devices). The current MyGabb app no longer contains the FiLIP host.

Limits of the evidence: one account, one Gabb Watch 3e that was powered off (last report two days old). Multi-device accounts, intermittent drop-outs from `get-all`, the units of `speed`, `altitude` and `signal_strength`, and the 0.4.x upgrade on a real install are unverified.

## Upgrade from 0.4.x (decided 2026-12-06)

- An old device is matched to a line only when the line's `smartcom_device_id` equals the old FiLIP device id exactly. Matched devices are rekeyed in place, so entity ids, history and customisations carry over. Matching by name, or pairing a sole old device with a sole new one, was ruled out as guessing.
- IMEI matching is not possible: 0.4.x stored the FiLIP id only, its IMEI sensor is not a restore-state entity, and the recorder is not queried.
- **Accounts already dropped from FiLIP report `smartcom_device_id: null` (the owner's does), so nothing matches.** Their old entries are removed and they get fresh entities, under the same entity ids where the device name is unchanged. These are the accounts that had lost their devices on 0.4.x.
- The old firmware sensor is removed in every case.
- **Removing a tracker's registry entry makes Home Assistant's person component drop that entity id from every person**, even when a new entity takes the same id straight away. On the unmatched path every `person.<child>` ends up with no trackers and state unknown. The migration raises a persistent, non-fixable repair issue (`person_tracker_removed_<entry id>`) listing the removed trackers; the user has to re-add them under Settings > People. The integration never edits person storage.
- The registry step waits for a poll that returns at least one line. An empty line list leaves the entry at 2.1 and the old entries alone; a coordinator listener registered before the platforms' listeners runs the step when lines first appear, so old entries are gone before new entities are added.
- This path is tested with registry fixtures only. No account with a non-null `smartcom_device_id` was available, so the type and format of that field on a live line are unconfirmed; the matcher compares it as a trimmed string.

## Decisions from the PR #32 review (2026-12-06)

- **Auth failures come only from the sign-in endpoint rejecting the password** (401 or 422 there). A 403 anywhere and a 401 on a token from a fresh sign-in are connection errors, so a firewall or IP block cannot start a reauth loop. Refresh treats 401 and 422 as a rejected refresh token and falls back to sign-in.
- **Availability is split.** `GabbDevice.available` goes false after three location responses without the device, and only entities with `_requires_location` follow it. Phone number, IMEI, device type and model come from the line and stay available.
- **Diagnostics are an allowlist** (`LINE_FIELDS`, `LOCATION_FIELDS` in `diagnostics.py`) plus the report's age in minutes. A denylist leaked `created_at`, `updated_at` and `activation_date`. Add a field there only when it cannot identify or locate anyone.
- **Reauth** updates the entry, calls `async_schedule_reload` and aborts. `async_update_reload_and_abort` logs a deprecation on an entry that has an update listener.
- **Device lookup by identifier** goes through `migration.find_device`, a scan of the entry's devices. `DeviceRegistry.async_get_device` is deprecated on current Home Assistant and its replacement does not exist on 2025.1.
- The tracker does not override `battery_level` (deprecated on `TrackerEntity`).
- **CI runs two jobs:** Python 3.14 with the newest `pytest-homeassistant-custom-component`, and Python 3.13 with `0.13.205` (Home Assistant 2025.1.4, the minimum in `hacs.json`). The old job pins `pycares<4.9`; newer pycares starts a shutdown thread that the old test plugin reports as a leak.
- Scheduled coordinator refreshes are background tasks. Tests that drive a real client through a poll must use `async_block_till_done(wait_background_tasks=True)`.

## Release 1.0.0 and HACS status (2026-12-07 UTC)

- **1.0.0 is released.** PR #32 was squash-merged as `1d67d28`; `release.yml` created tag `v1.0.0` on that commit and the GitHub release. The auto-generated release body was replaced by hand with notes written for people updating through HACS (`gh release edit v1.0.0 --notes-file ...`). Do that for every release: HACS shows the release body in its update dialog, and the generated one is only a PR list.
- Issue #30 has a comment asking the reporter to update and confirm. It stays open until they do; whether their account was moved off FiLIP is not known.
- The repo description no longer mentions the publisher. Topics: `mqtt` removed, `integration` and `hacs-integration` added.
- **HACS default list: hacs/default PR #15837 is open and in the review queue** (https://github.com/hacs/default/pull/15837), from branch `add-gabbwireless-mqtt-1-0` of the `jaycollett/default` fork. hacs-bot labeled it `New default repository` and posted its queue comment within seconds, and every check passed: HACS action, Hassfest, Owner, Releases, Sorted, JQ, JSON schema, Editable PR, Core domain conflict, Existing repository, Removed repository, Require Pull Request labels. Leave it alone now: no comments, no pushes, no merging master in unless a maintainer asks.
  - History: #8441 (June) was closed as stale after a merge conflict and could not be reopened; GitHub answers `Could not open the pull request`. Its branch `add-gabbwireless-mqtt` still exists on the fork and can be deleted. #8441 had also failed `Sorted`: `scripts/is_sorted.py` in hacs/default sorts with `str.casefold`, so `jaycollett/gabbwireless_mqtt` goes before `jaycollett/OpenIRBlaster`. Run that script before pushing.
  - **Lesson: the PR body must be exact at the moment the PR is opened.** hacs-bot looks at a PR once, within about five seconds of the `opened` event, and never again. #15836 was opened without the template's hidden `<!-- tid:... -->` line and with an extra sentence, so the bot skipped it: no label, `Require Pull Request labels` failed and the repository checks never ran. Editing the body and closing and reopening changed nothing. It was withdrawn and #15837 opened with the right body from the start. Build the body from the raw `.github/PULL_REQUEST_TEMPLATE.md` (tick the boxes, fill the three links, change nothing else), diff it against the template, and pass it with `gh pr create --body-file`. Branch from current hacs/default master; the bot drafts out-of-date branches.
  - Do not request reviews or comment to chase it; the template and the bot both say that gets a PR closed. Reviews take months.
  - Requirements were checked against https://hacs.xyz/docs/publish/start and `/include` on this date and all are met: public repo, description, topics, README, `hacs.json` with a name, manifest keys, `brand/icon.png` inside the integration, MIT license detected by GitHub, issues enabled, a full release, and passing HACS and hassfest actions with no ignored checks.
  - If it merges: drop the custom-repository steps from the README install section. Issue #21 (the request to publish on HACS) is already closed.
- The upgrade from 0.4.x has only been exercised in tests. Watch the first reports after release.
- The repair issue raised when a tracker is replaced never clears by itself; the user has to ignore it.

## Release flow (do not break this)

- `custom_components/gabb_wireless/manifest.json` `version` is the single source of truth. Bump it, update CHANGELOG.md, push to master.
- `release.yml` creates GitHub release `v<version>`. Since 1.0.0 that is all it does; the Docker publish job and `BuildAndPublish.yml` went away with the publisher.
- **Gotcha:** releases created with `GITHUB_TOKEN` do not emit events, so a `release: published` trigger never fires for automated releases. Anything that must run on release has to be called from `release.yml` directly.
- `ci.yml` blocks PRs that change shipped code (`custom_components/gabb_wireless`) without bumping the manifest version past the latest tag. Tags v0.4.0+ are v-prefixed; older ones (0.1.0..0.3.0) are not, the check handles both.
- (2026-12-06) The version check used to run on every PR and every push to master. That failed every Dependabot PR, and it failed master itself on any push after a release, because by then the version equals the newest tag. It now runs on PRs only and passes when no shipped code changed. Dependency, CI, docs and test changes merge without a bump and ship with the next release.
- (2026-12-06) Merging to master without a version bump does not release: `release.yml` skips when the `v<version>` tag already exists.

## Gotchas and decisions

- **Brand icon: NEVER use Gabb's logo/wordmark/trade dress.** Owner decision 2026-06-12, non-negotiable. Current icon is original artwork (navy watch + map pin on teal), 1024px master at `assets/icon_1024.png`, shipped copies at `custom_components/gabb_wireless/brand/icon.png` (256) and `icon@2x.png` (512).
- **home-assistant/brands no longer accepts custom integration PRs** (Brands Proxy API, Feb 2026: https://developers.home-assistant.io/blog/2026/02/24/brands-proxy-api). Icons are bundled in `brand/` inside the integration; HA 2026.3+ serves them locally. HACS default checks accept the bundled dir. A brands-fork branch was created and then deleted during this work; nothing lives there.
- **Entity-id invariants:** unique ids are `gabb_wireless_<gabb_id>_<key>` and device identifiers are `(gabb_wireless, <gabb_id>)`. 0.4.x used the numeric FiLIP device id in the same positions; `migration.py` tells the two apart by whether the id parses as a UUID. `const.VERSION` must equal the manifest version (a test checks it); it feeds the User-Agent.
- **OptionsFlowWithReload requires HA >= 2025.8**; hacs.json pins minimum 2025.1.0, so the integration uses a listener-based reload instead. If the minimum HA ever rises past 2025.8, this can be simplified.
- **strings.json and translations/en.json must stay byte-identical**; ci.yml diffs them.
- Integration test venv used during development: `/tmp/gabb_ha_test_venv` (ephemeral, rebuild with `pip install pytest-homeassistant-custom-component`).
- (2026-12-06) **Ruff rules are pinned in `ruff.toml`** (`E4`, `E7`, `E9`, `F`). CI installs ruff unpinned, and ruff 0.17 widened its built-in default rule set, which turned CI red on master with no code change (UP017, I001, FURB162 in the integration). The wider set reports 18 findings across the repo, none of them bugs; adopting it is a separate cleanup that touches shipped code and so needs a version bump.
- (2026-12-06) **GitHub disables scheduled workflows after 60 days without repo activity.** `Validate` went to `disabled_inactivity` around the end of September 2026. Check `gh workflow list --all` after any quiet stretch and re-enable with `gh workflow enable`.
- (2026-12-06) **A workflow re-enabled after `disabled_inactivity` can still be stuck.** `Validate` showed as active, yet pushes and pull requests created no run and manual dispatches sat `queued` forever with zero jobs (and could not be cancelled). `gh workflow disable <id>` followed by `gh workflow enable <id>` cleared it; the next dispatch ran in under a minute. If runs sit queued with no jobs, cycle the workflow before looking for a YAML problem.
- (2026-12-06) **HACS validates manifest `categories`.** The HACS action warns when the manifest has none. The manifest lists `presence_location.trackers`; the allowed values are at https://contributors.home-assistant.io/core/integrations/categories/.

## Verification commands

```sh
pytest tests_integration --asyncio-mode=auto                # needs pytest-homeassistant-custom-component
ruff check custom_components/gabb_wireless tests_integration
gh run list --limit 5                                       # Validate + CI + Release should all be green
```
