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
| `held` | Someone was detected inside **after** every door to the area closed. Stays occupied until a door opens, or until the clearing timeout passes with no presence detected. This covers someone asleep out of a sensor's view. |
| `checking` | A door just closed; the area is waiting for activity to decide between `held`/`occupied` and `vacant`. |

### Timeouts

Each area has its own timeout (a `timer` helper), configurable per area:

- **Vacate timeout:** how long an `occupied` area with no presence or
  spillover activity waits before becoming `vacant`. Bedrooms and living
  rooms usually need long values; rooms with nowhere to sit can be short.
- **Checking timeout:** how long a `checking` area waits for activity after a
  door closes before becoming `vacant`. Bedrooms need a long one (for
  example 15 minutes) so someone lying still is picked up.
- **Clearing timeout:** how long a `held` area goes with no presence detected
  before becoming `vacant`, so a false detection cannot leave a closed room
  disarmed forever. Suggested: 1 hour for bathrooms, 3 hours for common
  areas, 10 hours for bedrooms. Only presence sensors restart it.

Any presence or spillover activity restarts the vacate and checking timers.

## Behavior

### Presence sensor triggers in an area

- `vacant` → **`motion` alarm** (see *Alarms*), unless:
  - one of its doors is **open to an `occupied`, `held` or `checking` area** (someone
    walked in from there; the area becomes `occupied`). An area whose door
    is open next to an occupied one is in effect disarmed, and re-arms once
    that neighbor and then the area itself time out;
  - one of its doors opened or closed moments before (the door handles it);
  - or the area is suppressed for the vacuum.

  Otherwise the area becomes `occupied`, or `held` if all its doors are
  closed. Presence explained by a door that just closed makes the area
  `checking` instead, so the checking timeout decides.
- `checking` → `held` if all its doors are closed, else `occupied`. Presence
  within the **door-close settle time** (default 5 s) of one of its doors
  closing is ignored, since a sensor can see the door, or the person closing
  it, as it swings shut. The checking timeout still decides.
- `occupied` → restart the vacate timer; becomes `held` if all doors are
  closed (outside the settle time).
- `held` → restart the clearing timeout.

A Secure Area asks the Secure Doors about open doors with a
`secure_areas_motion_check` event during its alarm confirmation delay; a door
that is open with an `occupied`, `held` or `checking` area on its other side
marks the asking area `occupied`.

### Deciding a `checking` area

