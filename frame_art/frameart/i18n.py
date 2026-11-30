"""What Frame Art puts on the wall, in English or Norwegian (AUG-1501): the morning picture and the posters.

The language is `language` in the options: en, nb, or auto (the default), which follows Home Assistant's system
language (GET /api/config). Any other language gives English. keep() looks it up in the background, since Home
Assistant may still be starting when the add-on does. The add-on's page and its device in Home Assistant are always
in English.
"""
import asyncio
import json
import logging

log = logging.getLogger(__name__)

LANGUAGES = ("en", "nb")
LOOK_SECONDS = 600  # Home Assistant's language is looked at again this often (every 30 s until it answers)

STRINGS = {
    "en": {
        # The morning picture
        "days": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
        "months": ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
                   "November", "December"],
        "date": "{month} {day}",
        "week": "Week {n}",
        "name_day": " · Name day: {names}",
        "clock": "%H:%M",
        "sun": "Sunrise {rise} · sunset {set}",
        "slippery": "Risk of icy roads",
        "today": "TODAY",
        "new_in_stasera": "NEW IN STASERA",
        "electricity": "ELECTRICITY",
        "cheapest": "Cheapest {start}–{end}: {price}",
        "dearest": "Dearest {start}–{end}: {price}",
        "premiere": "Premiere: {title}",
        "series_premiere": "Series premiere: {title}",
        "new_season": "New season: {title}, season {season}",
        "new_episode": "New episode: {title} S{season}E{episode}",
        "and": " and ",
        "decimal": ".",
        # The weather
        "conditions": {"sunny": "Clear", "clear-night": "Clear", "partlycloudy": "Partly cloudy", "cloudy": "Cloudy",
                       "fog": "Fog", "rainy": "Rain", "pouring": "Heavy rain", "snowy": "Snow", "snowy-rainy": "Sleet",
                       "hail": "Hail", "lightning": "Thunder", "lightning-rainy": "Thunder and rain",
                       "windy": "Wind", "windy-variant": "Wind and clouds", "exceptional": "Unusual weather"},
        "winds": ["hurricane", "violent storm", "storm", "severe gale", "gale", "near gale", "strong breeze",
                  "fresh breeze"],
        "directions": ["north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest"],
        "wind_from": "{wind} from the {direction}",
        "gusts": ", gusts {n} m/s",
        "rain": "rain",
        "snow": "snow",
        "wet_all_day": "{what} most of the day",
        "wet_until": "{what} until {hour}:00",
        "wet_from": "{what} from {hour}:00",
        # Posters
        "tonight": "TONIGHT",
        "watching": "WATCHING",
        "want_to_start": "WANT TO START",
        "episode": "Season {season}, episode {episode}",
        "quote": "“{text}”",
        "hours_minutes": "{h} h {m} min",
        "hours": "{h} h",
        "minutes": "{m} min",
    },
    "nb": {
        "days": ["mandag", "tirsdag", "onsdag", "torsdag", "fredag", "lørdag", "søndag"],
        "months": ["januar", "februar", "mars", "april", "mai", "juni", "juli", "august", "september", "oktober",
                   "november", "desember"],
        "date": "{day}. {month}",
        "week": "Uke {n}",
        "name_day": " · Navnedag: {names}",
        "clock": "%H.%M",
        "sun": "Sola opp {rise} · ned {set}",
        "slippery": "Fare for glatte veier",
        "today": "I DAG",
        "new_in_stasera": "NYTT I STASERA",
        "electricity": "STRØM",
        "cheapest": "Billigst kl. {start}–{end}: {price}",
        "dearest": "Dyrest kl. {start}–{end}: {price}",
        "premiere": "Premiere: {title}",
        "series_premiere": "Seriepremiere: {title}",
        "new_season": "Ny sesong: {title}, sesong {season}",
        "new_episode": "Ny episode: {title} S{season}E{episode}",
        "and": " og ",
        "decimal": ",",
        "conditions": {"sunny": "Klart", "clear-night": "Klart", "partlycloudy": "Delvis skyet", "cloudy": "Overskyet",
                       "fog": "Tåke", "rainy": "Regn", "pouring": "Kraftig regn", "snowy": "Snø", "snowy-rainy": "Sludd",
                       "hail": "Hagl", "lightning": "Torden", "lightning-rainy": "Torden og regn",
                       "windy": "Vind", "windy-variant": "Vind og skyer", "exceptional": "Uvanlig vær"},
        "winds": ["orkan", "sterk storm", "full storm", "liten storm", "sterk kuling", "stiv kuling", "liten kuling",
                  "frisk bris"],
        "directions": ["nord", "nordøst", "øst", "sørøst", "sør", "sørvest", "vest", "nordvest"],
        "wind_from": "{wind} fra {direction}",
        "gusts": ", kast {n} m/s",
        "rain": "regn",
        "snow": "snø",
        "wet_all_day": "{what} det meste av dagen",
        "wet_until": "{what} til kl. {hour}",
        "wet_from": "{what} fra kl. {hour}",
        "tonight": "I KVELD",
        "watching": "SER PÅ",
        "want_to_start": "VIL BEGYNNE PÅ",
        "episode": "Sesong {season}, episode {episode}",
        "quote": "«{text}»",
        "hours_minutes": "{h} t {m} min",
        "hours": "{h} t",
        "minutes": "{m} min",
    },
}

