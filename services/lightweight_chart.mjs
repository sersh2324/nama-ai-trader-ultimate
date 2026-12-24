// TradingView Lightweight Charts™ — Copyright (c) 2026 TradingView, Inc.
const libraryUrl = "__NAMA_CHART_LIBRARY__";
let library;

function point(row, column) {
    return row[column] === null ? {time: row[0]} : {time: row[0], value: row[column]};
}

function candle([time, open, high, low, close]) {
    return open === null ? {time} : {time, open, high, low, close};
}

function volume(row) {
    return {...point(row, 5), color: row[4] >= row[1] ? "#168977" : "#d55c68"};
}

function initialize(lib, host, data) {
    const timeFormat = new Intl.DateTimeFormat("ar-SA-u-ca-gregory-nu-latn", {
        timeZone: data.zone, month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
    });
    const chart = lib.createChart(host, {
        autoSize: true,
        layout: {background: {color: "#101922"}, textColor: "#c5d1dc", attributionLogo: true},
        grid: {vertLines: {color: "#24313d"}, horzLines: {color: "#24313d"}},
        timeScale: {timeVisible: true, secondsVisible: false, shiftVisibleRangeOnNewBar: false,
                    tickMarkFormatter: time => timeFormat.format(time * 1000)},
        localization: {timeFormatter: time => timeFormat.format(time * 1000)},
    });
    const candles = chart.addSeries(lib.CandlestickSeries, {
        upColor: "#31c29b", downColor: "#f47580",
        wickUpColor: "#31c29b", wickDownColor: "#f47580", borderVisible: false,
        title: data.currency,
    });
    const volumeSeries = chart.addSeries(lib.HistogramSeries, {
        priceFormat: {type: "volume"}, priceScaleId: "", title: "حجم التداول",
    });
    volumeSeries.priceScale().applyOptions({scaleMargins: {top: 0.83, bottom: 0}});
    const palette = new Map(data.overlays);
    const layers = [[candles, candle], [volumeSeries, volume]];
    for (const [index, name] of data.lines.entries()) {
        const overlay = palette.has(name);
        const series = chart.addSeries(lib.LineSeries, {
            title: name, color: palette.get(name) || (index % 2 ? "#f4bd68" : "#76b2ff"),
            lineWidth: 1, priceLineVisible: false, crosshairMarkerVisible: false,
        }, overlay ? 0 : 1);
        layers.push([series, row => point(row, 6 + index)]);
    }
    for (const [title, price, color] of data.levels) {
        candles.createPriceLine({title, price, color, lineWidth: 1, axisLabelVisible: true});
    }
    return {chart, candles, layers, viewKey: data.viewKey, rows: []};
}

function updateMarkers(lib, state, data) {
    const key = JSON.stringify([data.markers, data.signalMarkers]);
    if (state.markerKey === key) return;
    state.markerKey = key;
    const labels = new Map();
    for (const [time, label] of data.markers || []) {
        labels.set(time, [labels.get(time), label].filter(Boolean).join(" · "));
    }
    const calendarMarkers = [...labels].map(([time, text]) => ({
        time, position: "aboveBar", shape: "circle", color: "#E8B969", text,
    }));
    const signalMarkers = (data.signalMarkers || []).map(([time, text, position, shape, color]) =>
        ({time, text, position, shape, color}));
    const markers = [...calendarMarkers, ...signalMarkers].sort((left, right) => left.time - right.time);
    if (state.markerLayer) state.markerLayer.setMarkers(markers);
    else if (markers.length) state.markerLayer = lib.createSeriesMarkers(state.candles, markers);
}

// Compare by timestamp so a rolling window can append without moving the user's zoom.
function updatePlan(previous, next) {
    if (!previous.length || !next.length) return {reset: true, updates: []};
    const lastTime = previous.at(-1)[0];
    const known = new Map(previous.map(row => [row[0], row]));
    if (next.at(-1)[0] < lastTime) return {reset: true, updates: []};
    const updates = [];
    for (const row of next) {
        const old = known.get(row[0]);
        if (old && row.every((value, i) => value === old[i])) continue;
        if (!old && row[0] < lastTime) return {reset: true, updates: []};
        updates.push([row, row[0] < lastTime]);
    }
    const nextTimes = new Set(next.map(row => row[0]));
    if (previous.some(row => row[0] >= next[0][0] && !nextTimes.has(row[0]))) {
        return {reset: true, updates: []};
    }
    return {reset: false, updates};
}

