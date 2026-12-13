"""The Frame's Art Mode, through samsungtvws. One connection per change: the TV sleeps, wakes and restarts between.
Besides, watch() keeps one open to hear when Art Mode goes off, and launch() opens an app (AUG-1494)."""
import asyncio
import json
import logging
import re
import urllib.error
import weakref

from samsungtvws import helper
from samsungtvws.async_art import SamsungTVAsyncArt
from samsungtvws.async_remote import SamsungTVWSAsyncRemote
from samsungtvws.event import (D2D_SERVICE_MESSAGE_EVENT, IGNORE_EVENTS_AT_STARTUP, MS_CHANNEL_CLIENT_CONNECT_EVENT,
                               MS_CHANNEL_CLIENT_DISCONNECT_EVENT, MS_CHANNEL_CONNECT_EVENT, MS_CHANNEL_READY_EVENT,
                               MS_CHANNEL_UNAUTHORIZED)
from samsungtvws.exceptions import ConnectionFailure, UnauthorizedError
from samsungtvws.remote import SendRemoteKey
from websockets.asyncio.client import connect
from websockets.protocol import State

from . import events, net

log = logging.getLogger(__name__)

MY_PHOTOS = "MY-C0002"

# The TV's Art Mode settings the TV tab can change (AUG-1722): name -> samsungtvws' call. The values are strings.
ART_SETTINGS = {"brightness": "set_brightness", "color_temperature": "set_color_temperature",
                "motion_sensitivity": "set_motion_sensitivity", "motion_timer": "set_motion_timer",
                "brightness_sensor_setting": "set_brightness_sensor_setting"}

# Apps the TV tab asks about (AUG-1722): the streaming apps in Frame TV's library, by the ids the TV's REST API knows
# (Tizen ids, and Netflix's, Prime Video's and Apple TV's older Smart Hub ids). Those not installed answer 404.
APPS = ("3201907018807", "3201910019365", "3201807016597", "9Ur5IzDKqV.TizenYouTube", "n8N84lD1cR.NRKTVBeta",
        "PyZfkXAf88.tv2sumoTizen", "niYSnzL6h1.Viaplay", "5b8c3eb16b.BeamCTVDev", "NvZ26VG9Yw.HBOGOLAG",
        "MCmYXNxgcu.DisneyPlus", "rJeHak5zRg.Spotify", "5SLwh7m3En.TizenYouTubeKids", "AprZAARz4r.Jellyfin",
        "vIutycUzou.SteamLink")


READY_SECONDS = 20  # the art app says it's ready within a second or two when it's well
# The tasks in a conversation with the TV: a stop lets them end (an upload cut short looked for in My Photos) before
# it cancels the rest, samsungtvws' reader among them (AUG-1783)
TALKING = weakref.WeakSet()
REST_MAX = 64 * 1024  # bytes in an answer on port 8001 or 9197; the TV's are a few kB (AUG-1776)
MAC = re.compile(r"[0-9A-Fa-f]{2}([:-][0-9A-Fa-f]{2}){5}")
_NAMED = set()  # (tv_host, the address the TV named for an upload), logged once (AUG-1779)


class ArtAppStuck(Exception):
    pass


class _Closing:
    """samsungtvws' open(), but the socket is closed on any failure or interruption: samsungtvws leaves it open when
    it's interrupted before the TV's ms.channel.connect, while it's only its local (AUG-1775). verify() comes first
    each time: the remote control channel has the token in its address, and the art channel gets the picture
    (AUG-1779)."""

    def __init__(self, *args, verify=None, **kw):
        self.verify = verify
        super().__init__(*args, **kw)

    async def open(self):
        if self.is_alive():
            return self.connection
        if self.verify:
            await self.verify()
        tls = {"ssl": helper.get_ssl_context()} if self._is_ssl_connection() else {}
        connection = await connect(self._format_websocket_url(self.endpoint), open_timeout=self.timeout, **tls)
        try:
            await self._handshake(connection)
        except BaseException:
            try:
                await connection.close()
            except Exception:
                pass
            finally:
                if connection.state is not State.CLOSED:
                    connection.transport.abort()
            raise
        self.connection = connection
        return connection

    async def _handshake(self, connection):
        event = None
        while event is None or event in IGNORE_EVENTS_AT_STARTUP:
            response = helper.process_api_response(await connection.recv())
            event = response.get("event", "*")
            self._websocket_event(event, response)
        if event == MS_CHANNEL_UNAUTHORIZED:
            raise UnauthorizedError(response)
        if event != MS_CHANNEL_CONNECT_EVENT:
            raise ConnectionFailure(response)
        self._check_for_token(response)


