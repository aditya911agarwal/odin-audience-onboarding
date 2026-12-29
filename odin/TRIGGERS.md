# Cloud Build trigger checklist

Use the repository root that contains `odin/`. Open Cloud Build, select Triggers and edit the corresponding trigger. Enter each key with its first underscore. Put each value in a separate substitution. Save the trigger.

* **Set** means that the build needs a value and has no default.
* **Check** means that the build supplies a default. Verify it for this client. Enter the key only to change the value.
* **Optional** means that you can leave the value empty. Set the mobile app ID before you create a Google device list. Leave the source prefix empty for the bucket root.
* **Build** means that Cloud Build uses the value during deployment. All other names in the last column are runtime variables.

Cloud Build supplies `PROJECT_ID` and `BUILD_ID`. Use the same value for each shared storage path, table, dataset and routing secret. Set each service account separately. Check the actual locations of the buckets and dataset. A region setting does not move stored data. Use separate prefixes that end in `/`. Do not use `@@` in a value. Deployment replaces the runtime variable list.

Set `_SOURCE_BUCKET` in the decryption trigger to enable transfer from a separate source bucket. When empty, the service reads files already in the encrypted prefix.

## Secret Manager and client settings

Enter secret names only. Give the runtime service account access to the required secrets. The services read the latest version.

| Key | Content or action |
|---|---|
| `_SA_RUNNER` | Enter the runtime service account email for the service. |
| `_AR_REPOSITORY` | Enter the Artifact Registry repository name. |
| `_ACCOUNTS_SECRET` | Use one routing secret for all three services. See the example below. |
| `_SECRET_PRIVATE_KEY` | Reference the GPG private key. |
| `_SECRET_PASSPHRASE` | Reference the passphrase for that key. |
| `_GADS_ACCESS_SA_SECRET_NAME` | Reference the Google service account JSON. |
| `_GOOGLE_CONSENT` | Enter `CONSENT_GRANTED` only if every row has consent for both ad user data and ad personalization. Otherwise stop deployment and check the input. |
| `_META_TOKEN_SECRET` | Reference the raw Meta token. |
| `_META_VERSION` | Enter the Graph API version that the app supports, in the form `vNN.N`. |
| `_META_SOURCE` | Check the customer data source with the client. |
| `_DELETE_VERIFIED_SOURCE` | Set to `true` only to delete the verified client object generation. The default keeps it. |
| `_WORKFLOW_SA` | Enter the email of the account that can invoke all three services. |

Example routing secret with fictitious IDs

```json
{"GMP":{"111":"999","222":""},"META":["333","444"]}
```

Each Google customer ID maps to its manager ID. Use an empty string for direct access. Enter Meta account IDs as digit strings without the act_ prefix. Keep both keys. Use {} for an inactive Google route or [] for an inactive Meta route. Keep routes fixed during a run.

## Required entries at a glance

| Build file | Enter these substitutions |
|---|---|
| `odin/decryption/cloudbuild.yaml` | `_AR_REPOSITORY`, `_SA_RUNNER`, `_GCS_BUCKET_NAME`, `_ACCOUNTS_SECRET`, `_SECRET_PRIVATE_KEY`, `_SECRET_PASSPHRASE` |
| `odin/google-ads/cloudbuild.yaml` | `_AR_REPOSITORY`, `_SA_RUNNER`, `_GCS_BUCKET_NAME`, `_ACCOUNTS_SECRET`, `_GADS_ACCESS_SA_SECRET_NAME`, `_GOOGLE_CONSENT` |
| `odin/facebook/cloudbuild.yaml` | `_AR_REPOSITORY`, `_SA_RUNNER`, `_GCS_BUCKET_NAME`, `_ACCOUNTS_SECRET`, `_META_TOKEN_SECRET`, `_META_VERSION` |
| `odin/workflow/cloudbuild.yaml` | `_WORKFLOW_NAME`, `_WORKFLOW_SA` |
| `odin/tests/cloudbuild.yaml` | None |

## Upgrade from version 4

Remove the following old overrides from each trigger. Keep your other client values. The build replaces the runtime environment on deployment. Check any extra runtime variables before you deploy.

**decryption**

`_BQ_AUDIENCE_REGISTRY_TABLE`, `_BQ_CHUNK_LOG_TABLE`, `_UPLOADED_BY`, `_BATCH_SIZE`, `_GROUP_SIZE`, `_GOOGLE_RPM`, `_META_RPM`, `_META_SESSION_SECONDS`, `_SLICE_SECONDS`, `_MAX_REMOVAL_PCT`, `_MEMBERSHIP_DURATION_DAYS`, `_POLL_SECONDS`, `_MAX_REPAIRS`, `_RATE_DELAYS`, `_SERVER_DELAYS`, `_TRUST_LEGACY_REMOVALS`, `_ALLOW_META_WITHOUT_BASELINE`, `_RATE_MAX_ATTEMPTS`