A `checking` area becomes `held` (all doors closed) or `occupied` when a
presence sensor turns on after the door-close settle time, or when a
presence sensor is **still on** at the first look, which comes after the
settle time plus the **sensor clear delay** (default 30 s: set it to at least
your sensors' hold time). This catches someone who stays in view the whole
time. Otherwise it keeps waiting until the checking timeout, then becomes
`vacant`. Another of its doors closing while it is checking starts the check
over. A spillover detection restarts the checking timeout, but a spillover
sensor that merely stays on does not keep the area checking (or occupied).

### Sensors coming back online, and restarts

- A door sensor that comes back from `unavailable` already open after a
  **short** outage (up to 5 minutes, as at a restart) updates the areas as if
  it opened, but raises no alarm (it may have opened long ago). After a
  longer outage, such as a battery sensor marked unavailable, its first
  report is treated as a real opening.
- A presence sensor that comes back from `unavailable` already detecting
  after a short outage marks a `vacant` area `occupied`, with no alarm; after
  a long outage it is treated as a real detection.
- When Home Assistant starts or automations reload, an area (and Outside)
  whose timer is not running gets its timer restarted from the full
  timeout. A `held` area stays held until its clearing timeout.
- A timer that finishes just as the area's state changes is ignored, so a
  stale finish cannot skip the checking period.

### Spillover sensor triggers

- `occupied` / `checking` → restart the timer (does not change state). Only
  a new detection does this.
- `held` / `vacant` → ignored.

### A door opens

- If either side is `occupied`, `held` or `checking`: any `vacant` side becomes
  `occupied`, and any `held` side becomes `occupied` (its timer restarts).
  Which way anyone went is not guessed; it is settled when the door closes.
- If **both** sides are `vacant`:
  - **Interior door:** `door` alarm immediately.
  - **Exterior door:** wait a grace period (default 30 s) for a resident to
    arrive home (Secure Area Outside announces it with a
    `secure_areas_arrival` event). If nobody arrives, raise an alarm. The
    inside is only marked `occupied` once the wait ends, so reopening the
    door, or opening another exterior door, cannot make the home look
    occupied and cancel the alarm. An arrival shortly before the door
    opened has already made Outside `checking`, so the door is not an alarm
    at all. Outside is not marked occupied from an empty inside.

### A door closes

Both sides that are `occupied` or `held` become `checking`, and each starts
its checking timer. This applies to Outside too. Detection on a side then
resolves it to `held`/`occupied`; silence resolves it to `vacant`.

Areas joined by open doors are one space: when an area goes from `occupied`
to `checking`, every `occupied` area connected to it through open doors
re-checks too, and so on through the home. For example, with the bedroom
door open, closing the front door makes both the living area and the
bedroom re-check, and each becomes `vacant` after its own checking timeout
if nothing is detected.

### Outside

Outside works like a secure area whose sensors are the cameras' person
detection (for example Frigate occupancy sensors). Camera coverage is assumed
to be partial.

- **Door opens** from an occupied inside area → Outside becomes `occupied`.
- **Door closes** → Outside becomes `checking`. A camera detecting a person
  within its checking timeout (default 5 min) makes it `occupied`; otherwise
  it becomes `vacant`. So someone who goes out and is never seen by a camera
  is not tracked as outside, and coming back in to an empty home needs an
  arrival like any entry.
- **Arrival:** a person arrives home from a named zone, or from `not_home`
  after at least the **minimum time away** (default 10 min) → Outside
  becomes `checking` (or, if already checking, starts its check over), and
  the exterior doors are told with a `secure_areas_arrival` event. They are
  outside and about to come in, so the exterior doors expect them for the
  checking timeout, and a camera seeing them makes Outside `occupied`. A
  phone that only briefly dropped off Wi-Fi, or a person changing from
  `unknown` at a restart, is not an arrival. Person entities need a
  reliable home state: combine the Companion app's location with Wi-Fi or
  ping trackers, or give router trackers a few minutes of `consider_home`.
- **Stays occupied** while cameras keep seeing people; each detection
  restarts its clearing timeout.
- **Becomes vacant** when someone leaves home while it is `occupied`, or
  after the clearing timeout (default 1 h) with no detections. While it is
  `checking` (someone may be about to come in), a departure leaves it to the
  checking timeout.
- Cameras only confirm or extend Outside while **at least one resident is
  home**. With nobody home, a guest or cleaner seen leaving does not keep
  Outside occupied (which would disarm the exterior doors).
- A camera detection while Outside is `vacant` never marks it occupied on its
  own; it only raises an **outside activity** notification.

### Robot vacuum

While the vacuum is moving (`cleaning` or `returning`), plus a short cooldown
after it stops, presence in an area does not raise a `motion` alarm if the
vacuum could have reached it: the area is the vacuum's dock area, or every
door on the path from the dock area is open. An area that became reachable
during a run stays suppressed while the vacuum moves, in case it is shut in.
A paused or stuck (`error`) vacuum is not moving, so it does not suppress
alarms once the cooldown passes. The vacuum is checked again after the alarm
confirmation delay, in case it started moving just before it reported
cleaning. Door events are still processed normally during a run.

Known limitation: "during the run" means since the vacuum's last state
change, so pausing and resuming, or returning to the dock, forgets doors that
were open earlier in the run. This errs towards a false alarm, not a missed
one.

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
  there is one (Android only; iPhones still get the snapshot). Outside
  notifications can also have a button that opens a dashboard path you
  choose (for example a cameras dashboard); on alarms, which need two
  buttons of their own, the dashboard button replaces the camera button.
- On iPhones, `speak` behaves like `alarm`: iOS cannot read the message
  aloud.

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
| **Secure Area Outside** | once | Door and arrival logic for Outside, camera person sensors, outside notifications. |
| **Secure Area Notifier** | once per person | Turns `secure_areas_alert` events into that person's notifications. |

## Helpers you create

- Per secure area, including Outside: one `input_select` (options `vacant`,
  `occupied`, `held`, `checking`) and one `timer`.
- One `input_boolean` for the security mode (alarms on/off).

[examples/secure_areas_helpers.yaml](../examples/secure_areas_helpers.yaml)
is a package that creates them. Outside has helpers like an area, but uses
the Outside blueprint, never a Secure Area automation.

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
- The vacuum running with some doors open and some closed, its cooldown,
  and its error state.
- Someone seen at the glass of the front door of an empty home, and someone
  at home letting a guest in.
- Going out the front door while a roommate is on the couch, and opening
  and closing the door without going out.
- Walking into a room whose door was left open from an occupied area, and
  the same room alarming once the neighbor is vacant.
- Pulling a door shut from outside while the room's sensor sees you.
- A reload with an area's timer lost.
- A phone flapping followed by a camera detection, and a camera detection
  after a real arrival.
- Sensors coming back from `unavailable`.
- iPhone notifications.
- Notification classes, buttons, speech and auto-dismiss.