# The add-on's page, always in English: put into it as JSON when it's served (api.py)
PAGE = {
    "locale": "en-GB",
    "new_picture": "New picture",
    "show_morning": "Show the morning picture",
    "show_tonight": "Show tonight's show",
    "never": "Don't show again",
    "never_ask": "Never show “{title}” again?",
    "never_note": "Another picture comes at once.",
    "never_picture_ask": "Never show this picture again?",
    "never_picture_note": "It won't be shown on the wall or offered here again.",
    "never_yes": "Don't show again",
    "leaving_out": "Leaving the picture out and fetching another …",
    "pictures": "Pictures",
    "recently_shown": "Recently shown",
    "random": "Random",
    "show_others": "Show others",
    "close": "Close",
    "settings": "Settings",
    "interval": "Change the picture every",
    "repeat_days": "Don't repeat a picture for",
    "repeat_days_note": "Within this many days, as long as there are others; 0: not among the last 200",
    "days_unit": "days",
    "paused": "Pause the rotation",
    "paused_note": "The picture stays; the morning picture, tonight's show, the music and “New picture” still work",
    "paused_words": "paused · ",
    "morning_weather": "Weather",
    "morning_calendar": "Today's calendar events",
    "morning_price": "Electricity price",
    "morning_names": "Name days (in Norwegian)",
    "morning_stasera": "New in Stasera",
    "keep": "Pictures left on the TV",
    "keep_note": "Under “My Photos” in Art Mode; the older ones are deleted",
    "morning": "Morning picture",
    "morning_note": "Date, weather, week and what's new in Stasera; it stands through its window, day by day",
    "tv_on": "Turn the TV on",
    "tv_on_note": "With Wake-on-LAN, when the window starts or the night is over, if someone is home",
    "night_timer": "Art Mode timer at night",
    "night_timer_note": "Art Mode turned on at night goes off after this; 0: never",
    "away_off_setting": "Turn the TV off when nobody is home",
    "away_off_note": "As soon as {entity} says nobody is home, also while something plays",
    "asleep": "The night",
    "asleep_note": "While {entity} is on: the TV goes off from Art Mode, and comes on with the morning picture when it's off",
    "asleep_missing": "From when tonight's show ends until the morning picture starts; or sleep_entity in the configuration",
    "tv_timer_off": "Turn off the TV's own Art Mode timer and light sensor",
    "tv_timer_now": "So the schedule decides. The TV's timer: {value}",
    "tv_sensor_now": "; light sensor: {value}",
    "tv_sensor_on": "on",
    "tv_timer_is_off": "off",
    "tv_timer_unknown": "So the schedule decides. Read the next time Art Mode is on",
    "tonight": "Tonight's show",
    "tonight_note": "From “Tonight” in Stasera",
    "screensaver": "Screensaver",
    "screensaver_note": "Frame TV goes to Art Mode when it's left alone",
    "screensaver_stasera": "The screensaver with the Stasera pictures",
    "screensaver_stasera_note": "With the title; otherwise the usual rotation",
    "music": "Follow the music",
    "music_note": "The album cover while music is playing",
    "music_words": " · turn Follow the music off to choose another picture",
    "turn_tv_on": "Turn the TV on",
    "turn_art_mode_on": "Turn Art Mode on",
    "turning_art_mode_on": "Turning Art Mode on …",
    "away_app": "The TV isn't in Art Mode",
    "away_off": "The TV is off",
    "away_note": "This picture comes up when Art Mode is on again; the rotation waits until then.",
    "waking": "Turning the TV on …",
    "home_only": "Only when someone is home",
    "home_only_note": "Follow the music; from {entity}",
    "home_only_missing": "Set home_entity in the add-on's configuration",
    "link": "Link",
    "unlink": "Unlink",
    "tv_off": "The TV is off. Turn it on?",
    "tv_off_note": "It takes half a minute before the picture comes.",
    "turn_on": "Turn on",
    "cancel": "Cancel",
    "today_at": "today at {time}",
    "tomorrow_at": "tomorrow at {time}",
    "reading": "reading …",
    "n_pictures": "{n} pictures",
    "no_pictures": "no pictures",
    "n_hidden": "{n} of {seen} hidden",
    "n_unfit": "{n} couldn't be used",
    "not_changed": "Not changed yet",
    "changed_at": "changed {time}",
    "fixed": "Fixed picture",
    "fixed_until": "stays until {when} ",
    "resume": "Resume the rotation now",
    "coming": "coming right up",
    "held_until": "stands until {time}",
    "held_asleep": "stands until everyone's asleep",
    "saver": "Screensaver",
    "saver_words": "the Stasera pictures, a new one every {n} min",
    "rotation": "Rotation",
    "rotation_words": "a new picture every {n} min from {sources}",
    "source_one": "{n} source",
    "source_other": "{n} sources",
    "next_at": " · next {time}",
    "standing": "standing still: no sources are ticked",
    "choose": "Choose picture",
    "sum": "{on} of {total} sources · {pictures} pictures",
    "none_ticked": "No sources are ticked, so the picture doesn't change.",
    "reading_sources": "Reading the sources that haven't been read before …",
    "stasera_off": "Off: stasera_url is missing in the add-on's options.",
    "stasera_linked": "Linked. Tonight's show comes from “Tonight”.",
    "stasera_approve": "Approve the code {code} in {stasera}.",
    "stasera_unlinked": "Not linked.",
    "stasera_no_answer": "No answer from Stasera.",
    "turning_on": "Turning the TV on … {doing}",
    "done": "Done.",
    "failed": "Didn't work: {error}",
    "unknown_error": "unknown error",
    "no_answer": "No answer.",
    "saved": "Saved",
    "not_saved": "Not saved: {error}",
    "couldnt_save": "Couldn't save.",
    "showing_until": "Showing the picture and keeping it until the morning picture …",
    "fetching": "Fetching …",
    "gallery_off": "None of the sources in {name} are ticked.",
    "gallery_reading": "Reading {names} (the first time takes a while). Press “Show others” in a moment. ",
    "gallery_empty": "No pictures here. ",
    "gallery_hint": "A picture you press stays until the next morning picture.",
    "fetching_new": "Fetching a new picture and sending it to the TV …",
    "making_morning": "Making the morning picture …",
    "making_tonight": "Making the poster for tonight's show …",
    # The Debug tab (AUG-1520)
    "debug": "Debug",
    "events": "What happened",
    "events_note": "What the add-on did and saw the TV do, and why. The last 7 days are kept; GET /events gives them as JSON.",
    "events_one": "{n} event",
    "events_other": "{n} events",
    "events_empty": "Nothing this day.",
    "export": "Export as JSON",
    "not_known": "not known",
    "lane_power": "TV on",
    "lane_art": "Art Mode",
    "lane_app": "Frame TV",
    "lane_saver": "Screensaver",
    "lane_music": "Music",
    "lane_made": "Morning · tonight",
    "today": "Today",
    "source_all": "All",
    "source_tv": "TV",
    "source_rotation": "Rotation",
    "source_morning": "Morning picture",
    "source_tonight": "Tonight",
    "source_music": "Music",
    "source_saver": "Screensaver",
    "source_mqtt": "Home Assistant",
    "source_api": "API",
    "source_app": "Frame TV",
    # The TV tab (AUG-1722)
    "tv_tab": "TV",
    "tv_about": "About the TV",
    "tv_read": "Ask the TV again",
    "tv_asking": "Asking the TV …",
    "tv_read_at": "read {when}",
    "tv_off_read": "The TV is off; read {when}",
    "tv_gone": "The TV is off the network: Wake-on-LAN didn't wake it ({when}). Turn it on with the remote",
    "tv_nothing": "Nothing read yet: the TV has to be on.",
    "tv_off_network": "off the network",
    "on": "on",
    "off": "off",
    "tv_name": "Name",
    "tv_model": "Model",
    "tv_power": "Power",
    "tv_last_on": "Last came on",
    "tv_last_off": "Last went off",
    "tv_standby_note": "the TV said it was going to standby",
    "tv_resolution": "Resolution",
    "tv_network": "Network",
    "tv_network_wireless": "Wi-Fi",
    "tv_network_wired": "Cable",
    "tv_ip": "IP address",
    "tv_language": "Language and country",
    "tv_firmware": "Firmware",
    "tv_os": "System",
    "tv_api": "remote API {v}",
    "tv_developer": "Developer Mode",
    "tv_memory": "Memory",
    "tv_storage": "Storage",
    "tv_free": "{free} free of {total}",
    "tv_wifi": "Wi-Fi signal",
    "tv_reported": "as Frame TV saw it {when}",
    "tv_apps": "Apps",
    "tv_app_front": "in front",
    "tv_app_running": "running",
    "tv_app_closed": "closed",
    "tv_version": "version {v}",
    "tv_art_api": "Art Mode API",
    "tv_showing": "Showing",
    "tv_ours": "{n} of them from Frame Art",
    "tv_from_frame_art": "from Frame Art",
    "tv_slideshow": "Samsung's own slideshow",
    "tv_slideshow_on": "every {n} min",
    "tv_slideshow_note": "It changes the picture too, besides Frame Art's rotation.",
    "tv_brightness": "Brightness",
    "tv_color_temperature": "Colour temperature",
    "tv_motion_sensitivity": "Motion sensitivity",
    "tv_motion_timer": "Sleep After",
    "tv_light_sensor": "Light sensor",
    "tv_art_error": "The art channel didn't answer: {error}",
    "tv_art_off": "Art Mode is read when the TV is on.",
    "tv_art_busy": "Frame Art is talking to the TV just now; Art Mode is read again in a moment.",
    "tv_raw": "Everything the TV said",
    "tv_frame_art": "What Frame Art does with the TV",
    "tv_frame_art_note": "Kept by Frame Art, so they can be changed while the TV is off.",
    "tv_turn_on": "Turn on",
    "tv_turn_off": "Turn off",
    "tv_is_on": "The TV is on",
    "tv_is_off": "The TV is off",
    "tv_turning_off": "Turning the TV off …",
    "tv_saving": "Saving on the TV …",
    "tv_kept_off": "Kept off by Frame Art: see below",
    "tv_settings_unread": "Read when the TV is on.",
    "tv_settings_off": "The TV's own settings, as they were {when}. They can be changed when it's on.",
    "tv_now": "Now",
    "tv_state": "The TV",
    "tv_in_front": "In front",
    "tv_volume": "Volume",
    "tv_volume_short": "volume {n}",
    "tv_muted": "muted",
    "tv_power_use": "Power draw",
    "tv_power_averaged": "average over SmartThings' last 15 minutes, until {when}",
    "tv_picture_sound": "Picture and sound",
    "tv_picture_mode": "Picture mode",
    "tv_not_said": "not said in Art Mode",
    "tv_sound_mode": "Sound mode",
    "tv_source": "Source",
    "tv_learned": "Art Mode's brightness by light level",
    "tv_learned_note": "what the TV has learned you want, light level: brightness",
    "tv_from_smartthings": "From SmartThings in Home Assistant ({entity}), {when}.",
    "tv_no_smartthings": "Picture mode, sound mode and power come from SmartThings in Home Assistant: add the "
                         "SmartThings integration, or set smartthings_entity.",
    "tv_energy": "Power and energy",
    "tv_off_why": "Why it last went off",
    "tv_off_why_note": "as the TV says, {when}",
    "tv_last_off_why": "last off: {why}",
    "tv_why_power_key": "the power button",
    "tv_why_art_mode": "Art Mode itself (its timer or light sensor)",
    "tv_panel_time": "Screen on, in total",
    "tv_auto_power_off": "Auto Power Off",
    "tv_energy_saving": "Energy saving",
    "tv_eco_sensor": "Ambient light detection",
    "tv_no_signal_off": "Off when there's no signal",
    "tv_network_standby": "Network standby",
    "tv_sleep_timer": "Sleep timer",
    "tv_cec_off_too": "the other devices go off with the TV",
    "tv_from_service": "The TV's own settings, as Frame TV read them {when}.",
    "tv_no_service": "The TV's own settings come from Frame TV's service (FrameTVService.tpk): install Frame TV with it.",
    "tv_apps_sum": "{n} installed, {running} running",
    # Another device on the TV's address (AUG-1779)
    "stopped": "Stopped",
    "not_connecting": "not connecting to the TV",
    "other_device": "Another device answers at {host}.",
    "other_device_note": "It isn't the TV Frame Art knows ({tv}), so Frame Art doesn't connect or send the TV's token. "
                         "If you have reset or replaced the TV, accept it.",
    "this_is_my_tv": "This is my TV",
    "accept_ask": "Accept the device at {host} as your TV? Frame Art will send it the TV's token.",
    "accepting": "Accepting the device as your TV …",
    "tv_known": "Known TV",
    "tv_known_since": "{id} · since {when}",
    "tv_known_other": "another device answers now",
}

