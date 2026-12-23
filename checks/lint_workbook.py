#!/usr/bin/env python3
"""Вахтёр воркбука: читает .twb/.twbx и сверяет его структуру с ТЗ. Офлайн, без библиотек.

  python lint_workbook.py workbook.twbx

FAIL = нарушение ТЗ, WARN = посмотреть глазами. Внешний вид и живую работу action не проверяет.
"""
import re, sys, zipfile
from collections import Counter
from urllib.parse import unquote
import xml.etree.ElementTree as ET

norm = lambda s: re.sub(r"[^a-z0-9]", "", (s or "").lower())
SELECTABLE = ["CTR", "CPC", "CPL", "ROMI", "Clicks to Leads Conversion", "Reach to Leads Conversion"]
F = lambda a, b: rf"sum\(\[(total_)?{a}\]\)/(nullif\(|zn\()?sum\(\[(total_)?{b}\]\)"
FORMULAS = {
    "CTR": F("clicks", "impressions"), "CPC": F("spend", "clicks"), "CPM": F("spend", "impressions"),
    "CPL": F("spend", "leads"), "ROMI": F("value", "spend"),
    "Clicks to Leads Conversion": F("leads", "clicks"), "Reach to Leads Conversion": F("leads", "reach"),
    "monthly_leads": r"\{fixed.*sum\(\[(total_)?leads\]\)", "monthly_spend": r"\{fixed.*sum\(\[(total_)?spend\]\)",
    "corr leads spend": r"corr\(",
}
PERCENT = ["CTR", "ROMI", "Clicks to Leads Conversion", "Reach to Leads Conversion"]
CHARTS = ["Spend vs Leads Analysis", "Metric Trend", "Campaign Ranking", "Campaign Efficiency Analysis"]
KPIS = ["Spend", "Impressions", "Clicks", "Leads", "CTR", "CPC", "CPL", "CPM", "ROMI"]
FILTERS = {"период дат": ["ad_date", "month"], "source": ["source"], "campaign_name": ["campaign_name"],
           "adset_name": ["adset_name", "audience_segment"], "utm_campaign": ["utm_campaign"]}


def load(path):
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            return ET.fromstring(z.read(next(n for n in z.namelist() if n.endswith(".twb"))))
    return ET.parse(path).getroot()


