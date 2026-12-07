# stage: dev, sandbox, sit, uat, prod
bignbit_stage = "sandbox"
# Temporarily OPS to test scheduled discovery of OSCAR NRT, whose current granules are only in CMR OPS. Revert to UAT
# before merging: the regression suite reads this setting to choose its test cases, and they are all UAT cases.
bignbit_cmr_environment = "OPS"
prefix = "gitc-sandbox"

gibs_region="us-east-1"
gibs_queue_name="mocked"
gibs_account_id="mocked"
create_gibs_mock_queue=true

force_delete_ecr             = false
force_destroy_staging_bucket = false

# Harmony job status timeout parameters for BrowseImageWorkflow
# Increase max attempts from 15 to 60 to extend timeout from 5 minutes to >90 minutes
# (924 second ramp + 41 attempts * max 120 seconds interval ~= 5844 seconds = 97 minutes)
harmony_job_status_max_attempts = 60
harmony_job_status_backoff_rate = 1.1
harmony_job_status_max_delay_seconds = 120

# Scheduled discovery (see "Scheduled discovery" in the README). A stack runs either Cumulus-triggered
# or scheduled, not both. OSCAR re-ingests the last few days every day, so a daily run can find up
# to ~30 revised granules.
scheduled_discovery_enabled = true
scheduled_discovery_collections = {
  "oscar-nrt" = {
    short_name            = "OSCAR_L4_OC_NRT_V2.0"
    version               = "2.0"
    provider              = "POCLOUD"
    collection_concept_id = "C2102958977-POCLOUD" # OPS, leave out to search by short name
    schedule_expression   = "cron(23 8 * * ? *)"
    max_granules_per_run  = 100
    max_concurrency       = 5
  }
}
