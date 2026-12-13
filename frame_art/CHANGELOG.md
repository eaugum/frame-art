# Changes

## 0.48.0

- Frame Art no longer has a schedule: Home Assistant turns the TV on and off and holds the morning picture and tonight's
  show, with the new buttons Back to the rotation, TV on in Art Mode and TV off from Art Mode. home_entity, sleep_entity
  and the schedule's settings are gone; see "Run it from Home Assistant" in the documentation before updating. The API
  has `/release`, `/tv/on?art_mode=1` and `/tv/off?from_art=1`; `/schedule` is gone and `/settings` refuses the
  schedule's keys.
- A turn-off within 90 seconds of the last one is no longer refused when the TV was turned on in between.

## 0.47.5

- The morning picture and tonight's show wait while the TV is off, instead of trying it every 5 minutes; they go up
  when it comes on, or when it wakes for a minute in standby.
- Frame TV's screensaver doesn't ask for Art Mode while the schedule is turning the TV off, or once it's off.
- After turning the TV off, the schedule doesn't hold power again before the power look has seen it go off.

## 0.47.4

- From Art Mode, Frame Art leaves Art Mode before holding power, the one way that turns the TV off since firmware
  1722; holding power in Art Mode only made the screen blink (AUG-1920).

## 0.47.3

- When holding power leaves the TV on, Frame Art tries three other ways at once (again on a new connection, held
  5 s, Art Mode off first) and the event log says which one worked (AUG-1920).

## 0.47.2

- When the TV comes on after the morning picture's or tonight's time is over (home late at night after a day
  with the TV off), the rotation changes the picture at once instead of showing the old one for a whole interval.

## 0.47.1

- Frame Art takes the art channel's messages only from the TV itself, and connects to it without the token
  (AUG-1893).

## 0.47.0

- Frame Art remembers the TV it is paired with and connects, sends its token and uploads only to that TV at
  `tv_host`, following no redirects. If another device answers there, it stops and says so; "This is my TV" on the
  page accepts a new or reset TV (AUG-1779).
- The Home Assistant token is checked at start, album covers come only from Spotify or Home Assistant's own picture
  paths, the Stasera pairing link must be https, and the ingress address counts only inside Home Assistant (AUG-1780).
- Weather in °F, mph, knots or inches is converted, a second "Link" to Stasera keeps its new code and "Unlink" stops
  waiting, and `scripts/remote_probe.py` says when it saved a token (AUG-1784).

## 0.46.0

- State is saved safely, and a damaged state file no longer stops the start; the list of pictures left out has a
  limit (AUG-1778).
- The event list stays small and readable whatever is sent to it (AUG-1774).
- A picture is recorded as soon as it is uploaded, so none is left on the TV unknown, and Art Mode presses the power
  key only when the TV says it is off (AUG-1775).
- A background job that stops is started again, and MQTT commands are checked; retained commands are ignored
  (AUG-1776).
- The add-on stops cleanly within a second, and pictures, thumbnails and the Stasera token are written through a
  temporary file (AUG-1783).

## 0.45.0

- Safer fetching: web sources are fetched only from public addresses, and a folder source reads only the pictures it
  lists; a link in the folder that points outside it is not followed (AUG-1772).
- Pictures, downloads and listings stay within the box's memory and time; a slow source is skipped for the rest of a
  change (AUG-1773). Pictures over 90 megapixels, RGBA, greyscale or palette pictures over about 50 megapixels, and
  CMYK or sideways photos over about 52 megapixels are no longer shown. EPS, PSD, JPEG 2000 and ICO files are refused.
- The API key stays out of the log and the event list, and pictures are asked for with `?picture=` (AUG-1777). After
  updating, empty `api_key` in the configuration once to get a new key.
- Tests run against a fake TV.

## 0.44.1

- The page works again while a chosen picture stands: sources, settings and "Resume the rotation now" are back, and a
  saved setting says it was saved (AUG-1782).
- Ticking several days of a week in a row keeps every change, not only the last (AUG-1782).
- A home or sleep entity that is unknown or unavailable, as during a Home Assistant restart, now counts as not known:
  the schedule leaves the TV as it is, and "someone came home" needs a real away first (AUG-1781).
