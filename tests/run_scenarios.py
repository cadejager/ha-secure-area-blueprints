#!/usr/bin/env python3
"""Scenario tests for the Secure Areas blueprints.

Runs against the throwaway Home Assistant started by tests/start_ha.sh. Doors,
sensors, people and the vacuum are fake entities: this script sets their
states through the REST API and checks the area helpers and the alerts that
the blueprints log.

Usage: python3 tests/run_scenarios.py [scenario-name ...]
"""

import json
import pathlib
import subprocess
import sys
import time

import requests

BASE = "http://127.0.0.1:18123"
CONTAINER = "ha-sa-test"
CLIENT_ID = BASE + "/"
AUTH_FILE = pathlib.Path(__file__).parent / "_auth.json"

AREAS = ["main", "bedroom", "bath", "laundry", "outside"]
DOORS = ["door_front", "door_bedroom", "door_bath", "door_laundry", "door_back"]
SENSORS = [
    "main_presence", "main_near_front", "bedroom_presence", "bedroom_spillover",
    "bath_presence", "laundry_presence", "porch_person_occupancy",
    "yard_person_occupancy",
]


# --------------------------------------------------------------------------
# Auth: onboard the fresh instance once, then reuse its refresh token.

def _token():
    if AUTH_FILE.exists():
        refresh = json.loads(AUTH_FILE.read_text())["refresh_token"]
        r = requests.post(BASE + "/auth/token", data={
            "grant_type": "refresh_token", "refresh_token": refresh,
            "client_id": CLIENT_ID})
        r.raise_for_status()
        return r.json()["access_token"]
    import secrets
    r = requests.post(BASE + "/api/onboarding/users", json={
        "client_id": CLIENT_ID, "name": "Tester", "username": "tester",
        "password": secrets.token_urlsafe(16), "language": "en"})
    r.raise_for_status()
    code = r.json()["auth_code"]
    r = requests.post(BASE + "/auth/token", data={
        "grant_type": "authorization_code", "code": code, "client_id": CLIENT_ID})
    r.raise_for_status()
    tok = r.json()
    AUTH_FILE.write_text(json.dumps({"refresh_token": tok["refresh_token"]}))
    return tok["access_token"]


S = requests.Session()


def setup():
    S.headers["Authorization"] = "Bearer " + _token()


def set_state(entity, state, **attrs):
    r = S.post(f"{BASE}/api/states/{entity}", json={"state": state, "attributes": attrs})
    r.raise_for_status()


def state(entity):
    r = S.get(f"{BASE}/api/states/{entity}")
    return r.json()["state"] if r.status_code == 200 else None


def call(domain, service, **data):
    r = S.post(f"{BASE}/api/services/{domain}/{service}", json=data)
    r.raise_for_status()


def fire(event, **data):
    S.post(f"{BASE}/api/events/{event}", json=data).raise_for_status()


# --------------------------------------------------------------------------
# Log scraping for alerts and notifications.

class Log:
    def __init__(self):
        self.since = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - 1))

    def lines(self, marker):
        res = subprocess.run(["podman", "logs", "--since", self.since, CONTAINER],
                             capture_output=True, text=True)
        out = res.stdout + res.stderr
        found = []
        for line in out.splitlines():
            if marker in line:
                payload = line.split(marker, 1)[1].replace("\x1b[0m", "").strip()
                try:
                    found.append(json.loads(payload))
                except ValueError:
                    found.append(payload)
        return found

    def alerts(self):
        return self.lines("TESTALERT")

    def notifications(self):
        return self.lines("TESTNOTIFY")

    def errors(self):
        out = subprocess.run(["podman", "logs", "--since", self.since, CONTAINER],
                             capture_output=True, text=True)
        text = out.stdout + out.stderr
        return [l for l in text.splitlines()
                if ("ERROR" in l or "Error" in l) and "secure_areas_test" not in l]


# --------------------------------------------------------------------------
# Scenario helpers.

def wait(seconds):
    time.sleep(seconds)


