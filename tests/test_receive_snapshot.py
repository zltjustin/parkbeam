import sqlite3
import tempfile
import unittest
from pathlib import Path
from contextlib import closing
from datetime import datetime, UTC

from receive_snapshot import capture
from receive_web import query


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.src = folder/"source.sqlite"
        self.dest = folder/"snapshot.sqlite"
        self.db = self.enterContext(closing(sqlite3.connect(self.src)))
        self.db.executescript("""
        CREATE TABLE raw(id TEXT PRIMARY KEY,lot TEXT,observed TEXT,body TEXT,received TEXT,outcome TEXT);
        CREATE VIEW production_events AS SELECT rowid AS rowid,* FROM raw WHERE id!='legacy';
        CREATE TABLE latest(lot TEXT PRIMARY KEY,observed TEXT,id TEXT);
        INSERT INTO raw VALUES('legacy','A01','old','{}','old','ACCEPTED');
        INSERT INTO latest VALUES('A01','old','legacy');
        """)

    def read(self):
        with closing(sqlite3.connect(self.dest)) as db:
            return query(db,datetime.now(UTC),"","","","",1)

    def test_snapshot(self):
        capture(self.src,self.dest,"active")
        self.assertEqual(self.read()["total"],0)
        self.assertFalse(self.read()["current"])
        self.db.executescript("""
        INSERT INTO raw VALUES('new','A01','2026','{}','2026-01-01T00:00:00+00:00','ACCEPTED');
        UPDATE latest SET id='new',observed='2026';
        """)
        capture(self.src,self.dest,"active")
        self.db.executescript("INSERT INTO raw VALUES('late','A01','2025','{}','2026-01-01T00:00:00+00:00','STALE');")
        original=self.src.read_bytes()
        capture(self.src,self.dest,"active")
        self.assertEqual(original,self.src.read_bytes())
        self.assertEqual(self.read()["total"],2)
        self.assertEqual(self.read()["current"]["A01"]["id"],"new")
        self.db.executescript("DELETE FROM raw WHERE id='late';")
        with self.assertRaises(RuntimeError):
            capture(self.src,self.dest,"active")
        self.assertEqual(self.read()["total"],2)

    def test_missing_view(self):
        self.db.execute("DROP VIEW production_events")
        with self.assertRaises(RuntimeError):
            capture(self.src,self.dest,"unknown")
