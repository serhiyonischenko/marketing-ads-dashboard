#!/usr/bin/env python3
"""Собирает .twbx: данные (extract), вычисляемые поля, параметр, листы, дашборд и action.

  pip install tableauhyperapi
  python build_workbook.py --csv dataset.csv --out workbook.twbx

Tableau Public открывает только книги с extract, поэтому данные из CSV кладутся внутрь файла (.hyper).
Схемы формата: https://github.com/tableau/tableau-document-schemas. Прохождение схемы
не гарантирует, что Tableau откроет файл, поэтому итог проверяется в Tableau.
"""
import argparse
import csv
import datetime
import os
import re
import tempfile
import uuid
import zipfile
from urllib.parse import quote
from xml.sax.saxutils import escape, quoteattr as q

DS, CONN, TABLE, OBJ = "federated.adsdataset", "hyper.adsdataset", "dataset.csv", "dataset.csv_1"
PARAM = "[Parameters].[Parameter 1]"
HYPER = "Data/Extracts/dataset.hyper"
NUM, DEC, PCT2, PCT4 = "n#,##0;-#,##0", "n#,##0.00;-#,##0.00", "p0.00%", "p0.0000%"
RAW = [  # поле, тип, подпись, формат
    ("ad_date", "date", "Date", None), ("source", "string", "Source", None), ("campaign_name", "string", "Campaign", None),
    ("adset_name", "string", "Ad Set", None), ("utm_campaign", "string", "UTM Campaign", None),
    ("total_spend", "integer", "Spend", NUM), ("total_impressions", "integer", "Impressions", NUM),
    ("total_reach", "integer", "Reach", NUM), ("total_clicks", "integer", "Clicks", NUM),
    ("total_leads", "integer", "Leads", NUM), ("total_value", "integer", "Value", NUM),
]
SELECTABLE = ["CTR", "CPC", "CPL", "ROMI", "Clicks to Leads Conversion", "Reach to Leads Conversion"]
CALCS = [  # подпись, формула (ссылки на поля по подписи), тип, формат
    ("CTR", "SUM([total_clicks]) / SUM([total_impressions])", "real", PCT2),
    ("CPC", "SUM([total_spend]) / SUM([total_clicks])", "real", DEC),
    ("CPM", "SUM([total_spend]) / SUM([total_impressions]) * 1000", "real", DEC),
    ("CPL", "SUM([total_spend]) / SUM([total_leads])", "real", DEC),
    ("ROMI", "SUM([total_value]) / SUM([total_spend])", "real", PCT2),
    ("Clicks to Leads Conversion", "SUM([total_leads]) / SUM([total_clicks])", "real", PCT2),
    ("Reach to Leads Conversion", "SUM([total_leads]) / SUM([total_reach])", "real", PCT4),
    ("monthly_leads", "{ FIXED DATETRUNC('month', [ad_date]) : SUM([total_leads]) }", "integer", NUM),
    ("monthly_spend", "{ FIXED DATETRUNC('month', [ad_date]) : SUM([total_spend]) }", "integer", NUM),
    ("corr leads spend", "CORR([monthly_spend], [monthly_leads])", "real", "n0.000;-0.000"),
    ("Selected Metric", f"CASE {PARAM}\n" + "\n".join(f"WHEN '{m}' THEN [{m}]" for m in SELECTABLE) + "\nEND", "real", None),
    ("Selected Metric Label", f"CASE {PARAM}\n"
     "WHEN 'CTR' THEN STR(ROUND([CTR] * 100, 2)) + '%'\n"
     "WHEN 'CPC' THEN STR(ROUND([CPC], 2))\n"
     "WHEN 'CPL' THEN STR(ROUND([CPL], 2))\n"
     "WHEN 'ROMI' THEN STR(ROUND([ROMI] * 100, 2)) + '%'\n"
     "WHEN 'Clicks to Leads Conversion' THEN STR(ROUND([Clicks to Leads Conversion] * 100, 2)) + '%'\n"
     "WHEN 'Reach to Leads Conversion' THEN STR(ROUND([Reach to Leads Conversion] * 100, 4)) + '%'\n"
     "END", "string", None),
]
NAME = {c[0]: f"Calculation_{100 + i}" for i, c in enumerate(CALCS)}
REMOTE_TYPE = {"date": 133, "string": 129, "integer": 20}
AGG = {"date": "Year", "string": "Count", "integer": "Sum"}