**google-ads**

`_GCS_OUTDATED_PREFIX`, `_META_RPM`, `_META_SESSION_SECONDS`, `_REFRESH_ALERT_DAYS`, `_STALE_IN_PROGRESS_MINUTES`, `_ALLOW_META_WITHOUT_BASELINE`

**facebook**

`_GCS_OUTDATED_PREFIX`, `_GROUP_SIZE`, `_GOOGLE_RPM`, `_MEMBERSHIP_DURATION_DAYS`, `_REFRESH_DAYS`, `_REFRESH_ALERT_DAYS`, `_STALE_IN_PROGRESS_MINUTES`, `_POLL_SECONDS`, `_MAX_REPAIRS`, `_TRUST_LEGACY_REMOVALS`

Keep `_REFRESH_DAYS` equal for decryption and Google Ads. Discovery selects Google snapshots due for refresh. Google Ads selects the upload mode. Keep `_MAX_INVALID_PCT` equal across all three services because both uploaders can read legacy snapshots. Each service checks its account routes. Only the decryption service needs the source bucket and the GPG secrets.

## Decryption

Use `odin/decryption/cloudbuild.yaml`. The build defines 29 substitutions.

| Substitution | Action | Default | Runtime variable |
|---|---|---|---|
| `_SERVICE_NAME` | Check | `odin-decryption` | Build |
| `_DEPLOY_REGION` | Check | `europe-west1` | Build |
| `_AR_PROJECT_ID` | Check | `${PROJECT_ID}` | Build |
| `_AR_HOSTNAME` | Check | `europe-west1-docker.pkg.dev` | Build |
| `_AR_REPOSITORY` | Set | Empty | Build |
| `_SA_RUNNER` | Set | Empty | Build |
| `_GCS_BUCKET_NAME` | Set | Empty | `GCS_BUCKET_NAME` |
| `_SOURCE_BUCKET` | Optional | Empty | `SOURCE_BUCKET` |
| `_SOURCE_PREFIX` | Optional | Empty | `SOURCE_PREFIX` |
| `_DELETE_VERIFIED_SOURCE` | Check | `false` | `DELETE_VERIFIED_SOURCE` |
| `_GCS_ENCRYPTED_PREFIX` | Check | `encrypted/` | `GCS_ENCRYPTED_PREFIX` |
| `_GCS_DECRYPTED_PREFIX` | Check | `decrypted/` | `GCS_DECRYPTED_PREFIX` |
| `_GCS_PROCESSED_PREFIX` | Check | `processed/` | `GCS_PROCESSED_PREFIX` |
| `_GCS_ERROR_PREFIX` | Check | `error/` | `GCS_ERROR_PREFIX` |
| `_GCS_OUTDATED_PREFIX` | Check | `outdated/` | `GCS_OUTDATED_PREFIX` |
| `_GCS_STAGING_PREFIX` | Check | `staging/` | `GCS_STAGING_PREFIX` |
| `_STATE_PREFIX` | Check | `state-v2/` | `STATE_PREFIX` |
| `_BQ_DATASET_ID` | Check | `test` | `BQ_DATASET_ID` |
| `_BQ_LOCATION` | Check | `EU` | `BQ_LOCATION` |
| `_BQ_TABLE_ID` | Check | `log` | `BQ_TABLE_ID` |
| `_BQ_STATUS_TABLE` | Check | `status` | `BQ_STATUS_TABLE` |
| `_SECRET_PRIVATE_KEY` | Set | Empty | `SECRET_PRIVATE_KEY` |
| `_SECRET_PASSPHRASE` | Set | Empty | `SECRET_PASSPHRASE` |
| `_MAX_INVALID_PCT` | Check | `5` | `MAX_INVALID_PCT` |
| `_REFRESH_DAYS` | Check | `365` | `REFRESH_DAYS` |
| `_REFRESH_ALERT_DAYS` | Check | `500` | `REFRESH_ALERT_DAYS` |
| `_STALE_IN_PROGRESS_MINUTES` | Check | `60` | `STALE_IN_PROGRESS_MINUTES` |
| `_ACCOUNTS_SECRET` | Set | Empty | `ACCOUNTS_SECRET` |
| `_BQ_PIPELINE_EVENTS_TABLE` | Check | `pipeline_events` | `BQ_PIPELINE_EVENTS_TABLE` |

