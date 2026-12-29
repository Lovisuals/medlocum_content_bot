"""Private operator menu and native Telegram admission events."""
import asyncio
import logging
import os
import re
from contextlib import suppress
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from aiogram import Bot, Dispatcher, F
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from .config import Config, Runtime
from .store import Store

def kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=name,callback_data=key) for name,key in row] for row in rows])
def parse_time(day,clock,zone):
    naive=datetime.fromisoformat(day+"T"+clock)
    if naive.tzinfo is not None: raise ValueError("Enter a local date and time")
    tz=ZoneInfo(zone); local=naive.replace(tzinfo=tz)
    if (local.astimezone(timezone.utc).astimezone(tz).replace(tzinfo=None)!=naive or
            local.utcoffset()!=naive.replace(tzinfo=tz,fold=1).utcoffset()):
        raise ValueError("Ambiguous or nonexistent local time; choose another time")
    return local
def build(bot,s):
    dp=Dispatcher(); cfg=s.cfg; rt=s.rt
    def home():
        return kb([[("Content library","p:library"),("Schedule","p:queue")],[("Join requests","p:joins"),("Team access","p:team")],
                   *([[("Sponsored ads","p:ads")]] if cfg.sponsored_ads else []),[("Status & audit","p:health"),("Help","p:help")]])
    async def panel(actor,name,offset=0):
        await s.require(actor)
        if name=="home": return cfg.icon+" "+cfg.brand+" | "+cfg.bot_name,home()
        rows=[]; lines=[]; offset=max(0,offset); more=False
        if name=="joins":
            items=await s.pool.fetch("SELECT id,person,chat FROM joins WHERE state='pending' AND chat=ANY($1::bigint[]) ORDER BY id LIMIT 9 OFFSET $2",list(rt.chats),offset); more=len(items)>8
            for i in items[:8]:
                k=i["id"]; lines.append(f"Request {k}: {i['person']} → {i['chat']}")
                rows.append([(f"Approve {k}",f"j:y:{k}"),(f"Decline {k}",f"j:n:{k}")])
        elif name=="team":
            await s.require(actor,owner=True)
            items=await s.pool.fetch("SELECT person FROM team_requests WHERE state='pending' ORDER BY person LIMIT 9 OFFSET $1",offset); more=len(items)>8
            for i in items[:8]:
                n=i["person"]; lines.append(f"Account {n} requests team access.")
                rows.append([("Grant admin",f"t:y:{n}"),("Decline",f"t:n:{n}")])
            lines.append("Grant only to people you know. /invite for a single-use admin code; /revoke ID removes delegated access.")
        elif name=="library":
            items=await s.pool.fetch("SELECT id,body FROM posts WHERE NOT archived ORDER BY id DESC LIMIT 9 OFFSET $1",offset);more=len(items)>8
            for i in items[:8]:
                lines.append(f"#{i['id']}  {i['body'][:70]}")
                rows.append([(f"Preview #{i['id']}",f"v:{i['id']}")])
            lines.append("Create with /new Your post text")
        elif name=="queue":
            items=await s.pool.fetch("SELECT id,post,dest,due,freq,state FROM jobs ORDER BY id DESC LIMIT 9 OFFSET $1",offset);more=len(items)>8
            for i in items[:8]:lines.append(f"#{i['id']} post {i['post']} → {i['dest']} | {i['due'].astimezone(ZoneInfo(cfg.timezone)):%d %b %H:%M} | {i['freq']} | {i['state']}")
            lines+=["Timezone: "+cfg.timezone,"/schedule POST_ID GROUP_ID YYYY-MM-DD HH:MM once|daily|weekly","/cancel JOB_ID stops a scheduled occurrence."]
        elif name=="ads" and cfg.sponsored_ads:
            items=await s.pool.fetch("SELECT id,body,evidence IS NOT NULL AS ready FROM ads WHERE state='submitted' ORDER BY id LIMIT 9 OFFSET $1",offset);more=len(items)>8
            for i in items[:8]:
                k=i["id"];lines.append(f"Ad {k}: {i['body'][:65]} ({'receipt attached' if i['ready'] else 'awaiting evidence'})")
                rows.append([(f"Review {k}",f"a:preview:{k}")])
        elif name=="health":
            lines=["Database connected. Last 8 audit entries:"]
            for r in await s.pool.fetch("SELECT at,action FROM audit ORDER BY id DESC LIMIT 8"):
                lines.append(f"{r['at']:%Y-%m-%d %H:%M} UTC  {r['action']}")
            lines.append("Ambiguous deliveries stay uncertain; reconcile against the destination, never automatically retry.")
        elif name=="help":
            lines=["/new TEXT · /content · /users · /settings · /schedule · /backup","Native group admission and staff access are separate.","Editing brand rules, support contacts and FAQ is a host configuration change."]
        else: raise ValueError("Unknown menu")
        if offset or more:
            rows.append(([("Previous",f"p:{name}:{max(0,offset-8)}")] if offset else [])+([("More",f"p:{name}:{offset+8}")] if more else []))
        rows.append([("Menu","p:home")])
        return name.title()+"\n\n"+("\n".join(lines) if lines else "Nothing waiting."),kb(rows)

    @dp.chat_join_request()
    async def record(req):
        # No unsolicited direct message to applicants. Admin queue is read on demand.
        await s.join(req.chat.id,req.from_user.id,int(req.date.timestamp()))

    @dp.callback_query(F.data)
    async def callback(q):
        if not q.message or q.message.chat.type!="private": return await q.answer("Open your private desk.")
        actor=q.from_user.id; d=q.data.split(":")
        try:
            await s.require(actor)
            if d[0]=="p": text,keys=await panel(actor,d[1],int(d[2]) if len(d)==3 else 0)
            elif d[0]=="v":
                row=await s.pool.fetchrow("SELECT body FROM posts WHERE id=$1 AND NOT archived",int(d[1]))
                if not row:raise ValueError("Post unavailable")
                text=f"Draft #{d[1]}\n\n"+row["body"]+"\n\nUse /schedule to select a destination and local time."
                keys=kb([[("Library","p:library")]])
            elif len(d)==3 and d[0]=="j" and d[1] in {"y","n"}:
                text="Join decision: "+await s.decide_join(actor,int(d[2]),d[1]=="y",bot);keys=kb([[("Requests","p:joins")]])
            elif len(d)==3 and d[0]=="t" and d[1] in {"y","n"}:
                text="Team request updated." if await s.team_decide(actor,int(d[2]),d[1]=="y") else "Already handled."
                keys=kb([[("Team","p:team")]])
            elif d[0]=="a" and len(d)==3 and cfg.sponsored_ads:
                aid=int(d[2])
                if d[1]=="preview":
                    ad=await s.pool.fetchrow("SELECT body,evidence FROM ads WHERE id=$1 AND state='submitted'",aid)
                    if not ad:raise ValueError("Request already handled")
                    if ad['evidence']: await bot.send_photo(actor,ad['evidence'],caption="Private evidence only. Verify independently against the payment record.")
                    text=f"Review ad #{aid}\n\n"+ad["body"]+"\n\nConfirm only after checking actual funds. Approval creates a draft, not a scheduled post."
                    keys=kb([[("Payment checked",f"a:approve:{aid}"),("Reject",f"a:decline:{aid}")],[("Back","p:ads")]])
                elif d[1] in {"approve","decline"}:
                    pid=await s.review_ad(actor,aid,d[1]=="approve")
                    text=(f"Approved. Use /schedule for draft #{pid}." if d[1]=="approve" else "Declined.") if pid else "Already handled."
                    keys=kb([[("Ad desk","p:ads")]])
                else: raise ValueError("Unknown action")
            else: raise ValueError("Unknown action")
        except PermissionError: return await q.answer("Not authorised.",show_alert=True)
        except (ValueError,IndexError): return await q.answer("Action unavailable. Reopen the menu.",show_alert=True)
        await q.answer()
        await q.message.answer(text,reply_markup=keys)

    @dp.message(F.chat.type=="private")
    async def private(m):
        if not m.from_user:return
        uid=m.from_user.id; raw=m.text or m.caption or ""; cmd,_,arg=raw.partition(" ");cmd=cmd.lower();arg=arg.strip()
        try:
            if cmd in ("/admin","/menu","/start"):
                if await s.admin(uid):
                    t,k=await panel(uid,"home");return await m.answer(t,reply_markup=k)
                return await m.answer(cfg.icon+" "+cfg.brand+"\n"+cfg.welcome+"\n/rules · /faq · /support · /request (staff access)"+(" · /advertise" if cfg.sponsored_ads else ""))
            if cmd=="/rules":return await m.answer("\n".join(cfg.rules) or "Ask a community admin for the current rules.")
            if cmd=="/support":return await m.answer(await s.support(),disable_web_page_preview=True)
            if cmd=="/faq":return await m.answer(cfg.faq.get(arg.casefold()) or "Choose a topic: "+(", ".join(cfg.faq) or "none configured"))
            if cmd=="/request":
                await s.team_request(uid);return await m.answer("The owner can review staff requests in the team menu.")
            if cmd=="/redeem": return await m.answer("Access granted." if await s.redeem(uid,arg) else "Code invalid or expired.")
            if cmd=="/advertise":
                if not cfg.sponsored_ads:return await m.answer("The ad desk is not enabled.")
                if not arg:return await m.answer("Send /advertise followed by the sponsor name, copy and preferred timing.")
                aid=await s.submit_ad(uid,arg);return await m.answer(f"Request #{aid}. Attach your receipt as a photo with caption /receipt {aid}. Approval is manual.")
            if cmd=="/receipt" and m.photo:
                ok=await s.add_evidence(uid,int(arg),m.photo[-1].file_id);return await m.answer("Evidence received." if ok else "No matching open request.")
            if not await s.admin(uid):
                if raw.casefold() in cfg.faq:return await m.answer(cfg.faq[raw.casefold()])
                return await m.answer("Use /faq or /support.")
            menus={"/content":"library","/users":"team","/queue":"queue","/ads":"ads","/help":"help"}
            if cmd in menus:
                t,k=await panel(uid,menus[cmd]);return await m.answer(t,reply_markup=k)
            if cmd=="/invite":return await m.answer("Single-use admin code, expires in 10 minutes:\n"+await s.invite(uid))
            if cmd=="/revoke":
                await s.require(uid,owner=True); target=int(arg)
                if target==rt.owner:raise ValueError("The owner cannot be revoked")
                async with s.pool.acquire() as c,c.transaction():
                    await c.execute("DELETE FROM admins WHERE person=$1",target)
                    await c.execute("DELETE FROM team_requests WHERE person=$1",target)
                    await s.audit(c,uid,"team.revoke",target)
                return await m.answer("Delegated access removed.")
            if cmd=="/new":return await m.answer(f"Draft #{await s.create_post(uid,arg)} saved.")
            if cmd=="/schedule":
                bits=arg.split()
                if len(bits)!=5:return await m.answer("/schedule POST_ID GROUP_ID YYYY-MM-DD HH:MM once|daily|weekly\nTimezone: "+cfg.timezone)
                i,d,day,tm,freq=bits
                j=await s.schedule(uid,int(i),int(d),parse_time(day,tm,cfg.timezone),freq)
                return await m.answer(f"Scheduled job #{j}." if j else "Already scheduled.")
            if cmd=="/cancel":
                async with s.pool.acquire() as c,c.transaction():
                    ok=await c.fetchval("UPDATE jobs SET state='cancelled' WHERE id=$1 AND state='scheduled' RETURNING true",int(arg))
                    if ok:await s.audit(c,uid,"job.cancel",int(arg))
                return await m.answer("Cancelled." if ok else "No pending job by that ID.")
            if cmd=="/settings":return await m.answer(f"{cfg.brand} | {cfg.bot_name}\nTimezone: {cfg.timezone}\nDestinations: "+", ".join(map(str,rt.chats))+f"\nAd desk: {'enabled' if cfg.sponsored_ads else 'off'}")
            if cmd=="/backup":
                await s.require(uid,owner=True)
                return await m.answer("For a private database backup, follow INSTALL.md on your own host. Database dumps are never sent through Telegram.")
            return await m.answer("Open /menu for desk controls.")
        except PermissionError: await m.answer("Owner access required.")
        except (ValueError,IndexError,OverflowError): await m.answer("Check the supplied values. Use /help for the command format.")

    @dp.message(F.chat.type.in_({"group","supergroup"}))
    async def group(m):
        if m.chat.id not in rt.chats:return
        if m.new_chat_members:
            return await m.answer(cfg.welcome)
        text=(m.text or m.caption or "").casefold()
        if cfg.blocked_terms and any(x.casefold() in text for x in cfg.blocked_terms):
            if m.from_user and not await s.admin(m.from_user.id):
                # Opt-in list; bot requires native delete permission in this group.
                await m.delete();return
        match=cfg.faq.get(text)
        if match: await m.reply(match)
    return dp

async def run():
    cfg=Config.load(os.environ["CLIENT_CONFIG"]);rt=Runtime.load()
    s=await Store.open(cfg,rt)
    async with Bot(rt.token) as bot:
        async def drive():
            while True:
                try: found=await s.send_due(bot)
                except Exception:
                    logging.warning("Scheduler iteration failed; review health and database")
                    found=False
                if not found:await asyncio.sleep(3)
        pump=asyncio.create_task(drive())
        try:
            dp=build(bot,s)
            # Do not register webhooks, drop pending requests, or send startup DMs.
            await dp.start_polling(bot,handle_as_tasks=False,allowed_updates=dp.resolve_used_update_types(),close_bot_session=False)
        finally:
            pump.cancel()
            with suppress(asyncio.CancelledError):await pump
            await s.close()
if __name__=="__main__":
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(run())

