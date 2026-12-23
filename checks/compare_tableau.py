#!/usr/bin/env python3
"""Вахтёр цифр: сравнивает то, что показывает Tableau, с эталоном из Python.

  python compare_tableau.py expected.csv tableau_readings.csv [--tol 0.01]

tableau_readings.csv: section,key,metric,value (числа с экрана, проценты долей: 1.25% = 0.0125).
Допуск относительный, для корреляции 0.001 (снимать 3-4 знака). Обязательны все 9 KPI и корреляция, остальное по желанию.
"""
import argparse, csv, sys

KPI = ["Spend", "Impressions", "Clicks", "Leads", "CTR", "CPC", "CPL", "CPM", "ROMI"]
CORR = "corr по месяцам (правильная)"


def load(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return {(r["section"], r["key"], r["metric"]): float(r["value"]) if r["value"] else None for r in csv.DictReader(f)}


def run(expected, readings, tol=0.01):
    exp, got, res = load(expected), load(readings), []
    for k in [("KPI", "", m) for m in KPI] + [("Correlation", "", CORR)]:
        if k not in got:
            res.append(("FAIL", " ".join(filter(None, k)), "НЕ ПРОВЕРЕНО: значение не снято с Tableau"))
    for k, g in got.items():
        name = " ".join(filter(None, k))
        if k not in exp:
            res.append(("FAIL", name, "нет такого показателя в эталоне"))
            continue
        e = exp[k]
        # для корреляции допуск жёстче: верное и взвешенное значения могут отличаться лишь в третьем знаке
        lim = 0.001 if k[0] == "Correlation" else tol * max(abs(e or 0), 1e-9)
        ok = g == e if None in (g, e) else abs(g - e) <= lim
        note = ""
        if not ok and None not in (g, e):
            w = exp.get(("Correlation", "", "corr со взвешиванием по строкам (ловушка)"))
            if k[0] == "Correlation" and w is not None and abs(g - w) <= 0.001:
                note = " (корреляция взвешена по строкам, а не по месяцам)"
            elif e and abs(g / e - 100) < 1:
                note = " (похоже на лишнее умножение на 100)"
        res.append(("OK" if ok else "FAIL", name, f"Tableau {g}, эталон {e}{note}"))
    return res


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("expected"); p.add_argument("readings")
    p.add_argument("--tol", type=float, default=0.01)
    a = p.parse_args()
    res = run(a.expected, a.readings, a.tol)
    for r in res:
        print("{:6} {}: {}".format(*r))
    sys.exit(any(r[0] == "FAIL" for r in res))
