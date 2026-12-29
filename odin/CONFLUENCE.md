## Purpose

Update Google Ads and Meta audiences from full client snapshots. The schedule starts a workflow every two days. A single run can create new audiences and update existing audiences.

**To investigate an alert, open Workflows first.** Copy the execution ID. Run query 1 below. Check the last event and the next retry time before you start another run.

## Input

The client places encrypted files in a Cloud Storage inbox. Use the configured prefix. Do not add subfolders below it.

Example file name `EMAIL_SAMPLE_AUDIENCE_GMP_20250101_120000.csv.gpg`

| Part | Meaning |
|---|---|
| EMAIL | Identifier type. The other types are PHONENUMBER and DEVICEID. |
| SAMPLE_AUDIENCE | Audience name. The name can contain underscores. |
| GMP | Google Ads. META selects Meta. |
| 20250101_120000 | Snapshot date and time. The service uses this value to select the newest file. |

The CSV has one value per line and no header. Email and phone values must have 64 hexadecimal characters. The service keeps the hashes. It does not hash them again. Device IDs use the UUID format.

A stream is one combination of platform, audience name and identifier type. The service keeps email and phone streams separate. A baseline is the last snapshot that completed for one destination account.

## Service configuration

Use a separate service account for each Cloud Run service. Only the decryption service needs the client bucket and GPG secrets. Google Ads needs the Google credential. Meta needs the Meta token. All three services read the same routing secret and use the working bucket. Limit access to the secrets each service needs.

The decryption service selects snapshots that need a Google refresh. Keep REFRESH_DAYS equal in the decryption and Google Ads triggers. Both uploaders can validate older snapshots. Keep MAX_INVALID_PCT equal across all three services. Set MAX_REMOVAL_PCT in each upload trigger. Check TRIGGERS.md for the full list.

## Process flow

Workflows controls the queue and the wait times. It can process two jobs at a time. The Cloud Run services use the same Python files for storage, progress and recovery. This is why the workflow has fewer steps.

| Step | Component | Action |
|---|---|---|
| 1. Find files | Decryption service | Read the inbox and the account routes. Skip source generations that already have a receipt. |
| 2. Transfer | shared/store.py | Copy the specified generation to the working bucket. Check the byte count and CRC32C. Apply the source deletion setting. |
| 3. Select | shared/engine.py | Check pending work first. Select the latest eligible snapshot for each stream. Move older unused files to outdated/. |
| 4. Prepare | Decryption service | Decrypt the file. Validate, sort and remove duplicate values. Compare the result with each available baseline. |
| 5. Upload | Google Ads or Meta service | Look up the audience ID. Create a new audience if both the mapping and the prior baseline are absent. Save progress after each batch. |
| 6. Check | Upload service | Check the platform result. Save each successful account separately. A submitted batch does not prove completion. |
| 7. Close | Shared application code | Archive the encrypted file after all required accounts complete. Remove temporary files for this attempt. Workflows reports a failure if an error remains. |

Files that arrive after discovery wait for the next run. Do not change account routes during a run.

## Where the files go

These paths use the default trigger values. A UID identifies one processing attempt.

| Location | What to check |
|---|---|
| Client bucket | The default setting keeps the source file. Set `_DELETE_VERIFIED_SOURCE` to `true` to delete only the generation that passed verification. This change does not remove files that already have receipts. |
| encrypted/ | The working copy of the GPG file. A transfer between buckets uses a verified copy and optional deletion. The service uses a move operation for changes of location within the working bucket. |
| state-v2/receipts/ | Proof that the service handled a source generation. A receipt does not confirm an upload. |
| decrypted/&lt;uid&gt;/ | The temporary CSV from GPG. |
| staging/&lt;uid&gt;/ | The sorted snapshot and the lists of additions and removals. |
| processed/ | The normalized CSV appears after the first account succeeds. Check each account before you report success. |
| processed/encrypted/ | The original encrypted file after all required accounts complete. |
| outdated/ | Older snapshots that the service did not need. |
| error/&lt;uid&gt;/ | Files that failed decryption, data checks or the removal check before publication. |
| state-v2/streams/&lt;stream&gt; | Current job, progress, account baselines and any reason for a block. Use read access only. |

Do not delete a checkpoint or a snapshot that a checkpoint references. Check the configured bucket location separately from the Cloud Run region.

## How each platform updates an audience

**Google Ads.** The service sends the full list for a new audience. For an existing baseline, it sends additions and removals separately. It refreshes the full list after 365 days by default. Up to four accounts can share a request when their upload plans match. The default batch size is 10,000 identifiers. The service checks each destination through the Data Manager API. The default check interval is 30 minutes.

If an existing Google list has no usable baseline, the service can add all current members. It cannot identify all past members to remove. Check `historical_membership_unknown`. The service also holds removals from inferred legacy data by default. Check `legacy_removals_held` before you assume the audience matches the file.

**Meta.** The service replaces the audience with the full snapshot. It saves the session ID, batch number and file offset. Only the last batch has the final flag. Each batch contains up to 10,000 values. The service checks the audience status after the final batch. By default, it stops an existing audience replacement if the baseline is missing.

## What to do when a run stops or waits