def sensor(name, on):
    set_state(f"binary_sensor.{name}", "on" if on else "off")


def door(name, open_):
    set_state(f"binary_sensor.door_{name}", "on" if open_ else "off")


def area(name):
    return state(f"input_select.area_{name}")


def set_area(name, value):
    call("input_select", "select_option", entity_id=f"input_select.area_{name}", option=value)


def person(name, where):
    set_state(f"person.{name}", where)


def reset(alarms=True, home=("alice",)):
    """Quiet house: everything closed, off and vacant."""
    for s in SENSORS:
        set_state(f"binary_sensor.{s}", "off")
    for d in DOORS:
        set_state(f"binary_sensor.{d}", "off")
    set_state("vacuum.robot", "docked")
    for p in ("alice", "bob"):
        set_state(f"person.{p}", "home" if p in home else "not_home")
    call("input_boolean", "turn_on" if alarms else "turn_off",
         entity_id="input_boolean.security_mode")
    wait(1)
    for a in AREAS:
        set_area(a, "vacant")
    wait(0.5)
    for a in AREAS:
        call("timer", "cancel", entity_id=f"timer.{a}")
    # Let door/vacuum timestamps age past the grace windows.
    wait(5)


class Fail(Exception):
    pass


def expect(label, actual, wanted):
    ok = actual in wanted if isinstance(wanted, (list, tuple, set)) else actual == wanted
    print(f"    {'ok ' if ok else 'BAD'} {label}: {actual!r}" + ("" if ok else f" (wanted {wanted!r})"))
    if not ok:
        raise Fail(label)


def expect_alerts(log, kinds):
    got = [a.get("kind") if isinstance(a, dict) else a for a in log.alerts()]
    expect("alerts", got, [list(kinds)])


# --------------------------------------------------------------------------
# Scenarios.

def sc_bedroom_held_overnight():
    """Go into the bedroom, close the door, get seen again, sleep out of view: stays held."""
    reset()
    set_area("main", "occupied")
    log = Log()
    door("bedroom", True); wait(1)
    sensor("bedroom_presence", True); wait(1)
    door("bedroom", False); wait(1)
    expect("bedroom after door closed", area("bedroom"), "checking")
    sensor("bedroom_presence", False); wait(1.5)  # past the door-close settle time
    sensor("bedroom_presence", True); wait(1)  # seen again after the door closed
    expect("bedroom once seen again", area("bedroom"), "held")
    sensor("bedroom_presence", False)  # now asleep out of view
    wait(12)
    expect("bedroom long after", area("bedroom"), "held")
    expect("main (nobody there)", area("main"), "vacant")
    expect_alerts(log, [])
    # Morning: open the door, walk out. No alarm.
    door("bedroom", True); wait(1)
    sensor("main_presence", True); wait(2)
    expect("main in the morning", area("main"), "occupied")
    expect("bedroom in the morning", area("bedroom"), "occupied")
    expect_alerts(log, [])


def sc_bedroom_left_before_close():
    """Walk out of the bedroom and pull the door shut behind you: bedroom becomes vacant."""
    reset()
    set_area("bedroom", "occupied")
    door("bedroom", True); wait(1)
    sensor("bedroom_presence", True); wait(1)
    sensor("bedroom_presence", False)
    sensor("main_presence", True)
    door("bedroom", False); wait(6)
    expect("bedroom", area("bedroom"), "vacant")
    expect("main", area("main"), ["occupied", "held"])


def sc_bedroom_window_intrusion():
    """Bedroom closed and empty, someone watching TV: motion in bedroom alarms."""
    reset()
    set_area("main", "occupied")
    sensor("main_presence", True)
    log = Log()
    sensor("bedroom_presence", True); wait(3)
    expect_alerts(log, ["motion"])
    expect("bedroom", area("bedroom"), "held")
    notes = log.notifications()
    expect("notifications sent", len(notes) >= 1, True)
    expect("home alarm uses alarm stream", notes[0]["data"].get("channel"), "alarm_stream")


