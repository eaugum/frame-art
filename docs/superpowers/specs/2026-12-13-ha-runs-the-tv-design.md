# Home Assistant runs the TV; Frame Art shows the pictures

Date: 2026-12-13. Status: draft, for the owner's approval.

## Why

The owner's Home Assistant already knows what happens in the house: getting up (`automation.eivind_sta_opp`), leaving
and coming home (`automation.borte_modus`, `script.drar_hjemmefra`, `script.kommer_hjem`), going to bed
(`script.leggetid`, from HomeKit through `input_boolean.homekit_leggetid`) and the times of day (`schedule.morgenlys`,
`schedule.kveldslys`, `schedule.leggetid`). Frame Art has a second, separate brain for the same things: its schedule
(`Rotation.guard()` in `service.py`) looks every 20 s at `home_entity`, `sleep_entity` and its own week of windows, and
turns the TV on and off to match. The two already collide: `Eivind stå opp` turns the TV on, and its note says Frame Art
then "counts the night as over".

The owner wants one brain, in Home Assistant, so the TV follows the same events as the lights and blinds, can be changed
there without an add-on release, and can be triggered from HomeKit (Apple Home through Matter Hub). Frame Art becomes the
driver: good entities to trigger, the pictures, and the hard parts of talking to the TV.

## Goals

- Frame Art has no clock and no idea of home, away, asleep or night. It never turns the TV on or off by itself.
- Home Assistant decides when the TV is on, off and in Art Mode, and when the morning picture and tonight's show stand.
- Frame Art offers entities for all of that, reliable enough to use from automations and HomeKit.

## Non-goals