def uid(s):
    return "{" + str(uuid.uuid5(uuid.NAMESPACE_URL, "marketing-ads-dashboard/" + s)).upper() + "}"


def formula(f):
    for cap, name in NAME.items():
        f = f.replace(f"[{cap}]", f"[{name}]")
    return f


def param_column():
    default = '"CPL"'
    members = "".join("<member value=" + q(f'"{m}"') + "/>" for m in SELECTABLE)
    return ("<column caption='Select Metric' datatype='string' name='[Parameter 1]' param-domain-type='list' role='measure' "
            f"type='nominal' value={q(default)}><calculation class='tableau' formula={q(default)}/><members>{members}</members></column>")


def opt(attr, value):
    return f" {attr}={q(value)}" if value else ""


def raw_column(name):
    n, t, cap, fmt = next(r for r in RAW if r[0] == name)
    role, kind = {"date": ("dimension", "ordinal"), "string": ("dimension", "nominal"), "integer": ("measure", "quantitative")}[t]
    return f"<column{opt('caption', cap)} datatype='{t}'{opt('default-format', fmt)} name='[{n}]' role='{role}' type='{kind}'/>"


def calc_column(cap):
    _, f, t, fmt = next(c for c in CALCS if c[0] == cap)
    kind = "nominal" if t == "string" else "quantitative"
    text = q(formula(f), {"\n": "&#10;"})
    return (f"<column caption={q(cap)} datatype='{t}'{opt('default-format', fmt)} name='[{NAME[cap]}]' "
            f"role='measure' type='{kind}'><calculation class='tableau' formula={text}/></column>")


def datasource():
    relation = f"<relation connection='{CONN}' name='Extract' table='[Extract].[Extract]' type='table'/>"
    meta = "".join(
        f"<metadata-record class='column'><remote-name>{n}</remote-name><remote-type>{REMOTE_TYPE[t]}</remote-type>"
        f"<local-name>[{n}]</local-name><parent-name>[Extract]</parent-name><remote-alias>{n}</remote-alias><ordinal>{i}</ordinal>"
        f"<local-type>{t}</local-type><aggregation>{AGG[t]}</aggregation><contains-null>true</contains-null>"
        f"<object-id>[{OBJ}]</object-id></metadata-record>"
        for i, (n, t, _, _) in enumerate(RAW))
    named = (f"<connection authentication='auth-none' class='hyper' dbname='{HYPER}' default-settings='yes' schema='Extract' "
             "server='' sslmode='' tablename='Extract' username='tableau_internal_user'/>")
    colors = "".join(f"<map to='{c}'><bucket>&quot;{s}&quot;</bucket></map>" for s, c in SOURCE_COLOR.items())
    return (f"<datasource caption='dataset' inline='true' name='{DS}' version='18.1'><connection class='federated'><named-connections>"
            f"<named-connection caption='dataset' name='{CONN}'>{named}</named-connection></named-connections>{relation}"
            f"<metadata-records>{meta}</metadata-records></connection><aliases enabled='yes'/>"
            + "".join(raw_column(r[0]) for r in RAW) + "".join(calc_column(c[0]) for c in CALCS)
            + dim("source")[1]
            + "<layout dim-ordering='alphabetic' measure-ordering='alphabetic' show-structure='true'/>"
            f"<style><style-rule element='mark'><encoding attr='color' field='{dim('source')[0]}' type='palette'>{colors}</encoding></style-rule></style>"
            f"<object-graph><objects><object caption='{TABLE}' id='{OBJ}'><properties context=''>{relation}</properties></object></objects></object-graph>"
            "</datasource>")