def sc_spillover_never_alarms():
    """Hallway activity seen by the bedroom's spillover zone: no alarm, no occupancy."""
    reset()
    set_area("main", "occupied")
    log = Log()
    sensor("bedroom_spillover", True); wait(3)
    expect("bedroom", area("bedroom"), "vacant")
    expect_alerts(log, [])


def sc_walk_between_rooms():
    """Open bath door from occupied main, go in, close it: no alarm, bath held, main vacates."""
    reset()
    set_area("main", "occupied")
    log = Log()
    door("bath", True); wait(0.3)
    sensor("bath_presence", True); wait(1)
    door("bath", False); wait(1)
    sensor("bath_presence", False); sensor("bath_presence", True)  # moving around inside
    wait(6)
    expect("bath", area("bath"), "held")
    expect("main", area("main"), "vacant")
    expect_alerts(log, [])


def sc_interior_door_both_empty():
    """Interior door opens with both sides vacant: door alarm."""
    reset()
    log = Log()
    door("laundry", True); wait(2)
    expect_alerts(log, ["door"])
    expect("main", area("main"), "occupied")
    expect("laundry", area("laundry"), "occupied")


def sc_out_back_in_front():
    """Leave through the back door (laundry), wander outside, come in the front. Home otherwise empty."""
    reset()
    set_area("laundry", "occupied")
    sensor("laundry_presence", True)
    log = Log()
    door("back", True); wait(1)
    expect("outside after exit", area("outside"), "occupied")
    sensor("laundry_presence", False)
    door("back", False); wait(1)
    sensor("yard_person_occupancy", True); wait(1)  # seen in the yard
    sensor("yard_person_occupancy", False); wait(5)
    expect("laundry after exit", area("laundry"), "vacant")
    wait(10)  # wandering out of camera view
    expect("outside still occupied", area("outside"), "occupied")
    door("front", True); wait(1)
    sensor("main_presence", True); wait(1)
    door("front", False)
    wait(7)
    expect_alerts(log, ["outside_activity"])
    expect("main", area("main"), ["occupied", "held"])
    expect("outside after coming in", area("outside"), "vacant")


def sc_empty_home_front_door_no_arrival():
    """Nobody home, front door opens, no phone arrives: door alarm after grace (away class)."""
    reset(home=())
    log = Log()
    door("front", True); wait(2)
    expect_alerts(log, [])
    wait(5)
    expect_alerts(log, ["door"])
    notes = log.notifications()
    expect("away alarm channel", notes[0]["data"].get("channel"), "Security alarm (away)")


def sc_empty_home_front_door_arrival():
    """Nobody home, front door opens, a phone arrives within grace: no alarm."""
    reset(home=())
    log = Log()
    door("front", True); wait(2)
    person("alice", "home"); wait(5)
    expect_alerts(log, [])


def sc_arrival_before_door():
    """Phone joins Wi-Fi just before the door opens: no alarm."""
    reset(home=())
    log = Log()
    person("alice", "home"); wait(1)
    door("front", True); wait(7)
    expect_alerts(log, [])


def sc_guest_home_alone():
    """Residents away, guest in the living room: guest's area stays occupied, door is fine."""
    reset(home=())
    set_area("main", "occupied")
    sensor("main_presence", True)
    log = Log()
    door("front", True); wait(1)
    sensor("main_presence", False)
    door("front", False); wait(1)
    sensor("main_presence", True); wait(6)
    expect_alerts(log, [])
    expect("main", area("main"), ["occupied", "held"])


def sc_phone_flap_inside():
    """Phone drops off Wi-Fi and rejoins while its owner is inside: Outside unaffected."""
    reset()
    set_area("main", "occupied")
    person("alice", "not_home"); wait(1)
    person("alice", "home"); wait(2)
    expect("outside", area("outside"), "vacant")