_chosen = "auto"  # the option
_lang = "en"  # what's in use


def normalize(code):
    """'nb', 'no', 'nn' and 'nb-NO' are Norwegian; English otherwise."""
    code = (code or "").lower().replace("_", "-").split("-")[0]
    return "nb" if code in ("nb", "no", "nn") else "en"


def setup(cfg):
    """The language from the options; with auto, English until keep() has asked Home Assistant."""
    global _chosen, _lang
    _chosen = (cfg.get("language") or "auto").strip().lower()
    if _chosen != "auto":
        _lang = normalize(_chosen)


def lang():
    return _lang


def ask(ha):
    """Home Assistant's language now (raises when it doesn't answer); the option when it isn't auto."""
    global _lang
    if _chosen != "auto":
        return _lang
    was = _lang
    _lang = normalize(json.loads(ha.get("/api/config")).get("language"))
    if _lang != was:
        log.info("language: %s (Home Assistant's)", _lang)
    return _lang


async def keep(ha):
    """With auto: Home Assistant's language, looked at now and then (it can change, and it may not answer at first)."""
    if _chosen != "auto" or not ha.ready():
        return
    failing = False
    while True:
        try:
            await asyncio.to_thread(ask, ha)
            failing = False
        except Exception as e:
            if not failing:
                log.info("language: no answer from Home Assistant yet (%s: %s)", type(e).__name__, e)
            failing = True
        await asyncio.sleep(30 if failing else LOOK_SECONDS)


def t(key, **values):
    """The text for key in the language in use (English when it's missing), filled in from values."""
    got = STRINGS[_lang].get(key, STRINGS["en"][key])
    return got.format(**values) if values and isinstance(got, str) else got

