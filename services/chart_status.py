"""Distinguish the regular session from the age and source of chart prices."""

from functools import lru_cache

import exchange_calendars as calendars
import pandas as pd


@lru_cache(maxsize=2)
def market_calendar(market):
    return calendars.get_calendar(market, side="left")


def chart_status(currency, now, *, historical, stale, feed, connection, last_trade):
    if historical:
        return "عرض تاريخي"
    market = "XSAU" if currency == "SAR" else "XNYS"
    try:
        is_open = market_calendar(market).is_open_on_minute(pd.Timestamp(now).floor("min"))
    except ValueError:
        is_open = None
    if is_open is False:
        return "خارج الجلسة الرئيسية"
    if stale:
        return "تعذّر التحديث · آخر بيانات متاحة"
    if not feed:
        return "بيانات قد تتأخر"
    if connection is None:
        return "شموع من مزوّد الأسعار"
    if connection != "متصل":
        return "البث غير متصل"
    if last_trade is None:
        return "متصل · بانتظار أول صفقة"
    age = pd.Timestamp(now) - pd.Timestamp(last_trade)
    if pd.Timedelta(0) <= age <= pd.Timedelta(seconds=90):
        return "لحظي · صفقة حديثة"
    return "متصل · آخر صفقة قديمة"
