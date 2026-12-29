import asyncio, json, os, secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import quote
import asyncpg
import pytest
from desk.config import Config, Runtime
from desk.main import build, parse_time
from desk.store import Store
from aiogram import Bot
from aiogram.types import Update

ROOT=Path(__file__).resolve().parents[1]
ENV={"BOT_TOKEN":"424242:"+("X"*35),"OWNER_ID":"52","CHAT_IDS":"-100001,-100002","DATABASE_URL":"postgresql://dummy/local"}
def cfg():return Config.load(ROOT/"configs/neutral.json")
@pytest.mark.parametrize("filename",["neutral","trading-academy"])
def test_examples(filename):
    c=Config.load(ROOT/f"configs/{filename}.json")
    assert c.brand and len(c.starter_posts)==10 and not c.support
@pytest.mark.parametrize("key,value",[("accent","blurple"),("sponsored_ads",1),("brand",""),("unknown",False),("support",["http://example.org"]),("rules","no"),("starter_posts",["x"*901])])
def test_config_rejects(tmp_path,key,value):
    data=json.loads((ROOT/"configs/neutral.json").read_text());data[key]=value
    p=tmp_path/"bad.json";p.write_text(json.dumps(data))
    with pytest.raises(ValueError): Config.load(p)
@pytest.mark.parametrize("key,value",[("BOT_TOKEN","bad"),("OWNER_ID","0"),("CHAT_IDS","-1,-1"),("CHAT_IDS","2"),("DATABASE_URL","sqlite:///foo")])
def test_runtime_rejects(key,value):
    with pytest.raises(ValueError):Runtime.load(ENV|{key:value})
def test_secrets_not_in_repr():
    r=Runtime.load(ENV);assert r.token not in repr(r) and r.dsn not in repr(r)
@pytest.mark.parametrize("day,tm",[("2025-11-02","01:30"),("2025-03-09","02:30")])
def test_dst_ambiguity(day,tm):
    with pytest.raises(ValueError):parse_time(day,tm,"America/New_York")
def test_known_local_time():
    assert parse_time("2027-01-06","10:00","Africa/Lagos").hour==10

# All integration tests create one unique schema, never truncate/rebind a shared DB.
def pgcase(func):
    def run():
        async def inner():
            url=os.environ.get("TEST_DATABASE_URL")
            if not url:pytest.skip("Set TEST_DATABASE_URL to a disposable PostgreSQL instance")
            schema="fdk_"+secrets.token_hex(9);c=await asyncpg.connect(url)
            await c.execute("CREATE SCHEMA "+schema)
            rt=Runtime.load(ENV|{"DATABASE_URL":url+("&" if "?" in url else "?")+"search_path="+schema})
            s=None
            try:
                from dataclasses import replace
                s=await Store.open(replace(cfg(),sponsored_ads=True,support=("https://t.me/example_one","https://t.me/example_two")),rt)
                await func(s)
            finally:
                if s and not s.pool._closed:await s.close()
                await c.execute("DROP SCHEMA "+schema+" CASCADE");await c.close()
        asyncio.run(inner())
    run.__name__=func.__name__;return run

@pgcase
async def test_admit_duplicate_only_once(s):
    j=await s.join(-100001,91,600);api=AsyncMock()
    assert j and not await s.join(-100001,91,600)
    assert await s.decide_join(52,j,True,api)=="approved"
    assert await s.decide_join(52,j,True,api)=="No pending request"
    api.approve_chat_join_request.assert_awaited_once_with(chat_id=-100001,user_id=91)
@pgcase
async def test_decline_and_role_checks(s):
    j=await s.join(-100001,91,600);api=AsyncMock()
    with pytest.raises(PermissionError):await s.decide_join(68,j,False,api)
    assert await s.team_request(68) and not await s.team_request(68)
    assert await s.team_decide(52,68,True) and not await s.team_decide(52,68,True)
    with pytest.raises(PermissionError):await s.team_decide(68,88,True)
    assert await s.decide_join(68,j,False,api)=="declined"
    api.decline_chat_join_request.assert_awaited_once_with(chat_id=-100001,user_id=91)
@pgcase
async def test_recurring_flow_and_idempotency(s):
    p=await s.create_post(52,"New notice");now=datetime.now(timezone.utc)+timedelta(hours=1)
    j=await s.schedule(52,p,-100001,now,"daily")
    assert j and not await s.schedule(52,p,-100001,now,"daily")
    await s.pool.execute("UPDATE jobs SET due=now()-interval '8 days' WHERE id=$1",j)
    api=AsyncMock()
    assert await s.send_due(api) and not await s.send_due(api)
    assert await s.pool.fetchval("SELECT count(*) FROM jobs WHERE state='scheduled' AND due>now()")==1
    api.send_message.assert_awaited_once_with(chat_id=-100001,text="New notice")
@pgcase
async def test_replay_stale_and_out_of_scope(s):
    api=AsyncMock();assert not await s.join(-2345,91,600)
    j=await s.join(-100001,91,600);j2=await s.join(-100001,91,602)
    assert j2 and not await s.join(-100001,91,601)
    assert await s.decide_join(52,j,True,api)=="No pending request"
    api.approve_chat_join_request.assert_not_awaited()
