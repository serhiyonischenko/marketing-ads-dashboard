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
PICTURE, CORR_FRAME = "Image/background.png", "Image/correlation.png"  # рисует tools/make_background.py
NUM, DEC, PCT2, PCT4 = "n#,##0;-#,##0", "n#,##0.00;-#,##0.00", "p0.00%", "p0.0000%"
RAW = [  # поле, тип, подпись, формат
    ("ad_date", "date", "Date", None), ("source", "string", "Source", None), ("campaign_name", "string", "Campaign", None),
    ("adset_name", "string", "Ad Set", None), ("utm_campaign", "string", "UTM Campaign", None),
    ("total_spend", "integer", "Spend", NUM), ("total_impressions", "integer", "Impressions", NUM),
    ("total_reach", "integer", "Reach", NUM), ("total_clicks", "integer", "Clicks", NUM),
    ("total_leads", "integer", "Leads", NUM), ("total_value", "integer", "Value", NUM),
]


def two_digits(value):
    """Число с двумя знаками и запятыми между тысячами: в Tableau нет функции форматирования, а STR отбрасывает нули."""
    cents = f"INT(ROUND({value} * 100, 0))"
    whole = f"REGEXP_REPLACE(STR(INT({cents} / 100)), '(\\d)(?=(\\d{{3}})+$)', '$1,')"
    return f"{whole} + '.' + RIGHT('0' + STR({cents} % 100), 2)"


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
     f"WHEN 'CTR' THEN {two_digits('[CTR] * 100')} + '%'\n"
     f"WHEN 'CPC' THEN {two_digits('[CPC]')}\n"
     f"WHEN 'CPL' THEN {two_digits('[CPL]')}\n"
     f"WHEN 'ROMI' THEN {two_digits('[ROMI] * 100')} + '%'\n"
     f"WHEN 'Clicks to Leads Conversion' THEN {two_digits('[Clicks to Leads Conversion] * 100')} + '%'\n"
     "WHEN 'Reach to Leads Conversion' THEN STR(ROUND([Reach to Leads Conversion] * 100, 4)) + '%'\n"
     "END", "string", None),
    ("Metric Rank", "RANK([Selected Metric])", "integer", None),  # цвет столбцов в рейтинге
    # Одна ось не умеет показывать и деньги, и проценты, поэтому у каждого вида метрик своя ось с нужным форматом
    ("Selected Metric (number)", f"IF {PARAM} = 'CPC' OR {PARAM} = 'CPL' THEN [Selected Metric] END", "real", None),
    ("Selected Metric (percent)", f"IF {PARAM} <> 'CPC' AND {PARAM} <> 'CPL' THEN [Selected Metric] END", "real", "p0.0##%"),
    # По двум месяцам корреляция всегда ровно 1 или -1, вывод делать нельзя
    ("Correlation Answer", "IF ISNULL([corr leads spend]) OR COUNTD(DATETRUNC('month', [ad_date])) < 3 THEN 'Not enough months'\n"
     "ELSEIF [corr leads spend] >= 0.7 THEN 'Strong link: more spend, more leads'\n"
     "ELSEIF [corr leads spend] >= 0.4 THEN 'Moderate link: more spend, more leads'\n"
     "ELSEIF [corr leads spend] > -0.4 THEN 'Weak link: spend does not explain leads'\n"
     "ELSE 'Inverse link: more spend, fewer leads' END", "string", None),
    # Для фильтра по месяцам: понятное имя вместо «Month, Year of Date»
    ("Month", "DATE(DATETRUNC('month', [ad_date]))", "date", "*mmmm yyyy"),
]
DIMENSIONS = {"Month"}
TABLE_CALC = {"Metric Rank": "<table-calc ordering-type='Columns'/>"}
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
    role = "measure"
    if cap in DIMENSIONS:
        role, kind = "dimension", "ordinal"
    return (f"<column caption={q(cap)} datatype='{t}'{opt('default-format', fmt)} name='[{NAME[cap]}]' "
            f"role='{role}' type='{kind}'><calculation class='tableau' formula={text}>{TABLE_CALC.get(cap, '')}</calculation></column>")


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
                 f"type='{'nominal' if text else 'quantitative'}'" + (f">{TABLE_CALC[cap]}</column-instance>" if cap in TABLE_CALC else "/>"))