def deps(caps):
    """Все поля, от которых зависят поля листа (рекурсивно), и нужен ли параметр."""
    raws, calcs, stack, param = set(), set(), list(caps), False
    while stack:
        c = stack.pop()
        if c not in NAME:
            raws.add(c)
        elif c not in calcs:
            calcs.add(c)
            f = next(x[1] for x in CALCS if x[0] == c)
            param |= PARAM in f
            stack += [n for n in list(NAME) + [r[0] for r in RAW] if f"[{n}]" in f]
    return sorted(raws), sorted(calcs), param


def instance(cap):
    """Имя и определение поля на листе: SUM для сырых, AGG для вычисляемых."""
    if cap not in NAME:
        ref = f"[sum:{cap}:qk]"
        return ref, f"<column-instance column='[{cap}]' derivation='Sum' name='{ref}' pivot='key' type='quantitative'/>"
    text = next(c[2] for c in CALCS if c[0] == cap) == "string"
    ref = f"[usr:{NAME[cap]}:{'nk' if text else 'qk'}]"
    return ref, (f"<column-instance column='[{NAME[cap]}]' derivation='User' name='{ref}' pivot='key' "
                 f"type='{'nominal' if text else 'quantitative'}'/>")


# Тёмная тема. Facebook и Google одинаковы на всех листах, для Spend и Leads взяты другие цвета, чтобы не путать
WHITE, MUTED, LINE, PAGE = "#ffffff", "#e3e7f2", "#2a2f42", "#0f111a"
TIP_NAME, TIP_VALUE = "#666666", "#191919"  # всплывающая подсказка остаётся на белом фоне
SOURCE_COLOR = {"Facebook": "#1fb6ff", "Google": "#ff8a1f"}
SPEND, LEADS = "#d04bff", "#39ffb0"
RANK_GRADIENT = ("#8a4bff", "#d04bff", "#ff2ea6")
KPI_COLOR = ("#d04bff", "#ff4fb0", "#ff8a1f", "#ffe14d", "#39ffb0", "#1fb6ff")
CONTROL = "#262c40"  # фон выпадающих списков

DASH = "Marketing Performance Dashboard"
SCATTER, TREND, SPEND_LEADS, RANKING, CORR_SHEET = (
    "Campaign Efficiency Analysis", "Metric Trend", "Spend vs Leads Analysis", "Campaign Ranking", "Correlation")
KPIS = [("Spend", "total_spend"), ("Impressions", "total_impressions"), ("Clicks", "total_clicks"), ("Leads", "total_leads")]
KPIS += [(m, m) for m in ("CTR", "CPC", "CPL", "CPM", "ROMI")]
# Поле, способ (derivation), имя на листе, подпись фильтра на дашборде
FILTERS = [("ad_date", "MY", "Period (month, year)"), ("source", "None", "Source"), ("campaign_name", "None", "Campaign"),
           ("adset_name", "None", "Ad set"), ("utm_campaign", "None", "UTM campaign")]
DERIVED = {"None": ("none", "nk", "nominal"), "MY": ("my", "ok", "ordinal"), "Month-Trunc": ("tmn", "qk", "quantitative")}


def dim(field, how="None"):
    """Имя и определение измерения на листе: как есть, месяц с годом (MY) или начало месяца."""
    short, suffix, kind = DERIVED[how]
    ref = f"[{short}:{field}:{suffix}]"
    return ref, f"<column-instance column='[{field}]' derivation='{how}' name='{ref}' pivot='key' type='{kind}'/>"


def full(inst):
    return f"[{DS}].{inst[0]}"


def text(*runs):
    """Текст из кусков (строка, атрибуты). Поле вставляется как <[источник].[поле]>, перенос строки как Æ."""
    return "<formatted-text>" + "".join(
        "<run>\u00c6&#10;</run>" if t == "\n" else f"<run{''.join(f' {k}={q(str(v))}' for k, v in a.items())}>{escape(t)}</run>"
        for t, a in runs) + "</formatted-text>"


def rule(element, *formats):
    """formats: (attr, value) или (attr, value, поле, полка)."""
    body = "".join(f"<format attr='{f[0]}'" + (" class='0'" if len(f) > 3 else "") + (f" field={q(f[2])}" if len(f) > 2 else "")
                   + (f" scope='{f[3]}'" if len(f) > 3 else "") + f" value={q(f[1])}/>" for f in formats)
    return f"<style-rule element='{element}'>{body}</style-rule>"


