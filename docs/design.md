# Secure Area Blueprints: Design

This document describes how the blueprints in
`blueprints/automation/secure_areas/` behave.

## Goal

Track whether each part of a home is occupied, using door contact sensors and
motion/presence sensors, and treat every unoccupied part as "armed". The same
occupancy data can drive lights, media and climate automations.

The project is a set of Home Assistant **automation blueprints** plus a few
helpers that you create yourself. No custom integration is needed, so there is
no Python code to maintain.

## Concepts

### Secure area

A **secure area** is one or more Home Assistant areas with no door between
them, for example a living room, kitchen and hallway that are open to each
other. Doors separate secure areas from each other. A special **Outside** area
is on the far side of every exterior door.

### Sensor roles

Each presence/motion sensor (or each zone of a multi-zone sensor) is assigned
to a secure area in one of two roles:

| Role | Meaning | Can mark the area occupied? | Can raise an alarm? |
|---|---|---|---|
| **Presence** | Detection means someone is inside this area. | Yes | Yes |
| **Spillover** | Can also see beyond the area, for example into the hallway through a doorway. | No: it can only keep an already occupied area occupied. | No |

No area is assumed to be fully covered. A presence sensor that sees nothing
never proves an area is empty on its own; emptiness is decided by a timeout
(see below) and by door state.

### Area states

Each secure area has one state, stored in an `input_select` helper:

| State | Meaning |
|---|---|
| `vacant` | Nobody is believed to be inside. The area is effectively **armed**. |
| `occupied` | Someone is inside, and at least one of its doors is open (or it has no doors). |
| `held` | Someone was detected inside **after** every door to the area closed. Stays occupied with no timeout until a door opens. This covers someone asleep out of a sensor's view. |
| `checking` | A door just closed; the area is waiting for activity to decide between `held`/`occupied` and `vacant`. |

### Timeouts

Each area has its own timeout (a `timer` helper), configurable per area:

- **Vacate timeout:** how long an `occupied` area with no presence or
  spillover activity waits before becoming `vacant`. Bedrooms and living
  rooms usually need long values; rooms with nowhere to sit can be short.
- **Checking timeout:** how long a `checking` area waits for activity after a
  door closes before becoming `vacant`.

Any presence or spillover activity restarts the timer. `held` areas do not
run a timer.

## Behavior

### Presence sensor triggers in an area

- `vacant` → **`motion` alarm** (see *Alarms*), unless the detection is
  explained by a door that opened from an occupied area moments before, or the
  area is suppressed for the vacuum. The area becomes `occupied`
  (or `held` if all its doors are closed).
- `checking` → `held` if all its doors are closed, else `occupied`.
- `occupied` → restart the vacate timer; becomes `held` if all doors closed.
- `held` → no change.

### Spillover sensor triggers

- `occupied` / `checking` → restart the timer (does not change state).
- `held` / `vacant` → ignored.

### A door opens

- If either side is `occupied`, `held` or `checking`: any `vacant` side becomes
  `occupied`, and any `held` side becomes `occupied` (its timer restarts).
- If **both** sides are `vacant`:
  - **Interior door:** `door` alarm immediately.
  - **Exterior door:** wait a grace period (default 30 s) for an **arrival**
    (the number of `person` entities at home increases). An arrival up to the
    grace period *before* the door opened also counts. If none arrives,
    raise an alarm. If Outside is `occupied`, an exterior door never raises
    an alarm.

For an exterior door, the direction matters for Outside:

- **Going out** when the door's optional *inside approach sensors* (presence
  sensors that see the inside of the door) were active in the last few
  seconds. Without them, going out is assumed when the inside is occupied and
  Outside is vacant. Outside becomes `occupied`.
- **Coming in** otherwise. The inside becomes `occupied`, and an occupied
  Outside becomes `checking` (someone else may still be out there).

### A door closes

Both sides that are not `vacant` become `checking`, and each starts its
checking timer. Detection on a side then resolves it to `held`/`occupied`;
silence resolves it to `vacant`.

### Outside

Outside has no motion sensors of its own; its state comes from doors, people
and optional camera person detection (for example Frigate occupancy sensors).
Camera coverage is assumed to be partial.

- **Exit:** an exterior door opens from an occupied inside area → Outside
  becomes `occupied`.
- **Arrival:** the number of people home increases **and**, within a
  configurable window, a camera detects a person or an exterior door opens →
  Outside becomes `occupied`. An increase with neither (for example a phone
  rejoining Wi-Fi while its owner is inside) changes nothing.
- **Stays occupied** while you are outside, even if no door opens for a long
  time. Camera detections restart its timeout.
- **Becomes vacant** when:
  - someone comes inside and no camera sees a person for a few minutes, or
  - the number of people home decreases (someone left), or
  - its long safety timeout expires.
- A camera detection while Outside is `vacant` never marks it occupied on its
  own; it only raises an **outside activity** notification.

### Robot vacuum

While the vacuum entity is cleaning (plus a short cooldown after it docks),
presence in an area does not raise a `motion` alarm if the vacuum could have
reached it: the area is the vacuum's dock area, or every door on the path from
the dock area is open. An area that became reachable during a run stays
suppressed until the run ends, in case the vacuum is shut in. Door events are
still processed normally during a run.

