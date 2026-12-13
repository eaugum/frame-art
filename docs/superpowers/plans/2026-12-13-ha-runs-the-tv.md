# Home Assistant runs the TV: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Frame Art 0.48.0 has no schedule of its own. Home Assistant turns the TV on and off and holds and releases the
morning picture and tonight's show through MQTT buttons.

**Architecture:** One "hold" in the state file replaces the fixed picture (`cfg["fixed"]`) and the window logic
(`window_now`/`held`/`due`/`made`). `wanted()` reads the hold. `guard()` and everything only it uses are deleted. The
one part of the guard that stays, turning off the TV's own timer and light sensor, moves into `watch_power()`. Three new
MQTT buttons and three API calls are thin wrappers around `Rotation.hold`/`release`/`on_art`/`off_from_art`.

**Tech Stack:** Python 3.12 asyncio, aiohttp, aiomqtt, unittest (in Docker through `scripts/check.sh`), plain JS in
`page.html`.

**Spec:** `docs/superpowers/specs/2026-12-13-ha-runs-the-tv-design.md`

## Global Constraints

- Version `0.48.0` in both `frame_art/config.yaml` and `frame_art/frameart/__init__.py`, with a line in
  `frame_art/CHANGELOG.md`.
- Code, comments, docs, commits and CHANGELOG in English. Short comments, only where the why isn't obvious.
- Frame Art never turns the TV on or off unless HA (MQTT/API/page) asks. Nothing switches an app to Art Mode.
- Old saved settings and state (`morning_time`, `morning_days`, `away_off`, `fixed`, `made`, `woke`, …) load without
  error and are ignored.
- Work on branch `ha-runs-the-tv` in `~/Utvikling/frame-art`. Commit per task. **Don't push or bump in HA without asking
  the owner.**
- Done means `scripts/check.sh` ends with `All checks passed.`

One test file while working:
`tests/pack.sh | docker run --rm -i --network none frameart-test sh -c 'tar -xf - --no-same-owner && python -m unittest discover -s tests -p "<file>.py" -v'`
(build the image once with `scripts/check.sh`).

## Review Focus

1. **The add-on restarts while a picture is held:** the hold is still there and the rotation doesn't change the picture
   (Task 1, `test_hold_survives_restart`).
2. **An old state.json with `fixed`, `made`, `woke`, `slept`, and settings with the removed keys:** it starts, ignores
   them, and nothing is held (Task 2, `test_old_state_and_settings_load`).
3. **`morning_now` while tonight's show is held, or pressed twice:** the newest hold wins and the picture is made again
   (Task 1, `test_new_hold_replaces_old`).
4. **`on_art` while a film plays in an app:** nothing happens to the TV (Task 3, `test_on_art_leaves_an_app_alone`).
5. **No guard any more:** the TV's own Art Mode timer is still turned off when Art Mode is seen (Task 2,
   `test_tv_timer_still_turned_off`).

---

### Task 1: The hold

**Files:**
- Modify: `frame_art/frameart/service.py` (STATE, `wanted`, `prepared`, `change`, `choose`, `fix_showing`, `never`,
  `_put`, `status`, `run`, `_reason`, `_after_music`)
- Create: `tests/test_hold.py`

**Interfaces:**
- Produces:
  - `Rotation.hold(kind: str, key: str | None = None, label: str | None = None) -> None`. `kind` is `"morning"`,
    `"tonight"` or `"fixed"`. It saves `state["hold"] = {"kind", "key", "label", "shown": False, "at": time.time()}`,
    logs an event and sets `self.wake`. For `"fixed"`, key and label are the picture's and `shown` is True.
  - `Rotation.release(why: str) -> None`: drops `state["hold"]`, pops `unseen`, and sets `state["changed"] = 0` and
    `counts_from = 0` so the rotation changes the picture at once. It sets `self.wake`. Nothing held: a no-op.
  - `Rotation.holding() -> dict | None`: the saved hold.
  - `wanted()` returns `"music"`, then the hold's kind (`"morning"` / `"tonight"` / `"fixed"`), then `"saver"`, then
    `"rotation"`. These strings go unchanged to `sensor.frame_art_wanted`.

