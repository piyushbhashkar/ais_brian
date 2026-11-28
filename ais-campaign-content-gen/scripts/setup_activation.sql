-- Content contract for CustomerLake Campaign Agents, Braze and other audience tools. Rerun safe. See docs/ACTIVATION_CONTRACT.md.
-- Run with scripts/run_sql.sh, which fills ${catalog}, ${schema} and ${app_sp} and runs each statement as its own query:
--   APP=ais-campaign-studio SCHEMA=campaign_studio scripts/run_sql.sh scripts/setup_activation.sql

CREATE TABLE IF NOT EXISTS ${catalog}.${schema}.merge_variable_map (
  destination STRING NOT NULL COMMENT 'customerlake or braze.',
  variable STRING NOT NULL COMMENT 'Merge tag name as Campaign Studio writes it, for example first_name in {{first_name}}.',
  render_tag STRING NOT NULL COMMENT 'What the tag becomes in this destination dialect.',
  profile_column STRING COMMENT 'Profile column or attribute the destination fills the tag from.',
  attribute_kind STRING COMMENT 'standard or custom (Braze), profile_column (CustomerLake).',
  source STRING COMMENT 'Where the dialect comes from: a docs URL, or assumed.'
)
COMMENT 'One row per destination x merge variable. Variables missing here render as {{custom_attribute.${name}}} for Braze and stay {{name}} for CustomerLake.';

MERGE INTO ${catalog}.${schema}.merge_variable_map t
USING (
  SELECT 'customerlake' AS destination, 'first_name' AS variable, '{{first_name}}' AS render_tag, 'first_name' AS profile_column,
         'profile_column' AS attribute_kind, 'assumed: CustomerLake maps personalization variables to profile columns, no public docs on the input format' AS source
  UNION ALL
  SELECT 'braze', 'first_name', '{{${first_name}}}', 'first_name', 'standard',
         'https://www.braze.com/docs/user_guide/personalization_and_dynamic_content/liquid/supported_personalization_tags'
) AS s
ON t.destination = s.destination AND t.variable = s.variable
WHEN NOT MATCHED THEN INSERT *;

CREATE TABLE IF NOT EXISTS ${catalog}.${schema}.creative_publications (
  creative_id STRING NOT NULL COMMENT 'Campaign Studio creative id.',
  language STRING NOT NULL COMMENT 'th or en.',
  asset_url STRING NOT NULL COMMENT 'Public HTTPS URL of the rendered PNG.',
  host STRING COMMENT 'Where the URL is served from, for example braze_media_library or signed_url_service.',
  published_at TIMESTAMP NOT NULL COMMENT 'When the PNG was published (UTC).'
)
COMMENT 'Public URLs for rendered creatives. Empty until a publish step exists. content_activation.creative_asset_url reads it.';

CREATE OR REPLACE TABLE ${catalog}.${schema}.audience_segment_members
COMMENT 'SYNTHETIC sample of the audience input shape: one row per customer x segment_code. Replace with a view over the CustomerLake audience or NBO output.'
AS SELECT
  concat('SYN-', lpad(CAST(id AS STRING), 6, '0')) AS customer_id,
  CASE WHEN id <= 300 THEN 'PO-SEG003' ELSE 'PO-SEG002' END AS segment_code,
  CASE WHEN id % 5 = 0 THEN 'en' ELSE 'th' END AS preferred_language,
  DATE'2026-11-23' AS as_of_date
FROM range(1, 501) AS r(id);

