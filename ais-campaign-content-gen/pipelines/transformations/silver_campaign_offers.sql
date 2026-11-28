-- Typed, normalized catalog rows. Expectations only warn: every row is kept and its problems are listed in
-- quality_issues, so the app can show "needs facts" instead of silently losing an offer.
CREATE OR REFRESH STREAMING TABLE silver_campaign_offers (
  CONSTRAINT offer_code_present EXPECT (offer_code IS NOT NULL),
  CONSTRAINT ussd_present EXPECT (ussd IS NOT NULL),
  CONSTRAINT current_price_numeric EXPECT (current_price_thb IS NOT NULL),
  CONSTRAINT target_price_numeric EXPECT (target_price_thb IS NOT NULL),
  CONSTRAINT end_date_valid EXPECT (offer_end_date IS NOT NULL),
  CONSTRAINT end_date_after_ingest EXPECT (offer_end_date >= CAST(ingested_at AS DATE)),
  CONSTRAINT end_after_launch EXPECT (offer_end_date >= launch_date),
  CONSTRAINT product_line_known EXPECT (product_line IN ('prepaid', 'postpaid')),
  CONSTRAINT granularity_known EXPECT (granularity IN ('micro', 'broad')),
  CONSTRAINT vat_mode_known EXPECT (vat_mode IN ('incl', 'excl'))
)
COMMENT 'Typed AIS offer x segment rows. quality_issues lists every failed check; no row is dropped.'
AS
WITH raw AS (
  SELECT
    nullif(trim(offer_code), '') AS offer_code,
    nullif(trim(package_name_en), '') AS package_name_en,
    nullif(trim(package_name_th), '') AS package_name_th_raw,
    lower(trim(product_line)) AS product_line,
    nullif(trim(current_price_thb), '') AS current_price_raw,
    nullif(trim(target_price_thb), '') AS target_price_raw,
    lower(trim(vat_mode)) AS vat_mode,
    filter(array(
      named_struct('amount_gb', try_cast(data_tier_1_gb AS DOUBLE), 'speed', nullif(trim(data_tier_1_speed), '')),
      named_struct('amount_gb', try_cast(data_tier_2_gb AS DOUBLE), 'speed', nullif(trim(data_tier_2_speed), '')),
      named_struct('amount_gb', try_cast(data_tier_3_gb AS DOUBLE), 'speed', nullif(trim(data_tier_3_speed), ''))
    ), t -> t.speed IS NOT NULL) AS data_tiers,
    named_struct(
      'all_networks_min', try_cast(voice_all_networks_min AS INT),
      'per_call_cap_min', try_cast(voice_per_call_cap_min AS INT),
      'onnet_free_24h', upper(trim(voice_onnet_free_24h)) IN ('Y', 'YES', 'TRUE', '1'),
      'onnet_per_call_cap_min', try_cast(voice_onnet_per_call_cap_min AS INT),
      'excess_rate_thb_per_min', try_cast(voice_excess_rate_thb_per_min AS DOUBLE)
    ) AS voice,
    filter(array(
      named_struct('kind', nullif(trim(freebie_1_kind), ''), 'name_en', freebie_1_name_en, 'name_th', freebie_1_name_th,
        'data_gb', try_cast(freebie_1_data_gb AS DOUBLE), 'validity_days', try_cast(freebie_1_validity_days AS INT),
        'validity_hours', try_cast(freebie_1_validity_hours AS INT), 'free_months', try_cast(freebie_1_free_months AS INT),
        'price_after_thb', try_cast(freebie_1_price_after_thb AS DOUBLE)),
      named_struct('kind', nullif(trim(freebie_2_kind), ''), 'name_en', freebie_2_name_en, 'name_th', freebie_2_name_th,
        'data_gb', try_cast(freebie_2_data_gb AS DOUBLE), 'validity_days', try_cast(freebie_2_validity_days AS INT),
        'validity_hours', try_cast(freebie_2_validity_hours AS INT), 'free_months', try_cast(freebie_2_free_months AS INT),
        'price_after_thb', try_cast(freebie_2_price_after_thb AS DOUBLE))
    ), f -> f.kind IS NOT NULL) AS freebies,
    try_cast(validity_days AS INT) AS validity_days,
    nullif(trim(ussd), '') AS ussd,
    nullif(trim(action_link), '') AS action_link,
    nullif(trim(segment_code), '') AS segment_code,
    trim(segment_name) AS segment_name,
    trim(segment_description) AS segment_description,
    try_cast(segment_size AS BIGINT) AS segment_size,
    lower(trim(granularity)) AS granularity,
    filter(transform(split(coalesce(channels, ''), '[|,;]'), c -> upper(trim(c))), c -> c != '') AS channels,
    try_cast(left(trim(launch_date), 10) AS DATE) AS launch_date,
    nullif(trim(offer_end_date), '') AS offer_end_date_raw,
    try_cast(left(trim(offer_end_date), 10) AS DATE) AS offer_end_date,
    try_cast(priority AS INT) AS priority,
    source_file,
    ingested_at
  FROM STREAM(bronze_offer_drops)
),
typed AS (
  SELECT *,
    try_cast(current_price_raw AS DOUBLE) AS current_price_thb,
    try_cast(target_price_raw AS DOUBLE) AS target_price_thb,
    package_name_th_raw IS NULL AND package_name_en IS NOT NULL AS package_name_th_model_filled
  FROM raw
)
SELECT
  offer_code,
  package_name_en,
  CASE WHEN package_name_th_model_filled THEN ai_translate(package_name_en, 'th') ELSE package_name_th_raw END
    AS package_name_th,
  package_name_th_model_filled,
  product_line,
  current_price_thb,
  target_price_thb,
  vat_mode,
  to_json(data_tiers, map('ignoreNullFields', 'false')) AS data_tiers_json,
  to_json(voice, map('ignoreNullFields', 'false')) AS voice_json,
  to_json(freebies, map('ignoreNullFields', 'false')) AS freebies_json,
  validity_days,
  ussd,
  action_link,
  segment_code,
  segment_name,
  segment_description,
  segment_size,
  granularity,
  channels,
  launch_date,
  offer_end_date,
  priority,
  source_file,
  ingested_at,
  filter(array(
    CASE WHEN offer_code IS NULL THEN 'missing_offer_code' END,
    CASE WHEN ussd IS NULL THEN 'missing_ussd' END,
    CASE WHEN current_price_raw IS NULL THEN 'missing_current_price' END,
    CASE WHEN current_price_raw IS NOT NULL AND current_price_thb IS NULL
         THEN concat('current_price_not_numeric: ', current_price_raw) END,
    CASE WHEN target_price_raw IS NULL THEN 'missing_target_price' END,
    CASE WHEN target_price_raw IS NOT NULL AND target_price_thb IS NULL
         THEN concat('target_price_not_numeric: ', target_price_raw) END,
    CASE WHEN offer_end_date_raw IS NULL THEN 'missing_offer_end_date' END,
    CASE WHEN offer_end_date_raw IS NOT NULL AND offer_end_date IS NULL
         THEN concat('offer_end_date_invalid: ', offer_end_date_raw) END,
    CASE WHEN offer_end_date < CAST(ingested_at AS DATE)
         THEN concat('offer_end_date_in_past: ', CAST(offer_end_date AS STRING)) END,
    CASE WHEN offer_end_date < launch_date THEN 'offer_end_before_launch' END,
    CASE WHEN product_line NOT IN ('prepaid', 'postpaid') OR product_line IS NULL THEN 'unknown_product_line' END,
    CASE WHEN granularity NOT IN ('micro', 'broad') OR granularity IS NULL THEN 'unknown_granularity' END,
    CASE WHEN vat_mode NOT IN ('incl', 'excl') OR vat_mode IS NULL THEN 'unknown_vat_mode' END,
    CASE WHEN package_name_th_model_filled THEN 'package_name_th_model_filled' END
  ), x -> x IS NOT NULL) AS quality_issues
FROM typed;
