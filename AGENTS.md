# AGENTS.md

Guidance for AI coding agents (and humans) working on this repository.

## What this is

Home Assistant **automation blueprints** (no custom integration) that track
which parts of a home are occupied, using door contact sensors and
presence/spillover sensors, and treat every unoccupied part as armed. Read
[docs/design.md](docs/design.md) before changing behavior: it is the spec.
[README.md](README.md) is the user-facing setup guide.

Keeping this as blueprints, so the owner has no integration to maintain, is
a deliberate choice. Don't propose turning it into a custom integration.

## Layout

| Path | What it is |
|---|---|
| `blueprints/automation/secure_areas/secure_area.yaml` | **Secure Area**: one per area. State machine, timers, `motion` alarms, vacuum suppression. |
| `blueprints/automation/secure_areas/secure_door.yaml` | **Secure Door**: one per door. Links the two sides, `door` alarms, motion-check answers. |
| `blueprints/automation/secure_areas/outside.yaml` | **Secure Area Outside**: once. Outside state from doors, arrivals, departures and camera person sensors; outside notifications. |
| `blueprints/automation/secure_areas/notifier.yaml` | **Secure Area Notifier**: one per person/phone. Companion app notifications, buttons. |
| `docs/design.md` | The spec. Keep it in step with the blueprints. |
| `examples/secure_areas_helpers.yaml` | Package that creates the helpers. |
| `tests/` | Scenario tests against a throwaway HA container. |

## The model (keep these rules)

- **Secure area:** rooms with no door between them. Every area has at least
  one door. State lives in an `input_select` (`vacant`, `occupied`, `held`,
  `checking`) plus a `timer`. `vacant` means armed.
- **Sensors are binary only, and only two kinds:** *presence* (detection
  means someone is in the area; can alarm) and *spillover* (can see outside
  the area; only extends occupancy on a new detection, never alarms). Never
  assume a room is fully covered, or that there is more than one sensor per
  room. Count-based sensors are the user's job (template binary sensors).
- **Door rules:**
  - A door opening never alarms if either side is `occupied`, `held` or
    `checking`.
  - An interior door between two vacant areas alarms immediately.
  - An exterior door into an empty home waits up to the grace period for a
    `secure_areas_arrival` event, and leaves the inside alone until the wait
    ends.
  - On close, the `occupied`/`held` sides go to `checking` and resolve with
    their own sensors.
- **Motion in a vacant area** alarms, unless:
  - one of its doors is open to an `occupied`/`held`/`checking` area (the
    `secure_areas_motion_check` handshake);
  - a door moved moments before;
  - the vacuum is moving (`cleaning`/`returning`) and could be there.
- **Timeouts:**
  - *vacate*: occupied with an open door; about 15 min for bedrooms, 5 min
    for living areas.
  - *checking*: after a door closes; long for bedrooms.
  - *clearing*: a backstop that clears a wrongly `held` room; hours.
- **A room with an open door vacates on its own vacate timeout.** There is
  deliberately no propagation between connected areas.
- **Outside:**
  - Occupied when an exterior door opens from an occupied inside.
  - `checking` on a genuine arrival (from a named zone, or from `not_home`
    after the minimum time away), which also fires `secure_areas_arrival`.
  - Cameras only confirm or extend it while a resident is home. A camera
    alone never marks it occupied.
  - It stays a separate blueprint: merging it into Secure Area was
    considered and rejected.
- **Restarts:** it is acceptable for areas not to fully re-arm after a
  restart. Waking a sleeping person is worse.

Owner-accepted limits are listed in the review PRs and the design doc.
Don't "fix" them without asking.

## Home Assistant pitfalls seen here

- A template that renders the text `false` is a **truthy string** in some
  contexts. In templates that return a boolean, write `{{ false }}` /
  `{{ true }}`, not bare words.
- Automation-level `variables` are rendered **when the trigger fires**. In
  `queued` mode, re-read live state (`is_state(...)`, `states(...)`) after
  any delay or wait before acting. The timer-finish branches guard on
  `is_state(state_entity, current)` and an idle timer.
- `context` isn't available in automation variables; use
  `trigger.event.context.id`.
- `timer.start` with `duration: 0` uses the timer's default, so clamp
  durations to at least 1 s. Duration inputs can be a mapping or a string:
  reuse the existing conversion snippet.
- Re-selecting the current `input_select` option fires no state change. To
  restart a check, call `timer.start` directly.
- Removing a blueprint input is safe: existing automations that still set
  it are ignored. The test config keeps a stale input on purpose to prove
  this. Adding an input needs a sensible default.
- YAML anchors work inside blueprints, including reusing a variable template
  later in `actions` (see `&vacuum_template`).
- Companion app details:
  - Android remembers a channel's sound the first time it is used.
  - `alarm_stream` and TTS (`message: TTS`) are Android-only.
  - `entityId:` button URIs are Android-only.
  - iOS uses `push.interruption-level`.

## Testing

The tests need Podman (or Docker; the runner reads logs with `podman logs`),
Python 3 and `requests`.

```sh
tests/stop_ha.sh --clean && tests/start_ha.sh   # fresh HA on 127.0.0.1:18123
python3 tests/run_scenarios.py                   # all scenarios (~20 min)
python3 tests/run_scenarios.py name1 name2       # selected scenarios
tests/stop_ha.sh                                 # stop when done
```

- The tests use fake entities set over the REST API and short timeouts:
  [tests/ha-config/automations.yaml](tests/ha-config/automations.yaml) holds
  the instances, and `tests/ha-config/configuration.yaml` the helpers.
- Alerts and notifications are read back from the HA log through the
  `TESTALERT`, `TESTNOTIFY`, `TESTIOSNOTIFY` and `TESTSIREN` markers.
- Every behavior change gets a scenario (`def sc_<name>()` with a one-line
  docstring) in [tests/run_scenarios.py](tests/run_scenarios.py).
- Run the full suite on a **fresh** instance before opening a PR. After
  starting HA, check `podman logs ha-sa-test` for blueprint load errors.
- When a scenario fails, first rule out the test's own timing or setup:
  - leftover timers from earlier steps;
  - `reset()` changing people, which counts as an arrival;
  - checking-timeout margins.
- The full suite outlasts a 10-minute tool timeout, so run it in the
  background.
- Not covered by tests: real phone delivery, iPhones, real sensor timing,
  and the 5-minute "long outage" rule.

## Privacy

This repo is **public**. Nothing pushed may identify the owner's home or
people:
- no real entity IDs, room layouts or names;
- no addresses or coordinates (the test config uses 0/0);
- no tokens.

Use generic names (alice/bob, Main, Bedroom, porch/yard). Keep house-specific
setup notes out of the repo. Files starting with `_` are gitignored for
scratch, and `tests/_auth.json` holds the test instance's token.

## Workflow

- Work on a branch and open a PR against `main`. The owner reviews and
  merges. Never push to `main` or merge yourself.
- Keep a PR to one change or one review round. Update `docs/design.md`,
  `README.md` and the input descriptions in the same PR as the behavior
  change.
- Independent reviews have been useful: a fresh agent reads the whole code
  and spec (read-only). Check each finding against the code before acting,
  and bring design choices to the owner rather than deciding them.
- End commit messages with the `Co-Authored-By` line your tooling requires.