def pane(mark, encodings=(), label="", tooltip="", formats=(), extra=""):
    enc = "".join(f"<{tag} column='{full(i)}'/>" for tag, i in encodings)
    return (f"<pane{extra} selection-relaxation-option='selection-relaxation-allow'><view><breakdown value='auto'/></view><mark class='{mark}'/>"
            + (f"<encodings>{enc}</encodings>" if enc else "")
            + (f"<customized-tooltip>{tooltip}</customized-tooltip>" if tooltip else "")
            + (f"<customized-label>{label}</customized-label>" if label else "")
            + (f"<style>{rule('mark', *formats)}</style>" if formats else "") + "</pane>")


def filters_xml():
    """Общие фильтры. context='true': иначе FIXED в monthly_spend и monthly_leads их не учтёт и корреляция не изменится."""
    return "".join(
        f"<filter class='categorical' column='{full(dim(f, how))}' context='true' filter-group='{i}'>"
        f"<groupfilter function='level-members' level='{dim(f, how)[0]}' user:ui-enumeration='all' user:ui-marker='enumerate'/></filter>"
        for i, (f, how, _) in enumerate(FILTERS, 2))


def view_deps(caps, instances, param):
    raws, calcs, uses_param = deps(caps)
    pdep = f"<datasource-dependencies datasource='Parameters'>{param_column()}</datasource-dependencies>" if param or uses_param else ""
    body = [raw_column(r) for r in raws] + [calc_column(c) for c in calcs] + sorted({i[1] for i in instances})
    head = (f"<datasources><datasource caption='dataset' name='{DS}'/>" + ("<datasource name='Parameters'/>" if pdep else "") + "</datasources>")
    return head + pdep + f"<datasource-dependencies datasource='{DS}'>{''.join(body)}</datasource-dependencies>"


def merge(style):
    """Tableau ждёт по одному style-rule на элемент: собирает повторы вместе."""
    rules = {}
    for element, body in re.findall(r"<style-rule element='([^']+)'>(.*?)</style-rule>", style):
        rules[element] = rules.get(element, "") + body
    return "".join(f"<style-rule element='{e}'>{b}</style-rule>" for e, b in rules.items())


THEME = "".join([
    rule("worksheet", ("color", WHITE), ("font-size", "10"), ("font-weight", "bold")), rule("table", ("background-color", PAGE)),
    rule("gridline", ("stroke-color", LINE)), rule("zeroline", ("stroke-color", LINE)),
    rule("header", ("color", WHITE)),
    rule("axis", ("tick-color", LINE), ("stroke-color", LINE)),
    rule("table-div", ("line-visibility", "off")), rule("header-div", ("line-visibility", "off")), rule("pane", ("border-style", "none")),
])


def sheet(name, title, measures, panes, dims=(), rows="", cols="", style="", sort=""):
    """measures: поля для расчёта, dims: определения измерений. Общие фильтры добавляются на каждый лист."""
    flt = [dim(f, how) for f, how, _ in FILTERS]
    caps = list(measures) + [f for f, _, _ in FILTERS]
    slices = "".join(f"<column>{full(i)}</column>" for i in flt)
    return (f"<worksheet name={q(name)}><layout-options><title>{title}</title></layout-options><table><view>"
            + view_deps(caps, [instance(m) for m in measures] + list(dims) + flt, PARAM in title)
            + f"{filters_xml()}{sort}<slices>{slices}</slices><aggregation value='true'/></view>"
            f"<style>{merge(style + THEME)}</style><panes>{panes}</panes><rows>{rows}</rows><cols>{cols}</cols></table>"
            f"<simple-id uuid='{uid('sheet/' + name)}'/></worksheet>")


H1 = {"bold": "true", "fontsize": 14, "fontcolor": WHITE}
SUB = {"bold": "true", "fontsize": 10, "fontcolor": MUTED}
NAMECOL, VALCOL = {"fontcolor": TIP_NAME}, {"bold": "true", "fontcolor": TIP_VALUE}
METRIC = f"<{PARAM}>"
BR = ("\n", {})