- [ ] **Step 1: Write the failing tests in `tests/test_hold.py`** (use `Temp.rotation()` from `test_smoke` and the fake
  TV the other tests use)
  - `test_morning_hold_is_wanted`: `rot.hold("morning")` → `rot.wanted() == "morning"`; `rot.holding()["shown"] is False`.
  - `test_shown_hold_stands`: after `_put` of a `morning:<day>` key in Art Mode → `holding()["shown"] is True`, and the
    run loop's decision (`wanted()` with `change_at()` in the past) does not change the picture.
  - `test_release_rotates_at_once`: hold and show, then `rot.release("test")` → `wanted() == "rotation"` and
    `rot.change_at() <= time.time()`.
  - `test_release_unseen_is_not_shown_later`: hold `"morning"` with the TV off, release → `wanted() == "rotation"` and
    `prepared()` returns a rotation picture, not a morning one.
  - `test_new_hold_replaces_old`: `hold("tonight")` then `hold("morning")` → kind `"morning"`, `shown is False`.
  - `test_change_ends_hold`: `await rot.change()` (a "next") ends a hold. `change(what="music")` does not.
  - `test_choose_is_a_fixed_hold`: `await rot.choose(key)` → `holding()["kind"] == "fixed"` and `holding()["key"] == key`,
    with no `until`.
  - `test_music_over_hold_and_back`: hold `"morning"` and show it, then music plays and stops → `_after_music` puts the
    morning picture back and the hold is unchanged.
  - `test_hold_survives_restart`: hold, then a new `Rotation` on the same data dir → `holding()` is equal.
  - `test_nothing_tonight_releases`: Stasera has nothing tonight, `hold("tonight")` and a change → `holding() is None`,
    `wanted() == "rotation"`, and an event of kind `tonight`/`nothing`.

- [ ] **Step 2: Run them and see them fail** (`-p test_hold.py`). Expected: `AttributeError: ... 'hold'`.

- [ ] **Step 3: Implement**
  - Add `"hold"` to `STATE` (default `None`, check: a dict with `kind` in `("morning", "tonight", "fixed")`).
  - `prepared()`: the kind comes from `what`, or from a hold of `morning`/`tonight` that isn't shown yet, instead of
    `due()`.
  - `_put()`: when the key's kind equals the hold's kind and the picture is in Art Mode, set `hold["shown"] = True`. This
    replaces the `window_now()`/`made` lines.
  - `run()`: `want in MADE` with the hold shown, or `want == "fixed"` → nap. `want in MADE` not yet shown follows the
    existing make/wait-for-the-TV path.
  - `change()` ends the hold (via `release`) unless `what == "music"` or `what` is the hold's own kind.
  - `choose()` and `fix_showing()` call `hold("fixed", key, label)`. `never()` releases a fixed hold on that key.
  - Delete `fixed()` and `_next_morning()`. `status()` gets `"hold": self.holding()` and loses `fixed`, `window`,
    `held` and `night`, and `"mode"` is `"fixed"` when the hold is fixed. `_reason()` loses the window times.

- [ ] **Step 4: Run `-p test_hold.py`. Expected: all pass.** Then run `scripts/check.sh` and note which old tests fail.
  Task 2 deletes them; don't fix them here.

- [ ] **Step 5: Commit** `The hold: one way for the morning picture, tonight's show and a fixed picture to stand`

### Task 2: The schedule goes

**Files:**
- Modify: `frame_art/frameart/service.py`, `frame_art/frameart/__main__.py:142`, `frame_art/frameart/music.py` (only
  if `home()` has no other user), `frame_art/config.yaml`, `frame_art/translations/*.yaml`
- Delete: `tests/test_home_state.py`
- Modify: every test that `grep -ln "guard\|night\|window_now\|held()\|due()\|home_entity\|sleep_entity\|away_off\|morning_time\|tonight_time\|music_home_only\|_wake_for\|_on_by_hand" tests/*.py` lists. Remove the
  schedule cases and keep the rest.
- Test: `tests/test_hold.py` (add to it)

**Interfaces:**
- Consumes: `hold`/`release`/`holding` from Task 1.
- Produces: `Rotation.watch_power()` also calls `self._tv_timer()` when `seen["art_mode"]` and
  `time.time() >= self.timer_at`.

