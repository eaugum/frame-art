"""A fake Frame TV on 127.0.0.1 for tests/serve_page.py and the tests: what frameart/tv.py asks of the real one.

Port 8002 (TLS, a self-made certificate; the client doesn't check it) has the art channel and the REST answer
samsungtvws asks for when it connects; port 8001 (plain) has the REST answer the add-on's powered_on() reads. An upload
comes in on a second, plain socket, as the TV does it. Not covered: the remote channel's keys (they're only
recorded), thumbnails, mattes and the TV's own slideshow. Nothing leaves this machine. My Photos lists each upload's
image_date as send_image gave it (what the real TV lists there is to be confirmed on it).

Steps that go wrong (AUG-1775), by name in .fail:
    connect          the art channel takes the connection and says nothing (no ms.channel.connect)
    ready            the art channel says ms.channel.connect, but never ms.channel.ready
    remote_connect   the remote control channel takes the connection and says nothing
    listen           get_artmode_status is answered with an error (samsungtvws asks it when it starts listening)
    list             get_content_list (My Photos) is refused
    upload           send_image is refused: nothing is stored
    upload_answer    the picture is stored, but image_added never comes
    select, delete   select_image, delete_image_list are refused
    set_artmode      set_artmode_status changes nothing
    artmode_unknown  after a set_artmode_status, get_artmode_status is answered without a value
    artmode_silent   after a set_artmode_status, get_artmode_status isn't answered

Odd answers on port 8001 (AUG-1776): .rest_body, bytes, is sent instead of the REST answer (a list: one each time, the
last for the rest), .rest_trickle seconds apart byte by byte when it's set.

Another device on the TV's address (AUG-1779): .device has fields added to the REST answer (wifiMac, modelName: its
id); .redirect, {port: url}, answers GET /api/v2/ on that port with a redirect there; .upload_ip is the address
send_image names for the upload (127.0.0.1 without it). .tokens records the token each websocket came with.

Other clients on the art channel (AUG-1893): as on the real TV, ms.channel.connect lists the clients, the TV's own with
isHost: true, and a d2d_service_message a client emits "to": "broadcast" reaches every other client, with the sender's
id in "from". The art app's own messages come from HOST_ID; .say() sends one of its events to every client.
"""
import asyncio
import json
import logging
import os
import random
import ssl
import subprocess
import tempfile

from aiohttp import WSMsgType, web

log = logging.getLogger(__name__)

TOKEN = "FAKE-TV-TOKEN-0000"
HOST_ID = "f0c67539-9958-44e-94df-9fa44d3d252c"  # the art app's client: the real TV's id has a 3-digit group too