def number_sheet(name, caption, cap, size, color=WHITE):
    """Карточка с одним числом: подпись в заголовке листа, значение в тексте."""
    i = instance(cap)
    look = {"bold": "true", "fontsize": size, "fontcolor": color, "fontalignment": 1}
    return sheet(name, text((caption, {"bold": "true", "fontsize": 11, "fontcolor": WHITE, "fontalignment": 1})), [cap],
                 pane("Text", [("text", i)], label=text((f"<{full(i)}>", look)),
                      tooltip=text((f"{caption}: ", NAMECOL), (f"<{full(i)}>", VALCOL)), formats=[("mark-labels-show", "true")]),
                 style=rule("cell", ("text-align", "center"), ("vertical-align", "center"), ("font-size", str(size)), ("font-weight", "bold"), ("color", color)))


def tip(*pairs):
    runs = []
    for label, i in pairs:
        runs += ([BR] if runs else []) + [(label + ": ", NAMECOL), (f"<{full(i)}>", VALCOL)]
    return text(*runs)


def gradient(metric):
    colors = "".join(f"<color>{c}</color>" for c in RANK_GRADIENT)
    return (f"<style-rule element='mark'><encoding attr='color' field='{full(metric)}' type='custom-interpolated'>"
            f"<color-palette custom='true' name='' type='ordered-sequential'>{colors}</color-palette></encoding></style-rule>"
            "<style-rule element='worksheet'><format attr='display-field-labels' scope='rows' value='false'/></style-rule>")


def chart_sheets():
    month, src, camp = dim("ad_date", "Month-Trunc"), dim("source"), dim("campaign_name")
    spend, leads = instance("total_spend"), instance("total_leads")
    metric, label = instance("Selected Metric"), instance("Selected Metric Label")
    months = [("text-format", "*mmm yyyy", full(month))]
    no_date_title = ("title", "", full(month), "cols")
    tip_metric = (METRIC, label)

    yield sheet(
        SPEND_LEADS,
        text(("Spend vs Leads Analysis", H1), BR, ("Spend", {**SUB, "bold": "true", "fontcolor": SPEND}), (" (bars) and ", SUB),
             ("Leads", {**SUB, "bold": "true", "fontcolor": LEADS}), (" (line) by month", SUB)),
        ["total_spend", "total_leads"],
        pane("Automatic")
        + pane("Bar", tooltip=tip(("Month", month), ("Spend", spend)), formats=[("mark-color", SPEND)], extra=f" id='1' y-axis-name='{full(spend)}'")
        + pane("Line", tooltip=tip(("Month", month), ("Leads", leads)), formats=[("mark-color", LEADS)], extra=f" id='2' y-axis-name='{full(leads)}'"),
        dims=[month], rows=f"({full(spend)} + {full(leads)})", cols=full(month),
        # fold='true' накладывает вторую ось на первую, без него получаются два графика друг под другом
        style=f"<style-rule element='axis'><encoding attr='space' class='0' field='{full(leads)}' field-type='quantitative' fold='true' "
              "scope='rows' type='space'/></style-rule>"
        + rule("axis", ("title", "Spend", full(spend), "rows"), ("title", "Leads", full(leads), "rows"), no_date_title) + rule("label", *months))

    yield sheet(
        TREND, text(("Metric Trend: ", H1), (METRIC, H1), BR, ("by month, Facebook and Google separately", SUB)),
        ["Selected Metric", "Selected Metric Label"],
        pane("Line", [("color", src), ("text", label)], label=text((f"<{full(label)}>", {"bold": "true", "fontsize": 9, "fontcolor": WHITE})),
             tooltip=tip(("Month", month), ("Source", src), tip_metric),
             formats=[("mark-labels-show", "true"), ("mark-labels-cull", "true"), ("mark-labels-mode", "line-ends"), ("mark-labels-line-first", "false"), ("mark-labels-line-last", "true")]),
        dims=[month, src], rows=full(metric), cols=full(month),
        style=rule("axis", ("title", "Selected Metric", full(metric), "rows"), no_date_title) + rule("label", *months))

    yield sheet(
        RANKING, text(("Campaign Ranking: ", H1), (METRIC, H1), BR, ("highest value first", SUB)),
        ["Selected Metric", "Selected Metric Label"],
        pane("Bar", [("color", metric), ("text", label)], label=text((f"<{full(label)}>", {"bold": "true", "fontsize": 10, "fontcolor": WHITE})), tooltip=tip(("Campaign", camp), tip_metric),
             formats=[("mark-labels-show", "true"), ("mark-labels-cull", "false")]),
        dims=[camp], rows=full(camp), cols=full(metric),
        style=rule("axis", ("title", "Selected Metric", full(metric), "cols")) + gradient(metric),
        sort=f"<computed-sort column='{full(camp)}' direction='DESC' using='{full(metric)}'/>")

    yield sheet(
        SCATTER, text(("Campaign Efficiency Analysis: Spend vs ", H1), (METRIC, H1), BR,
                      ("Point size = Leads. Click a campaign to filter Metric Trend and Spend vs Leads", SUB)),
        ["total_spend", "total_leads", "Selected Metric", "Selected Metric Label"],
        pane("Circle", [("color", src), ("size", leads), ("lod", camp), ("text", camp), ("tooltip", label)],
             label=text((f"<{full(camp)}>", {"bold": "true", "fontsize": 9, "fontcolor": WHITE})),
             tooltip=tip(("Campaign", camp), ("Source", src), ("Spend", spend), tip_metric, ("Leads", leads)),
             formats=[("mark-labels-show", "true"), ("mark-labels-cull", "true"), ("mark-transparency", "200"), ("has-stroke", "true"),
                      ("stroke-color", PAGE)]),
        dims=[src, camp], rows=full(metric), cols=full(spend),
        style=rule("axis", ("title", "Spend", full(spend), "cols"), ("title", "Selected Metric", full(metric), "rows")))


