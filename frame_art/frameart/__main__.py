"""python -m frameart [--config options.json] [--data dir] [--once | --preview dir] [--what morning|tonight]

Running, it changes the picture on its own and answers on api_port (8099; 0 = no API), see api.py.

In the Home Assistant add-on, the options are /data/options.json and the state stays in /data.
"""
import argparse
import asyncio
import json
import logging
import os
import time

from . import api, events, i18n, mqtt, threads
from .service import Rotation

log = logging.getLogger("frameart")
RESTART_FIRST, RESTART_MAX = 10, 600  # seconds before a job that stopped is started again: doubling, up to the most


def main():
    p = argparse.ArgumentParser(prog="frameart")
    p.add_argument("--config", default="/data/options.json")
    p.add_argument("--data", help="token, state and the next picture (default: the config's folder)")
    p.add_argument("--once", action="store_true", help="change the picture once and stop")
    p.add_argument("--preview", metavar="DIR", help="save a few pictures here instead of sending them to the TV")
    p.add_argument("-n", type=int, default=5, help="how many pictures --preview makes")
    p.add_argument("--what", choices=("morning", "tonight"), help="The morning picture or tonight's poster, not the rotation")
    a = p.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    logging.getLogger("samsungtvws").setLevel(logging.WARNING)  # it logs the TV's token at INFO
    with open(a.config) as f:
        cfg = json.load(f)
    data = a.data or os.path.dirname(os.path.abspath(a.config))
    os.makedirs(data, exist_ok=True)
    events.setup(data)
    rot = Rotation(cfg, data)
    if a.preview or a.once:
        try:
            i18n.ask(rot.ha)  # Home Assistant's language, once
        except Exception:
            pass  # English

    if a.preview:
        os.makedirs(a.preview, exist_ok=True)
        for i in range(1 if a.what else a.n):
            got = rot.make(a.what) if a.what else rot.pick()
            if not got:
                break
            path = os.path.join(a.preview, "%d-%s.jpg" % (i + 1, got[2].split(":")[0]))
            with open(path, "wb") as f:
                f.write(got[0])
            logging.info("%s -> %s", got[1], path)
        rot.state.save()
    elif a.once:
        asyncio.run(rot.change(what=a.what))
    else:
        asyncio.run(run(rot, cfg, int(cfg.get("api_port", 8099))))


async def keep(name, source, job):
    """job() for as long as the add-on runs (AUG-1776): when it raises, a log line and an event, and it's started
    again after RESTART_FIRST seconds, twice as long each time it stops again soon, up to RESTART_MAX. A job that
    returns has nothing to do (no broker, no tv_host) and stays ended; the add-on stopping (cancelled) ends it too."""
    pause = RESTART_FIRST
    while True:
        started = time.monotonic()
        try:
            return await job()
        except (Exception, asyncio.CancelledError) as e:
            if threads.stopping(e):
                raise
            if time.monotonic() - started > RESTART_MAX:
                pause = RESTART_FIRST  # it ran well for a while
            try:
                what = "%s: %s" % (type(e).__name__, e)
            except Exception:  # an exception that can't say what it is still gets the job started again
                what = type(e).__name__
            log.error("%s stopped (%s); starting it again in %g s", name, what, pause, exc_info=True)
            events.add(source, "restarted", "%s stopped (%s); starting it again in %g s" % (name, what, pause), why="")
        await asyncio.sleep(pause)
        pause = min(pause * 2, RESTART_MAX)


async def run(rot, cfg, port):
    if port:
        await api.serve(rot, port)
    jobs = [asyncio.create_task(keep(*job)) for job in (
        ("MQTT", "mqtt", lambda: mqtt.serve(rot, cfg)),  # Home Assistant, when there's a broker
        ("Watching Art Mode", "tv", rot.watch),  # back to Frame TV when Art Mode goes off
        ("Watching the TV's power", "tv", rot.watch_power),  # the TV on or off, for the event log
        ("Follow the music", "music", rot.follow),  # from Home Assistant
        ("The schedule", "tv", rot.guard),  # the TV on and off by the week's windows
        ("Home Assistant's language", "rotation", lambda: i18n.keep(rot.ha)),  # with auto
    )]
    try:
        await keep("The rotation", "rotation", rot.run)
    finally:
        for job in jobs:
            job.cancel()
        for pool in (threads.FETCHERS, threads.SCHEDULE):
            pool.shutdown(wait=False, cancel_futures=True)


if __name__ == "__main__":
    main()