- Tests and `scripts/check.sh`, which runs every check before a release.

## 0.44.0

- Pictures left out, per category and source (AUG-1873): the Pictures section shows "5 of 17 hidden" after a
  category's or source's count when "Don't show again" has hidden some of what you've seen, and an opened category
  says how many pictures couldn't be used (not close to 16:9, too small, not free). Counting starts with this version;
  pictures left out before it stay out but count in neither. `/status` has the numbers in `left_out` and on each
  category.

## 0.43.1

- Another client connecting while Frame Art waits for the TV's art channel no longer ends the connection, so Frame
  Art's two connections stop throwing each other out every minute. When the TV's art app hangs and never says it's
  ready (20 s), the log says so and suggests unplugging the TV.

## 0.43.0

- The TV tab in sections (AUG-1728): Now and Art Mode first, then Picture and sound, Power and energy, Apps and About
  the TV, closed until opened (the page remembers which).
- New on it: the volume (asked of the TV over UPnP), picture mode, sound mode, source and power draw from Home
  Assistant's SmartThings integration (the new `smartthings_entity` option, or the `media_player` with the TV's name),
  and, from Frame TV's new service, why the TV last went off, how long the screen has been on, Auto Power Off, energy
  saving, ambient light detection, network standby, the sleep timer, HDMI-CEC and Art Mode's learned brightness.
- `sensor.frame_art_tv_off_reason` in Home Assistant: why the TV last went off, as it says itself.

## 0.42.1

- The TV tab: a TV that doesn't answer is "off" (in standby it often doesn't), not "off, or away from the network". It
  says the TV is off the network only when Wake-on-LAN didn't wake it, until it's seen on again.

## 0.42.0

- The TV is turned on with Wake-on-LAN, sent by Home Assistant (`wake_on_lan.send_magic_packet`) to the MAC address
  the TV gives about itself, instead of through a `media_player`: the `tv_entity` option is gone. Add the Wake on LAN
  integration in Home Assistant (see the documentation).
- The TV tab: "Turn on" is no longer locked while the TV doesn't answer. A TV in standby often doesn't, and wakes all
  the same.

## 0.41.2

- The TV tab: "Turn off the TV's own Art Mode timer and light sensor" and "Turn the TV off when nobody is home" have a
  heading of their own, since they're Frame Art's and can be changed while the TV is off; the note on the TV's own
  settings comes right under them.
- A locked switch no longer shows the checkbox behind it (the light sensor on the TV tab, "Only when someone is home"
  without `home_entity`).

## 0.41.1