WIDTH, HEIGHT = 1300, 1060


def dashboard():
    ids = iter(range(1, 1000))
    def zone(x, y, w, h, attrs="", inner="", *look):
        """Координаты в пикселях, в файле доли от 100000."""
        style = "".join(f"<format attr='{k}' value='{v}'/>" for k, v in look)
        return (f"<zone h='{round(h * 100000 / HEIGHT)}' id='{next(ids)}' w='{round(w * 100000 / WIDTH)}' "
                f"x='{round(x * 100000 / WIDTH)}' y='{round(y * 100000 / HEIGHT)}'{attrs}>{inner}"
                + (f"<zone-style>{style}</zone-style>" if style else "") + "</zone>")
    card = [("border-color", LINE), ("border-style", "solid"), ("border-width", "1"), ("background-color", PAGE), ("margin", "4")]
    plain = [("border-color", "#000000"), ("border-style", "none"), ("border-width", "0"), ("margin", "4")]
    fit = "<layout-cache type-h='scalable' type-w='scalable'/>"
    put = lambda name, *box, border=LINE: zone(*box, f" name={q(name)}", fit, ("border-color", border), *card[1:])
    row = lambda x, y, w, h, inner, fixed="", even="": zone(x, y, w, h, f"{fixed} {even} param='horz' type-v2='layout-flow'", inner, *plain[:3], ("margin", "0"))
    fixed = lambda px: f" fixed-size='{px}' is-fixed='true'"
    small = {"fontsize": 9, "fontcolor": MUTED}
    L, W = 8, WIDTH - 16

    head = zone(L, 8, W, 60, fixed(60) + " forceUpdate='true' type-v2='text'",
                text((" ".join(DASH.upper()).replace("   ", "     "), {"bold": "true", "fontsize": 20, "fontcolor": WHITE, "fontalignment": 1}), BR,
                     ("Facebook Ads and Google Ads. Spend, traffic, leads and campaign efficiency", {"bold": "true", "fontsize": 11, "fontcolor": MUTED, "fontalignment": 1})), *plain)
    cell = W / (len(FILTERS) + 2)
    controls = "".join(
        zone(L + n * cell, 68, cell, 62, f" custom-title='true' mode='checkdropdown' name={q(SPEND_LEADS)} param='{full(dim(f, how))}' type-v2='filter'",
             text((title, small)), *plain) for n, (f, how, title) in enumerate(FILTERS))
    controls += zone(L + 5 * cell, 68, cell, 62, f" custom-title='true' mode='compact' param='{PARAM}' type-v2='paramctrl'", text(("Select Metric", small)), *plain)
    controls += zone(L + 6 * cell, 68, cell, 62, f" name={q(SCATTER)} param='{full(dim('source'))}' type-v2='color'", "", *plain)
    kpi = W / len(KPIS)
    cards = "".join(put(f"KPI {n}", L + i * kpi, 130, kpi, 86, border=KPI_COLOR[i % len(KPI_COLOR)]) for i, (n, _) in enumerate(KPIS))
    top = put(SPEND_LEADS, L, 216, W / 2, 396) + put(TREND, L + W / 2, 216, W / 2, 396)
    low = put(RANKING, L, 612, W / 2, 440) + put(SCATTER, L + W / 2, 612, W / 2, 440)
    even = "layout-strategy-id='distribute-evenly'"
    body = (head + row(L, 68, W, 62, controls, fixed(62), even) + row(L, 130, W, 86, cards, fixed(86), even)
            + row(L, 216, W, 396, top, "", even) + row(L, 612, W, 440, low, "", even))
    tree = zone(0, 0, WIDTH, HEIGHT, " type-v2='layout-basic'", zone(L, 8, W, HEIGHT - 16, " param='vert' type-v2='layout-flow'", body),
                ("background-color", PAGE))
    floating = put(CORR_SHEET, L + W / 2 - 204, 222, 194, 66)  # поверх графика Spend vs Leads

    flt = [dim(f, how) for f, how, _ in FILTERS]
    dep = view_deps([f for f, _, _ in FILTERS], flt, True)
    look = "".join(rule(e, ("color", c), ("font-weight", "bold"), ("font-size", "10")) for e, c in (("quick-filter-title", WHITE), ("parameter-ctrl-title", WHITE), ("legend-title", WHITE), ("legend", WHITE)))
    look += "".join(rule(e, ("color", WHITE), ("background-color", CONTROL)) for e in ("quick-filter", "parameter-ctrl"))
    look += rule("table", ("background-color", PAGE))
    return (f"<dashboard name={q(DASH)}><style>{look}</style><size maxheight='{HEIGHT}' maxwidth='{WIDTH}' minheight='{HEIGHT}' minwidth='{WIDTH}'/>"
            f"{dep}<zones>{tree}{floating}</zones><simple-id uuid='{uid('dashboard')}'/></dashboard>")


