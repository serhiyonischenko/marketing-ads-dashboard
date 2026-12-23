#!/usr/bin/env python3
"""Кто сторожит сторожей: портим эталон известными ошибками и проверяем, что вахтёры их ловят.

  python selftest.py

Данные синтетические. Воркбук-образец собирает tools/build_workbook.py, тот же код, что и настоящий.
"""
import csv, os, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "tools")]
import build_workbook as bw, check_dataset as cd, compare_tableau as ct, lint_workbook as lw

FX = os.path.join(HERE, "fixtures")
DS, CTL = os.path.join(FX, "dataset_synthetic.csv"), os.path.join(FX, "control_synthetic.csv")
TMP = tempfile.mkdtemp()
rows, head = cd.read_csv(DS)
failed = 0


def expect(name, res, code):
    global failed
    hits = [r for r in res if r[0] == "FAIL"]
    ok = not hits if code is None else any(code in r[1] for r in hits)
    failed += not ok
    print(f"{'OK    ' if ok else 'ПРОПУСК'} {name}: " + (hits[0][1] if hits else "ошибок нет"))


def data(change, control=CTL):
    path = os.path.join(TMP, "d.csv")
    new = change([dict(r) for r in rows])
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, head, extrasaction="ignore")
        w.writeheader()
        w.writerows(new)
    return cd.run(path, control)[0]


def each(**kw):
    return lambda rs: [{**r, **{k: v(r) for k, v in kw.items()}} for r in rs]


print("Данные")
expect("чистый файл", data(lambda r: r), None)
expect("DBeaver выгрузил только 200 строк", data(lambda r: r[:200]), "D20")
expect("потерян Google", data(lambda r: [x for x in r if x["source"] == "Facebook"]), "D08")
expect("JOIN размножил строки", data(lambda r: r + r[:10]), "D10")
expect("потеряна одна строка", data(lambda r: r[1:]), "D20")
expect("запятая в числах", data(each(total_spend=lambda r: r["total_spend"] + ",5")), "D05")
expect("нет COALESCE", data(lambda r: [{**r[0], "total_leads": ""}] + r[1:]), "D06")
expect("'nan' остался", data(each(utm_campaign=lambda r: r["utm_campaign"] or "nan")), "D11")
expect("utm не в нижнем регистре", data(each(utm_campaign=lambda r: r["utm_campaign"].title())), "D12")
expect("utm не декодирован", data(each(utm_campaign=lambda r: r["utm_campaign"].replace(" ", "%20"))), "D13")
expect("испорчена кириллица", data(each(utm_campaign=lambda r: r["utm_campaign"].encode().decode("latin-1"))), "D13")
expect("даты dd.mm.yyyy", data(each(ad_date=lambda r: ".".join(reversed(r["ad_date"].split("-"))))), "D03")
expect("нет контрольных сумм", data(lambda r: r, None), "D20")

print("\nЦифры Tableau")
exp = cd.run(DS, CTL)[1]
E, R = os.path.join(TMP, "e.csv"), os.path.join(TMP, "r.csv")


def table(path, lines):
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["section", "key", "metric", "value"])
        w.writerows(lines)


table(E, exp)
base = {x[2]: x[3] for x in exp if x[0] in ("KPI", "Correlation")}


def readings(**kw):
    v = {**base, **kw}
    table(R, [("Correlation" if k.startswith("corr") else "KPI", "", k, x) for k, x in v.items() if x is not None])
    return ct.run(E, R)


expect("совпадает", readings(), None)
expect("CTR умножен на 100", readings(CTR=base["CTR"] * 100), "CTR")
expect("CPC как среднее по строкам", readings(CPC=base["CPC"] * 1.04), "CPC")
expect("корреляция взвешена по строкам", readings(**{ct.CORR: base["corr со взвешиванием по строкам (ловушка)"]}), "Correlation")
expect("KPI не снят с экрана", readings(CPM=None), "CPM")

print("\nВоркбук")
twb = bw.build()


def book(old=None, new=""):
    if old and old not in twb:
        raise SystemExit(f"образец не содержит: {old}")
    path = os.path.join(TMP, "w.twb")
    with open(path, "w", encoding="utf-8") as f:
        f.write(twb.replace(old, new) if old else twb)
    return lw.run(path)


CTR = "SUM([total_clicks]) / SUM([total_impressions])"
utm = f"[{bw.DS}].[none:utm_campaign:nk]"


def on_sheet(name, old, new=""):
    """Портит только один лист."""
    a = twb.index(f'<worksheet name="{name}">')
    b = twb.index("</worksheet>", a)
    if old not in twb[a:b]:
        raise SystemExit(f"на листе {name} нет: {old}")
    return book(twb[a:b], twb[a:b].replace(old, new))


expect("правильный воркбук", book(), None)
expect("построчное деление CTR", book(CTR, "[total_clicks] / [total_impressions]"), "W01 CTR")
expect("CTR с *100", book(CTR, CTR + " * 100"), "W02 CTR")
expect("ROMI от прибыли не по ТЗ", book("SUM([total_value]) / SUM([total_spend])", "(SUM([total_value])-SUM([total_spend]))/SUM([total_spend])"), "W01 ROMI")
expect("месяц без года", book("DATETRUNC('month', [ad_date])", "MONTH([ad_date])"), "W04")
expect("по умолчанию не CPL", book("""value='"CPL"'><calc""", """value='"CTR"'><calc"""), "W11")
expect("метрика забыта в параметре", book("""<member value='"ROMI"'/>"""), "W10")
expect("размер точек не по лидам", on_sheet("Campaign Efficiency Analysis", f"<size column='[{bw.DS}].[sum:total_leads:qk]'/>"), "W26 scatter size")
expect("нет сортировки", book("direction='DESC'", "direction='ASC'"), "W25")
expect("нет фильтра utm на дашборде", book(f"param='{utm}' type-v2='filter'", f"param='{utm}' type-v2='text'"), "W32")
expect("фильтр utm действует не на все листы", on_sheet("Metric Trend", f"<filter class='categorical' column='{utm}'", "<filter class='categorical' column='x'"), "W34")
expect("на листе отдельный фильтр source", on_sheet("Metric Trend", "filter-group='4'", "filter-group='9'"), "W35")
expect("прозрачный лист со светлым текстом", on_sheet("Correlation", f"attr='background-color' value=\"{bw.card_fill('Correlation')}\"", "attr='background-color' value='#00000000'"), "W38")
expect("общий фильтр в группе 2", book("filter-group='3'", "filter-group='2'"), "W37")
expect("оси Spend и Leads не наложены", book(" fold='true'"), "W23 оси")
expect("параметр не показан", book("type-v2='paramctrl'", "type-v2='text'"), "W33")
expect("action без campaign_name", book("%5Bcampaign_name%5D~s0=&lt;[campaign_name]", "%5Bsource%5D~s0=&lt;[source]"), "W41")
expect("action не действует на Metric Trend", book("Correlation,Campaign Ranking", "Correlation,Metric Trend,Campaign Ranking"), "W42")
expect("скрытый лист", book("""<window class='worksheet' name="Correlation">""", """<window class='worksheet' hidden='true' name="Correlation">"""), "W27")

print("\nПропущено ошибок:", failed)
sys.exit(bool(failed))
