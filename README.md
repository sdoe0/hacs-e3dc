# Homeassistant E3DC S10 - Git Version

This integration will interface with the E3DC Storage systems supporting the RCSP
protocol. Its  Fork of torbennehmers [hacs-e3dc](https://github.com/torbennehmer/hacs-e3dc).


## Disclaimer

This integration is provided without any warranty or support by E3DC
. I do not take responsibility for any problems it may cause in
all cases. Use it at your own risk.

## Installation

The recommend way to install this extension is using Marketplace. If you want more
control, use the manual installation method.

### Marketplace Installation

1. Go to *Marketplace -> Integrations*
1. Click the Triple-Dot menu on the top right and select *Custom Repositories*
1. Set `https://github.com/sdoe0/hacs-e3dc.git` as repository name for
   the category *Integrations*
1. Open the repository (it will be displayed by default), select *Download* and
   confirm it
1. Restart Home Assistant
1. In the HA UI go to *Configuration -> Integrations* click "+" and search for
   "E3DC Remote Storage Control Protocol (Git)"

## Configuration

Once you add the integration, you'll be asked to authenticate yourself for a
local connection to your E3DC.

- **Username:** Your E3DC portal user name
- **Password:** Your E3DC portal password
- **Hostname:** The Hostname or IP address of the E3/DC system
- **RSCP Password:** This is the encryption key used in RSCP communications. You
  have to set on the device under *Main Page -> Personalize -> User profile ->
  RSCP password.*

### RSCP configuration

Right now, the integration will use the default configuration provided by
pye3dc. Additional PVIs, powermeters or batteries not covered yet by an option
flow. You can find details about these options at the [pye3dc
readme](https://github.com/fsantini/python-e3dc#configuration).


## Battery locks

| Entity | Description |
| --- | --- |
| Discharge lock, Charge lock (switches) | Lock discharging or charging the battery until they are turned off again, even if Home Assistant is not running. The other direction is not affected. |
| Apply idle periods (switch) | Turns all idle periods (*Sperrzeiten*) on or off. |
| Idle period 1, 2, ... (switch, type, from, until) | The idle periods which are stored in the E3DC. Name and weekdays are listed in the attributes of the switch. |
| Wallbox battery discharge in sun mode / in mixed mode (switches) | Only lock discharging the battery into the car. |

The locks set the limit of the operating range (*Smart-Funktionen -> SmartPower*) to 0 W.
Previous limits are restored afterwards, unless Home Assistant has been restarted in the
meantime. In this case, the battery may be used without a limit again. Keep in mind:

- According to a [post in the ioBroker forum](https://forum.iobroker.net/post/1248183), the
  E3DC writes each change of the limits to its internal storage. So use the locks a few
  times a day, but not to control the battery every few minutes. The operation mode *Idle*
  is meant for this, but it stops charging as well.
- It is not documented whether a lock also applies to emergency power. If you rely on
  emergency power, test it while the lock is on.

The service `set_idle_period` creates an idle period or changes the one with the same
name, `delete_idle_period` deletes it:

```yaml
action: e3dc_rscp.set_idle_period
data:
  device_id: 64d3b74a1bcf319288844ff9e93e4010
  name: Cheap power
  type: discharge
  weekdays: [mon, tue, wed, thu, fri]
  start: "01:00:00"
  stop: "05:00:00"
```

The E3DC only accepts the complete list of idle periods. If it does not report the
existing ones reliably, nothing is changed and you get an error message.

## Other controls

Settings only have an entity if your E3DC supports them. Changed settings are read back,
you get an error message if the E3DC did not take them over.

| Function | Entities |
| --- | --- |
| Operating range | Manual power limits, maximum charge and discharge, minimum required discharge |
| Operation mode | Mode (normal, idle, discharge, charge, charge from grid) and its power. It ends if Home Assistant stops. |
| Manual charge | Start and stop, amount of energy |
| Price-based charging | On/off, price limit, state of charge, months (disabled by default) |
| Emergency power | Delay, start on failure of a single phase, reserve, limits for the wallbox (see below) |
| Wallbox | Pause charging, boost mode, charge strategy, phases, minimum current, holding time, priority of the battery. Disabled by default: RFID, key switch, bidirectional charging, charging without connection, state of charge of the car |
| Smart home actuators | One switch each. Switching them may end the automatic mode of the E3DC. |
| System | Acknowledge errors, buzzer. Disabled by default: restart, reboot, install updates |

The *battery capacity reserved for the house on emergency power* is named after the portal.
The RSCP documentation describes the same value the other way round, as the energy which the
wallbox may take from the battery. Check its effect before you rely on it.

Functions that concern the safety of the system or that are reserved for installers have no
entities, for example starting emergency power, feed-in limits, battery training, grid and
network settings. Their requests can still be sent by the service `send_telegram` with
`allow_write: true`.


## my-PV heater

If your E3DC controls an AC ELWA or AC THOR from my-PV, each of them shows up as a
device named *my-PV heater*. The integration only talks to the E3DC, never to the heater
itself. Therefore, it has to be set up on the display of the E3DC first
(*Smart-Funktionen -> Smart Home -> my-PV*).

| Entity | Description |
| --- | --- |
| Water temperature, Power, Maximum temperature, Status | Values reported by the heater. The maximum temperature can only be changed on the heater itself. |
| Control by E3DC (switch) | Turns the control by the E3DC on or off . |
| Surplus mode (select) | Which power is used for heating: power that would be fed in , power that would be curtailed  or no surplus at all . |
Boost 15 minutes, Stop boost (buttons) | Heats with full power, regardless of the surplus. |
|Active time windows | Number of active time windows of the, all windows are listed in its attributes.

The service `mypv_boost` starts a boost of up to 240 minutes, a duration of zero stops
it. `mypv_set_window` changes one of the existing time windows, for example its minimum
temperature (35 to 65 °C). Both the boost and the time windows may draw power from the
grid or the battery.


## Upstream source

The extension is based on [Python E3DC
library](https://github.com/fsantini/python-e3dc) from @fsantini. The general considerations mentioned in his project do apply to this integration.