- The TV tab: "Turn on" and the TV's settings are locked while the TV doesn't answer (off the network, so Home
  Assistant can't wake it either), and the settings stay locked until the TV has answered, rather than for the first
  seconds showing what was read before. Locked rows are dimmed, the sliders and lists too.

## 0.41.0

- The TV on and off from the TV tab and from Home Assistant (`switch.frame_art_tv_power`, AUG-1722): on through
  `tv_entity`, then Frame TV opens; off by holding power, whatever it shows. `POST /tv/off`.

## 0.40.0

- A **TV** tab on the page (AUG-1722): what the TV says about itself (model, power, network, when it last came on and
  went off), its streaming apps (in front, running or closed) and Art Mode (what it shows, My Photos, Samsung's own
  slideshow). With an updated Frame TV, also the firmware, Tizen and Chromium versions, memory, storage and the
  Wi-Fi signal. With the TV off, it shows what was read last. `GET /tv/info`.
- The TV's own Art Mode settings can be changed there: brightness, colour temperature, motion sensitivity, Sleep After
  and the light sensor (`POST /tv/settings`). They're entities in Home Assistant too, unavailable while the TV is off,
  and read again each time it goes to Art Mode.
- "Turn off the TV's own Art Mode timer and light sensor" and "Turn the TV off when nobody is home" moved to the TV
  tab, and are switches in Home Assistant (`switch.frame_art_tv_timer_off`, `switch.frame_art_away_off`).
- Fixed: the note under "Turn off when nobody is home" ended up in the Frame Art tab's note instead.

## 0.39.3

- "Turn off the TV's own Art Mode timer" also turns off the TV's light sensor, which put the TV in standby within a
  minute in a dark room, such as when the morning picture turned it on at 06:00. The page shows both.

## 0.39.2

- A TV waking from standby, by itself or turned on through Home Assistant, no longer counts as OK in the TV's Art
  Mode menu: the picture it names then isn't a choice, so no new picture comes (0.39.1 only covered a TV already on).
- The log says when the TV comes on, goes off, goes to standby and turns Art Mode on or off, and why, so a TV that falls
  asleep again can be followed.

## 0.39.1

- Art Mode coming on no longer counts as OK in the TV's Art Mode menu, so it doesn't bring a new picture (nor one
  after the TV has been turned off for the night).
- The music no longer tries a TV that's off every 5 minutes; the song goes up when the TV comes on.

## 0.39.0

- "Don't repeat a picture for" on the Settings tab: a picture shown within that many days isn't drawn again while its
  source has others (0, the default, keeps the old rule: not among the last 200).
- "Pause the rotation" on the Settings tab and as `switch.frame_art_paused`: the picture stays, while the morning
  picture, tonight's show, the music and "New picture" still work.
- The morning picture's parts can be turned off one by one: the weather, the calendar, the electricity price, the name
  day and what's new in Stasera.
- Debug tab: a source button shows only that source (again, or "All", shows them all), sources with nothing that day
  are left out, and "Today" comes back from an earlier day.

## 0.38.0

- A new schedule: Art Mode is on while someone is home, except at night. The night is from when tonight's window ends
  until the morning window starts, or while `sleep_entity` is on. The TV comes on when the night is over, when a window
  starts and when someone comes home; it goes off when the night starts, and when nobody is home, also while
  something plays.
- The morning picture and tonight's show stand through their window instead of the rotation; with `sleep_entity`,
  tonight's show stands until everyone's asleep.
- Turned on by hand less than two hours before the morning window, the night is over and the morning picture comes
  at once. Art Mode turned on at night goes off after the new "Art Mode timer at night" (30 min).
- The TV no longer goes off when a window ends, and the Art Mode timer outside the windows is gone.

## 0.37.1

- Fixed: since 0.36.2 the add-on sent tonight's show to the TV again every 15 seconds, as two checks had the same name.
- The event log and the page say the right version again.

## 0.37.0

- New picture from the remote: in Art Mode, right and then OK in the TV's own menu gives a new picture, like "New
  picture" on the page. Choosing a picture there is the only key the TV tells about.

## 0.36.2

- When Art Mode or the TV comes on, the picture on the wall gets a whole interval from then, instead of changing at
  once because its time ran out while nobody saw it.

## 0.36.1

- Moving a window on the add-on's page so that now falls outside it no longer turns the TV off: a window ends only
  when its end time has passed.
- The event log says the right version when the add-on starts.

## 0.36.0

- The schedule: the morning picture and tonight's show each have a week on the add-on's page, with on, from and until
  for every day. Outside its window a picture is skipped that day, so a morning picture no longer comes in the
  afternoon.
- The TV is turned on when a window starts, and again when someone comes home or wakes up within it. A picture only
  puts the TV in Art Mode just after Frame Art turned it on, never over something else on the screen.
- The TV goes off from Art Mode when a window ends, when nobody is home, when everyone's asleep (the new option
  `sleep_entity`), and after the Art Mode timer outside the windows (120 min by default). Never while something else
  is on the screen.
- The TV's own Art Mode timer ("Sleep After") is turned off, so the schedule decides; the page shows what it's at.
## 0.35.0

- "Choose picture": the × in a thumbnail's corner leaves that picture out for good, after a question. `POST /never` takes
  `?picture=…` for the same.
- A picture that's left out while it's waiting to come next no longer comes.
- The new service `nasjonalbiblioteket` and the category Old Norway: photos from the National Library of Norway, public
  domain. Saved options don't get them by themselves; see "Sources" in the documentation.
- The add-on's page: Settings and Stasera have their own tab, and each category in Pictures opens and closes, one at a
  time, with its sources and "Choose picture".

## 0.34.0

- The add-on uses Stasera's own ids, `titleId` and `episodeId`, so it only knows Stasera.

