-- Raw catalog drops, one row per sheet row. Every catalog column lands as STRING so a malformed cell
-- (for example a price typed as "399 บาท") reaches silver, where it is flagged instead of failing the load.
CREATE OR REFRESH STREAMING TABLE bronze_offer_drops (
  offer_code STRING, package_name_en STRING, package_name_th STRING, product_line STRING, current_price_thb STRING, target_price_thb STRING, vat_mode STRING, data_tier_1_gb STRING, data_tier_1_speed STRING, data_tier_2_gb STRING, data_tier_2_speed STRING, data_tier_3_gb STRING, data_tier_3_speed STRING, voice_all_networks_min STRING, voice_per_call_cap_min STRING, voice_onnet_free_24h STRING, voice_onnet_per_call_cap_min STRING, voice_excess_rate_thb_per_min STRING, freebie_1_kind STRING, freebie_1_name_en STRING, freebie_1_name_th STRING, freebie_1_data_gb STRING, freebie_1_validity_days STRING, freebie_1_validity_hours STRING, freebie_1_free_months STRING, freebie_1_price_after_thb STRING, freebie_2_kind STRING, freebie_2_name_en STRING, freebie_2_name_th STRING, freebie_2_data_gb STRING, freebie_2_validity_days STRING, freebie_2_validity_hours STRING, freebie_2_free_months STRING, freebie_2_price_after_thb STRING, validity_days STRING, ussd STRING, action_link STRING, segment_code STRING, segment_name STRING, segment_description STRING, segment_size STRING, granularity STRING, channels STRING, launch_date STRING, offer_end_date STRING, priority STRING,
  _rescued_data STRING,
  source_file STRING,
  file_modified_at TIMESTAMP,
  ingested_at TIMESTAMP
)
COMMENT 'Raw AIS offer catalog drops (xlsx or csv) from the offer_drops volume folder, all columns as text.';

CREATE FLOW offer_drops_xlsx AS INSERT INTO bronze_offer_drops BY NAME
SELECT *, _metadata.file_path AS source_file, _metadata.file_modification_time AS file_modified_at,
       current_timestamp() AS ingested_at
FROM STREAM read_files(
  '${offer_drops_path}',
  format => 'excel',
  headerRows => 1,
  pathGlobFilter => '*.xlsx',
  rescuedDataColumn => '_rescued_data',
  schema => 'offer_code STRING, package_name_en STRING, package_name_th STRING, product_line STRING, current_price_thb STRING, target_price_thb STRING, vat_mode STRING, data_tier_1_gb STRING, data_tier_1_speed STRING, data_tier_2_gb STRING, data_tier_2_speed STRING, data_tier_3_gb STRING, data_tier_3_speed STRING, voice_all_networks_min STRING, voice_per_call_cap_min STRING, voice_onnet_free_24h STRING, voice_onnet_per_call_cap_min STRING, voice_excess_rate_thb_per_min STRING, freebie_1_kind STRING, freebie_1_name_en STRING, freebie_1_name_th STRING, freebie_1_data_gb STRING, freebie_1_validity_days STRING, freebie_1_validity_hours STRING, freebie_1_free_months STRING, freebie_1_price_after_thb STRING, freebie_2_kind STRING, freebie_2_name_en STRING, freebie_2_name_th STRING, freebie_2_data_gb STRING, freebie_2_validity_days STRING, freebie_2_validity_hours STRING, freebie_2_free_months STRING, freebie_2_price_after_thb STRING, validity_days STRING, ussd STRING, action_link STRING, segment_code STRING, segment_name STRING, segment_description STRING, segment_size STRING, granularity STRING, channels STRING, launch_date STRING, offer_end_date STRING, priority STRING'
);

CREATE FLOW offer_drops_csv AS INSERT INTO bronze_offer_drops BY NAME
SELECT *, _metadata.file_path AS source_file, _metadata.file_modification_time AS file_modified_at,
       current_timestamp() AS ingested_at
FROM STREAM read_files(
  '${offer_drops_path}',
  format => 'csv',
  header => true,
  multiLine => true,
  pathGlobFilter => '*.csv',
  rescuedDataColumn => '_rescued_data',
  schema => 'offer_code STRING, package_name_en STRING, package_name_th STRING, product_line STRING, current_price_thb STRING, target_price_thb STRING, vat_mode STRING, data_tier_1_gb STRING, data_tier_1_speed STRING, data_tier_2_gb STRING, data_tier_2_speed STRING, data_tier_3_gb STRING, data_tier_3_speed STRING, voice_all_networks_min STRING, voice_per_call_cap_min STRING, voice_onnet_free_24h STRING, voice_onnet_per_call_cap_min STRING, voice_excess_rate_thb_per_min STRING, freebie_1_kind STRING, freebie_1_name_en STRING, freebie_1_name_th STRING, freebie_1_data_gb STRING, freebie_1_validity_days STRING, freebie_1_validity_hours STRING, freebie_1_free_months STRING, freebie_1_price_after_thb STRING, freebie_2_kind STRING, freebie_2_name_en STRING, freebie_2_name_th STRING, freebie_2_data_gb STRING, freebie_2_validity_days STRING, freebie_2_validity_hours STRING, freebie_2_free_months STRING, freebie_2_price_after_thb STRING, validity_days STRING, ussd STRING, action_link STRING, segment_code STRING, segment_name STRING, segment_description STRING, segment_size STRING, granularity STRING, channels STRING, launch_date STRING, offer_end_date STRING, priority STRING'
);
