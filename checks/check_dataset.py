#!/usr/bin/env python3
"""Вахтёр данных: сверяет CSV для Tableau с контрольными суммами из сырых таблиц.
Только стандартная библиотека, работает офлайн.

  python check_dataset.py dataset.csv --control control_totals.csv --expected expected.csv

Код выхода: 0 = ошибок нет, 1 = есть FAIL. Без контрольных сумм сверка считается НЕ пройденной.
"""
import argparse, csv, re, sys
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation

DIMS = ["ad_date", "source", "campaign_name", "adset_name", "utm_campaign"]
METRICS = ["total_spend", "total_impressions", "total_reach", "total_clicks", "total_leads", "total_value"]
TOL = Decimal("0.01")


def read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        head = f.readline()
        f.seek(0)
        rows = csv.DictReader(f, delimiter=max(",;\t", key=head.count))
        return list(rows), [h.strip() for h in rows.fieldnames or []]


def is_null(v):
    return v is None or v.strip() in ("", "NULL", "[NULL]")


def corr(xs, ys):
    n = len(xs)
    if n < 2:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sx = sum((x - mx) ** 2 for x in xs)
    sy = sum((y - my) ** 2 for y in ys)
    if not sx or not sy:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy) ** 0.5


def ratios(t):
    d = lambda a, b, k=1: float(t[a] / t[b] * k) if t[b] else None
    return {
        "CTR": d("total_clicks", "total_impressions"), "CPC": d("total_spend", "total_clicks"),
        "CPM": d("total_spend", "total_impressions", 1000), "CPL": d("total_spend", "total_leads"),
        "ROMI": d("total_value", "total_spend"),
        "Clicks to Leads Conversion": d("total_leads", "total_clicks"),
        "Reach to Leads Conversion": d("total_leads", "total_reach"),
    }


