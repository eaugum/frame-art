"""python -m frameart [--config options.json] [--data dir] [--once | --preview dir] [--what morning|tonight]

Running, it changes the picture on its own and answers on api_port (8099; 0 = no API), see api.py.

In the Home Assistant add-on, the options are /data/options.json and the state stays in /data.
"""
import argparse
import asyncio
import json
import logging
import os
import signal
import sys
import threading
import time

from . import api, events, i18n, mqtt, threads
from . import tv as tvmod
from .service import Rotation

log = logging.getLogger("frameart")
RESTART_FIRST, RESTART_MAX = 10, 600  # seconds before a job that stopped is started again: doubling, up to the most
STOP_SECONDS = 8  # from SIGTERM to the process gone: within the 10 s the Supervisor (and docker stop) waits, then kills
JOBS_SECONDS = 3  # for the jobs to end once cancelled, when the rotation ended without a signal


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


class Stop:
    """SIGTERM (the Supervisor stopping, restarting or updating the add-on; docker stop) and SIGINT end run() as a
    real cancellation (AUG-1783): keep() starts nothing again, and run()'s clean-up runs. Python is the container's
    PID 1 (init: false), which gets no SIGTERM at all without a handler, so every stop used to end in SIGKILL."""

    def __init__(self):
        self.at = None  # when the first signal came (time.monotonic())
        task, loop = asyncio.current_task(), asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, self.asked, sig, task)

    def asked(self, sig, task):
        if self.at is not None:
            log.info("%s: already stopping", sig.name)
            return
        self.at = time.monotonic()
        log.info("%s: stopping", sig.name)
        task.cancel()
        # a clean-up that hangs, or an event loop that's blocked, doesn't keep the add-on from stopping
        timer = threading.Timer(STOP_SECONDS, self.deadline)
        timer.daemon = True
        timer.start()

    def left(self):
        """Seconds the clean-up may still wait for something, keeping one for the end."""
        return max(0.0, STOP_SECONDS - 1 - (time.monotonic() - self.at)) if self.at is not None else JOBS_SECONDS

    @staticmethod
    def deadline():
        log.warning("not stopped within %d s; stopping anyway", STOP_SECONDS)
        sys.stderr.flush()
        os._exit(1)


async def _cancel(tasks, seconds):
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.wait(tasks, timeout=seconds)


async def run(rot, cfg, port):
    stop = Stop()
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
    except asyncio.CancelledError:
        if stop.at is None:
            raise
    finally:
        # first the jobs and any change talking to the TV (asked for through the API or MQTT): MQTT says offline, an
        # upload that was cut short is looked for in My Photos, the TV's channels close. samsungtvws' reader has to go
        # on for that, so whatever is left (it, requests waiting) is cancelled only after
        loop, me = asyncio.get_running_loop(), asyncio.current_task()
        talking = {t for t in tvmod.TALKING if t.get_loop() is loop and not t.done()} - {me}
        await _cancel(set(jobs) | talking, stop.left())
        if stop.at is not None:
            await _cancel(asyncio.all_tasks() - {me}, stop.left())
        for pool in (threads.FETCHERS, threads.SCHEDULE):
            pool.shutdown(wait=False, cancel_futures=True)
    if stop.at is not None:
        # not waiting for the threads: one still busy with a source or the network has nothing that must be kept, and
        # what they write goes through a temporary file, so it's the old file or the new one
        log.info("stopped")
        sys.stderr.flush()
        os._exit(0)


if __name__ == "__main__":
    main()
