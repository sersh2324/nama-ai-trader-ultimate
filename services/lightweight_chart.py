"""Render a price chart with persistent browser-side series."""

import base64
import gzip
from pathlib import Path

import numpy as np
import pandas as pd

from services.breakouts import marker_style
import streamlit as st


def chart_payload(frame, *, market_zone, currency, overlays, levels, panel,
                  title, view_key, viewport_bars, follow_latest, full_range, events=(), level_scope=None, signal_events=()):
    frame = frame.tail(250)
    index = frame.index
    if index.tz is None:
        index = index.tz_localize(market_zone, ambiguous="infer", nonexistent="shift_forward")

    def number(value):
        return float(value) if np.isfinite(value) else None

    line_names = [name for name, _ in overlays]
    if panel:
        line_names.extend(["RSI"] if panel == "RSI" else ["MACD", "MACD_Signal"])
    fields = ["Open", "High", "Low", "Close", "Volume", *line_names]
    rows = []
    for stamp, values in zip(index, frame.reindex(columns=fields).itertuples(index=False, name=None)):
        if not all(np.isfinite(value) for value in values[1:4]):
            continue
        rows.append([int(stamp.timestamp()), *map(number, values)])

    starts = {}
    for stamp in index.tz_convert(market_zone):
        starts.setdefault(stamp.date().isoformat(), int(stamp.timestamp()))
    markers = sorted((starts[date], title) for date, title in events if date in starts)
    available = {row[0] for row in rows}
    signal_markers = []
    for event in signal_events:
        stamp = pd.Timestamp(event["at"])
        if stamp.tz is None:
            stamp = stamp.tz_localize(market_zone)
        time = int(stamp.timestamp())
        if time in available:
            signal_markers.append((time, event["kind"], *marker_style(event["kind"])))
    return dict(markers=markers, signalMarkers=signal_markers, levelScope=level_scope, rows=rows, lines=line_names, overlays=overlays, levels=levels, panel=panel,
                zone=market_zone, currency=currency, title=title, viewKey=view_key,
                viewport=viewport_bars, follow=follow_latest, fullRange=full_range)


@st.cache_resource
def _component():
    source = Path(__file__).with_suffix(".mjs").read_text(encoding="utf-8")
    bundled = Path(__file__).with_name("vendor") / "lightweight-charts-5.3.0.mjs.gz"
    library_url = "data:text/javascript;base64," + base64.b64encode(gzip.decompress(bundled.read_bytes())).decode("ascii")
    return st.components.v2.component(
        "nama_lightweight_chart",
        html="""<div class="nama-chart-shell">
                  <div class="nama-chart-actions">
                    <button class="nama-chart-latest" type="button">العودة لآخر شمعة</button>
                    <button class="nama-chart-level" type="button" aria-pressed="false">اختيار مستوى</button>
                    <button class="nama-chart-expand" type="button" aria-expanded="false">تكبير الشارت</button>
                  </div>
                  <div class="nama-lightweight" role="group"></div>
                </div>""",
        js=source.replace("__NAMA_CHART_LIBRARY__", library_url),
        css="""
            .nama-lightweight { width: 100%; height: clamp(340px, 65vh, 620px); }
            .nama-chart-actions {
                display: flex; flex-wrap: wrap; gap: .4rem; justify-content: flex-end;
                margin-bottom: .4rem;
            }
            .nama-chart-actions button {
                min-height: 44px;
                color: #e6edf3; background: #263849; border: 1px solid #506678;
                border-radius: 8px; padding: .35rem .75rem; cursor: pointer;
            }
            .nama-chart-actions [aria-pressed="true"] { border-color: #64E4B5; color: #64E4B5; }
            .nama-chart-shell.expanded {
                background: #101922; position: fixed; inset: 3.75rem 0 0; z-index: 10000;
                padding: max(.5rem, env(safe-area-inset-top)) .5rem .5rem;
                display: flex; flex-direction: column;
            }
            .nama-chart-shell.expanded .nama-lightweight { flex: 1; min-height: 0; }
        """,
    )


def show_lightweight_chart(frame, **settings):
    result = _component()(data=chart_payload(frame, **settings), key="nama_lightweight_workspace",
                          on_level_pick_change=lambda: None, width="stretch")
    return result.get("level_pick")