## Google Ads

Use `odin/google-ads/cloudbuild.yaml`. The build defines 39 substitutions.

| Substitution | Action | Default | Runtime variable |
|---|---|---|---|
| `_SERVICE_NAME` | Check | `odin-gads-service` | Build |
| `_DEPLOY_REGION` | Check | `europe-west1` | Build |
| `_AR_PROJECT_ID` | Check | `${PROJECT_ID}` | Build |
| `_AR_HOSTNAME` | Check | `europe-west1-docker.pkg.dev` | Build |
| `_AR_REPOSITORY` | Set | Empty | Build |
| `_SA_RUNNER` | Set | Empty | Build |
| `_GCS_BUCKET_NAME` | Set | Empty | `GCS_BUCKET_NAME` |
| `_GCS_ENCRYPTED_PREFIX` | Check | `encrypted/` | `GCS_ENCRYPTED_PREFIX` |
| `_GCS_DECRYPTED_PREFIX` | Check | `decrypted/` | `GCS_DECRYPTED_PREFIX` |
| `_GCS_PROCESSED_PREFIX` | Check | `processed/` | `GCS_PROCESSED_PREFIX` |
| `_GCS_ERROR_PREFIX` | Check | `error/` | `GCS_ERROR_PREFIX` |
| `_GCS_STAGING_PREFIX` | Check | `staging/` | `GCS_STAGING_PREFIX` |
| `_STATE_PREFIX` | Check | `state-v2/` | `STATE_PREFIX` |
| `_BQ_DATASET_ID` | Check | `test` | `BQ_DATASET_ID` |
| `_BQ_LOCATION` | Check | `EU` | `BQ_LOCATION` |
| `_BQ_TABLE_ID` | Check | `log` | `BQ_TABLE_ID` |
| `_BQ_STATUS_TABLE` | Check | `status` | `BQ_STATUS_TABLE` |
| `_BQ_AUDIENCE_REGISTRY_TABLE` | Check | `audience_registry` | `BQ_AUDIENCE_REGISTRY_TABLE` |
| `_BQ_CHUNK_LOG_TABLE` | Check | `chunk_log` | `BQ_CHUNK_LOG_TABLE` |
| `_GADS_ACCESS_SA_SECRET_NAME` | Set | Empty | `GADS_ACCESS_SA_SECRET_NAME` |
| `_GOOGLE_CONSENT` | Set | Empty | `GOOGLE_CONSENT` |
| `_UPLOADED_BY` | Check | `CRM` | `UPLOADED_BY` |
| `_BATCH_SIZE` | Check | `10000` | `BATCH_SIZE` |
| `_GROUP_SIZE` | Check | `4` | `GROUP_SIZE` |
| `_GOOGLE_RPM` | Check | `240` | `GOOGLE_RPM` |
| `_SLICE_SECONDS` | Check | `1100` | `SLICE_SECONDS` |
| `_MAX_INVALID_PCT` | Check | `5` | `MAX_INVALID_PCT` |
| `_MAX_REMOVAL_PCT` | Check | `30` | `MAX_REMOVAL_PCT` |
| `_MEMBERSHIP_DURATION_DAYS` | Check | `540` | `MEMBERSHIP_DURATION_DAYS` |
| `_REFRESH_DAYS` | Check | `365` | `REFRESH_DAYS` |
| `_POLL_SECONDS` | Check | `1800` | `POLL_SECONDS` |
| `_MAX_REPAIRS` | Check | `1` | `MAX_REPAIRS` |
| `_RATE_DELAYS` | Check | `60,120,240,480,960,1800` | `RATE_DELAYS` |
| `_SERVER_DELAYS` | Check | `300,600,1200,2400,3600` | `SERVER_DELAYS` |
| `_TRUST_LEGACY_REMOVALS` | Check | `false` | `TRUST_LEGACY_REMOVALS` |
| `_ACCOUNTS_SECRET` | Set | Empty | `ACCOUNTS_SECRET` |
| `_RATE_MAX_ATTEMPTS` | Check | `14` | `RATE_MAX_ATTEMPTS` |
| `_BQ_PIPELINE_EVENTS_TABLE` | Check | `pipeline_events` | `BQ_PIPELINE_EVENTS_TABLE` |
| `_MOBILE_APP_ID` | Optional | Empty | `MOBILE_APP_ID` |

## Meta

Use `odin/facebook/cloudbuild.yaml`. The build defines 35 substitutions.

