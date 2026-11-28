CREATE SCHEMA IF NOT EXISTS ${catalog}.${schema} COMMENT 'AIS campaign studio: briefs, comm plans, creatives';
CREATE VOLUME IF NOT EXISTS ${catalog}.${schema}.assets COMMENT 'Creative backgrounds and rendered creatives';
CREATE TABLE IF NOT EXISTS ${catalog}.${schema}.campaign_briefs (brief_id STRING NOT NULL, payload STRING, status STRING, updated_at TIMESTAMP) USING DELTA;
CREATE TABLE IF NOT EXISTS ${catalog}.${schema}.comm_plans (brief_id STRING NOT NULL, message_id STRING NOT NULL, channel STRING, stage_key STRING, payload STRING, report STRING, generated_at TIMESTAMP, model STRING) USING DELTA;
CREATE TABLE IF NOT EXISTS ${catalog}.${schema}.creatives (creative_id STRING NOT NULL, brief_id STRING, message_id STRING, payload STRING, background_path STRING, rendered_paths STRING, updated_at TIMESTAMP) USING DELTA;
CREATE TABLE IF NOT EXISTS ${catalog}.${schema}.generation_log (run_id STRING NOT NULL, kind STRING, brief_id STRING, status STRING, started_at TIMESTAMP, finished_at TIMESTAMP, detail STRING) USING DELTA;