@pgcase
async def test_uncertain_join(s):
    api=AsyncMock();api.approve_chat_join_request.side_effect=TimeoutError
    j=await s.join(-100001,91,600);assert await s.decide_join(52,j,True,api)=="uncertain"
    assert await s.decide_join(52,j,True,api)=="No pending request"
@pgcase
async def test_no_duplicate_after_uncertain_send(s):
    pid=await s.create_post(52,"Hello")
    with pytest.raises(ValueError): await s.schedule(52,pid,-777,datetime.now(timezone.utc),"once")
    jid=await s.schedule(52,pid,-100001,datetime.now(timezone.utc)+timedelta(minutes=10),"once")
    await s.pool.execute("UPDATE jobs SET due=now()-interval '1 second' WHERE id=$1",jid)
    api=AsyncMock();api.send_message.side_effect=TimeoutError
    assert await s.send_due(api) and not await s.send_due(api)
    assert await s.pool.fetchval("SELECT state FROM jobs WHERE id=$1",jid)=="uncertain"
@pgcase
async def test_manual_ad_no_fulfilment_or_public_receipt(s):
    aid=await s.submit_ad(92,"A workshop")
    with pytest.raises(ValueError):await s.review_ad(52,aid,True)
    assert not await s.add_evidence(99,aid,"private-photo")
    assert await s.add_evidence(92,aid,"private-photo")
    with pytest.raises(PermissionError):await s.review_ad(91,aid,True)
    p=await s.review_ad(52,aid,True)
    assert p and not await s.review_ad(52,aid,True)
    assert await s.pool.fetchval("SELECT body FROM posts WHERE id=$1",p)=="Sponsored\nA workshop"
    assert await s.pool.fetchval("SELECT count(*) FROM jobs")==0
@pgcase
async def test_invite_expiry_and_reuse(s):
    code=await s.invite(52);assert await s.redeem(910,code) and not await s.redeem(911,code)
    code=await s.invite(52);await s.pool.execute("UPDATE invites SET expires=now()-interval '1 minute'")
    assert not await s.redeem(912,code)
@pgcase
async def test_support_rotation(s):
    assert (await s.support(),await s.support(),await s.support())==(*s.cfg.support,s.cfg.support[0])
@pgcase
async def test_requires_own_database_and_worker(s):
    from dataclasses import replace
    with pytest.raises(RuntimeError,match="active bot"):await Store.open(s.cfg,s.rt)
    await s.close()
    with pytest.raises(RuntimeError,match="different bot"):await Store.open(s.cfg,replace(s.rt,owner=888))
    restarted=await Store.open(s.cfg,s.rt)
    assert await restarted.pool.fetchval("SELECT count(*) FROM posts")==10
    await restarted.close()
@pgcase
async def test_actual_dispatcher_handles_native_join_event(s):
    async with Bot(s.rt.token) as bot:
        dp=build(bot,s)
        assert "chat_join_request" in dp.resolve_used_update_types()
        await dp.feed_update(bot,Update.model_validate({"update_id":1,"chat_join_request":{"chat":{"id":-100001,"type":"supergroup"},"from":{"id":992,"is_bot":False,"first_name":"Fixture"},"user_chat_id":992,"date":1780000000}}))
        assert await s.pool.fetchval("SELECT count(*) FROM joins WHERE person=992")==1

@pgcase
async def test_native_update_admin_panel_emits_one_approved_call(s):
    from aiogram.client.session.base import BaseSession
    from aiogram.methods import SendMessage
    from aiogram.types import Message
    class Recorder(BaseSession):
        def __init__(self):super().__init__();self.calls=[]
        async def close(self):pass
        async def stream_content(self,*args,**kw):
            if False:yield b""
        async def make_request(self,bot,method,timeout=None):
            self.calls.append(method.__api_method__)
            if isinstance(method,SendMessage):
                return Message.model_validate({"message_id":31,"date":1780000001,"chat":{"id":int(method.chat_id),"type":"private"},"text":method.text})
            return True
    rec=Recorder()
    async with Bot(s.rt.token,session=rec) as bot:
        dp=build(bot,s);j=await s.join(-100001,99,1780000000)
        async def feed(actor,cb,count):
            u={"id":actor,"is_bot":False,"first_name":"Test operator"}
            obj={"update_id":count,"callback_query":{"id":str(count),"from":u,"chat_instance":"local","data":cb,
                "message":{"message_id":7,"date":1780000000,"chat":{"id":actor,"type":"private"},"text":"Operator menu"}}}
            await dp.feed_update(bot,Update.model_validate(obj))
        await feed(61,f"j:y:{j}",11)
        assert "approveChatJoinRequest" not in rec.calls
        await feed(52,"p:joins",12)
        await feed(52,f"j:y:{j}",13);await feed(52,f"j:y:{j}",14)
        assert rec.calls.count("approveChatJoinRequest")==1
        assert "sendMessage" in rec.calls