def run(dataset, control=None):
    """Возвращает (результаты, эталонные строки). Результат: (статус, код, текст)."""
    res = []
    add = lambda bad, code, ok, msg, level="FAIL": res.append((level if bad else "OK", code, msg if bad else ok))
    rows, header = read_csv(dataset)
    missing = [c for c in DIMS + METRICS if c not in header]
    add(missing, "D01 колонки", "все 11 полей на месте", f"нет полей: {missing}")
    if missing or not rows:
        if not rows:
            res.append(("FAIL", "D01 колонки", "файл пустой"))
        return res, []
    extra = [c for c in header if c not in DIMS + METRICS]
    add(extra, "D02 лишние поля", "лишних нет", f"лишние технические поля: {extra}", "WARN")

    bad_dates, null_dates, bad_num, null_num, neg = [], 0, [], 0, 0
    clean = []
    for i, r in enumerate(rows, 2):
        o = {k: (None if is_null(r[k]) else r[k].strip()) for k in DIMS}
        if o["ad_date"] is None:
            null_dates += 1
        else:
            try:
                o["ad_date"] = date.fromisoformat(o["ad_date"][:10])
            except ValueError:
                bad_dates.append((i, o["ad_date"]))
                o["ad_date"] = None
        for m in METRICS:
            if is_null(r[m]):
                null_num += 1
                o[m] = Decimal(0)
                continue
            try:
                o[m] = Decimal(r[m].strip())
            except InvalidOperation:
                bad_num.append((i, m, r[m]))
                o[m] = Decimal(0)
            neg += o[m] < 0
        clean.append(o)
    add(bad_dates, "D03 даты", "формат YYYY-MM-DD", f"не читаются: {bad_dates[:3]}")
    add(null_dates, "D04 пустые даты", "нет", f"строк без даты: {null_dates}, они выпадут из помесячных графиков", "WARN")
    add(bad_num, "D05 числа", "все метрики числовые", f"не числа (запятая вместо точки?): {bad_num[:3]}")
    add(null_num, "D06 COALESCE", "пустых метрик нет", f"пустых значений метрик: {null_num}")
    add(neg, "D07 знак", "отрицательных нет", f"отрицательных значений: {neg}", "WARN")
    srcs = {r["source"] for r in clean}
    add(srcs != {"Facebook", "Google"}, "D08 source", "Facebook и Google", f"найдено: {srcs}")
    for f in ("campaign_name", "adset_name"):
        n = sum(r[f] is None for r in clean)
        add(n, f"D09 {f}", "пустых нет", f"пустых: {n} (ID нет в справочнике?)", "WARN")
    dup = [k for k, n in Counter(tuple(r[d] for d in DIMS) for r in clean).items() if n > 1]
    add(dup, "D10 дубли", "одна строка на комбинацию измерений", f"повторов: {len(dup)}, пример: {dup[:1]}")

    utms = {r["utm_campaign"] for r in clean if r["utm_campaign"]}
    x = [u for u in utms if u.lower() == "nan"]
    add(x, "D11 utm nan", "'nan' заменён на NULL", f"остались: {x}")
    x = [u for u in utms if u != u.lower()]
    add(x, "D12 utm регистр", "нижний регистр", f"есть заглавные: {x[:3]}")
    x = [u for u in utms if re.search(r"%[0-9a-fA-F]{2}", u) or "\ufffd" in u or re.search("[ðÐ]|[ñÑ][\x80-\xbf]", u)]
    add(x, "D13 utm декодирование", "следов кодировки нет", f"не декодировано: {x[:3]}")
    add(not utms, "D14 utm заполнен", f"уникальных значений: {len(utms)}", "все utm_campaign пустые")

    for m, name in (("total_reach", "охват"), ("total_clicks", "клики")):
        x = sum(r[m] > r["total_impressions"] for r in clean)
        add(x, f"D15 {name}", "не больше показов", f"больше показов в {x} строках из {len(clean)}", "WARN")
    dates = [r["ad_date"] for r in clean if r["ad_date"]]
    if dates:
        a, b = min(dates), max(dates)
        months = {(d.year, d.month) for d in dates}
        span = (b.year - a.year) * 12 + b.month - a.month + 1
        add(span != len(months), "D16 месяцы", f"{len(months)} мес., {a} - {b}", f"пропущено месяцев: {span - len(months)}", "WARN")
    bysrc = defaultdict(set)
    for r in clean:
        bysrc[r["campaign_name"]].add(r["source"])
    x = sorted(str(k) for k, v in bysrc.items() if len(v) > 1)
    add(x, "D17 кампании в двух источниках", "нет", f"{x}: на scatter будет 2 точки, action отфильтрует обе", "WARN")

    # Сверка с независимыми контрольными суммами
    if not control:
        res.append(("FAIL", "D20 сверка", "НЕ ПРОВЕРЕНО: нет control_totals.csv"))
    else:
        ctl = {(r["check_name"], r["source"]): r["value"] for r in read_csv(control)[0]}
        for s in ("Facebook", "Google"):
            for m in METRICS:
                got = sum((r[m] for r in clean if r["source"] == s), Decimal(0))
                want = ctl.get((m, s))
                bad = want is None or abs(got - Decimal(want)) > TOL
                add(bad, f"D20 {s} {m}", str(got), f"в CSV {got}, в базе {want}")
            sd = [r["ad_date"] for r in clean if r["source"] == s and r["ad_date"]]
            rng = (str(min(sd)), str(max(sd))) if sd else (None, None)
            want = (ctl.get(("min_date", s)), ctl.get(("max_date", s)))
            add(rng != want, f"D21 {s} период", " - ".join(map(str, rng)), f"в CSV {rng}, в базе {want}")
        for k in ("dup_campaign_ids", "dup_adset_ids"):
            v = ctl.get((k, "Facebook"))
            add(v != "0", f"D22 {k}", "справочник уникален", f"= {v}: JOIN размножит строки")
        for k in ("orphan_campaign_rows", "orphan_adset_rows"):
            v = ctl.get((k, "Facebook"))
            add(v != "0", f"D23 {k}", "все ID найдены", f"= {v}: строки останутся без названия", "WARN")

    # Эталон для сверки с Tableau
    exp = []
    total = {m: sum((r[m] for r in clean), Decimal(0)) for m in METRICS}
    for m in ("total_spend", "total_impressions", "total_clicks", "total_leads"):
        exp.append(("KPI", "", m.replace("total_", "").capitalize(), float(total[m])))
    exp += [("KPI", "", k, v) for k, v in ratios(total).items()]

    def group(key, label):
        g = defaultdict(lambda: {m: Decimal(0) for m in METRICS})
        for r in clean:
            k = key(r)
            if k is not None:
                for m in METRICS:
                    g[k][m] += r[m]
        for k in sorted(g):
            for n, v in {"Spend": float(g[k]["total_spend"]), "Leads": float(g[k]["total_leads"]), **ratios(g[k])}.items():
                exp.append((label, k, n, v))
        return g
    ym = lambda r: r["ad_date"].strftime("%Y-%m") if r["ad_date"] else None
    monthly = group(ym, "Month")
    group(lambda r: f"{ym(r)} | {r['source']}" if r["ad_date"] else None, "Month and source")
    camp = group(lambda r: r["campaign_name"] or "Null", "Campaign")
    group(lambda r: f"{r['campaign_name'] or 'Null'} | {r['source']}", "Campaign and source")
    x = [k for k, v in camp.items() if not v["total_leads"]]
    add(x, "D18 кампании без лидов", "нет", f"{x}: CPL пустой, в рейтинге их не будет видно", "WARN")
    sp = {k: float(v["total_spend"]) for k, v in monthly.items()}
    ld = {k: float(v["total_leads"]) for k, v in monthly.items()}
    dated = [ym(r) for r in clean if r["ad_date"]]
    exp.append(("Correlation", "", "corr по месяцам (правильная)", corr(list(sp.values()), list(ld.values()))))
    exp.append(("Correlation", "", "corr со взвешиванием по строкам (ловушка)", corr([sp[k] for k in dated], [ld[k] for k in dated])))
    return res, exp


def report(res):
    for st, code, msg in res:
        print(f"{st:6} {code}: {msg}")
    c = Counter(r[0] for r in res)
    print("\nИтог: " + ", ".join(f"{k} {v}" for k, v in sorted(c.items())))
    return 1 if c["FAIL"] else 0


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("dataset")
    p.add_argument("--control")
    p.add_argument("--expected")
    a = p.parse_args()
    res, exp = run(a.dataset, a.control)
    if a.expected and exp:
        with open(a.expected, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["section", "key", "metric", "value"])
            w.writerows(exp)
    sys.exit(report(res))
