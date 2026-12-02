# stage: dev, sandbox, sit, uat, prod
bignbit_stage = "sandbox"
bignbit_cmr_environment = "UAT"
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