| Substitution | Action | Default | Runtime variable |
|---|---|---|---|
| `_SERVICE_NAME` | Check | `odin-fb-service` | Build |
| `_DEPLOY_REGION` | Check | `europe-west1` | Build |
| `_AR_PROJECT_ID` | Check | `${PROJECT_ID}` | Build |
| `_AR_HOSTNAME` | Check | `europe-west1-docker.pkg.dev` | Build |
| `_AR_REPOSITORY` | Set | Empty | Build |
| `_SA_RUNNER` | Set | Empty | Build |
| `_GCS_BUCKET_NAME` | Set | Empty | `GCS_BUCKET_NAME` |
| `_GCS_ENCRYPTED_PREFIX` | Check | `encrypted/` | `GCS_ENCRYPTED_PREFIX` |
| `_GCS_DECRYPTED_PREFIX` | Check | `decrypted/` | `GCS_DECRYPTED_PREFIX` |
| `_GCS_PROCESSED_PREFIX` | Check | `processed/` | `GCS_PROCESSED_PREFIX` |
| `_GCS_ERROR_PREFIX` | Check | `error/` | `GCS_ERROR_PREFIX` |
| `_GCS_STAGING_PREFIX` | Check | `staging/` | `GCS_STAGING_PREFIX` |
| `_STATE_PREFIX` | Check | `state-v2/` | `STATE_PREFIX` |
| `_BQ_DATASET_ID` | Check | `test` | `BQ_DATASET_ID` |
| `_BQ_LOCATION` | Check | `EU` | `BQ_LOCATION` |
| `_BQ_TABLE_ID` | Check | `log` | `BQ_TABLE_ID` |
| `_BQ_STATUS_TABLE` | Check | `status` | `BQ_STATUS_TABLE` |
| `_BQ_AUDIENCE_REGISTRY_TABLE` | Check | `audience_registry` | `BQ_AUDIENCE_REGISTRY_TABLE` |
| `_BQ_CHUNK_LOG_TABLE` | Check | `chunk_log` | `BQ_CHUNK_LOG_TABLE` |
| `_META_TOKEN_SECRET` | Set | Empty | `META_TOKEN_SECRET` |
| `_META_VERSION` | Set | Empty | `META_VERSION` |
| `_UPLOADED_BY` | Check | `CRM` | `UPLOADED_BY` |
| `_BATCH_SIZE` | Check | `10000` | `BATCH_SIZE` |
| `_META_RPM` | Check | `65` | `META_RPM` |
| `_META_SESSION_SECONDS` | Check | `5250` | `META_SESSION_SECONDS` |
| `_SLICE_SECONDS` | Check | `1100` | `SLICE_SECONDS` |
| `_MAX_INVALID_PCT` | Check | `5` | `MAX_INVALID_PCT` |
| `_MAX_REMOVAL_PCT` | Check | `30` | `MAX_REMOVAL_PCT` |
| `_RATE_DELAYS` | Check | `60,120,240,480,960,1800` | `RATE_DELAYS` |
| `_SERVER_DELAYS` | Check | `300,600,1200,2400,3600` | `SERVER_DELAYS` |
| `_ALLOW_META_WITHOUT_BASELINE` | Check | `false` | `ALLOW_META_WITHOUT_BASELINE` |
| `_ACCOUNTS_SECRET` | Set | Empty | `ACCOUNTS_SECRET` |
| `_RATE_MAX_ATTEMPTS` | Check | `14` | `RATE_MAX_ATTEMPTS` |
| `_BQ_PIPELINE_EVENTS_TABLE` | Check | `pipeline_events` | `BQ_PIPELINE_EVENTS_TABLE` |
| `_META_SOURCE` | Check | `USER_PROVIDED_ONLY` | `META_SOURCE` |

## Workflow

Use `odin/workflow/cloudbuild.yaml`. The build defines 7 substitutions.

Deploy all three services first. Enter service names. The build looks up each URL in the project and region. It sets the three URL variables on the workflow. Check that each name matches the corresponding service trigger.

| Substitution | Action | Default | Runtime variable |
|---|---|---|---|
| `_REGION` | Check | `europe-west1` | Build |
| `_WORKFLOW_NAME` | Set | Empty | Build |
| `_WORKFLOW_SA` | Set | Empty | Build |
| `_DECRYPT_SERVICE` | Check | `odin-decryption` | `DECRYPT_URL` |
| `_GADS_SERVICE` | Check | `odin-gads-service` | `GADS_URL` |
| `_META_SERVICE` | Check | `odin-fb-service` | `META_URL` |
| `_ALERT_SECONDS` | Check | `57600` | `ALERT_SECONDS` |
