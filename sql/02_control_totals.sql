-- Контрольні суми напряму з сирих таблиць, НЕЗАЛЕЖНО від 01_final_dataset.sql.
-- Експортувати результат у control_totals.csv. Не здавати, це внутрішній контроль.
with raw as (
    select 'Facebook' as source, ad_date, spend, impressions, reach, clicks, leads, value from public.facebook_ads_basic_daily
    union all
    select 'Google', ad_date, spend, impressions, reach, clicks, leads, value from public.google_ads_basic_daily
), agg as (
    select source, count(*) as raw_rows, count(*) filter (where ad_date is null) as null_dates,
           min(ad_date) as min_date, max(ad_date) as max_date,
           coalesce(sum(spend),0) as spend, coalesce(sum(impressions),0) as impressions, coalesce(sum(reach),0) as reach,
           coalesce(sum(clicks),0) as clicks, coalesce(sum(leads),0) as leads, coalesce(sum(value),0) as value
    from raw group by source
)
select v.check_name, agg.source, v.value
from agg cross join lateral (values
    ('raw_rows', raw_rows::text), ('null_dates', null_dates::text),
    ('min_date', to_char(min_date,'YYYY-MM-DD')), ('max_date', to_char(max_date,'YYYY-MM-DD')),
    ('total_spend', spend::text), ('total_impressions', impressions::text), ('total_reach', reach::text),
    ('total_clicks', clicks::text), ('total_leads', leads::text), ('total_value', value::text)
) as v(check_name, value)
union all
select 'dup_campaign_ids', 'Facebook', count(*)::text
from (select campaign_id from public.facebook_campaign group by 1 having count(*) > 1) d
union all
select 'dup_adset_ids', 'Facebook', count(*)::text
from (select adset_id from public.facebook_adset group by 1 having count(*) > 1) d
union all
select 'orphan_campaign_rows', 'Facebook', count(*)::text
from public.facebook_ads_basic_daily f
where not exists (select 1 from public.facebook_campaign c where c.campaign_id = f.campaign_id)
union all
select 'orphan_adset_rows', 'Facebook', count(*)::text
from public.facebook_ads_basic_daily f
where not exists (select 1 from public.facebook_adset a where a.adset_id = f.adset_id)
order by 2, 1;