# Тёмная тема. Facebook и Google одинаковы на всех листах, для Spend и Leads взяты другие цвета, чтобы не путать
WHITE, MUTED, LINE, PAGE = "#ffffff", "#e3e7f2", "#2a2f42", "#0f111a"
TIP_NAME, TIP_VALUE = "#666666", "#191919"  # всплывающая подсказка остаётся на белом фоне
SOURCE_COLOR = {"Facebook": "#1fb6ff", "Google": "#ff8a1f"}
SPEND, LEADS = "#d04bff", "#39ffb0"
RANK_GRADIENT = ("#c23dff", "#ff2ea6", "#ff6b6b", "#ffe14d", "#39ffb0")  # от первого места к последнему
SPEND_GRADIENT = ("#6a3dff", "#b84dff", "#ff2ea6", "#ff7ac6")  # от меньших трат к большим
CONTROL = "#2a1b5e"  # подложка фильтров
KPI_COLOR = ("#d04bff", "#ff4fb0", "#ff7070", "#ffe14d", "#39ffb0", "#a594ff")  # без цветов Facebook и Google

BOLD = {"bold": "true", "fontname": "Tableau Bold"}
DASH = "Marketing Performance Dashboard"
SCATTER, TREND, SPEND_LEADS, RANKING, CORR_SHEET = (
    "Campaign Efficiency Analysis", "Metric Trend", "Spend vs Leads Analysis", "Campaign Ranking", "Correlation")
KPIS = [("Spend", "total_spend"), ("Impressions", "total_impressions"), ("Clicks", "total_clicks"), ("Leads", "total_leads")]
KPIS += [(m, m) for m in ("CTR", "CPC", "CPL", "CPM", "ROMI")]
FILTERS = [("Month", "None"), ("source", "None"), ("campaign_name", "None"), ("adset_name", "None"), ("utm_campaign", "None")]  # поле, derivation
DERIVED = {"None": ("none", "nk", "nominal"), "Month-Trunc": ("tmn", "qk", "quantitative")}


def dim(field, how="None"):
    """Имя и определение измерения на листе: как есть или начало месяца."""
    short, suffix, kind = DERIVED[how]
    if field in DIMENSIONS:
        field, suffix, kind = NAME[field], "ok", "ordinal"
    ref = f"[{short}:{field}:{suffix}]"
    return ref, f"<column-instance column='[{field}]' derivation='{how}' name='{ref}' pivot='key' type='{kind}'/>"


def full(inst):
    return f"[{DS}].{inst[0]}"


def text(*runs):
    """Текст из кусков (строка, атрибуты). Поле вставляется как <[источник].[поле]>, перенос строки как Æ."""
    return "<formatted-text>" + "".join(
        f"<run{''.join(f' {k}={q(str(v))}' for k, v in a.items())}>" + ("\u00c6&#10;" if t == "\n" else escape(t)) + "</run>"
        for t, a in runs) + "</formatted-text>"


def rule(element, *formats):
    """formats: (attr, value), (attr, value, поле) или (attr, value, поле, полка[, номер оси])."""
    body = "".join(f"<format attr='{f[0]}'" + (f" class='{f[4] if len(f) > 4 else 0}'" if len(f) > 3 else "") + (f" field={q(f[2])}" if len(f) > 2 else "")
                   + (f" scope='{f[3]}'" if len(f) > 3 else "") + f" value={q(f[1])}/>" for f in formats)
    return f"<style-rule element='{element}'>{body}</style-rule>"


def pane(mark, encodings=(), label="", tooltip="", formats=(), extra="", sizing=""):
    enc = "".join(f"<{tag} column='{full(i)}'/>" for tag, i in encodings)
    return (f"<pane{extra} selection-relaxation-option='selection-relaxation-allow'><view><breakdown value='auto'/></view><mark class='{mark}'/>{sizing}"
            + (f"<encodings>{enc}</encodings>" if enc else "")
            + (f"<customized-tooltip>{tooltip}</customized-tooltip>" if tooltip else "")
            + (f"<customized-label>{label}</customized-label>" if label else "")
            + (f"<style>{rule('mark', *formats)}</style>" if formats else "") + "</pane>")


