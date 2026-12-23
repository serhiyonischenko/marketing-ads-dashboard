-- Частина 1. Дослідження структури (запускати в DBeaver блоками, нічого не змінює)

-- 1. Колонки й типи всіх 4 таблиць
select table_name, ordinal_position, column_name, data_type, is_nullable
from information_schema.columns
where table_schema = 'public'
  and table_name in ('facebook_ads_basic_daily','facebook_campaign','facebook_adset','google_ads_basic_daily')
order by table_name, ordinal_position;

-- 2. Кількість рядків (факти: *_ads_basic_daily; довідники: facebook_campaign, facebook_adset)
select 'facebook_ads_basic_daily' as table_name, count(*) from public.facebook_ads_basic_daily
union all select 'google_ads_basic_daily', count(*) from public.google_ads_basic_daily
union all select 'facebook_campaign', count(*) from public.facebook_campaign
union all select 'facebook_adset', count(*) from public.facebook_adset;

-- 3. Зразки даних
select * from public.facebook_ads_basic_daily limit 20;
select * from public.google_ads_basic_daily limit 20;
select * from public.facebook_campaign limit 20;
select * from public.facebook_adset limit 20;

-- 4. Які utm_campaign є насправді (шукаємо 'nan', %XX, '+', великі літери)
select substring(url_parameters from '(?i)(?:^|[?&])utm_campaign=([^&#]*)') as raw_utm, count(*)
from (select url_parameters from public.facebook_ads_basic_daily
      union all
      select url_parameters from public.google_ads_basic_daily) t
group by 1 order by 2 desc;
