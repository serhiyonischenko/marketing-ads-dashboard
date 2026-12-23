-- СИНТЕТИЧНІ дані з навмисними пастками. НЕ дані курсу, лише для перевірки логіки SQL.
create table facebook_campaign(campaign_id text, campaign_name text);
create table facebook_adset(adset_id text, adset_name text);
create table facebook_ads_basic_daily(ad_date date, campaign_id text, adset_id text, spend int, impressions int, reach int, clicks int, leads int, value int, url_parameters text);
create table google_ads_basic_daily(ad_date date, campaign_name text, adset_name text, spend int, impressions int, reach int, clicks int, leads int, value int, url_parameters text);
insert into facebook_campaign values ('c1','Lookalike'),('c2','Brand'),('c3','Promo');
insert into facebook_adset values ('a1','Broad'),('a2','Narrow');
insert into facebook_ads_basic_daily
select d::date, 'c'||(1+n%3), 'a'||(1+n%2), 1000+(n*137)%900, 20000+(n*911)%7000, 15000+(n*577)%4000, 300+(n*37)%200, (n*7)%25, 1500+(n*271)%2500,
 (array['utm_source=facebook&utm_campaign=Summer%20Sale','utm_campaign=nan&utm_medium=cpc','utm_campaign=%D0%9A%D1%83%D1%80%D1%81','utm_source=fb','utm_source=facebook&utm_campaign=NaN','xutm_campaign=bad&utm_campaign=data+analyst'])[1+n%6]
from (select d, row_number() over() n from generate_series('2023-11-01'::date,'2024-03-31','1 day') d) s;
insert into google_ads_basic_daily
select d::date, (array['Brand','Search'])[1+n%2], 'Generic', 700+(n*91)%800, 9000+(n*613)%5000, 7000+(n*331)%2000, 200+(n*29)%150, (n*5)%18, 900+(n*173)%2100,
 (array['utm_campaign=search%2Bbrand','utm_campaign=nan','utm_campaign=brand'])[1+n%3]
from (select d, row_number() over() n from generate_series('2023-11-01'::date,'2024-03-31','1 day') d) s;
-- повністю однакові рядки (UNION їх загубив би), NULL-метрики, невідомий campaign_id
insert into google_ads_basic_daily select * from google_ads_basic_daily where ad_date='2024-01-10';
insert into facebook_ads_basic_daily values ('2024-02-02','c1','a1',null,null,null,null,null,null,null),('2024-02-03','c99','a1',500,4000,3000,80,3,900,'utm_campaign=');
