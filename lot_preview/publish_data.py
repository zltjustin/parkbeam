"""Publishing uses the existing v2 projection, never the ingress writer."""
from contextlib import closing
from datetime import UTC, datetime
import json
import sqlite3

import lot_registry
from core.example_policy import SYNC_FRESH, SNAPSHOT_FRESH
from receive_snapshot import PREFIX as TEST_PREFIX
from .display import ARCHIVE


def readonly(path):
    return closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=.5))


def ensure_lifecycle(db):
    # The token changes in the SAME transaction as restoring a deleted screen.
    # An old publication profile can no longer authorize the restored device.
    db.execute("""CREATE TABLE IF NOT EXISTS publication_reactivation(
        screen TEXT PRIMARY KEY, life TEXT NOT NULL)""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS publication_reactivated
        AFTER UPDATE OF deleted ON screens WHEN OLD.deleted=1 AND NEW.deleted=0
        BEGIN
          INSERT INTO publication_reactivation VALUES(NEW.id,hex(randomblob(16)))
          ON CONFLICT(screen) DO UPDATE SET life=excluded.life;
        END""")


def first_install(catalogue):
    """Run only on the new deployment path, before serving requests."""
    with catalogue.lock, closing(sqlite3.connect(catalogue.path.as_uri()+"?mode=rw",uri=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS publication_install(id INTEGER PRIMARY KEY,at TEXT)")
        if db.execute("SELECT 1 FROM publication_install WHERE id=1").fetchone():
            installed=db.execute("""SELECT count(*) FROM sqlite_master WHERE
                (type='table' AND name='publication_reactivation') OR
                (type='trigger' AND name='publication_reactivated')""").fetchone()[0]
            if installed==0:
                catalogue._backup()
                ensure_lifecycle(db)
                lot_registry.changed(db,lot_registry.stamp())
            elif installed!=2:
                raise RuntimeError("Incomplete screen lifecycle schema")
            return 0
        catalogue._backup()
        ensure_lifecycle(db)
        now=lot_registry.stamp()
        version=lot_registry.changed(db,now)
        keys=[r[0] for r in db.execute("SELECT screen FROM bindings")]
        for key in keys:
            old=lot_registry.screen_state(db,key)
            db.execute("DELETE FROM bindings WHERE screen=?",(key,))
            db.execute("UPDATE screens SET version=version+1 WHERE id=?",(key,))
            lot_registry.audit_screen(db,key,old,now,version,"首次启用发布前解绑")
        db.execute("CREATE TABLE publication_generation(screen TEXT PRIMARY KEY,gen INTEGER)")
        db.execute("""CREATE TRIGGER publication_bound AFTER INSERT ON bindings BEGIN
            INSERT INTO publication_generation VALUES(NEW.screen,1)
            ON CONFLICT(screen) DO UPDATE SET gen=gen+1;
            END""")
        db.execute("INSERT INTO publication_install VALUES(1,?)",(now,))
        return len(keys)


def fresh(at,limit):
    return bool(at) and 0 <= (datetime.now(UTC)-datetime.fromisoformat(at)).total_seconds() <= limit


def sources(catalogue,only=None):
    with readonly(catalogue.path) as db:
        db.execute("BEGIN")
        targets={k:dict(lot=lot,binding=version,
                        generation=gen,life=life,spec=ARCHIVE.get(k,{}).get("spec","待核实"),offline=True,online=None,
                        site=" ".join([site or "",pos or ""]).strip())
                 for k,lot,version,gen,life,site,pos in db.execute("""
                 SELECT s.id,coalesce(b.lot,''),s.version,coalesce(g.gen,0),r.life,s.site,s.position
                 FROM screens s LEFT JOIN bindings b ON b.screen=s.id
                 LEFT JOIN publication_generation g ON g.screen=s.id
                 LEFT JOIN publication_reactivation r ON r.screen=s.id WHERE s.deleted=0"""+
                 (" AND s.id=?" if only else "")+" ORDER BY s.id",(only,) if only else ())}
        selected=(targets.get(only,{}).get("lot"),) if only else ()
        lots={k:dict(name=name,enabled=bool(enabled),capacity=cap,version=ver) for k,name,enabled,cap,ver in
              db.execute("SELECT id,name,enabled,capacity,version FROM lots"+(" WHERE id=?" if only else ""),selected)}
        for k,t in targets.items():
            t["label"]=k+(" · "+lots[t["lot"]]["name"] if t["lot"] else "")
    with readonly(catalogue.publish_status) as db:
        db.execute("BEGIN")
        row=db.execute("""SELECT success,states FROM sync JOIN trusted ON trusted.at=sync.success
                          WHERE sync.id=1 AND trusted.id=1 AND failed IS NULL""").fetchone()
        if row and fresh(row[0],SYNC_FRESH):
            online=json.loads(row[1])
            restored={}
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='outages'").fetchone():
                restored=dict(db.execute("SELECT screen,max(ended) FROM outages WHERE ended IS NOT NULL"+
                    (" AND screen=?" if only else "")+" GROUP BY screen",(only,) if only else ()))
            for k,t in targets.items():
                t.update(offline=online.get(k)!=1,online=bool(online[k]) if online.get(k) in (0,1) else None,trustedAt=row[0],restoredAt=restored.get(k))
    with readonly(catalogue.events) as db:
        db.execute("BEGIN")
        meta=dict(db.execute("SELECT name,value FROM metadata"))
        if db.execute("PRAGMA user_version").fetchone() == (2,) and meta.get("service")=="active" and fresh(meta.get("snapshot"),SNAPSHOT_FRESH):
            for lot,event,raw,received in db.execute("""SELECT l.lot,l.id,c.body,c.received FROM latest l
                    JOIN current_values c ON c.id=l.id AND c.lot=l.lot AND c.observed=l.observed
                    WHERE c.outcome='ACCEPTED'"""+(" AND l.lot=?" if only else ""),selected):
                if lot not in lots or event.startswith(TEST_PREFIX):
                    continue
                body=json.loads(raw)
                if body.get("siteRef")==lot and body.get("sampleRef")==event:
                    lots[lot].update(status=body.get("status"),spaces=body.get("freeCount"),event=event,received=received,snapshot=meta["snapshot"])
    return targets,lots