CREATE OR REPLACE VIEW ${catalog}.${schema}.content_activation (
  content_key COMMENT 'Stable id of one sendable unit: brief_id:message_id:creative_slot:language. Outcomes join back on it.',
  brief_id COMMENT 'Campaign Studio brief id.',
  campaign_name COMMENT 'Campaign name shown in Campaign Studio.',
  offer_code COMMENT 'Catalog offer code, or the plan code for briefs not imported from the catalog.',
  segment_code COMMENT 'Catalog segment code. Audience join key. NULL for briefs not imported from the catalog.',
  granularity COMMENT 'micro or broad segment, from the catalog row.',
  message_id COMMENT 'Message id in the comm plan, for example MMS-S2.',
  channel COMMENT 'SMS, MMS or PNS.',
  stage_key COMMENT 'Journey stage key (S1, S2, ...).',
  send_offset COMMENT 'Send day relative to launch. D1 is the launch date, D0 the day before, D1+5 five days after launch.',
  send_date COMMENT 'launch_date shifted by send_offset. Start of the send window.',
  offer_end_date COMMENT 'Last day the offer is valid. End of the send window.',
  language COMMENT 'th or en.',
  creative_slot COMMENT 'Placement of the creative (mms_v1, pns_v3, mms_v1_youth) or text for a message with no creative.',
  variant COMMENT 'Creative variant number. NULL for text rows.',
  audience_variant COMMENT 'core or a named sub-audience. NULL for text rows.',
  header COMMENT 'Header with Campaign Studio merge tags ({{first_name}}). Also the CustomerLake form (assumed). NULL for SMS.',
  body COMMENT 'Body with Campaign Studio merge tags ({{first_name}}). Also the CustomerLake form (assumed).',
  header_braze COMMENT 'Header with merge tags rendered as Braze Liquid.',
  body_braze COMMENT 'Body with merge tags rendered as Braze Liquid.',
  merge_variables COMMENT 'Distinct merge tag names in header and body, without braces. See merge_variable_map.',
  cta_ussd COMMENT 'USSD code the message asks the subscriber to dial.',
  action_link COMMENT 'Deep link or URL for the call to action.',
  creative_id COMMENT 'Campaign Studio creative id. NULL for text rows.',
  creative_volume_path COMMENT 'Rendered PNG in the Unity Catalog volume. Not public.',
  creative_asset_url COMMENT 'Public HTTPS URL of the PNG from creative_publications. NULL until a publish step runs.',
  status COMMENT 'approved or exported. Only these statuses appear.',
  approved_by COMMENT 'Reviewer who approved the brief.',
  approved_at COMMENT 'When the brief was approved (UTC).',
  updated_at COMMENT 'Latest change to the brief, plan, creative or publication. Incremental syncs such as Braze Cloud Data Ingestion read it.'
)
COMMENT 'Content contract: one row per approved Campaign Studio brief x message x creative x language. Join segment_code to an audience. Outcomes key on content_key. See docs/ACTIVATION_CONTRACT.md.'
AS
WITH briefs AS (
  SELECT
    brief_id,
    get_json_object(payload, '$.campaign_name') AS campaign_name,
    coalesce(get_json_object(payload, '$.catalog.offer_code'), get_json_object(payload, '$.offer.plan_code')) AS offer_code,
    get_json_object(payload, '$.catalog.segment_code') AS segment_code,
    get_json_object(payload, '$.catalog.granularity') AS granularity,
    CAST(get_json_object(payload, '$.launch_date') AS DATE) AS launch_date,
    get_json_object(payload, '$.offer.ussd') AS cta_ussd,
    get_json_object(payload, '$.offer.action_link') AS action_link,
    CAST(get_json_object(payload, '$.offer.offer_end_date') AS DATE) AS offer_end_date,
    status,
    get_json_object(payload, '$.approved_by') AS approved_by,
    CAST(get_json_object(payload, '$.approved_at') AS TIMESTAMP) AS approved_at,
    updated_at
  FROM ${catalog}.${schema}.campaign_briefs${app_table_suffix}
  WHERE status IN ('approved', 'exported')
),
messages AS (
  SELECT
    p.brief_id,
    p.message_id,
    p.channel,
    p.stage_key,
    get_json_object(p.payload, '$.send_offset') AS send_offset,
    l.language,
    regexp_replace(get_json_object(p.payload, concat('$.header_', l.language)), r'\{\{\s*([A-Za-z0-9_]+)\s*\}\}', '{{$1}}') AS header,
    regexp_replace(get_json_object(p.payload, concat('$.body_', l.language)), r'\{\{\s*([A-Za-z0-9_]+)\s*\}\}', '{{$1}}') AS body,
    p.generated_at
  FROM ${catalog}.${schema}.comm_plans${app_table_suffix} p
  CROSS JOIN (VALUES ('th'), ('en')) AS l(language)
  WHERE p.payload IS NOT NULL
),
creatives AS (
  SELECT
    creative_id,
    brief_id,
    message_id,
    CAST(get_json_object(payload, '$.variant') AS INT) AS variant,
    coalesce(get_json_object(payload, '$.audience_variant'), 'core') AS audience_variant,
    concat(lower(get_json_object(payload, '$.channel')), '_v', get_json_object(payload, '$.variant'),
           CASE WHEN coalesce(get_json_object(payload, '$.audience_variant'), 'core') = 'core' THEN ''
                ELSE concat('_', get_json_object(payload, '$.audience_variant')) END) AS creative_slot,
    from_json(nullif(rendered_paths, ''), 'map<string,string>') AS rendered,
    updated_at
  FROM ${catalog}.${schema}.creatives${app_table_suffix}
),
braze AS (
  SELECT map_from_entries(collect_list(struct(variable, render_tag))) AS tags
  FROM ${catalog}.${schema}.merge_variable_map
  WHERE destination = 'braze'
),
slots AS (
  SELECT
    m.*,
    array_distinct(regexp_extract_all(concat_ws(' ', m.header, m.body), r'\{\{([A-Za-z0-9_]+)\}\}', 1)) AS merge_variables,
    c.creative_id,
    c.variant,
    c.audience_variant,
    coalesce(c.creative_slot, 'text') AS creative_slot,
    element_at(c.rendered, m.language) AS creative_volume_path,
    c.updated_at AS creative_updated_at
  FROM messages m
  LEFT JOIN creatives c ON c.brief_id = m.brief_id AND c.message_id = m.message_id
)
SELECT
  concat_ws(':', b.brief_id, s.message_id, s.creative_slot, s.language) AS content_key,
  b.brief_id,
  b.campaign_name,
  b.offer_code,
  b.segment_code,
  b.granularity,
  s.message_id,
  s.channel,
  s.stage_key,
  s.send_offset,
  date_add(b.launch_date,
           CAST(regexp_extract(s.send_offset, r'^D(\d+)', 1) AS INT) - 1
           + coalesce(CAST(nullif(regexp_extract(s.send_offset, r'\+(\d+)$', 1), '') AS INT), 0)) AS send_date,
  b.offer_end_date,
  s.language,
  s.creative_slot,
  s.variant,
  s.audience_variant,
  s.header,
  s.body,
  aggregate(s.merge_variables, s.header, (acc, v) ->
    replace(acc, concat('{{', v, '}}'), coalesce(element_at(z.tags, v), concat('{{custom_attribute.${', v, '}}}')))) AS header_braze,
  aggregate(s.merge_variables, s.body, (acc, v) ->
    replace(acc, concat('{{', v, '}}'), coalesce(element_at(z.tags, v), concat('{{custom_attribute.${', v, '}}}')))) AS body_braze,
  s.merge_variables,
  b.cta_ussd,
  b.action_link,
  s.creative_id,
  s.creative_volume_path,
  pub.asset_url AS creative_asset_url,
  b.status,
  b.approved_by,
  b.approved_at,
  greatest(b.updated_at, s.generated_at, s.creative_updated_at, pub.published_at) AS updated_at
