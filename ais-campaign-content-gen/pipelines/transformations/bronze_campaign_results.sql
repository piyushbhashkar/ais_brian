CREATE OR REFRESH STREAMING TABLE bronze_campaign_results
COMMENT 'Raw per-day send results by brief, channel and variant from the campaign_results volume folder. content_key (last column, NULL in older files) joins content_activation.'
AS SELECT *, _metadata.file_path AS source_file, current_timestamp() AS ingested_at
FROM STREAM read_files(
  '${campaign_results_path}',
  format => 'csv',
  header => true,
  rescuedDataColumn => '_rescued_data',
  schema => 'brief_id STRING, channel STRING, variant STRING, send_date DATE, sends BIGINT, opens BIGINT, clicks BIGINT, conversions BIGINT, revenue_thb DOUBLE, content_key STRING'
);
