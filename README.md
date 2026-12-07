# Gabb Wireless for Home Assistant

[![GitHub release](https://img.shields.io/github/v/release/jaycollett/gabbwireless_mqtt?include_prereleases)](https://github.com/jaycollett/gabbwireless_mqtt/releases)
[![GitHub last commit](https://img.shields.io/github/last-commit/jaycollett/gabbwireless_mqtt)](https://github.com/jaycollett/gabbwireless_mqtt/commits)
[![GitHub issues](https://img.shields.io/github/issues-raw/jaycollett/gabbwireless_mqtt)](https://github.com/jaycollett/gabbwireless_mqtt/issues)
[![GitHub](https://img.shields.io/github/license/jaycollett/gabbwireless_mqtt)](LICENSE)

Bring your kids' Gabb watches and phones into Home Assistant. Sign in with your Gabb parent account and each device on the account shows up in HA with GPS location, battery level, charging and online status, and device details. Put the kids on the map next to everyone else, get a low-battery notification before school pickup, or trigger automations when a watch comes home.

It installs through HACS and is set up entirely from the HA UI. There is no broker, container, or YAML to manage.

> **Heads up:** this project uses the same undocumented cloud API as the MyGabb app. It is not sanctioned by Gabb, it could break without notice, and using it may violate their terms. Use at your own risk.

## How to install

HACS is the recommended way to install. It handles updates for you and takes about two minutes.

### HACS (recommended)

1. Open **HACS** in Home Assistant.
2. Click the three-dot menu in the top right and choose **Custom repositories**.
3. Paste `https://github.com/jaycollett/gabbwireless_mqtt`, set the type to **Integration**, and click **Add**.
4. Search HACS for **Gabb Wireless** and click **Download**.
5. Restart Home Assistant.
6. Go to **Settings → Devices & services → Add integration**, search for **Gabb Wireless**, and sign in with the email address and password you use for the MyGabb app or gabb.com.

Every device on your account appears under Settings → Devices & services → Gabb Wireless. When a new version is released, HACS shows the update alongside your other integrations.

### Manual installation

1. Download the [latest release](https://github.com/jaycollett/gabbwireless_mqtt/releases/latest) and copy the `custom_components/gabb_wireless` folder into the `custom_components` directory of your Home Assistant config (create it if it doesn't exist).
2. Restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration**, search for **Gabb Wireless**, and sign in.

You'll need to repeat step 1 by hand for each update, which is why HACS is the better route.

Home Assistant 2025.1 or newer is required.

## What you get

For each watch or phone on the account:

| Entity | Notes |
|---|---|
| Device tracker | GPS location with reported accuracy. Shows up on the map and works with zones and the `person` entity |
| Battery | Percentage, with history and long-term statistics |
| Charging | On while the device is plugged in |
| Last GPS fix | When the device made its most recent location report |
| Speed | Speed at the last report, in m/s |
| Online | On when the device is not shut down and has reported its location in the last 45 minutes |
| Phone number, IMEI, device type, model | Diagnostic section of the device page |
| Altitude, signal strength | Created disabled. Turn them on from the device page if you want them |

The device is named after the child on the line, so entity ids look like `device_tracker.sam_example` and `sensor.sam_example_battery`.

Gabb watches report their location about every 15 minutes, less often when the child is not moving. Home Assistant shows the last report it was given. If a device briefly drops out of Gabb's response, the integration keeps its last known location. After three polls in a row without it, the tracker and the other entities fed by the location report go unavailable. Phone number, IMEI, device type and model come from the account and stay available.

## Options

Click **Configure** on the integration to change how often it polls Gabb. The default is every 5 minutes and the minimum is 60 seconds. Devices report far less often than that, so polling faster rarely gets you newer data.

If your Gabb password changes, HA prompts you to sign in again. A failed poll for any other reason, such as Gabb being unreachable or blocking the request, is retried on the next poll and does not ask for your password.

## Upgrading from 0.4.x

Version 1.0.0 moves the integration from the older FiLIP service to the Gabb cloud API that the MyGabb app uses. Gabb has been moving devices off the old service, and for accounts that have been moved it returns no devices at all, which is why devices disappeared for some people on 0.4.x.

What to expect when you update:

- Your sign-in carries over. You do not need to remove and re-add the integration.
- Devices and entities move to new internal ids. If Gabb still reports the old service's device id for a line, the existing device and entities are kept as they are, with their entity ids, history and customisations.
- For a device Gabb has already moved off the old service, there is nothing to match it by. Its old entries are removed and created again. The new entities take over the old entity ids when the device name is unchanged, but customisations made to the old entities (renames, areas, disabled state) are not carried over. This is the case for any account whose devices had disappeared on 0.4.x.
- **Add a recreated tracker back to its person.** Home Assistant takes a tracker off every person when its old entry is removed, even though the new tracker has the same entity id, and the person then shows as unknown. Go to **Settings → People**, open each child, and select their Gabb tracker again. A repair notice in **Settings** lists the trackers this applies to.
- A recreated device is named after the child's first and last name on the Gabb line. If the old service used a different name, the entity ids change and automations that reference them need updating.
- The firmware version sensor is gone, because the cloud API does not report firmware.
- The extra attributes that used to ride on the device tracker (ICCID, serial number, and so on) are gone. The tracker now carries only how the location was obtained. That includes `battery_level`: use the battery sensor in automations that read the battery from the tracker.
- Online is now worked out from the last location report, because the cloud API has no online flag.

## The Docker MQTT publisher

Earlier releases also shipped a standalone container that published device data to an MQTT broker. It talked to the same old service and is no longer part of this repository. Its last version is the [`v0.4.1`](https://github.com/jaycollett/gabbwireless_mqtt/tree/v0.4.1) tag, and the image published for that tag will not receive updates. The integration replaces it: install it through HACS as described above and remove the container, otherwise you will have stale MQTT devices alongside the new ones.

## Development

The tests run against a real Home Assistant install:

```sh
pip install pytest-homeassistant-custom-component ruff
ruff check custom_components/gabb_wireless tests_integration
pytest tests_integration --asyncio-mode=auto
```

CI runs ruff, the tests, hassfest, and HACS validation on every PR. The tests run twice: on the current Home Assistant with Python 3.14, and on Home Assistant 2025.1, the oldest release the integration supports. Pushing a `manifest.json` version bump to master creates the GitHub release that HACS installs from.

Notes on the cloud API and on how the project is released are in [docs/SESSION_KNOWLEDGE.md](docs/SESSION_KNOWLEDGE.md).

## Credits

Home Assistant integration by [@jaycollett](https://github.com/jaycollett). The original work on the older FiLIP API, which this project was built on until 1.0.0, was done by [@woodsbw](https://github.com/woodsbw/gabb).
