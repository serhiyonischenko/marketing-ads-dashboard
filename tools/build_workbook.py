#!/usr/bin/env python3
"""Собирает .twbx: данные (extract), вычисляемые поля, параметр и контрольный лист.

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
import tempfile
import uuid
import zipfile
from xml.sax.saxutils import escape, quoteattr as q

DS, CONN, TABLE, OBJ = "federated.adsdataset", "hyper.adsdataset", "dataset.csv", "dataset.csv_1"
PARAM = "[Parameters].[Parameter 1]"
HYPER = "Data/Extracts/dataset.hyper"
NUM, DEC, PCT2, PCT4 = "n#,##0;-#,##0", "n#,##0.00;-#,##0.00", "p0.00%", "p0.0000%"
RAW = [  # поле, тип, подпись, формат
    ("ad_date", "date", None, None), ("source", "string", None, None), ("campaign_name", "string", None, None),
    ("adset_name", "string", None, None), ("utm_campaign", "string", None, None),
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
    return (f"<datasource caption='dataset' inline='true' name='{DS}' version='18.1'><connection class='federated'><named-connections>"
            f"<named-connection caption='dataset' name='{CONN}'>{named}</named-connection></named-connections>{relation}"
            f"<metadata-records>{meta}</metadata-records></connection><aliases enabled='yes'/>"
            + "".join(raw_column(r[0]) for r in RAW if r[2]) + "".join(calc_column(c[0]) for c in CALCS)
            + "<layout dim-ordering='alphabetic' measure-ordering='alphabetic' show-structure='true'/>"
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


def check_sheet(name):
    """Один лист, где все показатели подписаны текстом: сверяется с эталоном по одному скриншоту."""
    show = [("Spend", "total_spend"), ("Impressions", "total_impressions"), ("Clicks", "total_clicks"), ("Leads", "total_leads")]
    show += [(c[0], c[0]) for c in CALCS if c[0] not in ("monthly_leads", "monthly_spend", "Selected Metric")]
    raws, calcs, param = deps([f for _, f in show] + ["Selected Metric"])
    inst = [instance(f) for _, f in show]
    runs = "".join(f"<run>{escape(label)}:  </run><run bold='true'>&lt;[{DS}].{i[0]}&gt;</run><run>\u00c6&#10;</run>"
                   for (label, _), i in zip(show, inst))
    body = "".join([raw_column(r) for r in raws] + [calc_column(c) for c in calcs] + [i[1] for i in inst])
    pdep = f"<datasource-dependencies datasource='Parameters'>{param_column()}</datasource-dependencies>" if param else ""
    return (f"<worksheet name={q(name)}><table><view><datasources><datasource caption='dataset' name='{DS}'/><datasource name='Parameters'/></datasources>"
            f"{pdep}<datasource-dependencies datasource='{DS}'>{body}</datasource-dependencies><aggregation value='true'/></view><style/>"
            "<panes><pane><view><breakdown value='auto'/></view><mark class='Text'/><encodings>"
            + "".join(f"<text column='[{DS}].{i[0]}'/>" for i in inst)
            + f"</encodings><customized-label><formatted-text>{runs}</formatted-text></customized-label></pane></panes><rows/><cols/></table>"
            f"<simple-id uuid='{uid('sheet/' + name)}'/></worksheet>")


def window(name):
    top = "".join(f"<strip size='2147483647'><card type='{t}'/></strip>" for t in ("columns", "rows", "title"))
    return (f"<window class='worksheet' maximized='true' name={q(name)}><cards>"
            "<edge name='left'><strip size='160'><card type='pages'/><card type='filters'/><card type='marks'/></strip></edge>"
            f"<edge name='top'>{top}</edge><edge name='right'><strip size='200'><card param='{PARAM}' type='parameter'/></strip></edge>"
            f"</cards><simple-id uuid='{uid('window/' + name)}'/></window>")


def build():
    sheet = "Check"
    # Формат 18.1: в формате 26.3 Tableau Public 2026.3 отклоняет файл из-за внутренней схемы
    features = ("AnimationOnByDefault", "MarkAnimation", "ObjectModelEncapsulateLegacy", "ObjectModelTableType",
                "SchemaViewerObjectModel", "SheetIdentifierTracking", "WindowsPersistSimpleIdentifiers")
    return ("<?xml version='1.0' encoding='utf-8' ?>\n"
            "<workbook original-version='18.1' source-build='2026.3.0 (20263.26.1120.1648)' source-platform='win' version='18.1' "
            "xmlns:user='http://www.tableausoftware.com/xml/user'>\n"
            f"<document-format-change-manifest>{''.join(f'<{x}/>' for x in features)}</document-format-change-manifest>\n"
            "<preferences><preference name='ui.encoding.shelf.height' value='24'/><preference name='ui.shelf.height' value='26'/></preferences>\n"
            "<datasources>"
            f"<datasource hasconnection='false' inline='true' name='Parameters' version='18.1'><aliases enabled='yes'/>{param_column()}</datasource>\n"
            f"{datasource()}</datasources>\n<worksheets>{check_sheet(sheet)}</worksheets>\n<windows>{window(sheet)}</windows>\n</workbook>\n")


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