class _Remote(_Closing, SamsungTVWSAsyncRemote):
    pass


class _Art(_Closing, SamsungTVAsyncArt):
    """Takes the art app's messages only from the TV's own client (AUG-1893): any device on the network can connect
    to the art channel, also without a token, and broadcast a d2d_service_message to every client. The TV puts the
    sender's id in "from" itself, and lists its own client with isHost: true. It connects without the token: the
    channel does all the same without one, and it lists the clients' tokens to every new client."""
    _hosts = ()
    _strangers = ()
    _SSL_URL_FORMAT = "wss://{host}:{port}/api/v2/channels/{app}?name={name}"  # samsungtvws' has &token=None

    def _websocket_event(self, event, response):
        data = response.get("data")
        if event == MS_CHANNEL_CONNECT_EVENT and isinstance(data, dict):
            self._hosts = {c.get("id") for c in data.get("clients") or () if isinstance(c, dict) and c.get("isHost")}
            self._strangers = set()
        elif event == MS_CHANNEL_CLIENT_CONNECT_EVENT and isinstance(data, dict) and data.get("isHost"):
            self._hosts = set(self._hosts) | {data.get("id")}
        elif event == MS_CHANNEL_CLIENT_DISCONNECT_EVENT and isinstance(data, dict):
            self._hosts = set(self._hosts) - {data.get("id")}
        super()._websocket_event(event, response)

    def from_tv(self, event, response):
        """False for a d2d_service_message from another client than the TV's own."""
        if event != D2D_SERVICE_MESSAGE_EVENT:
            return True
        sender = response.get("from")
        if not isinstance(sender, str):
            sender = repr(sender)[:40]
        elif sender in self._hosts:
            return True
        if sender not in self._strangers and len(self._strangers) < 10:  # once each, a few at most
            self._strangers = set(self._strangers) | {sender}
            log.warning("ignored a message on the art channel from another client than the TV (%s)",
                        sender[:40])
        return False

    async def _do_start_listening(self, callback, connection):
        def only_the_tv(event, response):
            return callback(event, response) if self.from_tv(event, response) else None
        return await super()._do_start_listening(callback and only_the_tv, connection)

    def get_token(self):
        """Not samsungtvws' model question on port 8002 when it's made, which follows redirects (AUG-1779), nor its
        pairing for 2024 models: TV.pair() asks for the token."""

    async def _send_art_request(self, request_data, *args, **kw):
        """The picture goes to tv_host, on the port the TV names, whatever address its answer names (AUG-1779)."""
        data = await super()._send_art_request(request_data, *args, **kw)
        if request_data.get("request") == "send_image" and data:
            conn = json.loads(data["conn_info"])
            if conn.get("ip") != self.host and (self.host, str(conn.get("ip"))) not in _NAMED:
                _NAMED.add((self.host, str(conn.get("ip"))))
                log.info("the TV named %s for the upload; it goes to %s (tv_host)", conn.get("ip"), self.host)
            data = dict(data, conn_info=json.dumps(dict(conn, ip=self.host)))
        return data

    async def _handshake(self, connection):
        """samsungtvws gives up when anything but ms.channel.ready follows the TV's ms.channel.connect, and waits for
        ever when nothing does. Another client connecting or leaving (HA, a phone, our own watcher) comes in between
        and isn't an answer: skipped. No ready at all means the TV's art app hangs (2026-11-20: from 23:07 until the
        TV was unplugged), and two connections waiting on it then threw each other out every minute."""
        await super()._handshake(connection)
        while True:
            try:
                data = await asyncio.wait_for(connection.recv(), READY_SECONDS)
            except asyncio.TimeoutError:
                raise ArtAppStuck("the TV took the connection, but its art app never said it's ready; "
                                  "if it lasts, unplug the TV for 30 s")
            response = helper.process_api_response(data)
            event = response.get("event", "*")
            self._websocket_event(event, response)
            if event == MS_CHANNEL_READY_EVENT:
                return
            if not self.from_tv(event, response):
                continue
            if event not in (MS_CHANNEL_CLIENT_CONNECT_EVENT, MS_CHANNEL_CLIENT_DISCONNECT_EVENT):
                raise ConnectionFailure(response)
            log.debug("another client on the art channel (%s) while waiting for it to be ready", event)