| Signal | Action |
|---|---|
| retry_pending or quota_wait | Check next_retry_at. Let the current execution continue. A temporary rate limit has INFO severity. Check for retry_resumed after the wait. |
| retry_exhausted | Check reason, API code and attempt count. Check the provider quota before you schedule more work. |
| transfer_failed | Check the source prefix, file name, object generation and permissions in both buckets. Check for a different file with the same name. |
| invalid_data or decrypt_failed | Check the key version, passphrase, file format and row counts. The default rejects a file with no valid rows or more than 5% invalid rows. |
| removal_hold | Compare the new file with the baseline. The default stops a removal of more than 30% of prior members. Ask the file owner to confirm the snapshot. |
| auth or permission | Check the service identity, secret version and destination account access. Never paste a token into the logs. |
| missing_meta_baseline or ambiguous_registry | Check the account mapping and the last successful CSV. Confirm the audience ID before you permit a replacement. |
| uncertain, partial or session_expired | Check the provider request or session ID and the saved checkpoint. Ask the application owner to reconcile the result. Do not resend a final batch or clear the block by hand. |
| No event in BigQuery | Check Workflows execution history and Cloud Run logs. Look for an invocation error or event_sink_failed. A service that did not start cannot write a pipeline event. |

The default rate limit waits are 1, 2, 4, 8, 16 and 30 minutes. Later waits stay at 30 minutes. The service adds up to 10 seconds and honors longer provider delays. It allows up to 14 rate limit waits in a failure sequence. A daily Google quota can delay the run until 00:02 Pacific time the next day. The service allows up to two such waits.

For temporary read errors, the waits are 5, 10, 20, 40 and 60 minutes. Workflows can retry a temporary service invocation error eight times. The default Meta upload session limit in the application is 5,250 seconds. A long wait can exceed that limit. The service stops if it cannot confirm the result of a write.

## Where to look

| Question | Location |
|---|---|
| Did the schedule start? | Cloud Scheduler job history, then Workflows executions. Check the start time, execution ID and failed step. |
| What caused a Teams alert? | Check the log entry at the alert time. Use the execution ID and stream to find related events. The existing log monitor sends Teams alerts. |
| Which account is incomplete? | BigQuery status. Compare customerid with the expected routes. A missing row can mean the service stopped before account setup. |
| Which batch did the platform receive? | BigQuery chunk_log. Check request_id and operation_type. Confirm the result with the provider. |
| Which audience did the service use? | BigQuery audience_registry. Check platform, customer_id, audience_name and audience_type together. |
| Which revision or setting changed? | Cloud Build history and Cloud Run revision details. Compare the trigger with TRIGGERS.md. |

In Logs Explorer, replace EXECUTION_ID with the ID from Workflows. Remove the execution filter if the service did not start. For a log entry without an ID, filter by time and service name.

```text
resource.type="cloud_run_revision"
jsonPayload.execution_id="EXECUTION_ID"
```

## BigQuery checks

Run one query at a time in the dataset location. The examples use a sample test dataset. Change the project, dataset and table names for other clients. Replace EXECUTION_ID in queries 1 to 3. Use the CSV name without the GPG extension in query 5.

### 1. Trace one execution

Read the events in time order. Use stream to follow one audience. Use request_id to match a batch with a platform request.

```sql
SELECT ts, stream, filename, platform, accounts, phase, event, severity,
       reason, attempt, next_retry_at, http_status, api_code,
       operation, batch, request_id
FROM `YOUR_PROJECT_ID.test.pipeline_events`
WHERE execution_id = 'EXECUTION_ID'
ORDER BY ts, event_id;
```

### 2. Check account results

This table shows the current status for a file and account. Use the event history for an earlier execution if a later run updated the row.

```sql
SELECT filename, platform, customerid, status, updated_at
FROM `YOUR_PROJECT_ID.test.status`
WHERE execution_id = 'EXECUTION_ID'
ORDER BY filename, customerid;
```

### 3. Check the last record for each batch

Use the Meta session ID or Google request ID to check a provider response. A missing batch record can also indicate a log write failure. Check for chunk_audit_failed.

```sql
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
```

### 4. Find the destination audience

Replace SAMPLE_AUDIENCE and EMAIL as necessary. Older rows can have a null platform. Check for more than one audience ID for the same account and type.

```sql
SELECT platform, customer_id, audience_name, audience_type,
       audience_id, last_updated
FROM `YOUR_PROJECT_ID.test.audience_registry`
WHERE audience_name = 'SAMPLE_AUDIENCE' AND audience_type = 'EMAIL'
ORDER BY customer_id, last_updated DESC;
```

### 5. Check the account log for one file

The destination field uses GMP for Google Ads and FB for Meta.

```sql
SELECT ts, destination, operation, result, log
FROM `YOUR_PROJECT_ID.test.log`
WHERE filename = 'EMAIL_SAMPLE_AUDIENCE_GMP_20250101_120000.csv'
ORDER BY ts DESC
LIMIT 100;
```

### 6. Find recent problems without an execution ID

This query includes temporary waits. Use query 1 to check if the service recovered.

```sql
SELECT ts, execution_id, filename, platform, phase, accounts,
       event, reason, attempt, next_retry_at
FROM `YOUR_PROJECT_ID.test.pipeline_events`
WHERE ts >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 7 DAY)
  AND (severity IN ('ERROR', 'WARNING')
       OR event IN ('retry_pending', 'quota_wait'))
ORDER BY ts DESC
LIMIT 500;
```

## Close an incident

Confirm the final workflow result. Check all expected destination accounts and any warnings about old membership. Record the execution ID, file name, account, request ID and outcome. Keep customer data and secret values out of the incident report.
