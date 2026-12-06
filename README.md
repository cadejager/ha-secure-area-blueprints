# Secure Area Blueprints

Home Assistant automation blueprints that track which parts of a home are
occupied, using door contact sensors and motion/presence sensors, and treat
every unoccupied part as armed: a presence sensor detecting someone in an
empty area, or a door opening between two empty areas, raises an alarm.

The same occupancy states can drive lights, media and climate automations.

There is no custom integration to install: just four blueprints and a few
helpers. See [docs/design.md](docs/design.md) for the full behavior.

## Concepts

- **Secure area:** one or more rooms with no door between them. Doors
  separate secure areas. **Outside** is a secure area on the far side of
  every exterior door.
- **Presence sensor:** detection means someone is in the area. Can mark the
  area occupied and raise alarms.
- **Spillover sensor:** can also see outside the area (for example into a
  hallway). Only keeps an occupied area occupied; never raises alarms.
- **Area states:**
  - `vacant`: nobody inside; armed.
  - `occupied`: someone inside, a door is open; becomes vacant after the
    vacate timeout with no activity.
  - `held`: someone was seen after every door closed; stays occupied until a
    door opens, or until the clearing timeout passes with no presence
    detected (someone asleep out of view).
  - `checking`: a door just closed; waiting for activity to decide.

## Blueprints

| Blueprint | Use it | Import |
|---|---|---|
| **Secure Area** | once per secure area | [![Import](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcadejager%2Fha-secure-area-blueprints%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fsecure_areas%2Fsecure_area.yaml) |
| **Secure Door** | once per door | [![Import](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcadejager%2Fha-secure-area-blueprints%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fsecure_areas%2Fsecure_door.yaml) |
| **Secure Area Outside** | once | [![Import](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcadejager%2Fha-secure-area-blueprints%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fsecure_areas%2Foutside.yaml) |
| **Secure Area Notifier** | once per person | [![Import](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcadejager%2Fha-secure-area-blueprints%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fsecure_areas%2Fnotifier.yaml) |

You can also copy the files from `blueprints/automation/secure_areas/` into
`<config>/blueprints/automation/secure_areas/` and reload automations.

## Setup

1. **Create the helpers.** For each secure area, and for Outside, create
   (Outside uses its own blueprint in step 4, never a Secure Area
   automation):
   - an **input_select** with the options `vacant`, `occupied`, `held`,
     `checking`, and
   - a **timer** (turn on "Restore" so it survives restarts).

   Also create one **input_boolean** for the security mode (alarms on/off).
   [examples/secure_areas_helpers.yaml](examples/secure_areas_helpers.yaml)
   is a package that creates them all at once.

2. **Secure Area**, one automation per area. Pick its helpers, its doors, and
   its presence and spillover sensors, and set its timeouts:
   - **Vacate timeout:** how long an occupied area with an open door must be
     quiet before it becomes vacant. For example 15 minutes for bedrooms, 5
     minutes for a living area, less for rooms with nowhere to sit. A room
     whose door is left open becomes vacant this way, on its own timeout,
     even after everyone has left through another door.
   - **Checking timeout:** after a door closes, how long to wait for someone
     to be detected. Use about 15 minutes for bedrooms, so someone lying
     still is picked up.
   - **Clearing timeout:** a held room with no presence detected for this
     long becomes vacant. About 1 hour for bathrooms, 3 hours for common
     areas, 10 hours for bedrooms.
   - **Sensor clear delay:** how long the area's presence sensors stay on
     after someone leaves their view. A sensor still on this long after a
     door closes means someone is inside.
   - **Door-close settle time:** presence this soon after a door closes is
     ignored, since the sensor may see the door or the person closing it.
   - **Robot vacuum (optional):** the vacuum entity, whether its dock is in
     this area, and which doors lie between the dock and this area.

3. **Secure Door**, one automation per door. Pick the two areas' helpers.
   For an exterior door, turn on **Exterior door**, use the Outside helper as
   side B. **Arrival grace period** is how long a door opening into an
   empty home waits for a phone to arrive before alarming (an arrival
   shortly before the door opens already counts, through Outside).

4. **Secure Area Outside**, once. Pick the Outside helpers, the people
   who live here, and the camera person sensors (for example Frigate's
   `binary_sensor.<camera>_person_occupancy`). Outside re-checks with the
   cameras whenever an exterior door closes, so someone who goes out stays
   tracked only if a camera sees them. A resident arriving home marks it
   `checking` for the checking timeout, which is how the exterior doors know
   someone is about to come in. Make sure each person's home state is
   reliable (Companion app location combined with Wi-Fi or ping, or a few
   minutes of `consider_home` on router/ping trackers), and that the camera
   sensors only see the property (use Frigate zone sensors or masks if a
   camera sees the street). **Minimum time away** keeps
   a phone briefly dropping off Wi-Fi from counting as an arrival.

5. **Secure Area Notifier**, once per person. Pick the person, enter
   their phone's Companion app notify action (for example
   `notify.mobile_app_pixel_8`), the phone type (Android or iPhone), and set
   the three notification classes:

   | Class | Default sound | Typical use |
   |---|---|---|
   | Alarm while this person is home | `speak` | Wake them up. |
   | Alarm while this person is away | `normal` | A normal notification. |
   | Outside activity | `silent` | A quiet snapshot of who is at the door. |

   Sound options: `silent`, `normal` (muted by silent mode), `alarm` (breaks
   through silent mode), `speak` (alarm, plus the phone reads the message
   aloud). Alarm notifications have **Sound alarm** (runs the siren actions
   you configure, for example a buzzer tune) and **Disable alarms** (turns
   off the security mode) buttons.

6. **Turn on the security mode** helper.

## Tuning tips

- Start with both alarm classes set to `normal` or `silent` for a week or
  two, then make the home class louder once you trust it.
- Watch the area helpers' history while you move around. An area that goes
  `vacant` while someone is in it needs a longer vacate or checking timeout.
- A sensor zone that can see past the area's doors belongs in **spillover**,
  not presence.
- The blueprints take binary sensors only. Some sensors report a people
  count per zone instead (for example the LD2450 radar). Make a template
  binary sensor for each zone that is on when its count is above 0, for
  example `{{ states('sensor.office_zone_1_target_count') | int(0) > 0 }}`,
  and use that.
- Android remembers a notification channel's sound the first time it is used.
  To change a class's sound later, either use a new channel name or change
  the channel in Android's notification settings.

## Using the states in other automations

The area helpers are ordinary entities. For example, turn off a room's
lights when it becomes vacant:

```yaml
triggers:
  - trigger: state
    entity_id: input_select.secure_area_main
    to: vacant
actions:
  - action: light.turn_off
    target:
      area_id: living_room
```

## Testing

`tests/` runs the blueprints in a throwaway Home Assistant container (Podman
or Docker) with fake doors, sensors and people, and checks scenarios such as
sleeping out of view, leaving through one door and returning through
another, a guest home alone, and the robot vacuum.

```sh
tests/start_ha.sh
python3 tests/run_scenarios.py          # or name specific scenarios
tests/stop_ha.sh --clean
```

The runner needs Python 3 with `requests`.

## License

[AGPL-3.0](LICENSE)