async def _art(**kw):
    return _Art(**kw)


class TV:
    def __init__(self, host, token_file, name="FrameArt", verify=None):
        """verify(): awaited before each connection to the TV; raises when it mustn't go (AUG-1779)."""
        self.host, self.token_file, self.name, self.verify = host, token_file, name, verify

    async def _new(self):
        # timeout covers the first connection, while someone answers "Allow" on the TV
        return await _art(host=self.host, port=8002, name=self.name, timeout=60, verify=self.verify)

    async def pair(self):
        """The remote control channel asks "Allow" and gives the token its keys need; the art channel needs none
        (AUG-1893). No keys are sent."""
        log.info("no token yet: answer 'Allow' for %s on the TV", self.name)
        remote = _Remote(host=self.host, port=8002, token_file=self.token_file, name=self.name,
                                        timeout=60, verify=self.verify)
        try:
            await asyncio.wait_for(remote.start_listening(), 90)
        finally:
            try:
                await remote.close()
            except Exception:
                pass
        if not self.has_token():
            raise RuntimeError("the TV gave no token (was 'Allow' answered?)")
        log.info("got a token from the TV")

    def has_token(self):
        try:
            with open(self.token_file) as f:
                return bool(f.read().strip())
        except OSError:
            return False

    async def __aenter__(self):
        TALKING.add(asyncio.current_task())
        if not self.has_token():
            await self.pair()
        self.art = await self._new()
        try:
            await asyncio.wait_for(self.art.start_listening(), 90)
        except BaseException:  # __aexit__ isn't called when __aenter__ fails (AUG-1775)
            await self.__aexit__()
            raise
        return self

    async def __aexit__(self, *exc):
        try:
            await self.art.close()
        except Exception:
            pass
        finally:
            TALKING.discard(asyncio.current_task())

    async def _ask(self, call, wait=30, tries=4):
        """samsungtvws waits 2 s for most answers and asserts when none came; the art app, just started (Art Mode
        switched on), can take longer. call() makes a new request each time."""
        for attempt in range(tries):
            try:
                return await asyncio.wait_for(call(), wait)
            except (AssertionError, asyncio.TimeoutError):
                if attempt == tries - 1:
                    raise RuntimeError("the art app on the TV didn't answer")
                await asyncio.sleep(3)

    async def in_art_mode(self):
        return await self._ask(self.art.get_artmode) == "on"

    async def art_mode_on(self):
        """Only called when the TV has just said it's not in Art Mode. A short press on power (the fallback) goes
        between TV and Art Mode either way, so it's sent only when the TV still says it isn't in Art Mode after
        set_artmode; not when it doesn't answer, when it may well be in Art Mode (AUG-1775)."""
        events.expect("art_mode_on")
        await asyncio.wait_for(self.art.set_artmode("on"), 30)
        now = await self._settled()
        if now == "on":
            return  # the event log has it from the art channel
        if now is None:
            events.add("tv", "art_mode_failed", "the TV doesn't say whether it's in Art Mode after set_artmode; power "
                       "isn't pressed, as that could switch Art Mode off")
            raise RuntimeError("the TV didn't say whether it went to Art Mode")
        log.info("set_artmode didn't take; pressing power once")
        events.add("tv", "power_key", "set_artmode didn't take; pressing power once")
        await self._keys([SendRemoteKey.click("KEY_POWER")])
        if await self._settled() != "on":
            events.add("tv", "art_mode_failed", "the TV didn't go to Art Mode, even after power")
            raise RuntimeError("the TV didn't go to Art Mode")
        events.add("tv", "art_mode_on", "Art Mode on, after pressing power")

    async def _keys(self, commands):
        """Keys on the remote control channel, with the token pair() got."""
        remote = _Remote(host=self.host, port=8002, token_file=self.token_file, name=self.name,
                                        timeout=30, verify=self.verify)
        try:
            await asyncio.wait_for(remote.start_listening(), 40)
            await remote.send_commands(commands)
        finally:
            try:
                await remote.close()
            except Exception:
                pass

    async def power_off(self, seconds=3):
        """The TV to standby: power held for 3 s, as Home Assistant does for The Frame (a short press only goes
        between Art Mode and TV). The callers decide where it's from: Art Mode, or anything when asked to."""
        events.expect("power_off")
        await self._keys(SendRemoteKey.hold("KEY_POWER", seconds))

    async def art_mode_off(self):
        """Out of Art Mode through the art channel, for turn_off's last try (AUG-1920)."""
        events.expect("art_mode_off")
        await asyncio.wait_for(self.art.set_artmode("off"), 30)

    async def motion_timer(self):
        """The TV's own Art Mode timer ("Sleep After"): (value, valid values), e.g. ("60", ["off", "5", ...])."""
        got = await self._ask(lambda: self.art.get_artmode_settings("motion_timer"), tries=2)
        valid = got.get("valid_values") or []
        if isinstance(valid, str):
            try:
                valid = json.loads(valid)
            except ValueError:
                valid = [valid]
        return str(got.get("value")), [str(v) for v in valid]

    async def set_motion_timer(self, value):
        await asyncio.wait_for(self.art.set_motion_timer(value), 30)

    async def light_sensor(self):
        """The TV's light sensor in Art Mode ("on"/"off"), which puts it in standby in a dark room; None on a TV
        without one."""
        got = await self._ask(lambda: self.art.get_artmode_settings("brightness_sensor_setting"), tries=2)
        return str(got.get("value")) if isinstance(got, dict) and got.get("value") is not None else None

    async def set_light_sensor(self, value):
        await asyncio.wait_for(self.art.set_brightness_sensor_setting(value), 30)

    async def info(self):
        """What the art channel says about Art Mode, for the TV tab (AUG-1722); each part on its own, since an older
        TV can lack one. Only reads."""
        out = {}
        for name, call in (("api_version", self.art.get_api_version), ("device", self.art.get_device_info),
                           ("settings", self.art_settings), ("slideshow", self.art.get_slideshow_status),
                           ("current", self.art.get_current)):
            try:
                out[name] = await self._ask(call, wait=15, tries=2)
            except Exception as e:
                log.info("the art channel's %s: %s: %s", name, type(e).__name__, e)
                out[name] = None
        try:
            out["my_photos"] = sorted(await self.my_photos())
        except Exception as e:
            log.info("the art channel's My Photos: %s: %s", type(e).__name__, e)
            out["my_photos"] = None
        return out

    async def art_settings(self):
        """The Art Mode settings as the TV has them: [{item, value, min, max} or {item, value, valid_values}]."""
        got = await self.art.get_artmode_settings()
        for x in got if isinstance(got, list) else ():
            if isinstance(x.get("valid_values"), str):  # motion_timer's comes as JSON in a string
                try:
                    x["valid_values"] = json.loads(x["valid_values"])
                except ValueError:
                    pass
        return got

    async def set_art_setting(self, name, value):
        """One of ART_SETTINGS; then the settings as the TV has them after. The TV may not answer a set_ request in
        time (samsungtvws asserts), so what counts is what it says after."""
        try:
            await asyncio.wait_for(getattr(self.art, ART_SETTINGS[name])(str(value)), 30)
        except AssertionError:
            log.info("no answer to %s=%s; reading it back", name, value)
        await asyncio.sleep(1)
        return await self._ask(self.art_settings, wait=15, tries=2)

    async def _settled(self):
        """Art Mode as the TV says it, asked five times 2 s apart: "on" as soon as it says so, else its last answer,
        "off", or None when that was no answer."""
        for _ in range(5):
            await asyncio.sleep(2)
            try:
                now = await self._ask(self.art.get_artmode)
            except Exception:
                now = None
            if now == "on":
                break
        return now if now in ("on", "off") else None

    async def slideshow_on(self):
        try:
            s = await self._ask(self.art.get_slideshow_status, tries=2)
            return s.get("value") not in (None, "off")
        except Exception:
            return False

    async def upload(self, jpeg, date=None):
        """date is the image_date the TV keeps with it ("%Y:%m:%d %H:%M:%S"; samsungtvws gives now without one)."""
        def send():
            # samsungtvws leaves the wait for image_added of a try that timed out, cancelled, and the next try would
            # end at once with its CancelledError (AUG-1776)
            stale = self.art.pending_requests.get("image_added")
            if stale is not None and stale.done():
                del self.art.pending_requests["image_added"]
            return self.art.upload(jpeg, file_type="JPEG", matte="none", portrait_matte="none", date=date, timeout=120)
        # a missing answer to send_image comes before any bytes are sent, so asking again is safe
        return await self._ask(send, wait=180, tries=3)

    async def show(self, content_id, now):
        """Makes it the picture in Art Mode; with now=False it's ready for the next time Art Mode comes on, and
        whatever is on the screen stays."""
        await asyncio.wait_for(self.art.select_image(content_id, category=MY_PHOTOS, show=now), 30)

    async def my_photos(self):
        return {a["content_id"] for a in await self._ask(lambda: self.art.available(MY_PHOTOS, timeout=20), wait=40)}

    async def dated(self, date):
        """The pictures in My Photos with this image_date (from upload()). That the real TV lists image_date as it was
        sent is still to be seen on it; without it, this finds none."""
        got = await self._ask(lambda: self.art.available(MY_PHOTOS, timeout=20), wait=40)
        return {a["content_id"] for a in got if a.get("image_date") == date}

    async def delete(self, content_ids):
        if content_ids:
            await asyncio.wait_for(self.art.delete_list(list(content_ids)), 60)


