# Marketing Ads Dashboard

Facebook Ads and Google Ads performance: from raw PostgreSQL tables to an interactive Tableau Public dashboard, with automated quality checks between the steps.

**[Open the live dashboard on Tableau Public](https://public.tableau.com/views/MarketingPerformanceDashboard_17980244365930/MarketingPerformanceDashboard)**

![Marketing Performance Dashboard](docs/screenshots/dashboard.png)

## What it does

1. **SQL** joins the Facebook tables with their lookups, combines them with Google Ads, cleans and decodes `utm_campaign`, and aggregates spend, impressions, reach, clicks, leads and value.
2. **Python checks** compare the exported dataset with control totals taken separately from the raw tables.
3. **Tableau** shows KPI cards, Spend vs Leads with correlation, metric trend, campaign ranking and campaign efficiency, with a metric switcher and cross-filtering.

Clicking a campaign on the scatter plot filters the two charts above it:

![Dashboard after clicking the Lookalike campaign](docs/screenshots/click.png)

## Quality gates

The project uses AI for drafting, so no result is accepted on trust. Every stage ends with a check and a manual approval.

| Gate | What it catches |
|---|---|
| [`check_dataset.py`](checks/check_dataset.py) | Lost or multiplied rows, truncated exports, undecoded UTM values, missing `COALESCE` |
| [`compare_tableau.py`](checks/compare_tableau.py) | Dashboard numbers that differ from independently calculated ones |
| [`lint_workbook.py`](checks/lint_workbook.py) | Wrong formulas, parameter default, filters, actions or hidden sheets inside a `.twb` or `.twbx` |
| [`selftest.py`](checks/selftest.py) | Weak checks: it plants 34 known errors and confirms each one is caught |
| [Independent AI review](checks/reviewer_prompt.md) | Requirements that code cannot judge |

Automated checks see the structure of the workbook, not how it looks. The published version was therefore also checked by hand on the website: that is where a broken month filter and a card showing `####` were found and fixed ([review log](docs/review-log.md), in Russian).

## Run the checks

Python 3.9+, no extra packages, works offline.

```
python checks/selftest.py
python checks/check_dataset.py dataset.csv --control control_totals.csv --expected expected.csv
```

## Repository

- [`sql/`](sql): exploration, final dataset, control totals
- [`checks/`](checks): quality gates and synthetic fixtures
- [`tools/`](tools): generates the complete Tableau workbook: calculated fields, parameter, sheets, dashboard and background image
- [`docs/`](docs): [control system](docs/control-system.md), [requirements](docs/requirements-checklist.md), [risks](docs/risks.md) and the [route without AI](docs/manual-route.md) (in Russian)

Database credentials and course data are not stored here. This is a final project for the GoIT Data Analytics course, built with the help of Claude.
