"""Connects to the remote control channel (gives the permission prompt and a token). Sends no keys."""
import asyncio, os, sys
from samsungtvws.async_remote import SamsungTVWSAsyncRemote

async def main(ip):
    tv = SamsungTVWSAsyncRemote(host=ip, port=8002, token_file="token.txt", name="FrameArt", timeout=60)
    old, got = os.path.exists("token.txt"), []
    save = tv._set_token  # samsungtvws leaves tv.token empty; this says whether the TV gave one in this run
    tv._set_token = lambda token: (got.append(token), save(token))
    await tv.start_listening()
    print("remote OK, token:", "saved" if got else "none" + (" (an older token.txt was already there)" if old else ""))
    await tv.close()
asyncio.run(main(sys.argv[1]))
