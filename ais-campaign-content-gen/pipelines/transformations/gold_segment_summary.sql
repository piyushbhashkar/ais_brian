CREATE OR REFRESH MATERIALIZED VIEW gold_segment_summary
COMMENT 'One row per segment: how many offers target it, its size, price range, offer window and rows needing facts.'
AS SELECT
  segment_code,
  first(segment_name) AS segment_name,
  first(product_line) AS product_line,
  first(granularity) AS granularity,
  max(segment_size) AS segment_size,
  count(DISTINCT offer_code) AS offer_count,
  min(target_price_thb) AS min_target_price_thb,
  max(target_price_thb) AS max_target_price_thb,
  min(launch_date) AS first_launch_date,
  max(offer_end_date) AS last_offer_end_date,
  count_if(size(quality_issues) > 0) AS rows_with_quality_issues
FROM gold_campaign_offers
GROUP BY segment_code;