class FakeTV:
    """started with start(); .uploads, .selected, .deleted and .commands record what it got, .connections() says how
    many websockets are open, .power_keys() how many times power was pressed."""

    def __init__(self, art_mode="on", rest_port=8001, ws_port=8002):
        self.art_mode = art_mode
        self.rest_port, self.ws_port = rest_port, ws_port
        self.photos = []  # content_ids, as "MY-C0002"
        self.dates = {}  # content_id -> image_date, for uploads
        self.uploads, self.selected, self.deleted, self.commands = [], [], [], []
        self.current = None
        self._sockets = []
        self._ids = {}  # art channel websocket -> its client id
        self.fail = set()  # see the module's doc
        self._set = False  # a set_artmode_status has come
        self.rest_body, self.rest_trickle = None, 0  # see the module's doc
        self.device, self.redirect, self.upload_ip, self.tokens = {}, {}, None, []  # see the module's doc
        self.motion_timer, self.light_sensor = "60", "off"  # Sleep After and the light sensor, set by the client

    async def start(self, host="127.0.0.1"):
        app = web.Application()
        app.add_routes([web.get("/api/v2/", self._device), web.get("/api/v2/channels/{app}", self._channel)])
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        await web.TCPSite(self._runner, host, self.rest_port).start()
        await web.TCPSite(self._runner, host, self.ws_port, ssl_context=self._tls()).start()
        self._upload_server = await asyncio.start_server(self._receive, host, 0)
        self.upload_port = self._upload_server.sockets[0].getsockname()[1]
        log.info("fake TV: art channel on %s:%d, REST on %d, uploads on %d", host, self.ws_port, self.rest_port,
                 self.upload_port)

    async def stop(self):
        self._upload_server.close()
        for ws in list(self._sockets):
            await ws.close()
        await self._runner.cleanup()

    def connections(self):
        return len(self._sockets)

    def power_keys(self):
        return len([c for c in self.commands if (c.get("params") or {}).get("DataOfCmd") == "KEY_POWER"])

    def _tls(self):
        d = tempfile.mkdtemp(prefix="fake-tv-")
        crt, key = os.path.join(d, "tv.crt"), os.path.join(d, "tv.key")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                        "-nodes", "-subj", "/CN=fake-tv", "-days", "2", "-keyout", key, "-out", crt],
                       check=True, capture_output=True)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(crt, key)
        return ctx

    async def _device(self, request):
        if request.url.port in self.redirect:
            raise web.HTTPFound(self.redirect[request.url.port])
        if self.rest_body is not None and request.url.port == self.rest_port:
            body = self.rest_body
            if isinstance(body, list):
                body = body.pop(0) if len(body) > 1 else body[0]
            if not self.rest_trickle:
                return web.Response(body=body, content_type="application/json")
            r = web.StreamResponse(headers={"Content-Type": "application/json"})
            await r.prepare(request)
            try:
                for i in range(len(body)):
                    await r.write(body[i:i + 1])
                    await asyncio.sleep(self.rest_trickle)
            except ConnectionResetError:  # the client gave up
                pass
            return r
        # a 2022 model: samsungtvws then doesn't open the remote channel to fetch a token
        return web.json_response({"device": dict({"model": "22_FAKE_FRAME", "name": "Fake Frame", "PowerState": "on",
                                                  "FrameTVSupport": "true"}, **self.device)})

    async def _channel(self, request):
        self.tokens.append(request.query.get("token"))
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self._sockets.append(ws)
        art = request.match_info["app"] == "com.samsung.art-app"
        me = "%08x-0000-4000-8000-%012x" % (random.getrandbits(32), random.getrandbits(48))
        if art:
            self._ids[ws] = me
        clients = [{"id": HOST_ID, "isHost": True, "deviceName": "Smart Device", "attributes": {"name": None}}] + [
            {"id": i, "isHost": False, "attributes": {"name": "client"}} for i in self._ids.values()]
        if ("connect" if art else "remote_connect") not in self.fail:
            await ws.send_json({"event": "ms.channel.connect", "data": {"id": me, "token": TOKEN, "clients": clients}})
        if art and not self.fail & {"connect", "ready"}:
            await ws.send_json({"event": "ms.channel.ready"})
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            body = json.loads(msg.data)
            params = body.get("params") or {}
            if art and params.get("event") == "art_app_request":
                await self._art_request(ws, json.loads(params["data"]))
            elif art and params.get("event") == "d2d_service_message" and params.get("to") == "broadcast":
                for other in [o for o in self._ids if o is not ws]:
                    await other.send_json({"event": "d2d_service_message", "data": params.get("data"), "from": me})
            else:
                self.commands.append(body)
                log.info("fake TV: %s got %s", request.match_info["app"], body)
        self._sockets.remove(ws)
        self._ids.pop(ws, None)
        return ws

    async def say(self, event, **data):
        """One of the art app's own events (art_mode_changed...) to every client on the art channel."""
        for ws in list(self._ids):
            await ws.send_json({"event": "d2d_service_message", "data": json.dumps(dict(data, event=event)),
                                "from": HOST_ID})

    async def _art_request(self, ws, req):
        name = req["request"]
        log.info("fake TV: art request %s", {k: v for k, v in req.items() if k not in ("id", "request_id")})
        self.commands.append(req)
        reply = {"request_id": req.get("request_id"), "id": req.get("id"), "event": name}
        refused = {"get_artmode_status": "listen", "send_image": "upload", "select_image": "select",
                   "delete_image_list": "delete", "get_content_list": "list"}.get(name)
        if refused in self.fail:
            reply.update(event="error", error_code="-1", request_data=json.dumps(req))
        elif name == "get_artmode_status" and self._set and "artmode_silent" in self.fail:
            return
        elif name == "get_artmode_status" and self._set and "artmode_unknown" in self.fail:
            reply["event"] = "artmode_status"
        elif name in ("get_artmode_status", "set_artmode_status"):
            if name == "set_artmode_status":
                self._set = True
                if "set_artmode" not in self.fail:
                    self.art_mode = req["value"]
            reply.update(event="artmode_status", value=self.art_mode, status=self.art_mode)
        elif name == "get_content_list":
            reply["content_list"] = json.dumps([dict({"content_id": c, "category_id": req.get("category")},
                                                     **({"image_date": self.dates[c]} if c in self.dates else {}))
                                                for c in self.photos])
        elif name == "send_image":
            self._key = "%08x" % random.getrandbits(32)
            reply.update(event="ready_to_use", conn_info=json.dumps(
                {"ip": self.upload_ip or "127.0.0.1", "port": self.upload_port, "key": self._key, "secured": False}))
            self._waiting, self._date = ws, req.get("image_date")
        elif name == "select_image":
            self.current = req["content_id"]
            self.selected.append({"content_id": self.current, "show": req.get("show")})
            log.info("fake TV: %s %s", "showing" if req.get("show") else "ready for Art Mode:", self.current)
            reply["event"] = "image_selected"
        elif name == "delete_image_list":
            gone = [c["content_id"] for c in req["content_id_list"]]
            self.photos = [c for c in self.photos if c not in gone]
            self.deleted += gone
            log.info("fake TV: deleted %s", gone)
            reply["event"] = "image_deleted"
        elif name == "get_current_artwork":
            reply["content_id"] = self.current
        elif name in ("get_api_version", "api_version"):
            reply["version"] = "4.3.4.0"
        elif name == "get_slideshow_status":
            reply.update(value="off", type="shuffleslideshow", category_id="MY-C0002")
        elif name == "get_artmode_settings":
            reply["data"] = json.dumps([
                {"item": "brightness", "value": "5", "min": "1", "max": "10"},
                {"item": "color_temperature", "value": "0", "min": "-5", "max": "5"},
                {"item": "motion_sensitivity", "value": "2", "min": "1", "max": "3"},
                {"item": "motion_timer", "value": self.motion_timer,
                 "valid_values": json.dumps(["off", "5", "15", "60"])},
                {"item": "brightness_sensor_setting", "value": self.light_sensor}])
        elif name == "set_motion_timer":
            self.motion_timer = req["value"]
        elif name == "set_brightness_sensor_setting":
            self.light_sensor = req["value"]
        elif name == "get_device_info":
            reply.update(model="22_FAKE_FRAME", device_name="Fake Frame")
        await ws.send_json({"event": "d2d_service_message", "data": json.dumps(reply), "from": HOST_ID})

    async def _receive(self, reader, writer):
        """An upload: 4 bytes of header length, the header (JSON), then fileLength bytes."""
        try:
            header = json.loads(await reader.readexactly(int.from_bytes(await reader.readexactly(4), "big")))
            body = await reader.readexactly(int(header["fileLength"]))
        finally:
            writer.close()
        if header.get("secKey") != self._key:
            log.warning("fake TV: an upload with the wrong key")
            return
        content_id = "MY_F%04d" % (len(self.uploads) + 1)
        self.photos.append(content_id)
        self.dates[content_id] = self._date
        self.uploads.append({"content_id": content_id, "bytes": len(body), "file_type": header["fileType"]})
        log.info("fake TV: got a %s upload, %d bytes, as %s", header["fileType"], len(body), content_id)
        if "upload_answer" in self.fail:
            return
        await asyncio.sleep(0.05)  # the client starts waiting for image_added once it has written
        await self._waiting.send_json({"event": "d2d_service_message", "data": json.dumps(
            {"event": "image_added", "content_id": content_id}), "from": HOST_ID})
