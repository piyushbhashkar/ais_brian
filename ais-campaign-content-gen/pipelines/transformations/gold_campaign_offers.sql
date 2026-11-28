-- App-facing offer catalog: latest version of each offer x segment across all drops, CONTRACT_V2 columns only.
CREATE OR REFRESH MATERIALIZED VIEW gold_campaign_offers
COMMENT 'Latest AIS offer x segment rows for Campaign Studio. quality_issues is empty when the row is campaign-ready.'
AS SELECT
  offer_code, package_name_en, package_name_th, product_line, current_price_thb, target_price_thb, vat_mode,
  data_tiers_json, voice_json, freebies_json, validity_days, ussd, action_link,
  segment_code, segment_name, segment_description, segment_size, granularity, channels,
  launch_date, offer_end_date, priority, source_file, ingested_at, quality_issues
FROM silver_campaign_offers
QUALIFY row_number() OVER (PARTITION BY offer_code, segment_code ORDER BY ingested_at DESC, source_file DESC) = 1;