def run(path):
    root, res = load(path), []
    add = lambda bad, code, ok, msg, level="FAIL": res.append((level if bad else "OK", code, msg if bad else ok))

    # Поля: подставляем человеческие имена вместо [Calculation_123]
    cols, names = {}, {}
    for c in root.iterfind("datasources/datasource/column"):
        cap = c.get("caption") or c.get("name", "").strip("[]")
        names[c.get("name", "").strip("[]")] = cap
        cols[norm(cap)] = c
    # На листах вычисляемое поле записано как [none:Calculation_123:ok]
    names.update({f"none:{n}:{kind}": cap for n, cap in list(names.items()) if n.startswith("Calculation_") for kind in ("ok", "nk", "qk")})
    human = lambda s: re.sub(r"\[([^\[\]]+)\]", lambda m: f"[{names.get(m[1], m[1])}]", s or "")

    def formula(n):
        c = cols.get(norm(n))
        k = c.find("calculation") if c is not None else None
        raw = re.sub(r"//[^\n]*", "", human(k.get("formula"))) if k is not None else ""
        return re.sub(r"\s+", "", raw).lower()

    for n, rx in FORMULAS.items():
        f = formula(n)
        if not f:
            res.append(("FAIL", f"W01 {n}", "вычисляемого поля нет"))
            continue
        add(not re.search(rx, f), f"W01 {n}", f, f"формула не похожа на ТЗ: {f}")
        if n in PERCENT:
            add("*100" in f, f"W02 {n} x100", "без умножения", "есть *100: в формате Percent значение завысится в 100 раз")
            fmt = cols[norm(n)].get("default-format", "")
            add("%" not in fmt, f"W03 {n} формат", fmt, f"формат по умолчанию не Percent: '{fmt}'", "WARN")
        if n == "CPM":
            add("1000" not in f, "W02 CPM x1000", "есть", "нет умножения на 1000")
        if n.startswith("monthly"):
            ok = "datetrunc" in f or ("year(" in f and "month(" in f) or re.search(r"fixed\[[^\]]*month", f)
            add(not ok, f"W04 {n} месяц", "месяц вместе с годом", "MONTH() без года склеит одинаковые месяцы разных лет")

    # Параметр и Selected Metric
    par = cols.get(norm("Select Metric"))
    if par is None or par.get("param-domain-type") is None:
        res.append(("FAIL", "W10 Select Metric", "параметра нет"))
    else:
        vals = {norm(m.get("value")) for m in par.iter("member")}
        miss = [m for m in SELECTABLE if norm(m) not in vals]
        add(miss, "W10 варианты параметра", "все 6 метрик", f"не хватает: {miss}")
        add(norm(par.get("value")) != "cpl", "W11 значение по умолчанию", "CPL", f"сохранено {par.get('value')}, нужно CPL")
    f = formula("Selected Metric")
    miss = [m for m in SELECTABLE if f"[{m}]".replace(" ", "").lower() not in f]
    add(miss, "W12 Selected Metric", "ссылается на 6 метрик", f"в формуле нет: {miss}")

    # Листы
    sheets = {w.get("name"): w for w in root.iterfind("worksheets/worksheet")}
    find = lambda n: next((s for s in sheets if norm(s) == norm(n)), None)
    text = lambda s: human(ET.tostring(sheets[s], encoding="unicode")) if s else ""
    for n in CHARTS:
        add(not find(n), f"W20 {n}", "лист есть", "листа с таким названием нет")
    for n in KPIS:
        hit = next((s for s in sheets if re.fullmatch(rf"(kpi)?(total)?{norm(n)}(kpi|card)?", norm(s))), None)
        add(not hit, f"W21 KPI {n}", f"лист '{hit}'", "не найден лист карточки (проверь имя)", "WARN")
    for n in CHARTS[1:]:
        if find(n):
            add("Selected Metric" not in text(find(n)), f"W22 {n}", "использует Selected Metric", "Selected Metric не используется")
    for n in (CHARTS[1], CHARTS[3]):
        if find(n):
            rows = sheets[find(n)].findtext("table/rows") or ""
            fmt = [c.get("default-format", "") for c in cols.values() if c.get("name", "[?]")[1:-1] in rows]
            add(not any("%" in f for f in fmt), f"W28 ось {n}", "есть ось в процентах", "для CTR и ROMI ось покажет доли вместо процентов", "WARN")
    s = find(CHARTS[0])
    if s:
        t = (sheets[s].findtext("table/rows") or "")
        t = human(t).lower()
        add(not ("spend" in t and "leads" in t), "W23 Dual Axis", "Spend и Leads на осях", "на Rows нет обеих мер")
        fold = [e for e in sheets[s].iter("encoding") if e.get("fold") == "true"]
        add(not fold, "W23 оси совмещены", "да", "оси не наложены: получатся два графика друг под другом")
    s = find("Metric Trend")
    if s:
        add("source" not in text(s), "W24 Metric Trend", "есть source", "нет разделения Facebook и Google")
    s = find("Campaign Ranking")
    if s:
        add("DESC" not in text(s), "W25 сортировка", "по убыванию", "не найдена сортировка по убыванию")
    s = find("Campaign Efficiency Analysis")
    if s:
        enc = {}
        for e in sheets[s].iterfind(".//encodings/*"):
            enc[e.tag] = enc.get(e.tag, "") + human(e.get("column", "")).lower()
        for tag, want in (("color", "source"), ("size", "leads"), ("lod", "campaign_name")):
            add(want not in enc.get(tag, ""), f"W26 scatter {tag}", want, f"ожидалось {want}, найдено '{enc.get(tag, '')}'")
    hidden = [w.get("name") for w in root.iterfind("windows/window") if w.get("class") == "worksheet" and w.get("hidden") == "true"]
    add(hidden, "W27 скрытые листы", "нет", f"скрыты: {hidden}, а ТЗ требует доступ ко всем листам")

    # Дашборд, фильтры, action
    dash = root.findall("dashboards/dashboard")
    if not dash:
        res.append(("FAIL", "W30 дашборд", "дашборда нет"))
        return res
    zones = [z for d in dash for z in d.iter("zone")]
    kind = lambda z: z.get("type-v2") or z.get("type")
    placed = {z.get("name") for z in zones if kind(z) is None}
    for n in CHARTS:
        if find(n):
            add(find(n) not in placed, f"W30 {n}", "на дашборде", "лист не добавлен на дашборд")
    corr_sheet = [s for s in placed if s in sheets and "corr leads spend" in text(s).lower()]
    add(not corr_sheet, "W31 корреляция", f"лист {corr_sheet}", "листа с corr leads spend на дашборде нет")
    params = lambda k: [human(z.get("param") or "").lower() for z in zones if kind(z) == k]
    for label, fields in FILTERS.items():
        add(not any(f in p for p in params("filter") for f in fields), f"W32 фильтр {label}", "есть", "фильтра на дашборде нет")
    add(not params("paramctrl"), "W33 параметр на дашборде", "есть", "переключатель Select Metric не показан")
    # Фильтр может стоять на дашборде и при этом действовать не на все листы
    groups = lambda s: {(human(f.get("column")).lower(), f.get("filter-group")) for f in sheets[s].iter("filter") if f.get("filter-group")}
    on_dash = [s for s in placed if s in sheets]
    for label, fields in FILTERS.items():
        own = {s: next((g for c, g in groups(s) if any(f in c for f in fields)), None) for s in on_dash}
        lost = sorted(s for s, g in own.items() if g is None)
        add(lost, f"W34 охват фильтра {label}", "все листы дашборда", f"не действует на: {lost}")
        add(len({g for g in own.values() if g}) > 1, f"W35 общий фильтр {label}", "один на все листы", "на листах разные фильтры")
    see_through = [s for s in on_dash if any(f.get("attr") == "background-color" and re.fullmatch(r"#[0-9a-fA-F]{6}00", f.get("value", ""))
                                             for r in sheets[s].iter("style-rule") if r.get("element") == "table" for f in r.iter("format"))]
    add(see_through, "W38 фон листов", "непрозрачный", f"прозрачный фон, светлый текст на отдельной вкладке не виден: {see_through}")
    second = sorted({c for s in on_dash for c, g in groups(s) if g == "2"})
    add(second, "W37 номер общего фильтра", "группы 2 нет", f"filter-group 2, на сайте подействует только на один лист: {second}")
    for s in corr_sheet:
        loose = [f.get("column") for f in sheets[s].iter("filter") if f.get("context") != "true"]
        add(loose, "W36 корреляция и фильтры", "фильтры в контексте", f"FIXED не учтёт фильтры вне контекста: {human(str(loose))}", "WARN")
    acts = [a for a in root.iterfind("actions/action") if a.find("source") is not None
            and norm(a.find("source").get("worksheet")) == norm(CHARTS[3])]
    if not acts:
        res.append(("FAIL", "W40 action", "нет Filter Action от Campaign Efficiency Analysis"))
    for a in acts:
        raw = unquote(unquote(ET.tostring(a, encoding="unicode")))
        add("campaign_name" not in raw, "W41 action поле", "campaign_name", "Selected Fields не связаны по campaign_name")
        excl = norm(next((p.get("value") for p in a.iter("param") if p.get("name") == "exclude"), ""))
        lost = [n for n in (CHARTS[0], CHARTS[1]) if norm(n) in excl]
        add(lost, "W42 action цели", "Metric Trend и Spend vs Leads", f"исключены из целей: {lost}")
    return res


if __name__ == "__main__":
    out = run(sys.argv[1])
    for r in out:
        print("{:6} {}: {}".format(*r))
    print("\nИтог:", dict(Counter(r[0] for r in out)))
    sys.exit(any(r[0] == "FAIL" for r in out))