### Away mode

There is no separate away mode. When nobody is home and every area is
`vacant`, every area is armed and every exterior door needs an arrival within
its grace period. A guest left at home keeps their area occupied, so leaving
does not arm the area they are in.

## Alarms and notifications

Blueprints never send notifications directly. They fire a Home Assistant event,
`secure_areas_alert`, with data such as:

```yaml
kind: motion | door | outside_activity
area: <secure area name>
entity_id: <sensor or door that caused it>
message: <human-readable text>
```

A **Security Notifier** blueprint, used once per person, listens for these
events and sends that person a notification through the Home Assistant
Companion app (`notify.mobile_app_*`). Whether the person counts as home or
away comes from their own `person` entity.

Each notifier has three notification classes:

1. **Alarm while this person is home**
2. **Alarm while this person is away**
3. **Outside activity:** someone seen by an outside camera.

Every notification can include a camera snapshot. The Outside blueprint pairs
each camera person sensor with its camera entity, and each exterior door with
the camera that watches it, so an outside activity notification shows the
person at that door, and a `door` alarm on an exterior door shows that door's
camera.

Each class has the same settings:

| Setting | Options |
|---|---|
| **Sound** | `silent`: no sound or vibration. `normal`: the phone's normal notification sound, so silent mode and Do Not Disturb mute it. `alarm`: plays on the alarm audio stream and breaks through silent mode and Do Not Disturb. `speak`: like `alarm`, and the phone also reads the message aloud at full volume (Android TTS on `alarm_stream_max`). |
| **Swipe to dismiss** | Whether the notification can be swiped away, or stays (Android `persistent`) until it is cleared by auto-dismiss or tapped. |
| **Auto-dismiss** | Clear the notification after this many minutes, or `0` to keep it until dismissed. For outside activity the time counts from when the camera stops seeing the person (a new detection restarts it); for alarms it counts from when the alarm was sent. |

Every notification also:

- Has a **tag** per source (for example per camera or per area), so a new
  detection at the same place replaces the old notification instead of
  stacking, and auto-dismiss can clear it with `clear_notification`. This
  works on both Android and iOS.
- Is sent with high priority and `ttl: 0`, so Android delivers it
  immediately.
- Has a button that opens the related camera in the Companion app, when
  there is one, and optionally a second button that opens a dashboard path
  you choose (for example a cameras dashboard).

Alarm notifications (`motion` and `door`) also have two buttons:

- **Sound alarm:** runs the **siren actions** you configure on the
  notifier, for example playing a tune on the buzzers of your presence
  sensors or turning on a siren.
- **Disable alarms:** turns off the security mode helper, which stops any
  further `motion` and `door` alarms until it is turned back on.

The notifier waits a configurable time (default 10 minutes) for a button
press, and ignores it after that.

Notes:

- On Android, sound is controlled by the notification **channel**, and the
  phone remembers a channel's sound the first time it is used. Each class
  therefore uses its own channel name (configurable), and `alarm` uses the
  Companion app's special `alarm_stream` channel. On iOS, `alarm` uses the
  `critical` interruption level, which needs the critical-alerts permission
  granted in the app.
- While the system is being tuned, set both alarm classes to `silent` or
  `normal`.

### Security mode

One `input_boolean` helper turns alarms on or off for the whole system. When it
is off, occupancy is still tracked (for lights, media and so on) and no
`motion` or `door` alerts fire. Outside activity alerts fire either way.

## Blueprints

| Blueprint | Used | Purpose |
|---|---|---|
| **Secure Area** | once per secure area | Presence/spillover sensors, timers, vacuum suppression, `motion` alarms. |
| **Secure Door** | once per door | Links two areas (or an area and Outside); updates both on open/close; exterior-door grace period. |
| **Outside** | once | Exit/arrival logic, camera person sensors, Outside timeout. |
| **Security Notifier** | once per person | Turns `secure_areas_alert` events into that person's notifications. |

## Helpers you create

- Per secure area, including Outside: one `input_select` (options `vacant`,
  `occupied`, `held`, `checking`) and one `timer`.
- One `input_boolean` for the security mode (alarms on/off).

An example YAML package that creates these will be included.

## Testing

`tests/` starts a throwaway Home Assistant container (Podman or Docker) with
the blueprints mounted, fake doors, sensors, people and vacuum whose states
are set through the REST API, and short timeouts. `tests/run_scenarios.py`
then plays through scenarios and checks the area states and the alerts and
notifications that were sent, including:

- Sleeping out of sensor view with the door closed, and walking out in the
  morning.
- Walking out of a room and pulling the door shut behind you.
- Presence in a closed, vacant room while the rest of the home is occupied.
- A spillover sensor seeing hallway activity.
- An interior door opening between two vacant areas.
- Leaving through one exterior door, staying outside, returning through
  another.
- Coming home with and without a phone arriving in time, and a phone
  arriving just before the door opens.
- A guest at home while every resident is away.
- A phone dropping off and rejoining Wi-Fi while its owner is inside.
- The vacuum running with some doors open and some closed, and its
  cooldown.
- Notification classes, buttons, speech and auto-dismiss.
