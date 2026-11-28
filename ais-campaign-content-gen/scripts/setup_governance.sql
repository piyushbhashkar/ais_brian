-- Unity Catalog governance for the offer catalog pipeline tables.
-- Rerun safe. Run after the pipeline has created the tables. Run with scripts/run_sql.sh, which fills ${catalog},
-- ${schema} and ${app_sp} (the service principal of $APP) and runs each statement as its own query:
--   APP=ais-campaign-studio SCHEMA=campaign_studio scripts/run_sql.sh scripts/setup_governance.sql

-- Tags. The workspace enforces governed tag policies, so governed keys use their allowed values:
-- domain (sales), source_system (product, marketing), data_quality (bronze, silver, gold), sensitivity (internal).
-- The governed pii key only accepts ssn or address, so the free key contains_pii = false records that these tables
-- hold no subscriber-level data (segments are cohort labels with an aggregate size).
SET TAG ON TABLE ${catalog}.${schema}.bronze_offer_drops domain = sales;
SET TAG ON TABLE ${catalog}.${schema}.bronze_offer_drops source_system = product;
SET TAG ON TABLE ${catalog}.${schema}.bronze_offer_drops data_quality = bronze;
SET TAG ON TABLE ${catalog}.${schema}.bronze_offer_drops sensitivity = internal;
SET TAG ON TABLE ${catalog}.${schema}.bronze_offer_drops contains_pii = false;
SET TAG ON TABLE ${catalog}.${schema}.bronze_offer_drops layer = bronze;
SET TAG ON TABLE ${catalog}.${schema}.silver_campaign_offers domain = sales;
SET TAG ON TABLE ${catalog}.${schema}.silver_campaign_offers source_system = product;
SET TAG ON TABLE ${catalog}.${schema}.silver_campaign_offers data_quality = silver;
SET TAG ON TABLE ${catalog}.${schema}.silver_campaign_offers sensitivity = internal;
SET TAG ON TABLE ${catalog}.${schema}.silver_campaign_offers contains_pii = false;
SET TAG ON TABLE ${catalog}.${schema}.silver_campaign_offers layer = silver;
SET TAG ON TABLE ${catalog}.${schema}.gold_campaign_offers domain = sales;
SET TAG ON TABLE ${catalog}.${schema}.gold_campaign_offers source_system = product;
SET TAG ON TABLE ${catalog}.${schema}.gold_campaign_offers data_quality = gold;
SET TAG ON TABLE ${catalog}.${schema}.gold_campaign_offers sensitivity = internal;
SET TAG ON TABLE ${catalog}.${schema}.gold_campaign_offers contains_pii = false;
SET TAG ON TABLE ${catalog}.${schema}.gold_campaign_offers layer = gold;
SET TAG ON TABLE ${catalog}.${schema}.gold_segment_summary domain = sales;
SET TAG ON TABLE ${catalog}.${schema}.gold_segment_summary source_system = product;
SET TAG ON TABLE ${catalog}.${schema}.gold_segment_summary data_quality = gold;
SET TAG ON TABLE ${catalog}.${schema}.gold_segment_summary sensitivity = internal;
SET TAG ON TABLE ${catalog}.${schema}.gold_segment_summary contains_pii = false;
SET TAG ON TABLE ${catalog}.${schema}.gold_segment_summary layer = gold;
SET TAG ON TABLE ${catalog}.${schema}.bronze_campaign_results domain = sales;
SET TAG ON TABLE ${catalog}.${schema}.bronze_campaign_results source_system = marketing;
SET TAG ON TABLE ${catalog}.${schema}.bronze_campaign_results data_quality = bronze;
SET TAG ON TABLE ${catalog}.${schema}.bronze_campaign_results sensitivity = internal;
SET TAG ON TABLE ${catalog}.${schema}.bronze_campaign_results contains_pii = false;
SET TAG ON TABLE ${catalog}.${schema}.bronze_campaign_results layer = bronze;
SET TAG ON TABLE ${catalog}.${schema}.gold_campaign_results domain = sales;
SET TAG ON TABLE ${catalog}.${schema}.gold_campaign_results source_system = marketing;
SET TAG ON TABLE ${catalog}.${schema}.gold_campaign_results data_quality = gold;
SET TAG ON TABLE ${catalog}.${schema}.gold_campaign_results sensitivity = internal;
SET TAG ON TABLE ${catalog}.${schema}.gold_campaign_results contains_pii = false;
SET TAG ON TABLE ${catalog}.${schema}.gold_campaign_results layer = gold;
SET TAG ON TABLE ${catalog}.${schema}.gold_campaign_offers consumer = campaign_studio_app;
SET TAG ON COLUMN ${catalog}.${schema}.gold_campaign_offers.package_name_th model_filled = possible;
SET TAG ON COLUMN ${catalog}.${schema}.gold_campaign_results.revenue_thb sensitivity = internal;

