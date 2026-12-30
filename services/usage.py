"""Optional first-party counts for the free workspace."""

import logging
import os
import sqlite3
from datetime import datetime, timedelta
from hashlib import sha256
from uuid import uuid4
from zoneinfo import ZoneInfo

import psycopg
import streamlit as st

from services.monitoring import storage

LOG = logging.getLogger(__name__)
EVENTS = {
    "visit": "استخدام التطبيق",
    "demo_open": "بدء رحلة أول فرصة",
    "demo_decision": "اتخاذ أول قرار تدريبي",
    "paper_trade": "التدريب بسعر الشارت",
    "signal_follow": "فتح مستجدات المتابعة",
    "scanner": "تشغيل الماسح",
    "session_review": "مراجعة جلسة سابقة",
}


def enabled():
    return os.getenv("NAMA_USAGE_ENABLED", "").lower() == "true"


def _table(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS nama_usage (
            day TEXT NOT NULL, actor TEXT NOT NULL, event TEXT NOT NULL, signed_in INTEGER NOT NULL,
            PRIMARY KEY (day, actor, event)
        )
    """)


def save_event(day, actor, event, *, signed_in):
    if event not in EVENTS:
        raise ValueError("Unknown workspace event")
    with storage() as (db, marker):
        _table(db)
        if event == "visit":
            cutoff = (day - timedelta(days=89)).isoformat()
            db.execute(f"DELETE FROM nama_usage WHERE day < {marker}", (cutoff,))
        fields = ", ".join([marker] * 4)
        db.execute(f"INSERT INTO nama_usage VALUES ({fields}) ON CONFLICT (day, actor, event) DO NOTHING",
                   (day.isoformat(), actor, event, int(signed_in)))


def record(owner, event):
    if not enabled():
        return
    day = datetime.now(ZoneInfo("Asia/Riyadh")).date()
    if owner:
        actor = sha256(f"nama-usage:{owner}".encode()).hexdigest()
    else:
        if "usage_guest" not in st.session_state:
            st.session_state.usage_guest = uuid4().hex
        actor = st.session_state.usage_guest
    logged = st.session_state.get("usage_logged")
    if not logged or logged[0] != day:
        st.session_state.usage_logged = logged = (day, set())
    key = actor, event
    if key not in logged[1]:
        try:
            save_event(day, actor, event, signed_in=bool(owner))
        except (sqlite3.Error, psycopg.Error, OSError):
            LOG.warning("NAMA usage storage unavailable")
        else:
            logged[1].add(key)


def summary(start):
    with storage() as (db, marker):
        _table(db)
        counts = dict(db.execute(
            f"SELECT event, COUNT(DISTINCT actor) FROM nama_usage WHERE day >= {marker} GROUP BY event",
            (start.isoformat(),),
        ).fetchall())
        repeats = db.execute(
            f"SELECT COUNT(*) FROM (SELECT actor FROM nama_usage WHERE day >= {marker} "
            "AND signed_in = 1 AND event = 'signal_follow' GROUP BY actor HAVING COUNT(*) >= 2) AS repeats",
            (start.isoformat(),),
        ).fetchone()[0]
    return counts, repeats


def show_admin(owner):
    if not (enabled() and owner and owner == os.getenv("NAMA_USAGE_ADMIN")):
        return
    with st.expander("استخدام النسخة المجانية"):
        days = st.selectbox("فترة القياس", (7, 30, 90), index=1)
        start = datetime.now(ZoneInfo("Asia/Riyadh")).date() - timedelta(days=days - 1)
        try:
            counts, repeats = summary(start)
        except (sqlite3.Error, psycopg.Error, OSError):
            st.info("تعذّر قراءة إحصاءات الاستخدام.")
            return
        audience, decisions, returned = st.columns(3)
        audience.metric("حسابات وجلسات ضيف", counts.get("visit", 0))
        decisions.metric("جرّبوا قرارًا في رحلة أول فرصة", counts.get("demo_decision", 0))
        returned.metric("حسابات عادت للمتابعة", repeats)
        st.dataframe([{"الخطوة": label, "حسابات أو جلسات ضيف": counts.get(event, 0)}
                      for event, label in EVENTS.items()], hide_index=True, width="stretch")
        st.caption("زيارة الضيف تُحسب على مستوى جلسة المتصفح. العائد للمتابعة هو حساب فتح المستجدات في يومين مختلفين.")