- [ ] **Step 1: Add the failing tests to `tests/test_hold.py`**
  - `test_old_state_and_settings_load`: write a `state.json` with `made`, `woke`, `slept`, and a settings file with
    `fixed`, `morning_time`, `morning_days`, `away_off`, `night_timer_minutes`, `music_home_only` → `Rotation` starts,
    `holding() is None`, and `settings()` has none of those keys.
  - `test_no_guard`: `hasattr(Rotation, "guard") is False`, and `__main__` has no "The schedule" job.
  - `test_tv_timer_still_turned_off`: fake TV with motion timer `"60"`, `seen["art_mode"] = True`, run one look of
    `watch_power` → the fake TV's motion timer is `"off"`.
  - `test_music_ignores_home`: Follow the music with no `home_entity` in the options and HA saying `zone.home` is `0` →
    the cover is still followed.

- [ ] **Step 2: Run them and see them fail.**

- [ ] **Step 3: Delete**
  - From `service.py`: `guard`, `_guard`, `_night_off`, `_is_home`, `_is_asleep`, `_wake_for`, `night`, `night_span`,
    `_night_began`, `_morning_from`, `window_now`, `held`, `due`, `days`, `_times`, `_window`, `_has_sleep`,
    `_clock`, `_on_by_hand`, `home_entity`, the `was_home`/`was_asleep`/`was_night`/`on_tries`/`on_retry_at` attributes,
    and `make()`'s `made`/`tried` bookkeeping for the window (keep making the picture).
  - From `SETTINGS`: `morning`, `morning_time`, `morning_days`, `tonight`, `tonight_time`, `tonight_days`,
    `art_timer_minutes`, `night_timer_minutes`, `away_off`, `morning_tv_on`, `tonight_tv_on`, `music_home_only`, and
    `SCHEDULE`/`schedule()`.
  - `_listen()`: no home check.
  - `__main__.py`: the "The schedule" job.
  - `config.yaml` and translations: `home_entity` and `sleep_entity` (options, schema, texts).
  - `_tv_timer` is called from `watch_power` as in Interfaces.

- [ ] **Step 4: Run `scripts/check.sh`. Expected: `All checks passed.`**

- [ ] **Step 5: Commit** `The schedule goes: Frame Art no longer turns the TV on or off by itself`

### Task 3: The TV on and off for Home Assistant

**Files:**
- Modify: `frame_art/frameart/service.py`, `frame_art/frameart/api.py:216-230,422-432`
- Create: `tests/test_ha_buttons.py`

**Interfaces:**
- Consumes: `turn_on()`, `turn_off(why, anything)`, `art_mode()`, `tvmod.powered_on`.
- Produces:
  - `async Rotation.on_art() -> bool`. TV off: `turn_on()`, then wait for `powered_on` (10 × 3 s, as `_wake_for` did),
    then `art_mode()`. Set `self.woke_at = time.time()` so a held picture goes up in Art Mode. TV on: nothing, and an
    event `on_art_skipped` says whether it's in Art Mode already or in an app. True when the TV is on in the end.
  - `async Rotation.off_from_art() -> bool`: `turn_off(events.why() or "asked to", anything=False)`. Not in Art Mode:
    nothing, with event `off_skipped` "not in Art Mode: left on".
  - API: `POST /tv/on?art_mode=1` → `on_art()`; `POST /tv/off?from_art=1` → `off_from_art()`;
    `POST /release` → `release("asked to")`.

- [ ] **Step 1: Write the failing tests in `tests/test_ha_buttons.py`** (fake TV, `turn_on` patched to flip the fake's
  power)
  - `test_on_art_from_off`: power off → `await rot.on_art()` is True, the fake TV is on and in Art Mode, and `launch` was
    not called (no `back_app`).
  - `test_on_art_leaves_an_app_alone`: power on, not in Art Mode → `on_art()` makes no art-mode or launch call. An
    `on_art_skipped` event exists.
  - `test_off_from_art_in_art`: in Art Mode → `off_from_art()` calls `turn_off` with `anything=False`, and the TV goes
    off.
  - `test_off_from_art_in_app`: not in Art Mode → returns False, and power is still on.
  - `test_api_routes`: `/tv/on?art_mode=1`, `/tv/off?from_art=1` and `/release` call the methods (aiohttp test client,
    as `test_api_key.py`).

- [ ] **Step 2: Run them and see them fail.**

- [ ] **Step 3: Implement** the two methods and the three routes. The existing `/tv/on` and `/tv/off` stay unchanged
  without the query.

