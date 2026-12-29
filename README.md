# Odin | Audience onboarding

Odin processes encrypted audience snapshots for Google Ads and Meta. Google Cloud Workflows coordinates three Cloud Run services. The services share checkpoints in Cloud Storage and record upload results in BigQuery.

## Deployment

1. Read the [deployment guide](odin/README.md) and [trigger checklist](odin/TRIGGERS.md).
2. Supply your own project, buckets, dataset and Secret Manager references. Replace YOUR_PROJECT_ID in the SQL files. The migration expects four existing tables.
3. Run the [Cloud Build tests](odin/tests/cloudbuild.yaml) before deployment. Use the repository root as the build context.
4. Deploy the three services before the workflow. The default names are odin-decryption, odin-gads-service and odin-fb-service. For existing deployments, set matching service name overrides in all affected triggers.

See the [operations guide](odin/CONFLUENCE.md) for file movement, upload behavior, retries and incident queries. Test in a separate project with authorized accounts before processing customer files.

Keep credentials, account routes, real audience files and execution logs out of this repository.