def sc_arrival_with_camera():
    """Arrive home, camera sees you in the yard, putter, then come in the back: no alarm."""
    reset(home=())
    log = Log()
    person("alice", "home"); wait(1)
    sensor("yard_person_occupancy", True); wait(1)
    expect("outside after arrival+camera", area("outside"), "occupied")
    sensor("yard_person_occupancy", False); wait(8)
    door("back", True); wait(6)
    expect_alerts(log, ["outside_activity"])
    notes = log.notifications()
    expect("outside notification has back camera image", notes[0]["data"].get("image"),
           "/api/camera_proxy/camera.back")


def sc_camera_alone_not_occupied():
    """A camera sees a person but nobody arrived: Outside stays vacant, notification sent."""
    reset()
    log = Log()
    sensor("porch_person_occupancy", True); wait(2)
    expect("outside", area("outside"), "vacant")
    notes = log.notifications()
    expect("outside notification sent", len(notes), 1)
    expect("silent", notes[0]["data"].get("importance"), "low")


def sc_vacuum():
    """Vacuum runs with the bedroom door open and the bath door closed."""
    reset()
    door("bedroom", True); wait(1)  # (opening into an empty home: reset the areas after)
    set_area("main", "vacant"); set_area("bedroom", "vacant"); wait(5)
    set_state("vacuum.robot", "cleaning"); wait(1)
    log = Log()
    sensor("main_presence", True); wait(3)
    sensor("bedroom_presence", True); wait(3)
    expect("main ignores vacuum", area("main"), "vacant")
    expect("bedroom ignores vacuum", area("bedroom"), "vacant")
    expect_alerts(log, [])
    sensor("bath_presence", True); wait(3)
    expect_alerts(log, ["motion"])


def sc_vacuum_cooldown_then_real():
    """After the vacuum docks and the cooldown passes, motion alarms again."""
    reset()
    set_state("vacuum.robot", "cleaning"); wait(1)
    set_state("vacuum.robot", "docked"); wait(1)
    log = Log()
    sensor("main_presence", True); wait(3)
    expect_alerts(log, [])
    sensor("main_presence", False); wait(3)
    sensor("main_presence", True); wait(3)
    expect_alerts(log, ["motion"])


def sc_alarms_off_tracks_occupancy():
    """Security mode off: no alarms, but occupancy still tracked."""
    reset(alarms=False)
    log = Log()
    sensor("main_presence", True); wait(3)
    expect("main", area("main"), ["occupied", "held"])
    expect_alerts(log, [])


def sc_occupied_times_out():
    """Occupied area with an open door goes vacant after the vacate timeout."""
    reset()
    door("bedroom", True); wait(5)
    set_area("main", "occupied")
    sensor("main_presence", True); wait(1)
    sensor("main_presence", False); wait(6)
    expect("main before timeout", area("main"), "occupied")
    wait(4)
    expect("main after timeout", area("main"), "vacant")


def sc_disable_button():
    """Pressing Disable alarms on a notification turns the security mode off."""
    reset()
    log = Log()
    sensor("main_presence", True); wait(3)
    notes = log.notifications()
    disable = [b["action"] for b in notes[0]["data"]["actions"] if b["title"] == "Disable alarms"][0]
    fire("mobile_app_notification_action", action=disable); wait(1)
    expect("security mode", state("input_boolean.security_mode"), "off")


def sc_sound_button():
    """Pressing Sound alarm runs the siren actions."""
    reset()
    log = Log()
    sensor("main_presence", True); wait(3)
    notes = log.notifications()
    sound = [b["action"] for b in notes[0]["data"]["actions"] if b["title"] == "Sound alarm"][0]
    fire("mobile_app_notification_action", action=sound); wait(1)
    expect("siren ran", len(log.lines("TESTSIREN")), 1)


def sc_speak():
    """Home alarm with sound 'speak' sends a TTS notification too."""
    reset()
    log = Log()
    sensor("laundry_presence", True); wait(3)
    msgs = [n["message"] for n in log.notifications()]
    expect("TTS sent", "TTS" in msgs, True)