# MARK: - Leaving Art Mode (AUG-1494)

async def watch(host, on_event, name="FrameArtWatch", verify=None):
    """Listens on the art channel for good, connecting again when the TV has been away; on_event(sub_event, data)
    for each of the art app's events (art_mode_changed, go_to_standby...), and channel_closed when it stops
    answering. Only listens: it sends nothing but the library's own question about Art Mode when it connects."""
    while True:
        try:
            art = await _art(host=host, port=8002, name=name, timeout=30, verify=verify)
        except Exception as e:
            log.debug("art channel not answering (%s: %s)", type(e).__name__, e)
            await asyncio.sleep(60)
            continue
        seen = art.process_event

        async def heard(event=None, response=None):
            try:
                if event == "d2d_service_message":
                    data = json.loads(response["data"])
                    await on_event(data.get("event"), data)
            except Exception as e:
                log.warning("watching Art Mode: %s: %s", type(e).__name__, e)
            await seen(event, response)

        art.process_event = heard
        listening = False
        try:
            await asyncio.wait_for(art.start_listening(), 60)
            listening = True
            log.info("listening for Art Mode going off")
            events.add("tv", "channel_open", "the art channel answers: listening for Art Mode", why="")
            while art.is_alive():
                await asyncio.sleep(10)
            log.info("the TV closed the art channel; connecting again in a minute")
            events.add("tv", "channel_closed", "the TV closed the art channel (off, or asleep)", why="")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.debug("art channel not answering (%s: %s)", type(e).__name__, e)  # off or away: tried each minute
        finally:
            try:
                await art.close()
            except Exception:
                pass
        if listening:
            await on_event("channel_closed", {})
        await asyncio.sleep(60)