function render(lib, host, data) {
    if (host.namaChart?.viewKey !== data.viewKey) {
        host.namaChart?.chart.remove();
        host.textContent = "";
        host.namaChart = initialize(lib, host, data);
    }
    const state = host.namaChart;
    const scale = state.chart.timeScale();
    const plan = updatePlan(state.rows, data.rows);
    // Prune in batches so a rolling 250-bar history keeps appending incrementally.
    const dropped = state.rows.filter(row => row[0] < data.rows[0]?.[0]).length;
    state.expired = (state.expired || 0) + dropped;
    const visible = state.rows.length ? scale.getVisibleRange() : null;
    const wasAtLatest = visible && visible.to >= state.rows.at(-1)[0];
    const advanced = state.rows.length && data.rows.at(-1)?.[0] > state.rows.at(-1)[0];
    if (plan.reset || state.expired >= 50) {
        state.expired = 0;
        for (const [series, convert] of state.layers) series.setData(data.rows.map(convert));
        if (visible && (!data.follow || !wasAtLatest || !advanced)) {
            scale.setVisibleRange(visible);
        } else if (data.fullRange || data.rows.length <= data.viewport) {
            scale.fitContent();
        } else {
            scale.setVisibleLogicalRange({from: data.rows.length - data.viewport, to: data.rows.length + 2});
        }
    } else {
        for (const [row, historical] of plan.updates) {
            for (const [series, convert] of state.layers) series.update(convert(row), historical);
        }
        if (advanced && data.follow && wasAtLatest) scale.scrollToRealTime();
        else if (advanced && visible) scale.setVisibleRange(visible);
    }
    state.rows = data.rows;
    updateMarkers(lib, state, data);
}

function priceFromChartClick(candles, {point, paneIndex}) {
    if (!point || paneIndex !== 0) return null;
    const price = candles.coordinateToPrice(point.y);
    return Number.isFinite(price) && price > 0 ? price : null;
}

export default function ({data, parentElement, setTriggerValue}) {
    const host = parentElement.querySelector(".nama-lightweight");
    if (!host || !data) return;
    const latest = parentElement.querySelector(".nama-chart-latest");
    latest.onclick = () => host.namaChart?.chart.timeScale().scrollToRealTime();
    const level = parentElement.querySelector(".nama-chart-level");
    level.hidden = !data.levelScope;
    if (host.namaLevelScope !== data.levelScope) {
        host.namaLevelScope = data.levelScope;
        level.setAttribute("aria-pressed", "false");
    }
    level.onclick = () => {
        const enabled = level.getAttribute("aria-pressed") === "true";
        level.setAttribute("aria-pressed", String(!enabled));
    };
    const expand = parentElement.querySelector(".nama-chart-expand");
    expand.onclick = () => {
        const expanded = host.parentElement.classList.toggle("expanded");
        expand.setAttribute("aria-expanded", String(expanded));
        expand.textContent = expanded ? "العودة إلى الصفحة" : "تكبير الشارت";
    };
    host.setAttribute("aria-label", data.title);
    if (!host.namaChart) host.textContent = "جارٍ تحميل الشارت الخفيف…";
    const renderToken = {};
    host.namaRenderToken = renderToken;
    library ??= import(libraryUrl).catch(error => { library = undefined; throw error; });
    library.then(lib => {
        if (host.isConnected && host.namaRenderToken === renderToken) {
            render(lib, host, data);
            const state = host.namaChart;
            if (state.pickLevel) state.chart.unsubscribeClick(state.pickLevel);
            state.pickLevel = undefined;
            if (!data.levelScope) return;
            state.pickLevel = event => {
                if (level.getAttribute("aria-pressed") !== "true") return;
                const price = priceFromChartClick(state.candles, event);
                if (price === null) return;
                level.setAttribute("aria-pressed", "false");
                setTriggerValue("level_pick", {scope: data.levelScope,
                                              nonce: crypto.randomUUID(), price});
            };
            state.chart.subscribeClick(state.pickLevel);
        }
    }).catch(() => {
        if (host.isConnected && host.namaRenderToken === renderToken) {
            host.namaChart?.chart.remove();
            delete host.namaChart;
            host.textContent = "تعذّر عرض الشارت الخفيف. اختر الشارت الحالي من أدوات الشارت.";
        }
    });
    return () => {
        // A data update can clean up the prior render before mounting the next one.
        queueMicrotask(() => {
            if (!host.isConnected && host.namaChart) {
                host.namaChart.chart.remove();
                delete host.namaChart;
            }
        });
    };
}
