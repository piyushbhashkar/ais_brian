CREATE OR REFRESH MATERIALIZED VIEW gold_campaign_results (
  CONSTRAINT clicks_not_above_sends EXPECT (clicks <= sends),
  CONSTRAINT conversions_not_above_clicks EXPECT (conversions <= clicks)
)
COMMENT 'Campaign performance per brief, channel, variant and content_key: totals plus open, click and conversion rates. content_key joins content_activation and is NULL for results recorded without one.'
AS SELECT
  brief_id,
  content_key,
  upper(channel) AS channel,
  upper(variant) AS variant,
  sum(sends) AS sends,
  sum(opens) AS opens,
  sum(clicks) AS clicks,
  sum(conversions) AS conversions,
  round(sum(revenue_thb), 2) AS revenue_thb,
  round(try_divide(sum(opens), sum(sends)), 4) AS open_rate,
  round(try_divide(sum(clicks), sum(sends)), 4) AS click_rate,
  round(try_divide(sum(conversions), sum(clicks)), 4) AS conversion_rate,
  min(send_date) AS first_send_date,
  max(send_date) AS last_send_date
FROM bronze_campaign_results
GROUP BY brief_id, content_key, upper(channel), upper(variant);