def _rest(host, method, path, timeout=10):
    """The REST API on port 8001: at most REST_MAX bytes, all within timeout (AUG-1776), no redirects (AUG-1779)."""
    body = net.request("http://%s:8001/api/v2/%s" % (host, path), method=method, timeout=timeout, limit=REST_MAX,
                       headers={"User-Agent": net.USER_AGENT}, redirects=0)[1]
    return json.loads(body or b"null")


def device(host, timeout=10):
    """What the TV says about itself on port 8001 (no token): its name, model, network, PowerState... Raises when it
    doesn't answer."""
    return _rest(host, "GET", "", timeout)


def identity(host, timeout=10):
    """The TV's id from port 8001, without a token (AUG-1779): {id: its Wi-Fi MAC address, model}, or None when the
    answer has none. Raises when it doesn't answer."""
    return id_of(device(host, timeout))


def id_of(answer):
    """The id in an answer from port 8001: {id, model}, or None when it has none."""
    d = answer.get("device") if isinstance(answer, dict) else None
    mac = d.get("wifiMac") if isinstance(d, dict) else None
    if not isinstance(mac, str) or not MAC.fullmatch(mac):
        return None
    model = d.get("modelName") or d.get("model")
    model = re.sub(r"[\x00-\x1f\x7f-\x9f]", "", model)[:60] if isinstance(model, str) else None  # for the log
    return {"id": mac.lower().replace("-", ":"), "model": model or None}