def action(names):
    """Клик по кампании на scatter фильтрует только Metric Trend и Spend vs Leads Analysis."""
    others = ",".join(n for n in names if n not in (TREND, SPEND_LEADS))
    link = f"tsl:{quote(DASH)}?{quote(f'[{DS}].[campaign_name]')}~s0=<[campaign_name]~na>"
    return ("<actions><action caption='Filter by campaign' name='[Action1]'><activation auto-clear='true' type='on-select'/>"
            f"<source dashboard={q(DASH)} type='sheet' worksheet={q(SCATTER)}/>"
            f"<link caption='Filter by campaign' delimiter=',' escape='\\' expression={q(link)} include-null='true' multi-select='true' url-escape='true'/>"
            f"<command command='tsc:tsl-filter'><param name='exclude' value={q(others)}/><param name='target' value={q(DASH)}/></command></action></actions>")


def window(name):
    top = "".join(f"<strip size='2147483647'><card type='{t}'/></strip>" for t in ("columns", "rows", "title"))
    return (f"<window class='worksheet' name={q(name)}><cards>"
            "<edge name='left'><strip size='160'><card type='pages'/><card type='filters'/><card type='marks'/></strip></edge>"
            f"<edge name='top'>{top}</edge><edge name='right'><strip size='200'><card param='{PARAM}' type='parameter'/></strip></edge>"
            f"</cards><simple-id uuid='{uid('window/' + name)}'/></window>")