FROM briefs b
JOIN slots s ON s.brief_id = b.brief_id
CROSS JOIN braze z
LEFT JOIN ${catalog}.${schema}.creative_publications pub
  ON pub.creative_id = s.creative_id AND pub.language = s.language;

CREATE OR REPLACE VIEW ${catalog}.${schema}.audience_content (
  customer_id COMMENT 'Customer id from the membership source.',
  segment_code COMMENT 'Segment the customer belongs to. Equals content_activation.segment_code.',
  content_key COMMENT 'The content row this customer gets. Record outcomes against it.',
  brief_id COMMENT 'Campaign Studio brief id.',
  message_id COMMENT 'Message id in the comm plan.',
  channel COMMENT 'SMS, MMS or PNS.',
  language COMMENT 'Customer preferred_language, th when unknown.',
  variant COMMENT 'Creative variant assigned by a stable hash of customer_id, brief_id and message_id. NULL for text rows.',
  send_date COMMENT 'Planned send day.',
  offer_end_date COMMENT 'Do not send after this day.',
  header COMMENT 'Header with Campaign Studio merge tags.',
  body COMMENT 'Body with Campaign Studio merge tags.',
  header_braze COMMENT 'Header in Braze Liquid.',
  body_braze COMMENT 'Body in Braze Liquid.',
  creative_asset_url COMMENT 'Public PNG URL, NULL until published.'
)
COMMENT 'One row per customer x message: audience_segment_members joined to content_activation on segment_code and language, one core variant per customer, rows past offer_end_date dropped. See docs/ACTIVATION_CONTRACT.md.'
AS
WITH content AS (
  SELECT
    c.*,
    dense_rank() OVER (PARTITION BY brief_id, message_id, language ORDER BY variant) - 1 AS slot_index,
    count(*) OVER (PARTITION BY brief_id, message_id, language) AS slot_count
  FROM ${catalog}.${schema}.content_activation c
  WHERE coalesce(audience_variant, 'core') = 'core'
)
SELECT
  m.customer_id,
  m.segment_code,
  c.content_key,
  c.brief_id,
  c.message_id,
  c.channel,
  c.language,
  c.variant,
  c.send_date,
  c.offer_end_date,
  c.header,
  c.body,
  c.header_braze,
  c.body_braze,
  c.creative_asset_url