- [ ] **Step 4: Run `-p test_ha_buttons.py`, then `scripts/check.sh`. Expected: all pass.**

- [ ] **Step 5: Commit** `TV on in Art Mode and off from Art Mode, for Home Assistant`

### Task 4: The entities in Home Assistant

**Files:**
- Modify: `frame_art/frameart/mqtt.py` (`BUTTONS`, `SWITCHES`, `configs`, `_command`, `publish_configs`)
- Modify: the existing MQTT test (find it with `grep -ln "mqtt" tests/*.py`), or create `tests/test_mqtt_entities.py`

**Interfaces:**
- Consumes: `hold`, `release` (Task 1), `on_art`, `off_from_art` (Task 3).
- Produces: the buttons `rotation` ("Back to the rotation", `mdi:shuffle-variant`), `on_art` ("TV on in Art Mode",
  `mdi:television`), `off_from_art` ("TV off from Art Mode", `mdi:television-off`). `REMOVED = ("switch/away_off",
  "switch/morning", "switch/tonight", "switch/music_home_only")`.

- [ ] **Step 1: Write the failing tests**
  - `test_new_buttons_in_discovery`: the config topics for `button/..._rotation`, `_on_art` and `_off_from_art` exist,
    and none for the four removed switches.
  - `test_removed_entities_cleared`: `publish_configs` publishes an empty retained payload (`b""`, `retain=True`) to each
    removed entity's discovery topic.
  - `test_buttons_call`: `morning_now/press` → `rot.hold("morning")` (not `change(art_mode=True)`);
    `tonight_now/press` → `hold("tonight")`; `rotation/press` → `release`; `on_art/press` → `on_art`;
    `off_from_art/press` → `off_from_art`.

- [ ] **Step 2: Run them and see them fail.**

- [ ] **Step 3: Implement.** Remove the four switches from `SWITCHES`. `_command` runs the new ones through
  `run_task` as the others do.

- [ ] **Step 4: Run the file, then `scripts/check.sh`. Expected: all pass.**

- [ ] **Step 5: Commit** `MQTT: Back to the rotation, TV on in Art Mode, TV off from Art Mode; the schedule's switches go`

### Task 5: Page, docs and version

**Files:**
- Modify: `frame_art/frameart/page.html` (the week, the times, "Turn the TV on", the night timer, `away_off`,
  `music_home_only`, the home/asleep notes; show the hold instead of "fixed until"), `frame_art/frameart/i18n.py` (the
  texts that go), `frame_art/DOCS.md` ("The schedule" becomes "Run it from Home Assistant"; the options, MQTT and API
  tables), `frame_art/CHANGELOG.md`, `frame_art/config.yaml`, `frame_art/frameart/__init__.py`

- [ ] **Step 1: Page.** Remove the controls listed above and their JS (`node --check` runs in `scripts/check.sh`). Where
  the page showed a fixed picture's "until", show "Held: <label>" with a "Back to the rotation" button that posts
  `/release`.
- [ ] **Step 2: DOCS.md.** "Run it from Home Assistant": the entities (the table in the spec), and three example
  automations with generic names (`schedule.morning` → morning picture / back to the rotation; leaving → TV off; going
  to bed → TV off from Art Mode). Also a note that `switch.frame_art_tv_power` is the one to give HomeKit. Remove
  `home_entity`/`sleep_entity` from Options, and the removed keys and `/schedule` from the API table. Add `/release`,
  `?art_mode=1` and `?from_art=1`.
- [ ] **Step 3: Version 0.48.0** in `config.yaml` and `frameart/__init__.py`. CHANGELOG:
  `- Frame Art no longer has a schedule: Home Assistant turns the TV on and off and holds the morning picture and tonight's show, with the new buttons Back to the rotation, TV on in Art Mode and TV off from Art Mode. home_entity, sleep_entity and the schedule's settings are gone; see "Run it from Home Assistant" in the documentation before updating.`
- [ ] **Step 4: Run `scripts/check.sh`. Expected: `All checks passed.`** (it checks the version in both places and the
  YAML).
- [ ] **Step 5: Commit** `Frame Art 0.48.0: Home Assistant runs the TV`

### After the plan (not code here)

The owner's HA side follows the spec's tables. It is built with Claude in HA with the TV steps `enabled: false` before
the owner presses Update, and enabled after. Ask the owner before pushing `ha-runs-the-tv`.
