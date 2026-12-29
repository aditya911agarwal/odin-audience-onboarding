# ODIN audience upload, version 5

Keep the odin directory at the repository root. Use Cloud Build triggers for all deployments. No local installation is necessary.

1. Review TRIGGERS.md. Check the client project, bucket locations and dataset. Configure the secrets and runtime identities.
2. For a client with the original four tables, check the project and table names in sql/migrate.sql. Apply the migration before deployment. It requires existing status, audience_registry, log and chunk_log tables. For a client with the current schema, verify the columns first.
3. Run tests/cloudbuild.yaml. Require the GPG test to pass in Cloud Build.
4. Deploy decryption, google-ads and facebook. Include shared directory changes in all three triggers. Deploy workflow last. Keep scheduled runs paused during the release.
5. Test in a separate project with authorized test accounts. Check source retention, a new audience, a second snapshot, an unchanged file, a rejected file and a retry. Compare account status with the platform results before you enable the schedule.

FUNCTIONS.md maps the old Python names to the new names. The workflow build helper endpoint is now get_cloud_run_url. Source comments were removed. Version 5 retains the HTTP contract and state paths. See TRIGGERS.md for the settings to remove. Decryption checks all storage prefixes at startup. Uploaders check the prefixes they use and validate the removal threshold. The test suite creates an independent HTTP mock for each test.

Use CONFLUENCE.md for the operating procedure. Run the statements in sql/diagnostics.sql separately. Replace the sample project and dataset for other clients. Never add private keys, tokens or customer identifiers from input rows to a ticket.
