# PV Surplus for KM200

Let your heat pump use the surplus of your solar system. This Home Assistant integration talks to the KM200 interface of Bosch and Buderus heating gateways in your home network and releases power for the heat pump whenever the sun covers what it asks for.

This is a private project. It is not a product of Bosch or Buderus and is not connected to them. Use it at your own risk; writing to a heating system can affect comfort, energy use and warranty.

<img src="images/device.png" alt="The heat pump in Home Assistant, with a release of 2150 W" width="700">

## What it does

The heat pump reports how much power it would like to have. Home Assistant compares that with your surplus and answers every 30 seconds:

- **Enough surplus:** the requested power plus 250 W is released.
- **Not enough surplus:** nothing is released, and the heat pump follows its own settings.

The heat pump decides itself what it does with a release. Typically it heats the hot water earlier and hotter. A hot water charge that has started is always finished, even if the sun is gone.

**Good for** using your own solar power for hot water, seeing what the heat pump is doing, and getting notified about faults.

**Not made for** saving a lot of money: expect a small amount per year, depending on your system and tariff.

## Supported devices

Heat pumps with the ID 172, for example Compress 6000 AW, Compress 7000i AW and Logatherm WLW196i. The ID is shown on the device page.

| Tested | Gateway | Heat pump | Result |
|---|---|---|---|
| Compress 7000i AW | iCom_Low_NSC_v1 (built in, "IP inside"), firmware 04.08.03 | ID 172, firmware 01.20 | Reading and releasing power work, pairing is not tested on a real system yet |

Other firmware versions should work too: every answer is checked, and nothing is written when a value is missing. Reports with the downloaded diagnostics are welcome.

Heat pumps with another ID are only observed: you see the values, but the energy management cannot be turned on. Newer models like the Compress 5800i and 6800i expect the release in another form.

The largest release is 4000 W. A heat pump that asks for more than 3750 W gets nothing.

## Before you start

**The gateway accepts a single controller.** If another one is already paired, for example the energy manager of the manufacturer, the gateway has to be reset first. A reset also deletes the access of the heating app.

You need:

- the device password on the label of the gateway
- the pairing value, see below
- a sensor with your surplus, see below

### The pairing value

The gateway only accepts controllers that know a certain value of 32 bytes. It is the same for all gateways. It is not part of this project, but you can read it from your own copy of the Android app Buderus MyDevice, where it is stored in the library `libcomlib-android.so`.

1. Get the APK file of the app, for example from your own Android phone:

   ```sh
   adb shell pm path com.bosch.tt.buderus
   ```

   This lists the files of the app. Copy the one with `arm64` in its name with `adb pull`, or `base.apk` if there is no other.
2. Name it `MyDevice.apk` and run this line in the same folder. It needs Python 3 and nothing else, on Linux, macOS and Windows:

   ```sh
   python3 -c "import hashlib, zipfile; d = zipfile.ZipFile('MyDevice.apk').read('lib/arm64-v8a/libcomlib-android.so'); print(*(d[i:i+16].hex() for h in ('eb485e26', '72f213c9') for i in range(0, len(d), 4) if hashlib.sha256(d[i:i+16]).hexdigest().startswith(h)), sep='')"
   ```

The line searches the library for the two halves of the value by the beginning of their SHA-256 checksums. If it prints 64 characters, that is the pairing value. Home Assistant checks it again when you enter it.

## Installation

<!-- ha-marketplace:exclude-start -->

[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=RaHehl&repository=ha-km200-pv&category=integration)

1. Select the button above, or go to **Settings > Marketplace**, select **Add from link** and enter `RaHehl/ha-km200-pv`. The Marketplace asks you to connect GitHub if you have not done that yet.
2. Open the repository and select **Install**.

Without the Marketplace, copy `custom_components/km200_pv` into your `custom_components` folder and restart Home Assistant.

<!-- ha-marketplace:exclude-end -->

After installing, go to **Settings > Devices & services**. The gateway is usually discovered by itself. Otherwise select **Add integration** and search for "PV Surplus for KM200".

| Connect | Pair | Recovery key |
|---|---|---|
| ![Choice between pairing and a recovery key](images/connect.png) | ![Device password and pairing value](images/pair.png) | ![The recovery key](images/recovery-key.png) |

| Surplus | Check |
|---|---|
| ![Selection of the surplus sensor](images/surplus.png) | ![The current surplus](images/check-surplus.png) |

### Setup options

