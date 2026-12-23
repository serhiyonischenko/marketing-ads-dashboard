# Чеклист требований ТЗ

Проверка: **D** `check_dataset.py`, **T** `compare_tableau.py`, **W** `lint_workbook.py`, **Р** ИИ-ревьюер, **Ч** человек.
Статус: ☐ не сделано, ◐ подготовлено, но на реальных данных не проверено, ☑ проверено.

## Часть 1. Исследование
| ID | Требование | Проверка | Статус |
|---|---|---|---|
| 1.1 | Просмотрены 4 таблицы, колонки и типы | Ч, `00_explore.sql` | ☑ |
| 1.2 | Факты: `*_ads_basic_daily`, справочники: `facebook_campaign`, `facebook_adset` | Ч | ☑ |
| 1.3 | Ключи: `campaign_id`, `adset_id`, в справочниках уникальны | D22, D23 | ◐ |

## Часть 2. SQL
| ID | Требование | Проверка | Статус |
|---|---|---|---|
| 2.1 | JOIN кампаний и сегментов, вместо ID названия | D01, D09, D23 | ☑ |
| 2.2 | Поле `source`: Facebook, Google | D08 | ☑ |
| 2.3 | Данные объединены без потерь | D20, D21 | ☑ |
| 2.4 | `decode_url_part` создана как временная функция | Р | ◐ |
| 2.5 | `utm_campaign`: SUBSTRING с regex, нижний регистр, `nan` → NULL, CASE, декодирование | D11-D14, Р | ☑ |
| 2.6 | COALESCE для метрик | D06, Р | ☑ |
| 2.7 | total spend, clicks, impressions, reach, leads, value | D01, D20 | ☑ |

## Часть 3. Экспорт
| ID | Требование | Проверка | Статус |
|---|---|---|---|
| 3.1 | CSV выгружен полностью | D20, D21 | ☑ |
| 3.2 | Числа и даты читаются | D03, D05 | ☑ |
| 3.3 | Типы в Tableau: дата как Date, метрики как Number | Ч, T | ☑ |

## Часть 4. Вычисляемые поля
| ID | Поле | Формула | Проверка | Статус |
|---|---|---|---|---|
| 4.1 | CTR | `SUM([total_clicks]) / SUM([total_impressions])`, Percent | W01-W03, T | ☑ |
| 4.2 | CPC | `SUM([total_spend]) / SUM([total_clicks])` | W01, T | ☑ |
| 4.3 | CPM | `SUM([total_spend]) / SUM([total_impressions]) * 1000` | W01, W02, T | ☑ |
| 4.4 | CPL | `SUM([total_spend]) / SUM([total_leads])` | W01, T | ☑ |
| 4.5 | ROMI | `SUM([total_value]) / SUM([total_spend])`, Percent | W01-W03, T | ☑ |
| 4.6 | Clicks to Leads Conversion | `SUM([total_leads]) / SUM([total_clicks])`, Percent | W01-W03, T | ☑ |
| 4.7 | Reach to Leads Conversion | `SUM([total_leads]) / SUM([total_reach])`, Percent | W01-W03, T | ☑ |
| 4.8 | monthly_leads | `{ FIXED DATETRUNC('month', [ad_date]) : SUM([total_leads]) }` | W01, W04 | ☑ |
| 4.9 | monthly_spend | `{ FIXED DATETRUNC('month', [ad_date]) : SUM([total_spend]) }` | W01, W04 | ☑ |
| 4.10 | corr leads spend | `CORR([monthly_spend], [monthly_leads])` | W01, T | ☑ |

## Часть 5. Параметр
| ID | Требование | Проверка | Статус |
|---|---|---|---|
| 5.1 | `Select Metric`: CTR, CPC, CPL, ROMI, обе конверсии | W10 | ☑ |
| 5.2 | `Selected Metric` переключает все 6 | W12, Ч | ☑ |
| 5.3 | Параметр виден на дашборде | W33 | ☑ |
| 5.4 | При сохранении выбран **CPL** | W11, Ч после публикации | ☑ |

## Часть 6. Дашборд
| ID | Требование | Проверка | Статус |
|---|---|---|---|
| 6.1 | 9 KPI: Spend, Impressions, Clicks, Leads, CTR, CPC, CPL, CPM, ROMI | W21, T | ☑ |
| 6.2 | Spend vs Leads Analysis: по месяцам, Dual Axis | W20, W23, Ч | ☑ |
| 6.3 | Корреляция: отдельный лист, плавающий поверх графика | W31, Ч | ☑ |
| 6.4 | Metric Trend: линии, Facebook и Google отдельно, Selected Metric | W22, W24 | ☑ |
| 6.5 | Campaign Ranking: горизонтальный, по убыванию, Selected Metric | W22, W25, Ч | ☑ |
| 6.6 | Campaign Efficiency Analysis: Spend против Selected Metric, Details кампания, Color source, Size leads | W22, W26 | ☑ |
| 6.7 | Filter Action от scatter к Metric Trend и Spend vs Leads, Selected Fields, `campaign_name` | W40-W42, Ч кликом | ☑ |

## Часть 7. Фильтры
| ID | Требование | Проверка | Статус |
|---|---|---|---|
| 7.1 | Период дат в формате «May 2015» | W32, Ч | ☑ |
| 7.2 | source, campaign_name, adset_name, utm_campaign | W32 | ☑ |
| 7.3 | Фильтры действуют на все нужные листы | Ч | ☑ |

## Часть 8. Оформление
| ID | Требование | Проверка | Статус |
|---|---|---|---|
| 8.1 | Понятное название, логичная структура, единый стиль | Р по скриншоту, Ч | ☑ |
| 8.2 | Проценты в Percent, деньги в Currency или Number | W03, Р, Ч | ☑ |
| 8.3 | Подписи читаются, не обрезаны | Р, Ч | ☑ |
| 8.4 | Цвет source одинаков на всех листах | Р, Ч | ☑ |
| 8.5 | Нет технических полей (`total_`, `Calculation_`) на экране | Р, Ч | ☑ |

## Часть 9. Публикация и сдача
| ID | Требование | Проверка | Статус |
|---|---|---|---|
| 9.1 | Опубликовано, ссылка открывается без входа | Ч в инкогнито | ☑ |
| 9.2 | Все листы доступны (Show Sheets включён) | W27, Ч | ☐ |
| 9.3 | Фильтры, параметр и action работают на опубликованной версии | Ч | ☑ |
| 9.4 | Приложен файл `.sql` и ссылка на воркбук | Ч | ☐ |