_SOAP = ('<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
         's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body><u:{0} '
         'xmlns:u="urn:schemas-upnp-org:service:RenderingControl:1"><InstanceID>0</InstanceID><Channel>Master</Channel>'
         '</u:{0}></s:Body></s:Envelope>')


def _upnp(host, action, answer, timeout):
    body = net.request("http://%s:9197/upnp/control/RenderingControl1" % host, data=_SOAP.format(action).encode(),
                       method="POST", timeout=timeout, limit=REST_MAX, redirects=0,
                       headers={"Content-Type": 'text/xml; charset="utf-8"', "User-Agent": net.USER_AGENT,
                                "SOAPACTION": '"urn:schemas-upnp-org:service:RenderingControl:1#%s"' % action})[1]
    got = re.search(r"<%s>([^<]*)</%s>" % (answer, answer), body.decode("utf-8", "replace"))
    if not got:
        raise ValueError("no %s in the answer to %s" % (answer, action))
    return got.group(1)


def volume(host, timeout=3):
    """{volume: 0-100, muted} from the TV's media renderer (UPnP, port 9197, no token; AUG-1728). Raises when it
    doesn't answer."""
    return {"volume": int(_upnp(host, "GetVolume", "CurrentVolume", timeout)),
            "muted": _upnp(host, "GetMute", "CurrentMute", timeout) in ("1", "true")}


def app_state(host, app_id, timeout=5):
    """{id, name, running, visible, version} for an installed app, None when it isn't installed."""
    try:
        return _rest(host, "GET", "applications/" + app_id, timeout)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def powered_on(host, timeout=10):
    """True when the TV says it's on (not in standby); False when it doesn't answer."""
    try:
        return (_rest(host, "GET", "", timeout).get("device") or {}).get("PowerState") == "on"
    except Exception:
        return False


def launch(host, app_id):
    """Opens an app on the TV, or brings it forward when it's running: the REST API on port 8001, with no token. The
    websocket's ed.apps.launch doesn't do it from Art Mode's menu; this does (tested 26.10.2026)."""
    events.expect("art_mode_off")  # an app in front ends Art Mode, when it was on
    return _rest(host, "POST", "applications/" + app_id, timeout=15) is True