- No change to how pictures are picked, made or uploaded, to the sources, Follow the music, the screensaver or Frame TV.
- No change to how Frame Art turns the TV off or on (AUG-1920's ways stay as they are).
- No blueprint or migration help for other users now. The repo is public; DOCS.md says how to do it in HA, with examples.

## Anti-goals

- Frame Art must not keep a hidden fallback schedule. If it turns the TV on or off without being asked, this has failed.
- An automation that turns the TV off at night must never interrupt something that plays (a film, a series).

## Decisions taken with the owner

1. The built-in schedule is **removed**, not made optional.
2. Picture windows are run by HA (**option A**): a button shows the morning picture or tonight's show and **holds** it;
   a new button "Back to the rotation" releases it. `schedule.morgenlys` / `schedule.kveldslys` are the only source of
   the times.
3. **One step**: one Frame Art version removes the schedule and adds the new entities. The owner prepares the HA side
   disabled before pressing Update, and turns it on afterwards.
4. HA side, **approach 1**: the TV goes into the life-event scripts and automations that exist, plus one small
   automation "Frame TV – Timeplan" for what isn't a life event.

## Approaches considered

Where the logic lives:

- **Everything in HA, Frame Art a driver** (chosen): one brain, event-driven, editable in the UI, HomeKit for free.
  Costs: the tested Python logic (`test_home_state`, `test_going_off`) is replaced by automations without tests.
- Keep the schedule as an optional default for other users: nobody loses anything, but two schedules to maintain and the
  two brains can still collide. Rejected by the owner.
- Leave it as it is: rejected; it is the reason for this change.

How picture windows are run:

- **A. HA holds and releases** (chosen): no clock in Frame Art; the schedules in HA are the only truth. One more button,
  and an automation must remember to release.
- B. HA sends a duration ("morning picture for 90 min"): Frame Art releases by itself, but the duration lives in the
  automation, not in the schedule.

Migration:

- **One step** (chosen): simpler to build; the owner has the HA side ready, disabled, before updating. No way back but
  downgrading the add-on.
- Two steps (new entities and a "built-in schedule" switch first, removal later): no gap, but both kept for a while.

HA side:

- **Into the existing life events** (chosen): what the owner asked for; a change to Leggetid applies to everything.
  The TV steps are spread over five or six places.
- One automation "Frame TV – Styring" listening to everything: all TV logic in one place, but the events are defined
  twice.

## What changes in Frame Art

### Removed

- `Rotation.guard()` / `_guard()` and everything only it uses: `night()`, `night_span()`, `_night_began()`,
  `_night_off()`, `_wake_for()`, `_is_home()`, `_is_asleep()`, `home_entity()`, `_on_by_hand()`, `on_tries`,
  `on_retry_at`, the `was_home` / `was_asleep` / `was_night` state, `woke` / `woke_at` / `slept` in the state file, and
  `made["on_morning"]` / `made["on_tonight"]`.
- The windows: `window_now()`, `held()`, `due()`, `_morning_from()`, `_window()`, `_times()`, `days()`,
  `_next_morning()`, and the automatic making of the morning picture / tonight's show at window start.
- Settings: `morning_time`, `tonight_time`, `morning_days`, `tonight_days`, `morning_tv_on`, `tonight_tv_on`,
  `night_timer_minutes`, `away_off`, `music_home_only`, `art_timer_minutes`. The switches `morning` and `tonight` go
  too: HA decides whether they come by pressing the button or not. Old keys in a saved settings file are ignored.
- Options: `home_entity` and `sleep_entity` (config.yaml `options` and `schema`, translations).
- MQTT: `switch.frame_art_away_off`, `switch.frame_art_morning`, `switch.frame_art_tonight`,
  `switch.frame_art_music_home_only`. Frame Art removes their discovery configs (empty retained payload) so HA drops
  the entities.
- The add-on page: the week, the times, "Turn the TV on" per picture, the night timer, "Turn the TV off when nobody is
  home", "Only when someone is home" under the music.
- API: the removed keys in `POST /settings`; `/schedule` (an alias of `/settings`) goes.

### Kept

- Turning off (`turn_off`, `OFF_WAYS`, `_gone_off`), turning on (`wake_up`, `_wol`, `turn_on`), the power look and the
  art channel, `tv_timer_off` (the TV's own timer and light sensor off), `back_app`, the screensaver, Follow the music,
  the rotation, fixed pictures, `never`, the event log.
- `_unseen` / `_seen_again` (a picture put up while the TV is off or out of Art Mode stays, and the rotation counts from
  when it's seen), and `_made_over` (the rotation takes over at once when a made picture is no longer held).

### Changed: holding a picture

There is one kind of hold. What holds: the morning picture, tonight's show, a fixed picture (chosen on the page, by
`POST /show`, or by "Fixed picture" in the mode select). While a picture is held, the rotation doesn't change it.
Follow the music still goes in front, and afterwards the held picture comes back (as `_after_music` does today).

A hold ends when HA presses "Back to the rotation", or another picture is asked for (`next`, `morning_now`,
`tonight_now`, `/show`, OK in the TV's Art Mode menu). Nothing else ends it; there is no time limit. The hold is saved,
so it survives a restart.

`wanted()` becomes: music, then a held picture, then the screensaver, then the rotation.

### Changed and new entities

| Entity | What it does |
|---|---|
| `button.frame_art_morning_now` (changed) | Holds the morning picture. TV in Art Mode: made (fresh weather, calendar, price) and shown at once. TV off: made and put up when the TV comes on, as 0.47.5 does; never turns the TV on. TV in an app: put on the TV, shown when Art Mode comes on |
| `button.frame_art_tonight_now` (changed) | The same for tonight's show. Nothing in Stasera tonight: nothing happens, the rotation goes on, and the event log says so |
| `button.frame_art_rotation` (new, "Back to the rotation") | Ends any hold. The rotation then changes the picture at once, also when the held picture was never seen: a morning picture released at 09:00 must not show up when the TV comes on at 18:00 (the owner's rule from 0.47.2, `_made_over`) |
| `button.frame_art_on_art` (new, "TV on in Art Mode") | TV off: Wake-on-LAN, then Art Mode with what it has (a held picture if there is one), **not** `back_app`. TV on in Art Mode: nothing. TV on in an app: **nothing** (the owner's rule from 2026-11-14: never switch to Art Mode while another app plays); the event log says so |
| `button.frame_art_off_from_art` (new, "TV off from Art Mode") | Turns the TV off only if it's in Art Mode, asked of the TV at the moment (`turn_off(anything=False)`); otherwise nothing, and the event log says why. For bedtime |
| `switch.frame_art_tv_power` (kept) | On: Wake-on-LAN and `back_app` (as today). Off: off whatever it shows. The one to expose to HomeKit |
| `button.frame_art_next`, `artmode`, `select.frame_art_mode`, sensors (kept) | As today. `sensor.frame_art_wanted` loses `morning`/`tonight` as window states and says `held` instead, with the kind in an attribute |

API: `POST /tv/on?art_mode=1` (Art Mode instead of `back_app`), `POST /tv/off?from_art=1`, `POST /release` mirror the
new buttons.

### Version and docs

A minor version (0.48.0), in `config.yaml` and `frameart/__init__.py`, with a CHANGELOG line that says the schedule is
gone and points to DOCS.md. DOCS.md: "The schedule" is replaced by "Run it from Home Assistant", with the entities and
example automations (generic entity names, not the owner's). The options' translations lose `home_entity` and
`sleep_entity`.

### Tests

Remove the tests of the schedule (`test_home_state`, the schedule parts of `test_going_off`, others that use the
removed settings). Add tests for: a hold from each button and from `/show`; release; music over a hold and back;
`morning_now` with the TV off (put up, not turned on, shown when Art Mode comes); `off_from_art` in an app (nothing) and
in Art Mode (off); `on_art` off and on; old settings keys in a saved file are ignored; the removed MQTT entities get an
empty retained config.

## What changes in Home Assistant (the owner's setup)

Built by the owner with Claude's help, after the Frame Art version is ready, before pressing Update. New TV steps go in
with `enabled: false`, and are enabled after the update.

| Event | Where | TV step |
|---|---|---|
| Getting up | `automation.eivind_sta_opp` | `button.frame_art_on_art` (instead of `media_player.turn_on`), then `morning_now`. The wait for the Devialet's optical input stays |
| Leaving | `script.drar_hjemmefra`, and `Borte-modus` (on) | `switch.frame_art_tv_power` off |
| Coming home | `script.kommer_hjem`, and `Borte-modus` ("Eivind hjemme") | `button.frame_art_on_art` |
| Bedtime | `script.leggetid` | `button.frame_art_off_from_art` (replaces the disabled `script.tv_stue_av` step, whose `media_player.turn_off` only leaves for Art Mode on The Frame) |

"Frame TV – Timeplan", one automation with trigger ids, in the style of `HomeKit - Scener`:

| Trigger | Condition | Action |
|---|---|---|
| `schedule.morgenlys` on | | `morning_now` (no TV on: getting up does that) |
| `schedule.morgenlys` off | | `rotation` |
| `schedule.kveldslys` on | | `tonight_now`; then, if someone is home, `on_art` |
| `schedule.kveldslys` off | | `rotation` |
| `schedule.leggetid` on | | `off_from_art` (the night begins; an Art Mode on since the evening goes off) |
| `binary_sensor.frame_art_art_mode` on for 30 min | `schedule.leggetid` on | `off_from_art` |

The picture buttons are pressed whether or not anyone is home: the picture is held, and comes up whenever the TV is
turned on within the window (by getting up, coming home, by hand or from HomeKit). That covers "turned on early in the
morning" and "came home during tonight's window" without a row of their own, and without Frame Art having to say
whether the picture was made today.

"Someone home" is the owner's own definition (`input_boolean.borte_modus` off, or `person.eivind_augum` home); Frame Art
used `zone.home`.

## Left to the builder

- Names in English for the new entities, and their icons; the Norwegian on the add-on page.
- Whether `sensor.frame_art_wanted` keeps the kind of hold as its state or an attribute, as long as an automation can
  tell "morning picture held" from "tonight's show held".
- How the hold is stored in the state file (it replaces `fixed` and the `made` window flags).
- The exact wording in DOCS.md and the CHANGELOG.