## 0.33.0

- The film pictures, tonight's show and the posters are fetched from `stasera_url`, so the add-on only knows Stasera.
- The service `tmdb` is now `stasera-art`. Sources with `type: tmdb` have to change to it, or they're left out; the log
  says which. If `services` is saved in your options, change the name there too, or leave both as they are: the old
  service still works.

## 0.32.0

- No service is in the code any more. The new option `services` describes each of them, with its address, and a
  source's type is the name of one, so they can all be seen, changed, replaced or removed in the options. It comes by
  itself with this update. See "Sources" in the documentation.
- A source with `type: stasera, query: recommendations` has to change to `type: stasera-recommendations`, or it finds
  nothing.
- `commons` searches the whole category tree in one go, which finds more; some titles read a little differently.
- A `tmdb` source makes one call per query, and `smk` no longer takes filters like `object_names` in its query: copy
  the service and change its `url` instead.

## 0.31.0

- A new service no longer takes code: the source type `json` describes any open JSON API in the options, with its
  address, where the list is and where each picture's address, title and size are. See "A new service" in the
  documentation. The sources already there are as they were.

## 0.30.0

- A TV in standby wakes for a minute now and then and says it's in Art Mode. That no longer counts until the TV is seen
  to be on, so it doesn't end "the morning picture stays", and it isn't in the Debug tab as Art Mode.
- "New picture" and "Don't show again" no longer take minutes: a source's list is read again in the background while
  the old one is used, and the picture is fetched without holding up Art Mode. Clicks while a new picture is on its way
  join it, instead of queuing up a picture each. "Don't show again" hides at once.
- The screensaver ends when the TV is off, not when it says it's going to standby: sometimes it stays on.
- The Debug tab: "nothing to show" says why, "Art Mode on" is listed once, what's done on the add-on's page says so,
  and an event Frame TV sends again counts once.
- The "Art Deco posters" source is gone from the defaults: Commons has no picture there that fits the screen. A list
  already in the options keeps it until it's deleted there.

## 0.29.1

- The documentation says what the add-on needs from Home Assistant and which integrations give what, has examples of
  automations and how Frame TV connects, and a longer troubleshooting section.
- A call with the wrong key says where the key is: `api_key` in the add-on's options.

## 0.29.0