def filters_xml():
    """Общие фильтры. context='true': иначе FIXED в monthly_spend и monthly_leads их не учтёт и корреляция не изменится.
    Номера с 3: у фильтра с filter-group 2 Tableau теряет имя источника, и на сайте он действует только на один лист."""
    return "".join(
        f"<filter class='categorical' column='{full(dim(f, how))}' context='true' filter-group='{i}'>"
        f"<groupfilter function='level-members' level='{dim(f, how)[0]}' user:ui-enumeration='all' user:ui-marker='enumerate'/></filter>"
        for i, (f, how) in enumerate(FILTERS, 3))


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
    rule("worksheet", ("color", WHITE), ("font-size", "10"), ("font-weight", "bold"), ("show-null-value-warning", "false")),
    rule("gridline", ("stroke-color", LINE)), rule("zeroline", ("stroke-color", LINE)),
    rule("header", ("color", WHITE)),
    rule("axis", ("tick-color", LINE), ("stroke-color", LINE)),
    rule("table-div", ("line-visibility", "off")), rule("header-div", ("line-visibility", "off")), rule("pane", ("border-style", "none")),
])


def sheet(name, title, measures, panes, dims=(), rows="", cols="", style="", sort=""):
    """measures: поля для расчёта, dims: определения измерений. Общие фильтры добавляются на каждый лист."""
    flt = [dim(f, how) for f, how in FILTERS]
    caps = list(measures) + [f for f, _ in FILTERS]
    slices = "".join(f"<column>{full(i)}</column>" for i in flt)
    return (f"<worksheet name={q(name)}><layout-options><title>{title}</title></layout-options><table><view>"
            + view_deps(caps, [instance(m) for m in measures] + list(dims) + flt, PARAM in title)
            + f"{filters_xml()}{sort}<slices>{slices}</slices><aggregation value='true'/></view>"
            f"<style>{merge(style + THEME + ''.join(rule(e, ('background-color', card_fill(name))) for e in ('table', 'title')))}</style><panes>{panes}</panes><rows>{rows}</rows><cols>{cols}</cols></table>"
            f"<simple-id uuid='{uid('sheet/' + name)}'/></worksheet>")


H1 = {**BOLD, "fontsize": 14, "fontcolor": WHITE}
SUB = {**BOLD, "fontsize": 10, "fontcolor": MUTED}
NAMECOL, VALCOL = {"fontcolor": TIP_NAME}, {**BOLD, "fontcolor": TIP_VALUE}
METRIC = f"<{PARAM}>"
BR = ("\n", {})
CENTER_BR = ("\n", {"fontalignment": 1})  # без выравнивания на самом переносе вторая строка уходит влево


def number_sheet(name, caption, cap, size, color=WHITE, note=None, hint=""):
    """Карточка с одним числом. Пояснение стоит в заголовке: число и текст в одной ячейке Tableau Public показывает как ####."""
    i = instance(cap)
    look = {**BOLD, "fontsize": size, "fontcolor": color, "fontalignment": 1}
    title = [(caption, {**look, "fontsize": 11, "fontcolor": WHITE})]
    if note:
        title += [CENTER_BR, (f"<{full(instance(note))}>", {**look, "fontsize": 8, "fontcolor": WHITE})]
    return sheet(name, text(*title), [cap] + ([note] if note else []),
                 pane("Text", [("text", i)] + ([("lod", instance(note))] if note else []), label=text((f"<{full(i)}>", look)),
                      tooltip=text((f"{caption}: ", NAMECOL), (f"<{full(i)}>", VALCOL), *([BR, (hint, NAMECOL)] if hint else [])), formats=[("mark-labels-show", "true")]),
                 style=rule("cell", ("text-align", "center"), ("vertical-align", "center"), ("font-size", str(size)), ("font-weight", "bold"), ("color", color)))


