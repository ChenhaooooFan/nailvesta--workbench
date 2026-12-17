"""Local archive and recovery index. The remote copy lives outside Streamlit."""
import json
import sqlite3
import hashlib
from pathlib import Path
from datetime import datetime
from contextlib import contextmanager
import nv_lark

@contextmanager
def db():
    folder = Path(nv_lark.DATA_DIR)
    folder.mkdir(exist_ok=True, parents=True)
    c = sqlite3.connect(folder / "history.sqlite3", timeout=20)
    try:
        with c:
            c.execute("CREATE TABLE IF NOT EXISTS history(id TEXT PRIMARY KEY, day TEXT, info TEXT, body BLOB, state TEXT)")
            c.execute("CREATE INDEX IF NOT EXISTS by_day ON history(day)")
            c.execute("CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, day TEXT, info TEXT)")
            yield c
    finally:
        c.close()


def identity(e):
    return "|".join((e["day"], e["kind"], e["md5"], e.get("meta", {}).get("run_id", ""), e.get("meta", {}).get("slot","")))


def verify(e):
    if hashlib.md5(e["raw"]).hexdigest() != e["md5"]:
        raise ValueError("文件校验不一致，请重试")


def save(e, state):
    verify(e)
    info = {k:v for k,v in e.items() if k not in ("df","raw","state")}
    info["at"] = e["at"].isoformat()
    with db() as c:
        c.execute("INSERT OR REPLACE INTO history VALUES(?,?,?,?,?)",
                  (identity(e), e["day"], json.dumps(info, ensure_ascii=False,default=str), e["raw"], state))


def mark(e, state):
    with db() as c:
        c.execute("UPDATE history SET state=? WHERE id=?", (state,identity(e)))


def entries(day, data=False):
    with db() as c:
        rows = c.execute("SELECT info,state," + ("body" if data else "length(body)") +
                         " FROM history WHERE day=? ORDER BY rowid", (day,))
        out = []
        for info,state,body in rows:
            e = json.loads(info)
            e.update(at=datetime.fromisoformat(e["at"]), state=state)
            if data:
                e["raw"]=body
                verify(e)
            else:
                e["size"]=body
            out.append(e)
        return out


def read(e):
    with db() as c:
        row = c.execute("SELECT body FROM history WHERE id=?", (identity(e),)).fetchone()
    if not row:
        raise ValueError("本机没有此文件，请从云端恢复")
    obj = dict(e,raw=row[0])
    verify(obj)
    return obj


def event(e):
    with db() as c:
        c.execute("INSERT OR IGNORE INTO events VALUES(?,?,?)",
                  (e["id"],e["day"],json.dumps(e,ensure_ascii=False,default=str)))


def events(day=None):
    with db() as c:
        rows=c.execute("SELECT info FROM events WHERE day=? ORDER BY rowid",(day,)) if day else c.execute("SELECT info FROM events ORDER BY rowid")
        return sorted((json.loads(row[0]) for row in rows), key=lambda item:item["ts"])