def dashboard_window(names):
    points = "".join(f"<viewpoint name={q(n)}><zoom type='entire-view'/></viewpoint>" for n in names)
    return (f"<window class='dashboard' maximized='true' name={q(DASH)}><viewpoints>{points}</viewpoints><active id='-1'/>"
            f"<simple-id uuid='{uid('window/dashboard')}'/></window>")


def build():
    sheets = [number_sheet(f"KPI {n}", n, cap, 17, KPI_COLOR[i % len(KPI_COLOR)]) for i, (n, cap) in enumerate(KPIS)]
    sheets.append(number_sheet(CORR_SHEET, "Correlation by month", "corr leads spend", 15))
    sheets += chart_sheets()
    names = [f"KPI {n}" for n, _ in KPIS] + [CORR_SHEET, SPEND_LEADS, TREND, RANKING, SCATTER]
    # Формат 18.1: в формате 26.3 Tableau Public 2026.3 отклоняет файл из-за внутренней схемы
    features = ("AnimationOnByDefault", "MarkAnimation", "ObjectModelEncapsulateLegacy", "ObjectModelTableType",
                "SchemaViewerObjectModel", "SetMembershipControl", "SheetIdentifierTracking", "SortTagCleanup", "WindowsPersistSimpleIdentifiers")
    return ("<?xml version='1.0' encoding='utf-8' ?>\n"
            "<workbook original-version='18.1' source-build='2026.3.0 (20263.26.1120.1648)' source-platform='win' version='18.1' locale='en_US' "
            "xmlns:user='http://www.tableausoftware.com/xml/user'>\n"
            f"<document-format-change-manifest>{''.join(f'<{x}/>' for x in features)}</document-format-change-manifest>\n"
            "<preferences><preference name='ui.encoding.shelf.height' value='24'/><preference name='ui.shelf.height' value='26'/></preferences>\n"
            "<datasources>"
            f"<datasource hasconnection='false' inline='true' name='Parameters' version='18.1'><aliases enabled='yes'/>{param_column()}</datasource>\n"
            f"{datasource()}</datasources>\n{action(names)}\n<worksheets>{''.join(sheets)}</worksheets>\n<dashboards>{dashboard()}</dashboards>\n"
            f"<windows>{dashboard_window(names)}{''.join(map(window, names))}</windows>\n</workbook>\n")


def write_hyper(csv_path, hyper_path):
    """Копия CSV в формате extract. Возвращает число строк."""
    import tableauhyperapi as h
    sql = {"date": h.SqlType.date(), "string": h.SqlType.text(), "integer": h.SqlType.big_int()}
    conv = {"date": datetime.date.fromisoformat, "string": str, "integer": int}
    with open(csv_path, encoding="utf-8-sig", newline="") as f:
        rows = [[conv[t](r[n]) if r[n] else None for n, t, _, _ in RAW] for r in csv.DictReader(f)]
    table = h.TableDefinition(h.TableName("Extract", "Extract"), [h.TableDefinition.Column(n, sql[t]) for n, t, _, _ in RAW])
    with h.HyperProcess(h.Telemetry.DO_NOT_SEND_USAGE_DATA_TO_TABLEAU, parameters={"log_config": ""}) as hp:
        with h.Connection(hp.endpoint, hyper_path, h.CreateMode.CREATE_AND_REPLACE) as c:
            c.catalog.create_schema("Extract")
            c.catalog.create_table(table)
            with h.Inserter(c, table) as ins:
                ins.add_rows(rows)
                ins.execute()
            return c.execute_scalar_query('select count(*) from "Extract"."Extract"')


def package(csv_path, out):
    with tempfile.TemporaryDirectory() as tmp:
        hyper = os.path.join(tmp, "dataset.hyper")
        n = write_hyper(csv_path, hyper)
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(os.path.splitext(os.path.basename(out))[0] + ".twb", build())
            z.write(hyper, HYPER)
    return n


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--csv", required=True)
    p.add_argument("--out", required=True)
    a = p.parse_args()
    print("строк в extract:", package(a.csv, a.out))