-- Column comments on the app-facing tables.
COMMENT ON COLUMN ${catalog}.${schema}.gold_campaign_offers.offer_code IS 'Catalog offer or plan code, as exported by the AIS product catalog.';
COMMENT ON COLUMN ${catalog}.${schema}.gold_campaign_offers.package_name_en IS 'Package name in English.';
COMMENT ON COLUMN ${catalog}.${schema}.gold_campaign_offers.package_name_th IS 'Package name in Thai. When the drop left it blank, ai_translate filled it and quality_issues contains package_name_th_model_filled.';
COMMENT ON COLUMN ${catalog}.${schema}.gold_campaign_offers.product_line IS 'prepaid or postpaid.';
COMMENT ON COLUMN ${catalog}.${schema}.gold_campaign_offers.current_price_thb IS 'Price of the plan the segment is on today, THB. NULL when the drop value was not numeric.';
COMMENT ON COLUMN ${catalog}.${schema}.gold_campaign_offers.target_price_thb IS 'Price of the offered plan, THB. NULL when the drop value was not numeric.';
COMMENT ON COLUMN ${catalog}.${schema}.gold_campaign_offers.vat_mode IS 'incl when prices include 7% VAT, excl when VAT is added on top.';
COMMENT ON COLUMN ${catalog}.${schema}.gold_campaign_offers.data_tiers_json IS 'JSON array of {amount_gb, speed}. amount_gb NULL means unlimited at that speed.';
COMMENT ON COLUMN ${catalog}.${schema}.gold_campaign_offers.voice_json IS 'JSON {all_networks_min, per_call_cap_min, onnet_free_24h, onnet_per_call_cap_min, excess_rate_thb_per_min}.';
COMMENT ON COLUMN ${catalog}.${schema}.gold_campaign_offers.freebies_json IS 'JSON array of {kind, name_en, name_th, data_gb, validity_days, validity_hours, free_months, price_after_thb}.';
COMMENT ON COLUMN ${catalog}.${schema}.gold_campaign_offers.validity_days IS 'Package validity in days.';
COMMENT ON COLUMN ${catalog}.${schema}.gold_campaign_offers.ussd IS 'USSD code the customer dials to take the offer. Required for SMS.';
COMMENT ON COLUMN ${catalog}.${schema}.gold_campaign_offers.action_link IS 'Deep link to the offer page, when the offer has one.';
COMMENT ON COLUMN ${catalog}.${schema}.gold_campaign_offers.segment_code IS 'Segment code. With offer_code, the row key.';
COMMENT ON COLUMN ${catalog}.${schema}.gold_campaign_offers.segment_name IS 'Segment label as written by the CVM team.';
COMMENT ON COLUMN ${catalog}.${schema}.gold_campaign_offers.segment_description IS 'Who is in the segment.';
COMMENT ON COLUMN ${catalog}.${schema}.gold_campaign_offers.segment_size IS 'Number of subscribers in the segment (aggregate count, no subscriber identifiers).';
COMMENT ON COLUMN ${catalog}.${schema}.gold_campaign_offers.granularity IS 'micro for a narrow behavioural cohort, broad for a price-band base segment.';
COMMENT ON COLUMN ${catalog}.${schema}.gold_campaign_offers.channels IS 'Channels the offer may be sent on (SMS, MMS, PNS, LINE, MYAIS).';
COMMENT ON COLUMN ${catalog}.${schema}.gold_campaign_offers.launch_date IS 'First day the offer can be sent.';
COMMENT ON COLUMN ${catalog}.${schema}.gold_campaign_offers.offer_end_date IS 'Last day the offer is valid.';
COMMENT ON COLUMN ${catalog}.${schema}.gold_campaign_offers.priority IS 'Catalog priority, 1 is highest.';
COMMENT ON COLUMN ${catalog}.${schema}.gold_campaign_offers.source_file IS 'Volume path of the drop file this row came from.';
COMMENT ON COLUMN ${catalog}.${schema}.gold_campaign_offers.ingested_at IS 'When the pipeline read the drop file.';
COMMENT ON COLUMN ${catalog}.${schema}.gold_campaign_offers.quality_issues IS 'Failed checks for the row. Empty array means campaign-ready. See docs/DATA_PLATFORM.md.';
COMMENT ON COLUMN ${catalog}.${schema}.gold_campaign_results.brief_id IS 'Campaign Studio brief the sends belong to.';
COMMENT ON COLUMN ${catalog}.${schema}.gold_campaign_results.variant IS 'Copy variant (A, B).';
COMMENT ON COLUMN ${catalog}.${schema}.gold_campaign_results.revenue_thb IS 'Incremental revenue attributed to conversions, THB.';

-- Grants for the app service principal.
GRANT USE CATALOG ON CATALOG ${catalog} TO `${app_sp}`;
GRANT USE SCHEMA ON SCHEMA ${catalog}.${schema} TO `${app_sp}`;
GRANT SELECT ON TABLE ${catalog}.${schema}.gold_campaign_offers TO `${app_sp}`;
GRANT SELECT ON TABLE ${catalog}.${schema}.gold_segment_summary TO `${app_sp}`;
GRANT SELECT ON TABLE ${catalog}.${schema}.gold_campaign_results TO `${app_sp}`;
GRANT READ VOLUME, WRITE VOLUME ON VOLUME ${catalog}.${schema}.assets TO `${app_sp}`;
