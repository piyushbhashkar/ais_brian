-- The five read-only table functions the Campaign Agent calls (agents/campaign_agent/agent_server/tools.py), built over
-- this bundle's own pipeline tables, for workspaces that do not have the NBO demo's ${catalog}.ai functions.
-- Names and parameters match tools.py. Columns come from the offer catalog and campaign_results, not a customer 360,
-- so they differ from the NBO demo's. get_churn_risk_summary returns no rows because this bundle has no churn data.
-- IF NOT EXISTS keeps functions that already exist. Run after the first pipeline update, with scripts/run_sql.sh:
--   FUNCTION_SCHEMA=<uc_function_schema> ... scripts/run_sql.sh scripts/setup_agent_functions.sql

CREATE SCHEMA IF NOT EXISTS ${catalog}.${function_schema};

CREATE FUNCTION IF NOT EXISTS ${catalog}.${function_schema}.get_segment_overview()
RETURNS TABLE (segment_code STRING, segment_name STRING, product_line STRING, customer_count BIGINT, offer_count BIGINT,
               avg_target_price_thb DOUBLE)
COMMENT 'Campaign Studio fallback: subscribers, offer count and average offered price per catalog segment.'
RETURN SELECT segment_code, first(segment_name), first(product_line), CAST(max(segment_size) AS BIGINT),
              CAST(count(DISTINCT offer_code) AS BIGINT), round(avg(target_price_thb), 2)
FROM ${catalog}.${schema}.gold_campaign_offers
GROUP BY segment_code
ORDER BY 4 DESC;

CREATE FUNCTION IF NOT EXISTS ${catalog}.${function_schema}.get_campaign_performance(days INT DEFAULT 30)
RETURNS TABLE (event_date DATE, total_impressions BIGINT, total_clicks BIGINT, total_orders BIGINT, ctr DOUBLE,
               conversion_rate DOUBLE)
COMMENT 'Campaign Studio fallback: daily sends, clicks and conversions over the last N days of campaign_results, counted back from the latest send date.'
RETURN SELECT send_date, CAST(sum(sends) AS BIGINT), CAST(sum(clicks) AS BIGINT), CAST(sum(conversions) AS BIGINT),
              round(try_divide(sum(clicks), sum(sends)), 4), round(try_divide(sum(conversions), sum(clicks)), 4)
FROM ${catalog}.${schema}.bronze_campaign_results
WHERE send_date > (SELECT date_sub(max(send_date), get_campaign_performance.days) FROM ${catalog}.${schema}.bronze_campaign_results)
GROUP BY send_date
ORDER BY send_date DESC
LIMIT 30;

CREATE FUNCTION IF NOT EXISTS ${catalog}.${function_schema}.get_offer_effectiveness(min_conversions INT DEFAULT 5)
RETURNS TABLE (offer_id STRING, offer_name STRING, total_impressions BIGINT, total_orders BIGINT, conversion_rate DOUBLE,
               total_revenue DOUBLE, avg_revenue_per_order DOUBLE)
COMMENT 'Campaign Studio fallback: campaigns (brief_id) with at least N conversions, with sends, conversion rate and revenue in THB.'
RETURN SELECT brief_id, brief_id, CAST(sum(sends) AS BIGINT), CAST(sum(conversions) AS BIGINT),
              round(try_divide(sum(conversions), sum(sends)), 4), round(sum(revenue_thb), 2),
              round(try_divide(sum(revenue_thb), sum(conversions)), 2)
FROM ${catalog}.${schema}.gold_campaign_results
GROUP BY brief_id
HAVING sum(conversions) >= get_offer_effectiveness.min_conversions
ORDER BY 5 DESC
LIMIT 20;

CREATE FUNCTION IF NOT EXISTS ${catalog}.${function_schema}.get_churn_risk_summary()
RETURNS TABLE (segment STRING, unique_customers_at_risk BIGINT, avg_risk_score DOUBLE, max_risk_score DOUBLE,
               signals_very_high BIGINT, signals_high BIGINT, signals_medium BIGINT)
COMMENT 'Campaign Studio fallback: always empty. This workspace has no churn model output.'
RETURN SELECT CAST(NULL AS STRING), CAST(NULL AS BIGINT), CAST(NULL AS DOUBLE), CAST(NULL AS DOUBLE),
              CAST(NULL AS BIGINT), CAST(NULL AS BIGINT), CAST(NULL AS BIGINT)
WHERE false;

CREATE FUNCTION IF NOT EXISTS ${catalog}.${function_schema}.get_channel_capacity()
RETURNS TABLE (channel_id STRING, total_impressions BIGINT, total_clicks BIGINT, ctr DOUBLE, total_orders BIGINT,
               total_revenue DOUBLE)
COMMENT 'Campaign Studio fallback: sends, clicks, click rate, conversions and revenue in THB per channel.'
RETURN SELECT channel, CAST(sum(sends) AS BIGINT), CAST(sum(clicks) AS BIGINT), round(try_divide(sum(clicks), sum(sends)), 4),
              CAST(sum(conversions) AS BIGINT), round(sum(revenue_thb), 2)
FROM ${catalog}.${schema}.gold_campaign_results
GROUP BY channel
ORDER BY 2 DESC;