def sc_notifier_without_phone():
    """A notifier with no phone selected logs a warning instead of failing."""
    reset()
    log = Log()
    sensor("main_presence", True); wait(3)
    expect("warning logged", len(log.lines("no phone selected")) >= 1, True)
    expect("others still notified", len(log.notifications()) >= 1, True)


def sc_exit_front_roommate_inside():
    """Roommate in the bedroom, you go out the front door, the porch camera sees you, come back later."""
    reset(home=("alice", "bob"))
    set_area("bedroom", "held")
    set_area("main", "occupied")
    log = Log()
    sensor("main_near_front", True); wait(0.5)
    door("front", True); wait(1)
    expect("outside after exit", area("outside"), "occupied")
    sensor("main_near_front", False)
    door("front", False); wait(1)
    sensor("porch_person_occupancy", True); wait(1)
    sensor("porch_person_occupancy", False); wait(5)
    expect("outside after the camera saw you", area("outside"), "occupied")
    expect("main after exit", area("main"), "vacant")
    expect("bedroom", area("bedroom"), "held")
    wait(5)
    door("front", True); wait(1)
    expect_alerts(log, ["outside_activity"])
    expect("main after coming in", area("main"), "occupied")


def sc_main_motion_while_outside():
    """You are outside, roommate in a closed bedroom, motion in the empty living room: alarm."""
    reset(home=("alice", "bob"))
    set_area("bedroom", "held")
    set_area("outside", "occupied")
    log = Log()
    sensor("main_presence", True); wait(3)
    expect_alerts(log, ["motion"])


def sc_outside_notification_payload():
    """Outside notification: tag, persistent setting, camera button; clears a minute after the camera stops."""
    reset()
    log = Log()
    sensor("porch_person_occupancy", True); wait(2)
    note = log.notifications()[0]
    expect("tag", note["data"].get("tag"), "secure_areas_outside_porch_person_occupancy")
    expect("swipe allowed (not persistent)", note["data"].get("persistent"), False)
    expect("ttl", note["data"].get("ttl"), 0)
    sensor("porch_person_occupancy", False)
    wait(65)
    clears = [n for n in log.notifications() if n["message"] == "clear_notification"]
    expect("cleared", len(clears), 1)


def sc_front_door_intruder_seen_inside():
    """Home empty; the approach sensor sees someone at the glass, then the door opens: door alarm."""
    reset(home=())
    log = Log()
    sensor("main_near_front", True); wait(0.5)
    door("front", True); wait(2)
    expect("outside not marked occupied", area("outside"), ["vacant", "checking"])
    wait(5)
    expect_alerts(log, ["door"])


def sc_guest_let_in():
    """Someone in the kitchen lets a guest in the front door: no alarm."""
    reset(home=())
    set_area("main", "occupied")
    sensor("main_presence", True)
    log = Log()
    door("front", True); wait(1)
    sensor("main_near_front", True); wait(7)
    expect_alerts(log, [])


def sc_open_door_to_occupied_area():
    """Bath door left open, bath timed out; walking in from the occupied main area: no alarm."""
    reset()
    door("bath", True); wait(1)
    set_area("main", "occupied"); set_area("bath", "vacant")
    sensor("main_presence", True); wait(5)
    log = Log()
    sensor("bath_presence", True); wait(3)
    expect_alerts(log, [])
    expect("bath", area("bath"), "occupied")


def sc_open_door_rearms_when_neighbor_empty():
    """Same open bath door, but main is vacant: motion in the bath alarms."""
    reset()
    door("bath", True); wait(1)
    set_area("main", "vacant"); set_area("bath", "vacant"); wait(5)
    log = Log()
    sensor("bath_presence", True); wait(3)
    expect_alerts(log, ["motion"])


def sc_pull_door_shut_from_outside():
    """Bedroom empty, door open; pulling it shut, the bedroom sensor sees you: no alarm, ends vacant."""
    reset()
    set_area("main", "occupied")
    sensor("main_presence", True)
    door("bedroom", True); wait(1)
    set_area("bedroom", "vacant"); wait(5)
    log = Log()
    door("bedroom", False); wait(0.3)
    sensor("bedroom_presence", True); wait(1.5)
    sensor("bedroom_presence", False); wait(6)
    expect_alerts(log, [])
    expect("bedroom", area("bedroom"), "vacant")


