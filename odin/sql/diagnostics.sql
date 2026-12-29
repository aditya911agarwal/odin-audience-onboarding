SELECT ts, stream, filename, platform, accounts, phase, event, severity,
       reason, attempt, next_retry_at, http_status, api_code,
       operation, batch, request_id
FROM `YOUR_PROJECT_ID.test.pipeline_events`
WHERE execution_id = 'EXECUTION_ID'
ORDER BY ts, event_id;

SELECT filename, platform, customerid, status, updated_at
FROM `YOUR_PROJECT_ID.test.status`
WHERE execution_id = 'EXECUTION_ID'
ORDER BY filename, customerid;

SELECT timestamp, file_name, platform, customer_id, operation_type,
       request_id, chunk_number, status, retry_count
FROM `YOUR_PROJECT_ID.test.chunk_log`
WHERE execution_id = 'EXECUTION_ID'
QUALIFY ROW_NUMBER() OVER (
  PARTITION BY file_name, platform, customer_id, operation_type,
               request_id, chunk_number
  ORDER BY timestamp DESC
) = 1
ORDER BY timestamp DESC;

SELECT platform, customer_id, audience_name, audience_type,
       audience_id, last_updated
FROM `YOUR_PROJECT_ID.test.audience_registry`
WHERE audience_name = 'SAMPLE_AUDIENCE' AND audience_type = 'EMAIL'
ORDER BY customer_id, last_updated DESC;

SELECT ts, destination, operation, result, log
FROM `YOUR_PROJECT_ID.test.log`
WHERE filename = 'EMAIL_SAMPLE_AUDIENCE_GMP_20250101_120000.csv'
ORDER BY ts DESC
LIMIT 100;

SELECT ts, execution_id, filename, platform, phase, accounts,
       event, reason, attempt, next_retry_at
FROM `YOUR_PROJECT_ID.test.pipeline_events`
WHERE ts >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 7 DAY)
  AND (severity IN ('ERROR', 'WARNING')
       OR event IN ('retry_pending', 'quota_wait'))
ORDER BY ts DESC
LIMIT 500;

SELECT ts,execution_id,filename,platform,accounts,phase,event,reason,attempt,
       next_retry_at,http_status,api_code,operation,batch,request_id
FROM `YOUR_PROJECT_ID.test.pipeline_events`
WHERE ts>=TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 7 DAY)
AND (severity IN ('ERROR','WARNING') OR event IN ('retry_pending','retry_resumed','quota_wait'))
ORDER BY ts DESC LIMIT 500;

SELECT * FROM `YOUR_PROJECT_ID.test.pipeline_events`
WHERE ts>=TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 7 DAY)
QUALIFY ROW_NUMBER() OVER(PARTITION BY execution_id,stream ORDER BY ts DESC)=1
ORDER BY ts DESC;

SELECT * FROM `YOUR_PROJECT_ID.test.chunk_log`
WHERE timestamp>=TIMESTAMP_SUB(CURRENT_TIMESTAMP(),INTERVAL 7 DAY)
QUALIFY ROW_NUMBER() OVER(PARTITION BY customer_id,request_id,operation_type,chunk_number ORDER BY timestamp DESC)=1
ORDER BY timestamp DESC LIMIT 500;

SELECT * FROM `YOUR_PROJECT_ID.test.status`
WHERE status IN ('in_progress','failed','retry_pending') ORDER BY updated_at DESC;
