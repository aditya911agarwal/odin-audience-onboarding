ALTER TABLE `YOUR_PROJECT_ID.test.status`
 ADD COLUMN IF NOT EXISTS execution_id STRING,
 ADD COLUMN IF NOT EXISTS platform STRING,
 ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP;
ALTER TABLE `YOUR_PROJECT_ID.test.audience_registry` ADD COLUMN IF NOT EXISTS platform STRING;
ALTER TABLE `YOUR_PROJECT_ID.test.chunk_log`
 ADD COLUMN IF NOT EXISTS customer_id STRING,
 ADD COLUMN IF NOT EXISTS execution_id STRING,
 ADD COLUMN IF NOT EXISTS operation_type STRING,
 ADD COLUMN IF NOT EXISTS request_id STRING,
 ADD COLUMN IF NOT EXISTS platform STRING;

CREATE TABLE IF NOT EXISTS `YOUR_PROJECT_ID.test.pipeline_events` (
  event_id STRING, ts TIMESTAMP, execution_id STRING, stream STRING,
  filename STRING, platform STRING, accounts STRING, phase STRING,
  event STRING, severity STRING, reason STRING, attempt INT64,
  delay_seconds INT64, next_retry_at TIMESTAMP, http_status INT64,
  api_code STRING, batch INT64, operation STRING, request_id STRING
) PARTITION BY DATE(ts) CLUSTER BY execution_id, platform, event;