def sc_checking_ignores_presence_while_door_settles():
    """Leave the bedroom and shut the door; sensor sees you through it: not held, becomes vacant."""
    reset()
    set_area("main", "occupied")
    sensor("main_presence", True)
    door("bedroom", True); wait(1)
    set_area("bedroom", "occupied"); wait(1)
    door("bedroom", False); wait(0.5)
    expect("bedroom checking", area("bedroom"), "checking")
    sensor("bedroom_presence", True); wait(1)
    expect("not held while settling", area("bedroom"), "checking")
    sensor("bedroom_presence", False); wait(5)
    expect("bedroom", area("bedroom"), "vacant")


def sc_reload_restarts_lost_timer():
    """An area left occupied with no running timer (as after a restart) vacates after a reload."""
    reset()
    door("bedroom", True); wait(5)
    set_area("main", "occupied"); wait(0.5)
    call("timer", "cancel", entity_id="timer.main"); wait(0.5)
    call("automation", "reload"); wait(2)
    expect("timer running", state("timer.main"), "active")
    wait(9)
    expect("main", area("main"), "vacant")


def sc_phone_flap_then_camera():
    """A phone briefly drops off Wi-Fi, then a camera sees someone: Outside stays vacant."""
    reset(home=("alice", "bob"))
    wait(11)  # let reset's own arrivals age out of the arrival window
    person("alice", "not_home"); wait(1)
    person("alice", "home"); wait(1)
    sensor("yard_person_occupancy", True); wait(2)
    expect("outside", area("outside"), "vacant")


def sc_camera_after_arrival():
    """Someone really away comes home, and a camera sees them a few seconds later: Outside occupied."""
    reset(home=())
    person("alice", "home"); wait(3)
    sensor("yard_person_occupancy", True); wait(1)
    expect("outside", area("outside"), "occupied")


def sc_arrival_well_before_door():
    """Phone joins Wi-Fi a few seconds before the door opens (past the grace): Outside checking excuses it."""
    reset(home=())
    log = Log()
    person("alice", "home"); wait(1)
    expect("outside after arrival", area("outside"), "checking")
    wait(2)
    door("front", True); wait(7)
    expect_alerts(log, [])

def sc_door_back_online_open():
    """A door sensor comes back from unavailable reporting open: occupancy tracked, no alarm."""
    reset()
    log = Log()
    set_state("binary_sensor.door_laundry", "unavailable"); wait(1)
    door("laundry", True); wait(2)
    expect_alerts(log, [])
    expect("main", area("main"), "occupied")
    expect("laundry", area("laundry"), "occupied")


def sc_presence_back_online():
    """A presence sensor comes back from unavailable already on: area occupied, no alarm."""
    reset()
    log = Log()
    set_state("binary_sensor.laundry_presence", "unavailable"); wait(1)
    sensor("laundry_presence", True); wait(3)
    expect_alerts(log, [])
    expect("laundry", area("laundry"), "occupied")


def sc_vacuum_paused_does_not_suppress():
    """A paused vacuum is not moving: after the cooldown, motion alarms again."""
    reset()
    set_state("vacuum.robot", "cleaning"); wait(1)
    set_state("vacuum.robot", "paused"); wait(4)
    log = Log()
    sensor("main_presence", True); wait(3)
    expect_alerts(log, ["motion"])

def sc_iphone_notification():
    """iPhone notifier: speak sends no TTS follow-up; no camera button (snapshot still attached)."""
    reset()
    log = Log()
    sensor("laundry_presence", True); wait(3)
    notes = log.lines("TESTIOSNOTIFY")
    expect("alarm notifications (no TTS)", len(notes), 1)
    expect("critical", notes[0]["data"]["push"]["interruption-level"], "critical")
    log = Log()
    sensor("yard_person_occupancy", True); wait(2)
    note = log.lines("TESTIOSNOTIFY")[0]
    expect("snapshot attached", note["data"].get("image"), "/api/camera_proxy/camera.back")
    expect("no camera button", [b["title"] for b in note["data"]["actions"]], [[]])