def tip(*pairs):
    runs = []
    for label, i in pairs:
        runs += ([BR] if runs else []) + [(label + ": ", NAMECOL), (f"<{full(i)}>", VALCOL)]
    return text(*runs)


def gradient(i, palette):
    colors = "".join(f"<color>{c}</color>" for c in palette)
    return (f"<style-rule element='mark'><encoding attr='color' field='{full(i)}' type='custom-interpolated'>"
            f"<color-palette custom='true' name='' type='ordered-sequential'>{colors}</color-palette></encoding></style-rule>")


def fold(i, scope, cls, same_scale=False):
    """Накладывает вторую ось на первую. Без fold='true' получаются два графика рядом."""
    return (f"<style-rule element='axis'><encoding attr='space' class='{cls}' field='{full(i)}' field-type='quantitative' fold='true' "
            f"scope='{scope}'{' synchronized=' + q('true') if same_scale else ''} type='space'/></style-rule>")


def chart_sheets():
    month, src, camp = dim("ad_date", "Month-Trunc"), dim("source"), dim("campaign_name")
    spend, leads = instance("total_spend"), instance("total_leads")
    metric, label, rank = instance("Selected Metric"), instance("Selected Metric Label"), instance("Metric Rank")
    months = [("text-format", "*mmm yyyy", full(month))]
    no_date_title = ("title", "", full(month), "cols")
    money, share = instance("Selected Metric (number)"), instance("Selected Metric (percent)")
    two_axes = f"({full(money)} + {full(share)})"
    axis_ids = [f" id='{n}' y-axis-name='{full(i)}'" for n, i in ((1, money), (2, share))]
    no_metric_title = [("title", "", full(i), "rows") for i in (money, share)]
    # Третья часть формата прячет ноль: на неиспользуемой оси он единственная подпись
    axis_formats = [("text-format", '*#,##0;-#,##0;" "', full(money)), ("text-format", '*0.0##%;-0.0##%;" "', full(share))]
    metric_fields = ["Selected Metric", "Selected Metric Label", "Selected Metric (number)", "Selected Metric (percent)"]
    tip_metric = (METRIC, label)
    ranking_tip = tip(("Campaign", camp), tip_metric, ("Spend", spend), ("Leads", leads))

    yield sheet(
        SPEND_LEADS,
        text(("Spend vs Leads Analysis", H1), BR, ("Spend", {**SUB, "fontcolor": SPEND}), (" (bars) and ", SUB),
             ("Leads", {**SUB, "fontcolor": LEADS}), (" (line) by month", SUB), BR,
             ("Correlation does not prove the cause", {**SUB, "fontsize": 9, "bold": "false"}),
             BR, (" ", {**SUB, "fontsize": 4})),  # опускает график, чтобы карточка корреляции не закрывала подпись оси
        ["total_spend", "total_leads"],
        pane("Automatic")
        + pane("Bar", [("color", spend)], tooltip=tip(("Month", month), ("Spend", spend)), formats=[("has-stroke", "false")],
               # столбец шириной 24 дня по центру своей даты, иначе линия Leads стоит на его левом краю
               sizing="<mark-sizing custom-mark-size-in-axis-units='24' mark-alignment='mark-alignment-center' "
                      "mark-sizing-setting='marks-scaling-off' use-custom-mark-size='true'/>", extra=f" id='1' y-axis-name='{full(spend)}'")
        + pane("Line", tooltip=tip(("Month", month), ("Leads", leads)), formats=[("mark-color", LEADS), ("size", "2"), ("mark-markers-mode", "all")], extra=f" id='2' y-axis-name='{full(leads)}'"),
        dims=[month], rows=f"({full(spend)} + {full(leads)})", cols=full(month),
        style=fold(leads, "rows", 0) + gradient(spend, SPEND_GRADIENT)
        + rule("axis", ("title", "Spend", full(spend), "rows"), ("title", "Leads", full(leads), "rows"), no_date_title) + rule("label", *months))

    yield sheet(
        TREND, text(("Metric Trend: ", H1), (METRIC, H1), BR, ("Facebook", {**SUB, "fontcolor": SOURCE_COLOR["Facebook"]}), (" and ", SUB),
                    ("Google", {**SUB, "fontcolor": SOURCE_COLOR["Google"]}), (" by month. No point = no data or no leads", SUB)),
        metric_fields,
        pane("Automatic") + "".join(
            pane("Line", [("color", src), ("text", label)], label=text((f"<{full(label)}>", {**BOLD, "fontsize": 9, "fontcolor": WHITE})),
                 tooltip=tip(("Month", month), ("Source", src), tip_metric), extra=axis,
                 formats=[("size", "2"), ("mark-markers-mode", "all"), ("mark-labels-show", "true"), ("mark-labels-cull", "true"),
                          ("mark-labels-mode", "line-ends"), ("mark-labels-line-first", "false"), ("mark-labels-line-last", "true")]) for axis in axis_ids),
        dims=[month, src], rows=two_axes, cols=full(month),
        style=fold(share, "rows", 0) + rule("axis", *no_metric_title, no_date_title) + rule("label", *months, *axis_formats))

    yield sheet(
        RANKING, text(("Campaign Ranking: ", H1), (METRIC, H1), BR, ("Highest value first. For CPL and CPC high means expensive", SUB)),
        ["Selected Metric", "Selected Metric Label", "Metric Rank", "total_spend", "total_leads"],
        pane("Automatic")
        + pane("Bar", [("color", rank), ("text", label), ("tooltip", spend), ("tooltip", leads)], tooltip=ranking_tip,
               # подпись у полосы, пробелы отодвигают её за круг
               label=text((f"\u00a0\u00a0\u00a0\u00a0<{full(label)}>", {**BOLD, "fontsize": 11, "fontcolor": WHITE})),
               formats=[("size", "0.45"), ("has-stroke", "false"), ("mark-labels-show", "true"), ("mark-labels-cull", "false")], extra=f" id='1' x-axis-name='{full(metric)}'")
        + pane("Circle", [("color", rank), ("tooltip", label), ("tooltip", spend), ("tooltip", leads)], tooltip=ranking_tip, extra=f" id='2' x-axis-name='{full(metric)}' x-index='1'",
               formats=[("size", "1.1"), ("mark-labels-show", "false")]),
        dims=[camp], rows=full(camp), cols=f"({full(metric)} + {full(metric)})",
        # постоянная высота строки: иначе при одной выбранной кампании полоса занимает весь график
        style=fold(metric, "cols", 1, same_scale=True) + gradient(rank, RANK_GRADIENT) + rule("cell", ("height", "29", full(camp)))
        + rule("axis", *[("display", "false", full(metric), "cols", c) for c in (0, 1)])
        + "<style-rule element='worksheet'><format attr='display-field-labels' scope='rows' value='false'/></style-rule>",
        sort=f"<computed-sort column='{full(camp)}' direction='DESC' using='{full(metric)}'/>")

    yield sheet(
        SCATTER, text(("Campaign Efficiency Analysis: Spend vs ", H1), (METRIC, H1), BR,
                      ("Facebook", {**SUB, "fontcolor": SOURCE_COLOR["Facebook"]}), (" and ", SUB), ("Google", {**SUB, "fontcolor": SOURCE_COLOR["Google"]}),
                      (". Point size = Leads. Click a point to filter the charts above", SUB)),
        ["total_spend", "total_leads"] + metric_fields,
        pane("Automatic") + "".join(
            pane("Circle", [("color", src), ("size", leads), ("lod", camp), ("text", camp), ("tooltip", label)],
                 label=text((f"<{full(camp)}>", {**BOLD, "fontsize": 9, "fontcolor": WHITE})),
                 tooltip=tip(("Campaign", camp), ("Source", src), ("Spend", spend), tip_metric, ("Leads", leads)), extra=axis,
                 formats=[("mark-labels-show", "true"), ("mark-labels-cull", "true"), ("size", "2.2"), ("mark-transparency", "225"),
                          ("has-stroke", "true"), ("stroke-color", PAGE)]) for axis in axis_ids),
        dims=[src, camp], rows=two_axes, cols=full(spend),
        style=f"<style-rule element='mark'><encoding attr='size' field='{full(leads)}' max-size='1' min-size='0.25' type='rangesize'/></style-rule>"
        + fold(share, "rows", 0) + rule("axis", ("title", "Spend", full(spend), "cols"), *no_metric_title) + rule("label", *axis_formats))