- The morning picture and tonight's show stay until they've been seen: when the TV goes off or out of Art Mode within
  10 minutes of them (the TV's own sleep in a dark room, say), the rotation counts from when Art Mode is on again,
  instead of changing the picture as soon as it comes back. The Debug tab says so ("the morning picture stays: the TV
  went to standby right after it").

## 0.28.0

- The rotation waits while the TV is off or out of Art Mode, instead of sending pictures nobody sees; when Art Mode
  comes on again and the interval has passed, a new one comes at once. The Debug tab says when it started waiting, and
  why. While the TV's state isn't known, the rotation goes on as before.
- When the TV closes the art channel, Art Mode counts as not known, not as what it was last heard to be.

## 0.27.0

- The add-on's page says when the picture isn't on the wall: when the TV is on without Art Mode, the picture is
  dimmed, marked "The TV isn't in Art Mode", with "Ready for the next time Art Mode comes on." and a "Turn Art Mode on"
  button; when the TV is off, the mark says so. While the TV's state isn't known, the page is as before.

## 0.26.0

- The Debug tab shows a day at a time, with a timeline at the top: when the TV was on, in Art Mode, showing Frame TV,
  the screensaver and the music, and when the morning picture and tonight's show came. ‹ and › go between the days.
- "Export as JSON" downloads the whole log (`GET /events/export`).
- Three new entities in Home Assistant: `binary_sensor.frame_art_tv_on`, `binary_sensor.frame_art_art_mode` and
  `sensor.frame_art_activity` (off, app, art, morning, tonight, saver, music), so the history shows what the TV did.
- The events are in the order they happened, also those Frame TV sent later.

## 0.25.0

- The Debug tab follows the TV: the add-on asks every 20 seconds whether it's on, and hears when Art Mode goes on or
  off. A change that comes soon after something Frame Art did says what that was; any other is marked "from outside"
  (the remote, the motion sensor, the TV's own sleep).
- Frame TV's own events are in the log too (`POST /event`): started, hidden and shown, what it opened, its screensaver
  and errors, also those it sent later while the add-on didn't answer.

## 0.24.0

- A Debug tab on the add-on's page: what the add-on did and what it saw the TV do, newest first, with when, what and
  why (the timer, the morning picture at 07:00, Home Assistant, Frame TV or the page). A button per source shows or
  hides its events. The last 7 days are kept in `/data/events.jsonl`, and `GET /events` gives them as JSON.

## 0.23.2

- "Don't show again" is in the top right corner of the picture on the add-on's page, not among the buttons, and asks
  first. It's hidden while the cover of Follow the music stands.

## 0.23.1

- "Turn the TV on" now shows when the TV is off. Whether it's off is asked of the TV itself: Home Assistant's
  `tv_entity` could say "on" for a TV that was asleep and didn't answer. The same goes for turning the TV on before the
  morning picture and tonight's show.
- While Follow the music shows the cover, "New picture" and the other picture buttons are greyed out, and so is
  choosing a picture; the line at the top says to turn Follow the music off first.

## 0.23.0

- "Turn the TV on" on the add-on's page, while `tv_entity` says the TV is off: on through Home Assistant, then
  `back_app` (Frame TV) opened. Also `POST /tv/on`. It works while the add-on is waiting for the sleeping TV.
- Follow the music is a button by "New picture" and the others, lit when it's on, instead of a switch under Settings.
  While the music plays, the line at the top says a picture you choose stays until the next song.
- With the TV off, a new song no longer makes the add-on try the TV again at once; it waits the usual five minutes.
  Each song held up the buttons on the page for a minute or two, so they were greyed out most of the time.

## 0.22.0

- Film and animation: six new categories, Pixar, Disney, Star Wars, Studio Ghibli, DreamWorks and Marvel, with
  backdrops without text from TMDB. They come through Stasera with the new source type `tmdb` (a studio, a film
  series or a show by its TMDB id), so they need the add-on linked to Stasera, and no TMDB key. Options you've saved
  keep their sources: to get the new ones, add the six lines from DOCS.md (Sources) under `sources`.
- "Don't show this picture again" on the add-on's page: the picture on the wall is never drawn again, and another one
  comes. It works for every source, for a backdrop with a logo after all or a picture you don't like. Also `POST /never`.

## 0.21.1

- The device in Home Assistant no longer goes unavailable for a minute and a half every six minutes while the TV is
  off. Connecting to a sleeping TV held up the whole add-on for up to 90 seconds (samsungtvws asks the TV for its model
  with a blocking request), long enough for the MQTT broker to drop the connection.
- Opening the app when Art Mode goes off (`back_app`) no longer stops working after the TV has been asleep: the watcher
  gave up for good the first time the TV didn't answer.

## 0.21.0

- Tonight's show can turn the TV on too, like the morning picture: "Turn the TV on first" under it on the add-on's
  page (on by default; it needs `tv_entity`).
- "Only when someone is home" is for turning the TV on as well as Follow the music, and is a setting of its own on the
  page. Who's home comes from the new option `home_entity` (`zone.home` by default; a person, device_tracker, group,
  binary_sensor or input_boolean works too).
- A morning picture asked for before `morning_time` (or tonight's show before `tonight_time`) no longer counts as the
  day's, so the one at its time still comes. Before, "Morning picture now" after midnight used up the next morning.

## 0.20.1

- The add-on's page, the device in Home Assistant and the options are always in English; `language` is only for the
  morning picture and the posters on the wall. `auto` follows Home Assistant's system language, not the language in
  your profile.
- `tv_host` is empty by default; without it the add-on says so in the log and stops. Saved options keep theirs.
- `back_app` is back as an option, empty by default: the app opened when Art Mode goes off while the TV is on. To
  keep opening Frame TV, set it to `FrameTVapp.FrameTV`.
- New documentation for everyone: a shorter README, and DOCS.md on the add-on's Documentation tab in HA.

## 0.20.0

- English or Norwegian: the morning picture, the posters, the device in Home Assistant and the add-on's page follow
  Home Assistant's language. The new option `language` is `auto` (the default), `en` or `nb`; other languages give
  English. The entity ids stay the same, so automations and dashboards keep working.
- The options have names and help text in HA (`translations/`), and the default sources have English names. Sources
  already saved in your options keep theirs.
- The electricity price follows the sensor's currency: øre and kroner for NOK, otherwise the number with its unit.
- The README and this changelog are in English.
- The Rijksmuseum source works again; since 0.15.0 every picture from it failed.

## 0.19.0

- The add-on's page: if the TV is off (`tv_entity`) when you press a button or choose a picture, the page asks whether
  to turn it on. Then HA turns it on, and the picture comes in Art Mode half a minute later. `GET /tv` says whether the
  TV is off, and `?wake=1` on `/next` and `/show` turns it on first.

## 0.18.0

- The morning picture uses the whole screen, with bigger type. Under the weather are the temperatures at 8, 12, 16 and
  20, the wind from fresh breeze, and "Risk of icy roads" when there's precipitation around zero degrees in the morning.
- The electricity is shown as bars hour by hour, with the cheapest and dearest hours marked. Tibber's price sensor now
  works (`tibber.get_prices`), as well as Nord Pool.

## 0.17.1

- The morning picture: the weather from HA (`weather_entity`, by default `weather.forecast_home`, met.no) and sunrise
  and sunset from `sun.sun`. Without it, or when HA doesn't answer, the picture comes without weather. Open-Meteo and
  `location` are removed.

## 0.17.0

- The morning picture: the weather from HA (`weather_entity`) with Open-Meteo as a fallback (removed again in 0.17.1).

## 0.16.0

- `tmdb_key`, `back_app` and the source type `tmdb` are removed; Stasera gives the film pictures, and Frame TV is always
  the app opened when Art Mode goes off.
- The add-on's page: the switch "Turn the TV on first" under the morning picture is back (on by default). The TV is
  `tv_entity` in the options; without it the switch is grey.

## 0.15.0

- The options in HA have what's set up once: `api_key` (empty: the add-on makes one and writes it in), `location` (a
  place name for the weather; empty: the home in HA), `tv_entity`, `calendars` and `price_entity`. The add-on's page no
  longer shows the key and no longer has the choices for the TV, the calendars and the electricity. If they were chosen
  on the page before, they must go into the options.
- The sources only have `name`, `category`, `type` and `query`. `years`, `shape`, `weight` and `enabled` are ignored:
  everything in the list is included, equally often, from every year. Silent film (which was off) is removed from the
  default list.

## 0.14.0

- Only pictures close to 16:9 (1.45–2.0), cropped to fill the screen. `shape` is ignored, and no pictures are shown
  whole on a blurred background any more. The sources are read again at startup; posters and woodblock prints therefore
  get far fewer pictures.
- The options in HA are only what the add-on needs to start: the TV, Stasera, `tmdb_key`, `back_app` and the sources.
  The interval, the times and the morning picture are on the add-on's page as before, and "Pictures left on the TV"
  (`keep`) has moved there. The weather is for the home in HA, unless `latitude` and `longitude` are in the options.
- The add-on's page: the list of TVs and electricity sensors shows the entity too. "Turn on Art Mode" is gone; the
  other buttons turn it on.

## 0.13.0

- The morning picture: the week and the name day under the date, and on the right today's events from the calendars in
  HA, what's new in Stasera today (episodes and premieres) and the cheapest and dearest hours for electricity. The
  calendars and the electricity sensor are chosen on the add-on's page.
- The screensaver: Frame TV says how often the picture changes (`POST /saver?minutes=`), no longer the interval.

## 0.12.0

- The morning picture can turn the TV on first: choose the TV among the media players in HA on the add-on's page and
  turn on "Turn the TV on first". If it's off, HA turns it on, and the morning picture comes in Art Mode.
- The add-on's page: a line under the title says what's in charge now (Rotation, Fixed picture, Follow the music, the
  morning picture, the screensaver), and the buttons are alike. The category is in front of the source; the version is
  gone.
- "Choose picture" only shows pictures from the sources that are ticked.
- The switch "Screensaver" (`screensaver`, `switch.frame_art_screensaver`): off, and Frame TV starts no screensaver.
  Frame TV reads it from `/status`.

## 0.11.0

- The add-on's page: each source has its own tick, and the rotation draws from those that are ticked. The sources are
  under their category, which ticks all in it at once. The modes Shuffle and Category are gone; what was chosen becomes
  the ticks (`sources_off` in `/data/settings.json`).
- The page is tidied: the buttons together under the picture, the sources in one list, the settings and the connections
  on their own. "Choose picture" opens the pictures under the category.
- Sources that have never been read are read in the background at startup, so the number of pictures is there at once.
- HA: `select.frame_art_mode` is Shuffle or Fixed picture; `select.frame_art_category` ticks only that category.

## 0.10.2

- Follow the music: a restart while music is playing no longer shows the picture from before for a moment.

## 0.10.1

- Follow the music: a new picture for each song, with the song, the artist and the album (when it isn't called the same
  as the song). The player is checked every 4 seconds.
- The add-on's page: the screensaver and Follow the music are no longer "coming", and "next" isn't shown while the
  music is in charge.

## 0.10.0

- Follow the music: when Spotify plays (`media_player.spotify*` in HA, SpotifyPlus too), the album cover comes on the
  wall, big on a surface in the cover's colours, with the album and the artist. One picture per album. Three minutes
  after the music stops, what was there before comes back. It goes in front of everything else; `wanted` can be
  `music`. The switch "Only when someone is home" uses `zone.home`.
- The add-on reads the state in HA (`homeassistant_api`), without a Spotify token of its own. `GET /status` has
  `music`.

## 0.9.1

- `stasera_url` is `https://www.stasera.app` by default. The old address (`https://<deployment>.convex.site`) still
  works. Use www: `stasera.app` redirects there, and the linking doesn't survive that.

## 0.9.0

- The screensaver (`POST /saver`): with "Stasera in the screensaver" on, what we watch and want to start in Stasera
  comes, as posters with the title, in turn with the interval, until Art Mode is turned off. `wanted` can be `saver`.
- Back to Frame TV: if Art Mode goes off while the TV is on (Back or power on the remote), the add-on opens Frame TV.
  The option `back_app` (empty turns it off).
- A picture still on the TV isn't sent again.

## 0.8.1

- The link to Stasera says it's Home Assistant, so it's under Home Assistant on Stasera's Connections page, not as a
  TV. A link from before is a TV until it's linked again.

## 0.8.0

- The API needs a key (the header `Authorization: Bearer …` or `?key=`). The add-on makes it, and the add-on's page
  shows it. The page in HA doesn't need it. Calls without a key, like old `rest_command`s, are refused: use the MQTT
  buttons.
- `POST /saver`: Frame TV's screensaver turns on Art Mode.

## 0.7.0

- Frame Art is a device in Home Assistant over MQTT (Mosquitto): buttons, mode and category, interval, switches, the
  picture showing and what decides now. The connection comes from the Supervisor. Without Mosquitto it runs as before.

## 0.6.1

- A new source type `stasera`: the backdrops of what we watch, the movies and the recommendations in Stasera, without a
  TMDB key. The Film category in the defaults uses it instead of `tmdb`, and `tmdb_key` is no longer there.

## 0.6.0

- Categories: the field `category` on the sources, seven in the defaults. Add it to your own sources (without it the
  category is the source's name).
- Modes on the add-on's page: Shuffle (the categories that are ticked), Category (one) and Fixed picture (choose a
  picture from a category; it stays until the next morning picture).
- What wins is decided in one place: what you choose yourself, then the morning picture and tonight's show, then the
  rotation.
- API: `/settings`, `/category`, `/thumb` and `/show`.

## 0.5.4

- `/status` and the add-on's page show the right version.

## 0.5.3

- A repo of its own, `eaugum/frame-art`: installed and updated from the Add-on Store.

## 0.5.2

- The add-on's page tells a source not read yet from one without pictures.

## 0.5.1

- The link to Stasera says what went wrong.

## 0.5

- The morning picture and tonight's show from Stasera, and the schedule on the add-on's page.

## 0.4

- The sources are a list in the options, with 26 sources: paintings, abstract, Japan, posters, nature, space and film.
