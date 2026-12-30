"""Visual treatment shared by the NAMA stock workspace."""

WORKSPACE_STYLE = """
<style>
.block-container { max-width: 1220px; padding-top: 3.2rem; }
.nama-brand {
    display: flex; justify-content: space-between; align-items: center;
    min-height: 3.5rem; margin-bottom: .45rem; padding: .5rem 0;
    border-bottom: 1px solid #324A52;
}
.nama-brand h1 { color: #64E4B5; font-size: 1.55rem; letter-spacing: .1em; margin: 0; padding: 0; }
.nama-brand span { color: #B7CDD1; font-size: .87rem; }
[data-testid="stMainBlockContainer"] [data-testid="stMarkdownContainer"],
[data-testid="stMainBlockContainer"] [data-testid="stWidgetLabel"],
[data-testid="stMainBlockContainer"] [data-testid="stCaptionContainer"] {
    text-align: right; direction: rtl;
}
[data-testid="stMetric"] { padding: .6rem .9rem; min-width: 0; }
[data-testid="stMetricValue"] { font-size: clamp(1.15rem,4vw,1.85rem); }
[data-testid="stMetricValue"] > div { overflow: visible; }
[data-testid="stTabs"] [role="tablist"] { gap: .65rem; }
[data-testid="stTabs"] [role="tab"] { min-height: 2.65rem; white-space: nowrap; }
.st-key-chart_quick_interval [role="radiogroup"],
.st-key-market [role="radiogroup"] { gap: .35rem; flex-wrap: wrap; }
.st-key-chart_quick_interval [role="radiogroup"] label,
.st-key-market [role="radiogroup"] label {
    padding: .4rem .58rem; background: #152A34; border: 1px solid #324A52;
    border-radius: .65rem; margin: 0; min-height: 2.55rem;
}
.st-key-chart_quick_interval [role="radiogroup"] label:has(input:checked),
.st-key-market [role="radiogroup"] label:has(input:checked) {
    background: #234739; border-color: #64E4B5;
}
.st-key-scenario_card {
    background: #122730; border-radius: .9rem; border-color: #35545A;
}
.st-key-nama_stock_picker {
    padding: .85rem 1rem;
    background: #101f29;
    border: 1px solid #29434c;
    border-radius: .9rem;
}
.st-key-nama_home_hero {
    padding: clamp(1.2rem, 4vw, 3.5rem);
    border: 1px solid #345a5e;
    border-radius: 1.2rem;
    background: radial-gradient(ellipse at 100% 0%, #183f3d 0%, #10252e 52%, #0d1923 100%);
}
.st-key-nama_home_hero h1 { text-align: right; font-size: clamp(1.6rem, 4vw, 2.6rem); line-height: 1.35; }
.st-key-nama_home_updates h3 { text-align: right; }
:is(.st-key-nama_home_decision, .st-key-nama_chart_decision, .st-key-nama_scanner_decision) {
    background: #122730;
    border-color: #35545A;
    border-radius: .9rem;
}
.st-key-nama_home_updates button { min-height: 44px; }
.st-key-nama_home_links { direction: rtl; }
.st-key-nama_home_links h3 { text-align: right; }
.st-key-nama_navigation [role="tablist"] {
    direction: rtl;
    justify-content: space-between;
    background: #10212b;
    border: 1px solid #2f4c56;
    border-radius: .8rem;
    padding: .25rem .4rem;
}
.st-key-nama_navigation [role="tablist"] [role="tab"] {
    flex: 1;
    justify-content: center;
    min-height: 44px;
    border-radius: .55rem;
}
.st-key-nama_navigation [role="tab"][aria-selected="true"] {
    color: #81edc5;
    background: #193d37;
    font-weight: 700;
}
.st-key-nama_navigation [role="tab"]:focus-visible,
.st-key-nama_home_hero button:focus-visible {
    outline: 2px solid #81edc5;
    outline-offset: -3px;
}
@media (max-width: 640px) {
    .block-container { padding: 2.8rem .8rem calc(5.4rem + env(safe-area-inset-bottom)); }
    .st-key-nama_stock_picker { padding: .55rem .65rem; }
    .st-key-nama_navigation [role="tablist"] {
        position: fixed !important;
        z-index: 30;
        inset: auto .65rem max(.6rem, env(safe-area-inset-bottom)) .65rem;
        gap: .12rem;
        padding: .25rem;
        box-shadow: 0 -8px 26px #081019aa;
    }
    .st-key-nama_navigation [role="tablist"] [role="tab"] {
        min-width: 0;
        padding-inline: .28rem;
    }
    .st-key-nama_navigation :is(.st-key-nama_follow_navigation, .st-key-nama_more_navigation) [role="tablist"] {
        position: relative !important;
        inset: auto;
        z-index: auto;
        box-shadow: none;
    }
    [data-testid="stTabs"] [role="tablist"] { gap: .45rem; }
    [data-testid="stTabs"] [role="tab"] { font-size: .84rem; }
    [data-testid="stMetric"] { padding: .2rem .35rem; }
    .st-key-chart_actions button, .st-key-chart_rule_controls button,
    .st-key-chart_rule_controls [role="combobox"] { min-height: 44px; }
    .st-key-chart_rule_controls [data-testid="stSelectbox"] { min-width: min(14rem, 100%); }
    .st-key-chart_quick_interval [role="radiogroup"] { gap: .24rem; }
    .st-key-chart_quick_interval [role="radiogroup"] label { padding: .3rem .39rem; }
    [data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"] { gap: .75rem; }
}
</style>
<div class="nama-brand"><h1>NAMA</h1><span lang="ar" dir="rtl">نماء للأسهم</span></div>
"""