WIDTH, HEIGHT = 1300, 1060
LEFT, INNER = 8, WIDTH - 16
HEAD, CONTROLS, KPI_ROW, TOP, LOW = (8, 64), (72, 74), (146, 98), (244, 386), (630, 422)  # y и высота рядов


def boxes():
    """Место каждого листа в пикселях и цвет рамки. По этим же числам рисуется фоновая картинка."""
    kpi, half = INNER / len(KPIS), INNER / 2
    out = {f"KPI {n}": (LEFT + i * kpi, KPI_ROW[0], kpi, KPI_ROW[1], KPI_COLOR[i % len(KPI_COLOR)]) for i, (n, _) in enumerate(KPIS)}
    for name, col, (y, h), color in ((SPEND_LEADS, 0, TOP, "#d04bff"), (TREND, 1, TOP, "#a594ff"), (RANKING, 0, LOW, "#ff4fb0"), (SCATTER, 1, LOW, "#39ffb0")):
        out[name] = (LEFT + col * half, y, half, h, color)
    out[CORR_SHEET] = (LEFT + half - 286, TOP[0] + 7, 268, 87, "#ffe14d")
    return out


def card_fill(name):
    """Непрозрачный фон листа: белый текст читается и на отдельной вкладке. Карточка на картинке залита тем же цветом."""
    color, k = boxes()[name][4], 0.09 if name in (SPEND_LEADS, TREND, RANKING, SCATTER) else 0.14
    dark, bright = (14, 16, 28), [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(a + (b - a) * k):02x}" for a, b in zip(dark, bright))


