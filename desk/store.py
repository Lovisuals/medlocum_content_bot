"""Durable state for exactly one installation; no live provider calls here."""
import contextlib
import hashlib
import secrets
from datetime import datetime, timezone
import asyncpg

SCHEMA = """
CREATE TABLE IF NOT EXISTS instance (singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton), bot_id bigint NOT NULL, owner_id bigint NOT NULL, rotation bigint NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS admins (person bigint PRIMARY KEY);
CREATE TABLE IF NOT EXISTS team_requests (person bigint PRIMARY KEY, state text NOT NULL DEFAULT 'pending');
CREATE TABLE IF NOT EXISTS invites (digest text PRIMARY KEY, expires timestamptz NOT NULL);
CREATE TABLE IF NOT EXISTS joins (id bigserial PRIMARY KEY, chat bigint NOT NULL, person bigint NOT NULL, event bigint NOT NULL, state text NOT NULL DEFAULT 'pending', UNIQUE(chat,person,event));
CREATE INDEX IF NOT EXISTS joins_pending ON joins (state,id DESC);
CREATE TABLE IF NOT EXISTS posts (id bigserial PRIMARY KEY, body text NOT NULL, created timestamptz NOT NULL DEFAULT now(), archived boolean NOT NULL DEFAULT false);
CREATE TABLE IF NOT EXISTS jobs (id bigserial PRIMARY KEY, post bigint NOT NULL REFERENCES posts, dest bigint NOT NULL, due timestamptz NOT NULL, freq text NOT NULL CHECK(freq IN ('once','daily','weekly')), state text NOT NULL DEFAULT 'scheduled', error text, UNIQUE(post,dest,due));
CREATE INDEX IF NOT EXISTS jobs_due ON jobs(state,due);
CREATE TABLE IF NOT EXISTS ads (id bigserial PRIMARY KEY, person bigint NOT NULL, body text NOT NULL, evidence text, state text NOT NULL DEFAULT 'submitted', post bigint REFERENCES posts);
CREATE TABLE IF NOT EXISTS audit (id bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(), actor bigint, action text NOT NULL, item bigint);
"""

