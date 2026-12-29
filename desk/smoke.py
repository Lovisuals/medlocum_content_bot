"""Offline startup gate: no Bot instance, no Telegram network calls."""
import asyncio
import os
from .config import Config,Runtime
from .store import Store

async def run():
    cfg=Config.load(os.environ["CLIENT_CONFIG"]);rt=Runtime.load()
    s=await Store.open(cfg,rt)
    try:
        assert await s.pool.fetchval("SELECT count(*) FROM instance")==1
        assert await s.admin(rt.owner)
        print("Configuration, database schema, instance identity and owner ACL verified. No Telegram contact.")
    finally: await s.close()
if __name__=="__main__": asyncio.run(run())