def dashboard():
    ids = iter(range(1, 1000))

    def zone(x, y, w, h, attrs="", inner="", *look):
        """Координаты в пикселях, в файле доли от 100000."""
        style = "".join(f"<format attr='{k}' value='{v}'/>" for k, v in look)
        return (f"<zone h='{round(h * 100000 / HEIGHT)}' id='{next(ids)}' w='{round(w * 100000 / WIDTH)}' "
                f"x='{round(x * 100000 / WIDTH)}' y='{round(y * 100000 / HEIGHT)}'{attrs}>{inner}"
                + (f"<zone-style>{style}</zone-style>" if style else "") + "</zone>")

    def plain(margin):
        return [("border-color", "#000000"), ("border-style", "none"), ("border-width", "0"), ("margin", str(margin))]

    def put(name, margin):
        return zone(*place[name][:4], f" name={q(name)}", "<layout-cache type-h='scalable' type-w='scalable'/>", ("background-color", card_fill(name)), *plain(margin))

    def row(span, inner, fixed=False):
        size = f" fixed-size='{span[1]}' is-fixed='true'" if fixed else ""
        return zone(LEFT, span[0], INNER, span[1], f"{size} layout-strategy-id='distribute-evenly' param='horz' type-v2='layout-flow'", inner, *plain(0))

    place = boxes()
    center = {**BOLD, "fontalignment": 1}
    # Две отдельные зоны: в одной Tableau Public выравнивает вторую строку влево.
    head = "".join(zone(LEFT, y, INNER, h, f" fixed-size='{h}' is-fixed='true' forceUpdate='true' type-v2='text'", text((words, {**center, **look})), *plain(0))
                   for y, h, words, look in (
                       (HEAD[0], 40, " ".join(DASH.upper()).replace("   ", "     "), {"fontsize": 20, "fontcolor": WHITE}),
                       (HEAD[0] + 40, HEAD[1] - 40, "Facebook Ads and Google Ads. Spend, traffic, leads and campaign efficiency", {"fontsize": 11, "fontcolor": MUTED})))
    cell = INNER / (len(FILTERS) + 2)
    kinds = [f" mode='checkdropdown' name={q(SPEND_LEADS)} param='{full(dim(f, how))}' type-v2='filter'" for f, how in FILTERS]
    kinds += [f" mode='compact' param='{PARAM}' type-v2='paramctrl'", f" name={q(SCATTER)} param='{full(dim('source'))}' type-v2='color'"]
    controls = "".join(zone(LEFT + n * cell, CONTROLS[0], cell, CONTROLS[1], k, "", *plain(4)) for n, k in enumerate(kinds))
    body = (head + row(CONTROLS, controls, True) + row(KPI_ROW, "".join(put(f"KPI {n}", 8) for n, _ in KPIS), True)
            + row(TOP, put(SPEND_LEADS, 14) + put(TREND, 14), True) + row(LOW, put(RANKING, 14) + put(SCATTER, 14)))
    # Порядок зон снизу вверх: картинка, прозрачные листы, корреляция поверх графика Spend vs Leads
    base = zone(0, 0, WIDTH, HEIGHT, " type-v2='layout-basic'", "", ("background-color", PAGE))
    def bitmap(path, *box):
        return zone(*box, f" is-centered='1' is-scaled='1' param='{path}' type-v2='bitmap'", "", *plain(0))

    picture = bitmap(PICTURE, 0, 0, WIDTH, HEIGHT)
    tree = base + picture + zone(LEFT, 8, INNER, HEIGHT - 16, " param='vert' type-v2='layout-flow'", body)
    # Рамка корреляции отдельной картинкой: общий фон здесь закрыт графиком, а рамка самой зоны бывает только с прямыми углами
    floating = bitmap(CORR_FRAME, *place[CORR_SHEET][:4]) + put(CORR_SHEET, 7)

    flt = [dim(f, how) for f, how in FILTERS]
    dep = view_deps([f for f, _ in FILTERS], flt, True)
    look = "".join(rule(e, ("color", c), ("font-weight", "bold"), ("font-size", "10")) for e, c in (("quick-filter-title", WHITE), ("parameter-ctrl-title", WHITE), ("legend-title", WHITE), ("legend", WHITE), ("parameter-ctrl", WHITE)))
    # Подложка нужна фильтрам: без неё они белые с белым текстом
    look = merge(look + "".join(rule(e, ("background-color", c)) for e, c in (("table", CONTROL), ("parameter-ctrl", CONTROL))))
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