| Field | Description |
|---|---|
| Host | Host name or IP address of the gateway. Only asked if it was not discovered. |
| Device password | Printed on the label of the gateway. |
| Pairing value | The 64 characters from [the app](#the-pairing-value). They are checked before anything is sent. |
| Recovery key | Instead of pairing: the key Home Assistant showed when it paired the gateway before. |
| Surplus | The sensor described below. You can change it later with **Configure**. |

**Write down the recovery key** shown after pairing. Without it, only a reset of the gateway helps if Home Assistant is lost.

After the setup, Home Assistant only observes. Turn on the switch **Energy management** to release power.

## The surplus sensor

The surplus is your solar power minus the consumption of the whole house, **including the heat pump**. It is negative when the house uses more than the sun delivers.

**Do not take the heat pump out of the consumption.** The integration knows its power from the gateway and adds it itself. Otherwise it would count twice, and the release would go on when the sun is no longer enough. An example while the heat pump is running:

| | |
|---|---|
| Solar power | 5000 W |
| House without the heat pump | 1000 W |
| Heat pump | 2000 W |
| **Your sensor:** 5000 - 1000 - 2000 | **2000 W** |
| Available for the heat pump, calculated by the integration: 2000 + 2000 | 4000 W |

Most inverters report both values. Create the sensor under **Settings > Devices & services > Helpers > Template > Sensor**, with the unit W, the device class "Power", and these two templates:

**Solar power and consumption**

```jinja
State:
{{ states('sensor.solar_power') | float - states('sensor.home_consumption') | float }}

Availability:
{{ expand('sensor.solar_power', 'sensor.home_consumption')
   | selectattr('state', 'is_number')
   | selectattr('last_reported', '>', now() - timedelta(minutes=2))
   | list | count == 2 }}
```

**Do not leave out the availability.** It ends the release when one of the sensors is missing or has been silent for two minutes. Without it, an inverter that lost its connection on a sunny day would release power all night. The number at the end is the number of sensors. If one of yours reports less often, allow it more time.

If your inverter reports the consumption as a negative value, add it instead.

**No battery, but a meter at the grid connection**

Use the same templates with the power to the grid minus the power from the grid. Do not do this with a home battery: the battery hides what is missing, and the heat pump would drain it.

**The heat pump goes before the car**

A wallbox that charges with surplus takes what is left. Leave its power out of the consumption, and the heat pump comes first; the wallbox then reduces its power by itself.

```jinja
State:
{{ states('sensor.solar_power') | float - states('sensor.home_consumption') | float
   + (states('sensor.wallbox_power') | float(0) if is_state('select.wallbox_mode', 'Eco') else 0) }}
```

This also keeps the cooling running when you plug in the car, if your heat pump only cools with solar surplus. Only add the wallbox while it really charges with surplus, as the check of its mode does here. With a fixed power it does not make room, and the heat pump would run on power from the grid.

**The battery goes first**

Subtract a reserve as long as the battery is not full:

```jinja
State:
{{ states('sensor.solar_power') | float - states('sensor.home_consumption') | float
   - (3000 if states('sensor.battery_level') | float(0) < 90 else 0) }}
```

## Entities

| Entity | Description |
|---|---|
| Energy management | Switch: releases power. Off means Home Assistant only observes. |
| Power | What the heat pump uses right now. |
| Requested power | What the heat pump would like to have, also while it stands still and waits. Unknown for the first five minutes, during a fault, and as long as there is no controller. |
| Released power | What Home Assistant releases. While observing, this is what it would release; while it waits or prepares, 0. |
| Activity | Heating, hot water, cooling, pool, pool and heating, defrosting, fault or off. |
| Fault | On while the heat pump reports a fault. |
| Available power | Diagnostic: average surplus plus what the heat pump uses already. |
| Controller role | Diagnostic: observing, waiting, preparing, active, or another controller was found. |
| Controller | Diagnostic, disabled by default: any controller is connected to the heat pump. |

## How the values are updated

Your surplus is measured every 30 seconds, and the gateway is asked every 30 seconds. An answer usually takes a few seconds, sometimes up to a minute. Decisions are based on the average of three minutes. A surplus sensor that is unavailable ends the release at once.

## What happens when something fails

- **The gateway does not answer:** the last values stay for two minutes, then the entities become unavailable. The heat pump drops a release by itself about four minutes after the last write.
- **Home Assistant stops:** the release is withdrawn. If that is not possible, the heat pump drops it by itself after about four minutes.
- **Home Assistant starts:** it waits until the old release has expired and then writes zero for five minutes. This takes about ten minutes.
- **Another controller appears:** Home Assistant turns its energy management off, creates a repair issue, and does not write any more.

## Example automation

Get a message when the heat pump reports a fault:

```yaml
triggers:
  - trigger: state
    entity_id: binary_sensor.heat_pump_fault
    to: "on"
    for: "00:05:00"
actions:
  - action: notify.notify
    data:
      message: The heat pump reports a fault.
```

## Known limitations

- A release cannot be taken back once a hot water charge has started. It can also start up to an hour after a short release.
- If another controller always writes the same value as Home Assistant, it is only noticed when the values differ.
- The gateway uses unencrypted HTTP with a simple encryption of the content. Anyone in your home network could record and repeat messages.
- Nobody sets the clock of the gateway any more when the energy manager of the manufacturer is gone. Check it after a change of daylight saving time.

## Troubleshooting

| Problem | Solution |
|---|---|
| "The gateway refused to pair" | Another controller is paired, or the device password is wrong. |
| "This is not the pairing value" | Copy all 64 characters again. |
| The line for the pairing value prints less than 64 characters | Use version 3.11.0 of the app, this one is known to work. |
| The line for the pairing value reports a `KeyError` | Take the file of the app with `arm64` in its name. |
| Energy management turns itself off | Another controller is active, see the repair issue. |
| Energy management cannot be turned on | The heat pump has another ID than 172, see [Supported devices](#supported-devices). |
| Requested power stays unknown | Without a controller the heat pump does not report it. Turn on the energy management, or wait five minutes. |
| No release although the sun is shining | Compare **Available power** with **Requested power**: it has to be 350 W higher for three minutes. |

For a bug report, download the diagnostics on the device page. They contain no passwords, keys or addresses.

## Removal

1. Turn off **Energy management**.
2. Delete the integration under **Settings > Devices & services**, then remove it in the Marketplace.

Home Assistant keeps the key of the gateway, so you can set it up again without a reset. To delete it, start the setup again and select **Delete the key**. Home Assistant only offers this while the gateway answers. The pairing itself stays in the gateway; only a reset of the gateway removes it.

## Thanks

- [EMS-ESP](https://github.com/emsesp/EMS-ESP32), which documents what many of the values on the heating bus mean
- [bosch-thermostat-client](https://github.com/bosch-thermostat/bosch-thermostat-client-python), which showed how the gateway encrypts its answers

## License

Apache-2.0, see [LICENSE](LICENSE).