FROM ${catalog}.${schema}.audience_segment_members m
JOIN content c
  ON c.segment_code = m.segment_code AND c.language = coalesce(m.preferred_language, 'th')
WHERE c.slot_index = pmod(xxhash64(m.customer_id, c.brief_id, c.message_id), c.slot_count)
  AND (c.offer_end_date IS NULL OR c.send_date <= c.offer_end_date);

ALTER VIEW ${catalog}.${schema}.content_activation SET TAGS ('domain' = 'sales', 'source_system' = 'marketing', 'data_quality' = 'gold', 'sensitivity' = 'internal', 'contains_pii' = 'false', 'layer' = 'gold', 'consumer' = 'customerlake_campaign_agents');

ALTER VIEW ${catalog}.${schema}.audience_content SET TAGS ('domain' = 'sales', 'source_system' = 'marketing', 'data_quality' = 'gold', 'sensitivity' = 'internal', 'contains_pii' = 'false', 'layer' = 'gold', 'consumer' = 'customerlake_campaign_agents');

ALTER TABLE ${catalog}.${schema}.audience_segment_members SET TAGS ('domain' = 'sales', 'data_quality' = 'bronze', 'sensitivity' = 'internal', 'contains_pii' = 'false', 'layer' = 'bronze');

GRANT SELECT ON TABLE ${catalog}.${schema}.content_activation TO `${app_sp}`;

GRANT SELECT ON TABLE ${catalog}.${schema}.audience_content TO `${app_sp}`;

GRANT SELECT ON TABLE ${catalog}.${schema}.merge_variable_map TO `${app_sp}`;

GRANT SELECT ON TABLE ${catalog}.${schema}.creative_publications TO `${app_sp}`