def fit(name):
    """Лист занимает всё место и на дашборде, и на своей вкладке. В рейтинге высота строк задана, поэтому только ширина."""
    return f"<zoom type='{'fit-width' if name == RANKING else 'entire-view'}'/>"


def window(name):
    top = "".join(f"<strip size='2147483647'><card type='{t}'/></strip>" for t in ("columns", "rows", "title"))
    return (f"<window class='worksheet' name={q(name)}><cards>"
            "<edge name='left'><strip size='160'><card type='pages'/><card type='filters'/><card type='marks'/></strip></edge>"
            f"<edge name='top'>{top}</edge><edge name='right'><strip size='200'><card param='{PARAM}' type='parameter'/></strip></edge>"
            f"</cards><viewpoint>{fit(name)}</viewpoint><simple-id uuid='{uid('window/' + name)}'/></window>")


def dashboard_window(names):
    points = "".join(f"<viewpoint name={q(n)}>{fit(n)}</viewpoint>" for n in names)
    return (f"<window class='dashboard' maximized='true' name={q(DASH)}><viewpoints>{points}</viewpoints><active id='-1'/>"
            f"<simple-id uuid='{uid('window/dashboard')}'/></window>")


def build():
    sheets = [number_sheet(f"KPI {n}", n, cap, 15, KPI_COLOR[i % len(KPI_COLOR)]) for i, (n, cap) in enumerate(KPIS)]
    sheets.append(number_sheet(CORR_SHEET, "Correlation by month", "corr leads spend", 12, note="Correlation Answer",
                               hint="Reacts to the filters, not to a click on a point. Correlation does not prove the cause."))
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
            for inside in (PICTURE, CORR_FRAME):
                z.write(os.path.join(os.path.dirname(os.path.abspath(__file__)), os.path.basename(inside)), inside)
    return n


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--csv", required=True)
    p.add_argument("--out", required=True)
    a = p.parse_args()
    print("строк в extract:", package(a.csv, a.out))