class Store:
    def __init__(self, pool, lease, config, runtime):
        self.pool,self.lease,self.cfg,self.rt=pool,lease,config,runtime

    @classmethod
    async def open(cls,cfg,rt):
        p=await asyncpg.create_pool(rt.dsn,min_size=1,max_size=6,command_timeout=15)
        c=await p.acquire()
        try:
            # One running worker per database, independent of tenant identity.
            if not await c.fetchval("SELECT pg_try_advisory_lock(2084108317)"):
                raise RuntimeError("Database already has an active bot")
            async with c.transaction():
                await c.execute(SCHEMA)
                values=await c.fetchrow("SELECT bot_id,owner_id FROM instance")
                if values and tuple(values)!=(rt.bot_id,rt.owner):
                    raise RuntimeError("Database is enrolled to a different bot or owner")
                if not values:
                    await c.execute("INSERT INTO instance(bot_id,owner_id) VALUES($1,$2)",rt.bot_id,rt.owner)
                    await c.executemany("INSERT INTO posts(body) VALUES($1)",[(s,) for s in cfg.starter_posts])
                # A killed worker may already have delivered. Never retry a blind send.
                await c.execute("UPDATE jobs SET state='uncertain',error='process interrupted' WHERE state='sending'")
                await c.execute("UPDATE joins SET state='uncertain' WHERE state='processing'")
            return cls(p,c,cfg,rt)
        except BaseException:
            await p.release(c); await p.close(); raise
    async def close(self):
        await self.pool.release(self.lease); await self.pool.close()
    async def admin(self,person):
        return person==self.rt.owner or bool(await self.pool.fetchval("SELECT true FROM admins WHERE person=$1",person))
    async def require(self,person,owner=False):
        if not (person==self.rt.owner if owner else await self.admin(person)):
            raise PermissionError
    async def audit(self,c,actor,action,item=None):
        await c.execute("INSERT INTO audit(actor,action,item) VALUES($1,$2,$3)",actor,action,item)
    async def team_request(self,person):
        if await self.admin(person): return False
        rec=await self.pool.fetchval("INSERT INTO team_requests(person) VALUES($1) ON CONFLICT DO NOTHING RETURNING person",person)
        return rec is not None
    async def team_decide(self,actor,person,approve):
        await self.require(actor,owner=True)
        async with self.pool.acquire() as c,c.transaction():
            changed=await c.fetchval("UPDATE team_requests SET state=$1 WHERE person=$2 AND state='pending' RETURNING person","approved" if approve else "declined",person)
            if changed and approve: await c.execute("INSERT INTO admins VALUES($1) ON CONFLICT DO NOTHING",person)
            if changed: await self.audit(c,actor,"team.approve" if approve else "team.decline",person)
            return bool(changed)
    async def invite(self,actor):
        await self.require(actor,owner=True)
        s=secrets.token_urlsafe(20)
        await self.pool.execute("INSERT INTO invites VALUES($1,now()+interval '10 minutes')",hashlib.sha256(s.encode()).hexdigest())
        return s
    async def redeem(self,person,code):
        async with self.pool.acquire() as c,c.transaction():
            erased=await c.fetchval("DELETE FROM invites WHERE digest=$1 AND expires>now() RETURNING true",hashlib.sha256(code.encode()).hexdigest())
            if erased:
                await c.execute("INSERT INTO admins VALUES($1) ON CONFLICT DO NOTHING",person)
                await self.audit(c,person,"team.redeem")
            return bool(erased)
    async def join(self,chat,person,event):
        if chat not in self.rt.chats: return
        async with self.pool.acquire() as c,c.transaction():
            if await c.fetchval("SELECT true FROM joins WHERE chat=$1 AND person=$2 AND event >= $3",chat,person,event): return
            await c.execute("UPDATE joins SET state='superseded' WHERE chat=$1 AND person=$2 AND state='pending'",chat,person)
            return await c.fetchval("INSERT INTO joins(chat,person,event) VALUES($1,$2,$3) ON CONFLICT DO NOTHING RETURNING id",chat,person,event)
    async def decide_join(self,actor,jid,approve,api):
        await self.require(actor)
        row=await self.pool.fetchrow("UPDATE joins SET state='processing' WHERE id=$1 AND state='pending' AND chat=ANY($2::bigint[]) RETURNING chat,person",jid,list(self.rt.chats))
        if not row: return "No pending request"
        try:
            if approve: await api.approve_chat_join_request(chat_id=row["chat"],user_id=row["person"])
            else: await api.decline_chat_join_request(chat_id=row["chat"],user_id=row["person"])
        except Exception:
            # Includes revoked invite rights, already handled requests and timeouts.
            # No optimistic success and no automatic replay of an uncertain effect.
            state="uncertain"
        else: state="approved" if approve else "declined"
        async with self.pool.acquire() as c,c.transaction():
            await c.execute("UPDATE joins SET state=$1 WHERE id=$2",state,jid)
            await self.audit(c,actor,"join."+state,jid)
        return state
    async def create_post(self,actor,text):
        await self.require(actor)
        if not 1<=len(text.strip())<=3500: raise ValueError("Post must be 1–3500 characters")
        return await self.pool.fetchval("INSERT INTO posts(body) VALUES($1) RETURNING id",text.strip())
    async def schedule(self,actor,pid,chat,when,freq):
        await self.require(actor)
        if chat not in self.rt.chats or freq not in {"once","daily","weekly"} or when.tzinfo is None or when<=datetime.now(timezone.utc):
            raise ValueError("Use an allowed destination and a future time")
        async with self.pool.acquire() as c,c.transaction():
            if not await c.fetchval("SELECT true FROM posts WHERE id=$1 AND NOT archived",pid):
                raise ValueError("Draft not found")
            jid=await c.fetchval("INSERT INTO jobs(post,dest,due,freq) VALUES($1,$2,$3,$4) ON CONFLICT DO NOTHING RETURNING id",pid,chat,when,freq)
            if jid: await self.audit(c,actor,"schedule",jid)
            return jid
    async def send_due(self,api):
        # Atomic claim: even overlapping workers cannot both issue the same occurrence.
        row=await self.pool.fetchrow("""UPDATE jobs SET state='sending' WHERE id=(
            SELECT id FROM jobs WHERE state='scheduled' AND due<=now() ORDER BY due,id LIMIT 1 FOR UPDATE SKIP LOCKED)
            RETURNING id,post,dest,due,freq""")
        if not row: return False
        jid,pid,chat,when,freq=row.values()
        text=await self.pool.fetchval("SELECT body FROM posts WHERE id=$1 AND NOT archived",pid)
        state="cancelled"
        if text and chat in self.rt.chats:
            try: await api.send_message(chat_id=chat,text=text)
            except Exception: state="uncertain"
            else: state="delivered"
        async with self.pool.acquire() as c,c.transaction():
            await c.execute("UPDATE jobs SET state=$1 WHERE id=$2",state,jid)
            await self.audit(c,None,"delivery."+state,jid)
            if state=="delivered" and freq!="once":
                days=1 if freq=="daily" else 7
                # Local clock arithmetic (DST safe); skip missed intervals after downtime.
                await c.execute("""INSERT INTO jobs(post,dest,due,freq)
                    SELECT $1,$2,((($3::timestamptz AT TIME ZONE $4)::timestamp + interval '1 day' * ($5::int * n)) AT TIME ZONE $4),$6
                    FROM generate_series(GREATEST(1,((now() AT TIME ZONE $4)::date-($3::timestamptz AT TIME ZONE $4)::date)/$5::int),GREATEST(2,((now() AT TIME ZONE $4)::date-($3::timestamptz AT TIME ZONE $4)::date)/$5::int+2)) n
                    WHERE ((($3::timestamptz AT TIME ZONE $4)::timestamp + interval '1 day'*($5::int*n)) AT TIME ZONE $4)>now()
                    ORDER BY n LIMIT 1 ON CONFLICT DO NOTHING""",pid,chat,when,self.cfg.timezone,days,freq)
        return True
    async def submit_ad(self,person,body):
        if not self.cfg.sponsored_ads: raise ValueError("The ad desk is not enabled")
        if not 1<=len(body.strip())<=3000: raise ValueError("Supply up to 3000 characters of sponsor copy")
        return await self.pool.fetchval("INSERT INTO ads(person,body) VALUES($1,$2) RETURNING id",person,body.strip())
    async def add_evidence(self,person,aid,fid):
        if not self.cfg.sponsored_ads: raise ValueError("Ad desk disabled")
        return bool(await self.pool.fetchval("UPDATE ads SET evidence=$1 WHERE id=$2 AND person=$3 AND state='submitted' RETURNING true",fid,aid,person))
    async def review_ad(self,actor,aid,approve):
        await self.require(actor)
        if not self.cfg.sponsored_ads: raise ValueError("Ad desk disabled")
        async with self.pool.acquire() as c,c.transaction():
            row=await c.fetchrow("SELECT * FROM ads WHERE id=$1 AND state='submitted' FOR UPDATE",aid)
            if not row: return False
            if approve and not row["evidence"]: raise ValueError("No receipt was attached")
            pid=await c.fetchval("INSERT INTO posts(body) VALUES($1) RETURNING id","Sponsored\n"+row["body"]) if approve else None
            await c.execute("UPDATE ads SET state=$1,post=$2 WHERE id=$3","approved" if approve else "declined",pid,aid)
            await self.audit(c,actor,"ad.manual-approval" if approve else "ad.decline",aid)
            return pid if approve else True
    async def support(self):
        if not self.cfg.support: return "Please contact your community administrator."
        k=await self.pool.fetchval("UPDATE instance SET rotation=rotation+1 RETURNING rotation-1")
        return self.cfg.support[k%len(self.cfg.support)]

