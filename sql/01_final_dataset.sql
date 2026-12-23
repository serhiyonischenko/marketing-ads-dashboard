-- Підсумковий проєкт, блок 2: єдиний аналітичний датасет Facebook Ads + Google Ads
-- База: ads_analysis_goit_course, схема public. Запускати весь файл в одній сесії DBeaver (Alt+X),
-- бо функція pg_temp існує лише в межах поточної сесії.

-- 1. Тимчасова функція декодування URL
CREATE OR REPLACE FUNCTION pg_temp.decode_url_part(p varchar)
RETURNS varchar AS
$$
SELECT convert_from(
        CAST(
          E'\\x' ||
          string_agg(
            CASE
              WHEN length(r.m[1]) = 1
                THEN encode(convert_to(r.m[1], 'SQL_ASCII'), 'hex')
              ELSE substring(r.m[1] from 2 for 2)
            END,
            ''
          ) AS bytea
        ),
        'UTF8'
      )
FROM regexp_matches(
      replace($1, '+', ' '),
      '%[0-9a-f][0-9a-f]|.',
      'gi'
    ) AS r(m);
$$ LANGUAGE SQL IMMUTABLE STRICT;

-- 2. Датасет
WITH all_ads AS (
    -- Facebook: LEFT JOIN, щоб не втратити витрати, якщо ID немає в довіднику
    SELECT
        f.ad_date,
        'Facebook' AS source,
        c.campaign_name,
        a.adset_name,
        f.url_parameters,
        COALESCE(f.spend, 0)       AS spend,
        COALESCE(f.impressions, 0) AS impressions,
        COALESCE(f.reach, 0)       AS reach,
        COALESCE(f.clicks, 0)      AS clicks,
        COALESCE(f.leads, 0)       AS leads,
        COALESCE(f.value, 0)       AS value
    FROM public.facebook_ads_basic_daily AS f
    LEFT JOIN public.facebook_campaign AS c ON c.campaign_id = f.campaign_id
    LEFT JOIN public.facebook_adset    AS a ON a.adset_id    = f.adset_id

    UNION ALL  -- саме ALL: UNION видалив би однакові рядки разом із витратами

    SELECT
        g.ad_date,
        'Google' AS source,
        g.campaign_name,
        g.adset_name,
        g.url_parameters,
        COALESCE(g.spend, 0),
        COALESCE(g.impressions, 0),
        COALESCE(g.reach, 0),
        COALESCE(g.clicks, 0),
        COALESCE(g.leads, 0),
        COALESCE(g.value, 0)
    FROM public.google_ads_basic_daily AS g
),
utm_raw AS (
    -- дістаємо сире значення utm_campaign (вже в нижньому регістрі)
    SELECT
        all_ads.*,
        SUBSTRING(LOWER(url_parameters) FROM '(?:^|[?&])utm_campaign=([^&#]*)') AS utm_campaign_raw
    FROM all_ads
),
utm_clean AS (
    -- CASE лише керує логікою: немає значення або 'nan' -> NULL, інакше декодуємо
    SELECT
        utm_raw.*,
        CASE
            WHEN utm_campaign_raw IS NULL OR utm_campaign_raw IN ('', 'nan') THEN NULL
            -- другий LOWER потрібен після декодування: %D0%9A перетворюється на велику «К»
            ELSE LOWER(pg_temp.decode_url_part(utm_campaign_raw))
        END AS utm_campaign
    FROM utm_raw
)
SELECT
    ad_date,
    source,
    campaign_name,
    adset_name,
    utm_campaign,
    SUM(spend)       AS total_spend,
    SUM(impressions) AS total_impressions,
    SUM(reach)       AS total_reach,
    SUM(clicks)      AS total_clicks,
    SUM(leads)       AS total_leads,
    SUM(value)       AS total_value
FROM utm_clean
-- у Facebook є один порожній запис: без дати, кампанії та метрик. Суми від цього не змінюються
WHERE ad_date IS NOT NULL
GROUP BY ad_date, source, campaign_name, adset_name, utm_campaign
ORDER BY ad_date, source, campaign_name, adset_name, utm_campaign;
