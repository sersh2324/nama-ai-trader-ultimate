import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import {test} from "node:test";

const source = await readFile(new URL("../services/lightweight_chart.mjs", import.meta.url), "utf8");
const {render, updatePlan, priceFromChartClick} = await import(
    "data:text/javascript;base64," + Buffer.from(source + "\nexport {render, updatePlan, priceFromChartClick};").toString("base64")
);

const row = (time, close) => [time, 10, Math.max(10, close), 9, close, 100];
const base = [row(60, 10), row(120, 11)];

test("updates a forming minute, appends the next minute, and accepts a revised close", () => {
    const next = [row(60, 10), row(120, 12), row(180, 13)];
    assert.deepEqual(updatePlan(base, next), {reset: false, updates: [[next[1], false], [next[2], false]]});
    const revised = [row(60, 10), row(120, 12.5), next[2]];
    assert.deepEqual(updatePlan(next, revised), {reset: false, updates: [[revised[1], true]]});
    assert.deepEqual(updatePlan(revised, revised), {reset: false, updates: []});
});

test("rolling history appends without reset and resets when earlier history changes", () => {
    assert.equal(updatePlan(base, [base[1], row(180, 13)]).reset, false);
    assert.equal(updatePlan(base, [row(60, 10), row(90, 11), row(120, 12)]).reset, true);
});

test("keeps the user's historical view while newer trades arrive, and switches symbols cleanly", () => {
    const calls = [];
    const visible = {from: 20, to: 90};
    const scale = {
        getVisibleRange: () => visible, setVisibleRange: range => calls.push(["visible", range]),
        fitContent: () => {}, scrollToRealTime: () => calls.push(["follow"]),
    };
    const lib = {createChart: () => ({
        timeScale: () => scale, remove: () => calls.push(["removed"]),
        addSeries: () => ({
            priceScale: () => ({applyOptions: () => {}}),
            setData: points => calls.push(["snapshot", points]),
            update: point => calls.push(["update", point]),
        }),
    })};
    const host = {};
    const options = {viewKey: "AAPL", zone: "America/New_York", overlays: [], lines: [],
                     levels: [], viewport: 60, follow: true};
    render(lib, host, {...options, rows: base});
    render(lib, host, {...options, rows: base});
    render(lib, host, {...options, rows: [base[0], row(120, 12), row(180, 13)]});
    assert.equal(calls.filter(([type]) => type === "snapshot").length, 2);
    assert.equal(calls.filter(([type]) => type === "update").length, 4);
    assert.deepEqual(calls.at(-1), ["visible", visible]);
    render(lib, host, {...options, viewKey: "2222.SR", rows: base});
    assert.equal(calls.filter(([type]) => type === "removed").length, 1);
});

test("price selection uses the price pane and rejects outside or invalid levels", () => {
    const series = {coordinateToPrice: y => 120 - y / 2};
    assert.equal(priceFromChartClick(series, {point: {y: 20}, paneIndex: 0}), 110);
    assert.equal(priceFromChartClick(series, {point: {y: 20}, paneIndex: 1}), null);
    assert.equal(priceFromChartClick(series, {point: {y: 500}, paneIndex: 0}), null);
    assert.equal(priceFromChartClick(series, {paneIndex: 0}), null);
});
