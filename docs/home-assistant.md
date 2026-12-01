# Home Assistant clients and migration

The bridge exposes the installed TRV through HA's Matter integration. Which
software can drive it depends on the entity or protocol that software accepts.

For everyday control, open the TRV's device page for its valve, climate,
battery, availability and installed firmware. The [bridge manager](manager.md) discovers existing TRVs, starts new BLE enrollments through S3 0.3.0, and assigns a Matter room sensor by name.

In valve-only mode, the HA thermostat can use its configured room-temperature
entity to calculate an opening and send that percentage to the Matter valve.
The room sensor can use a different integration from the TRV. Feeding a
temperature into the TRV's own regulator requires delivering the reading to
the TRV. The prototype can read a same-fabric Matter temperature sensor
with a scoped View grant. To test permission, use the bridge's read-only
USB probe before configuring a persistent binding.
[Room sensor setup](real-trv-bringup.md) ·
[External room-temperature compatibility](validation/2026-11-29-external-temperature.md)

| Client interface | How it works with the physical TRV |
| --- | --- |
| HA automation or thermostat with a percentage-capable `valve` output | Select the physical Matter valve. HA Core 2026.11.3 sends Open with a target for 1–100%, and Close for 0%. Read its `current_position` and availability. [HA implementation](https://github.com/home-assistant/core/blob/2026.11.3/homeassistant/components/matter/valve.py) |
| Software that selects a `climate` entity and writes a setpoint | The physical thermostat accepts a heating setpoint via `climate.set_temperature`. The command preserves the regulator setting. Clients that also switch the HVAC mode require separate support. [Setpoint test procedure](real-trv-bringup.md#9-test-a-physical-thermostat-setpoint) |
| HA thermostat or automation with a percentage `number` output | Select **Valve opening** on the Matter TRV. Manager 0.3.0 exposes this number automatically. It accepts whole percentages in valve-only mode and reports the observed opening. |
| Stock Better Thermostat 2.0.0 | Enable **Shelly compatibility** for the TRV in the manager and choose the resulting **(Shelly compatibility)** climate in BT. HA's built-in Shelly integration creates that climate and its valve-position number. BT selects its native Shelly adapter and sends absolute percentages. [Setup and migration](manager.md#use-better-thermostat-200) |
| Software using Shelly gateway RPC directly | A per-TRV loopback endpoint implements the Gen3 discovery, status and position operations used by HA Core's Shelly integration. LAN discovery, vendor management and arbitrary Shelly RPC calls are outside this interface. [API scope](architecture.md#home-assistant-shelly-compatibility) |

For each thermostat client, record its version, selected HA entity, outgoing action
and observed feedback for opening, closure and loss of contact. A climate client
needs independent setpoint and mode checks. Before retiring the vendor gateway,
repeat these checks with the original gateway absent for the test valve.
[Capability matrix](matter-mapping.md)

## Temperature entities

An enrolled TRV can have two HA sensors named **Temperature**
(**Temperatura** in Italian). The standalone sensor reads
`TemperatureMeasurement.MeasuredValue`. HA also creates a sensor from
`Thermostat.LocalTemperature` on the same endpoint and uses that attribute as
the climate entity's current temperature. The bridge feeds both attributes
from the same BLE measurement. The requested heating target is a separate
value, `Thermostat.OccupiedHeatingSetpoint`. [HA Matter sensor mappings](https://github.com/home-assistant/core/blob/2026.11.3/homeassistant/components/matter/sensor.py) · [HA Matter climate entity](https://github.com/home-assistant/core/blob/2026.11.3/homeassistant/components/matter/climate.py)

## Better Thermostat compatibility baseline

The original comparison baseline was 2.0.0-Beta2. Its generic adapter lacks
direct valve writes, as does the generic adapter in official 2.0.0. In the
manager's compatibility path, the climate entity is registered by HA's Shelly
integration. Stock BT 2.0.0 recognizes its model, selects its Shelly adapter
and finds the matching writable number. A runtime test covers BT's selection
and its adapter sending 20% and Close on simulated Matter data. After the
operator selected the compatibility climate in the installed BT, the physical
TRV acknowledged 48% and Close and confirmed each position on two reads.
[Released Shelly adapter](https://github.com/KartoffelToby/better_thermostat/blob/2.0.0/custom_components/better_thermostat/adapters/shelly.py)
· [Runtime evidence](validation/results.md#stock-better-thermostat-200-and-ha-valve-opening-numbers)
· [Installed TRV evidence](validation/results.md#better-thermostat-on-one-installed-trv)

A separate upstream contribution could add percentage support directly to
BT's generic Matter path. It is optional for the Shelly compatibility path.
[BT generic adapter](https://github.com/KartoffelToby/better_thermostat/blob/2.0.0/custom_components/better_thermostat/adapters/generic.py)

## Automation migration

Changing the physical climate selected in Better Thermostat only updates BT.
Room automations can also name the old position number in their state triggers,
write targets and feedback variables. Zone automations can name both the
physical climate and its position number in their triggers and room tables.
Check all those references when moving one TRV. Keep the existing BT climate,
room sensor, lock helpers and relay settings. If the replacement entities take
over the original entity IDs, verify each ID against its new device in HA.

With manager 0.3.0 you can also keep `number.set_value` and change only its target to **Valve opening**. Confirm closure and availability on the enrolled Matter valve. To migrate an automation to valve services, use the following mapping.

| Existing action/data | Replacement |
| --- | --- |
| `number.set_value` on valve-opening number | `valve.set_valve_position` with `position` |
| Number value used as physical feedback | `state_attr('valve.example', 'current_position')` |
| Zero-opening command | `valve.close_valve` |
| Command call completion used as closure | Wait for fresh, available physical position equal to zero |

Illustrative HA script fragment (replace entity ids and adapt timeouts to measured latency):

```yaml
sequence:
  - action: valve.close_valve
    target:
      entity_id: valve.example
  - wait_template: >-
      {{ has_value('valve.example') and
         is_state('valve.example', 'closed') and
         state_attr('valve.example', 'current_position') is number and
         state_attr('valve.example', 'current_position') == 0 }}
    timeout: "00:00:30"
    continue_on_timeout: false
```

This fragment only demonstrates service and feedback syntax. It does not establish
freshness by itself; the automation must also confirm a post-command observation or
other measured freshness evidence. An old zero must not satisfy a new closure lease.
Retain the existing boiler lease's owner, expiry, renewal and release rules unchanged.
Retain temperature locking and unavailable-state branches. Validate each automation in
isolation: delayed closure, wrong reported position, unavailable valve, HA restart,
expired lease, and return to service. Never release a boiler dependency solely because
a command was accepted. Keep a rollback copy of the original automations privately.

In the reviewed two-zone installation, each relay has its own 600-second lease,
renewable after 300 seconds. A locked room with an open or unknown TRV blocks
its zone. Once that TRV reports closed, another room may still request heat.
Use the zone automation trace to compare the aggregate assessment, the relay's
reported output and its local timer. The TRV position alone cannot establish
which relay decision the zone controller made. [Validation results](validation/results.md#zone-automation-compatibility)