def sc_leave_while_roommate_on_couch():
    """Roommate on the couch, you go out the front door and the porch camera sees you: both stay occupied."""
    reset(home=("alice", "bob"))
    set_area("main", "occupied")
    sensor("main_presence", True); sensor("main_near_front", True)
    log = Log()
    door("front", True); wait(1)
    door("front", False); wait(1)
    expect("main checking", area("main"), "checking")
    expect("outside checking", area("outside"), "checking")
    sensor("porch_person_occupancy", True); wait(1)
    sensor("porch_person_occupancy", False); wait(5)
    expect("main", area("main"), "held")
    expect("outside", area("outside"), "occupied")
    expect_alerts(log, ["outside_activity"])


def sc_door_open_close_nobody_out():
    """Someone opens the front door and closes it again without going out: Outside goes back to vacant."""
    reset()
    set_area("main", "occupied")
    sensor("main_presence", True)
    door("front", True); wait(1)
    door("front", False); wait(6)
    expect("outside", area("outside"), "vacant")
    expect("main", area("main"), "held")


def sc_walk_from_checking_area():
    """Close the laundry door (main goes checking), walk into the bath through its open door: no alarm."""
    reset()
    door("bath", True); door("laundry", True); wait(1)
    set_area("main", "occupied"); set_area("laundry", "occupied"); set_area("bath", "vacant")
    sensor("main_presence", True); wait(5)
    log = Log()
    door("laundry", False); wait(1)
    expect("main checking", area("main"), "checking")
    sensor("bath_presence", True); wait(3)
    expect_alerts(log, [])
    expect("bath", area("bath"), "occupied")


def sc_sensor_on_whole_time():
    """Go into the bath, close the door, stay in view, then go still: held."""
    reset()
    set_area("main", "occupied")
    door("bath", True); wait(0.3)
    sensor("bath_presence", True); wait(1)
    door("bath", False); wait(4)
    expect("bath after first look", area("bath"), "held")
    sensor("bath_presence", False); wait(5)
    expect("bath still held", area("bath"), "held")


def sc_held_clears_after_timeout():
    """A held room with no presence detected becomes vacant after the clearing timeout."""
    reset()
    set_area("bedroom", "held"); wait(1)
    expect("timer running", state("timer.bedroom"), "active")
    wait(12)
    sensor("bedroom_presence", True); wait(0.5)  # a detection restarts it
    sensor("bedroom_presence", False); wait(12)
    expect("still held after a detection", area("bedroom"), "held")
    wait(10)
    expect("bedroom", area("bedroom"), "vacant")


def sc_guest_leaves_nobody_home():
    """Nobody who lives here is home; a guest leaves and is seen walking off: Outside does not stay occupied."""
    reset(home=())
    set_area("main", "occupied")
    sensor("main_presence", True)
    door("front", True); wait(1)
    expect("outside while door open", area("outside"), "occupied")
    sensor("main_presence", False)
    door("front", False); wait(1)
    sensor("porch_person_occupancy", True); wait(1)
    sensor("porch_person_occupancy", False); wait(4)
    expect("outside", area("outside"), "vacant")


def sc_wifi_flap_does_not_excuse_door():
    """A phone drops off Wi-Fi briefly; the front door then opens into an empty home: door alarm."""
    reset(home=("alice",))
    wait(5)
    person("alice", "not_home"); wait(1)
    person("alice", "home"); wait(1)
    expect("outside", area("outside"), "vacant")
    log = Log()
    door("front", True); wait(7)
    expect_alerts(log, ["door"])


def alert_kinds(log):
    return [a.get("kind") if isinstance(a, dict) else a for a in log.alerts()]


