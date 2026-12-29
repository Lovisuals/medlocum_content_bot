"""One customer, one membership directory, one database. No default credentials."""
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

@dataclass(frozen=True)
class Config:
    brand: str
    bot_name: str
    accent: str
    icon: str
    timezone: str
    welcome: str
    rules: tuple
    support: tuple
    faq: dict
    starter_posts: tuple
    blocked_terms: tuple
    sponsored_ads: bool

    @classmethod
    def load(cls, path):
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(d, dict) or set(d) != set(cls.__dataclass_fields__):
            raise ValueError("Brand config has missing or unknown keys")
        def string(v, n):
            if not isinstance(v,str) or not v.strip() or len(v)>n:
                raise ValueError("Invalid text in brand config")
            return v.strip()
        for k,n in (("brand",60),("bot_name",60),("icon",8),("welcome",700)):
            d[k]=string(d[k],n)
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", d["accent"]):
            raise ValueError("Invalid accent")
        ZoneInfo(d["timezone"])
        for k,n,max_items in (("rules",250,10),("support",130,12),("starter_posts",900,30),("blocked_terms",64,50)):
            if not isinstance(d[k],list) or len(d[k])>max_items:
                raise ValueError("Invalid " + k)
            d[k]=tuple(string(v,n) for v in d[k])
        for link in d["support"]:
            # Intentionally no arbitrary redirects, personal passwords or non-HTTPS URLs.
            if not re.fullmatch(r"https://(?:wa\.me/[1-9]\d{6,14}|t\.me/[A-Za-z][A-Za-z0-9_]{3,31})",link):
                raise ValueError("Use a verified wa.me or t.me support contact")
        if not isinstance(d["faq"],dict) or len(d["faq"])>30 or type(d["sponsored_ads"]) is not bool:
            raise ValueError("Invalid FAQ or add-on setting")
        d["faq"]={string(k,60).casefold():string(v,900) for k,v in d["faq"].items()}
        return cls(**d)

@dataclass(frozen=True)
class Runtime:
    token: str = field(repr=False)
    owner: int
    chats: tuple
    dsn: str = field(repr=False)
    @classmethod
    def load(cls, env=None):
        e=os.environ if env is None else env
        token=e["BOT_TOKEN"]
        if not re.fullmatch(r"[1-9]\d{3,15}:[A-Za-z0-9_-]{20,}",token):
            raise ValueError("Invalid bot token format")
        owner=int(e["OWNER_ID"])
        chats=tuple(int(i.strip()) for i in e["CHAT_IDS"].split(","))
        if not 0<owner<2**53 or not chats or len(chats)>50 or len(set(chats))!=len(chats) or any(not -2**53<x<0 for x in chats):
            raise ValueError("Invalid owner or configured destination IDs")
        if urlsplit(e["DATABASE_URL"]).scheme not in ("postgres","postgresql"):
            raise ValueError("PostgreSQL DSN required")
        return cls(token,owner,chats,e["DATABASE_URL"])
    @property
    def bot_id(self):
        return int(self.token.split(":",1)[0])