def sc_reopen_exterior_door_still_alarms():
    """Home empty; someone opens the front door, closes it, reopens it within the grace: still a door alarm."""
    reset(home=())
    log = Log()
    door("front", True); wait(1)
    door("front", False); wait(1.5)
    door("front", True); wait(6)
    expect("door alarm sent", "door" in alert_kinds(log), True)


def sc_second_exterior_door_still_alarms():
    """Home empty; front door opens, then the back door within the grace: door alarms."""
    reset(home=())
    log = Log()
    door("front", True); wait(2)
    door("back", True); wait(6)
    expect("door alarms", alert_kinds(log).count("door") >= 1, True)
    expect("outside", area("outside"), "vacant")


def sc_arrival_while_checking_restarts():
    """Two people arrive a few seconds apart: the second arrival keeps Outside checking."""
    reset(home=())
    person("alice", "home"); wait(3)
    expect("outside", area("outside"), "checking")
    person("bob", "home"); wait(2.5)
    expect("outside still checking", area("outside"), "checking")
    log = Log()
    door("front", True); wait(7)
    expect_alerts(log, [])


def sc_departure_while_checking():
    """Someone arrives; someone else drives off right after: Outside keeps checking, no false alarm."""
    reset(home=("bob",))
    wait(6)  # let reset's own arrival pass
    expect("outside before", area("outside"), "vacant")
    person("alice", "home"); wait(1)
    person("bob", "not_home"); wait(1)
    expect("outside", area("outside"), "checking")
    log = Log()
    door("front", True); wait(7)
    expect_alerts(log, [])


def sc_zone_arrival_counts():
    """Coming home from a named zone counts as an arrival even after a short time there."""
    reset(home=())
    person("alice", "Near home"); wait(1)
    person("alice", "home"); wait(1)
    expect("outside", area("outside"), "checking")


def sc_open_door_room_vacates_on_its_own():
    """Bedroom door left open; leaving by the front door: the bedroom still vacates on its own timeout."""
    reset()
    door("bedroom", True); wait(1)
    set_area("main", "occupied"); set_area("bedroom", "occupied"); wait(5)
    log = Log()
    door("front", True); wait(1)
    door("front", False); wait(1)
    expect("main", area("main"), "checking")
    wait(9)
    expect("main after", area("main"), "vacant")
    expect("bedroom after", area("bedroom"), "vacant")
    expect_alerts(log, [])

def sc_second_door_restarts_check():
    """A second door of an area closing while it is checking starts the check over."""
    reset()
    door("laundry", True); door("back", True); wait(7)
    set_area("laundry", "vacant"); set_area("main", "vacant"); set_area("outside", "vacant"); wait(1)
    set_area("laundry", "occupied"); wait(1)
    door("laundry", False); wait(2)
    expect("laundry checking", area("laundry"), "checking")
    door("back", False); wait(2.5)  # the first check alone would have ended at 3 s
    expect("still checking after second close", area("laundry"), "checking")
    wait(3)
    expect("laundry", area("laundry"), "vacant")


def sc_spillover_stuck_on_does_not_keep_occupied():
    """A spillover sensor that stays on does not keep an occupied area from vacating."""
    reset()
    door("bedroom", True); wait(1)
    set_area("main", "vacant"); set_area("bedroom", "occupied"); wait(0.5)
    sensor("bedroom_spillover", True); wait(11)
    expect("bedroom", area("bedroom"), "vacant")


SCENARIOS = {name[3:]: fn for name, fn in globals().items() if name.startswith("sc_")}


def main(argv):
    setup()
    names = argv or list(SCENARIOS)
    failed = []
    for name in names:
        print(f"- {name}: {SCENARIOS[name].__doc__}")
        log = Log()
        try:
            SCENARIOS[name]()
        except Fail:
            failed.append(name)
        errs = log.errors()
        if errs:
            print("    HA errors:")
            for e in errs[:10]:
                print("      " + e[:300])
            if name not in failed:
                failed.append(name)
    print()
    print(f"{len(names) - len(failed)}/{len(names)} passed")
    if failed:
        print("failed: " + ", ".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
