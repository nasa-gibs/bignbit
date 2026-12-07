variable "stage" {
  type = string
  description = "Environment used for resource tagging (dev, int, ops, etc...)"
}

variable "cmr_environment" {
  type = string
  description = "Environment used when querying CMR during GIBS response handling. Defaults to var.stage if not provided"
  default = ""

  validation {
    condition     = contains(["UAT", "OPS"], upper(var.cmr_environment)) || var.cmr_environment == ""
    error_message = "Valid values for var: cmr_environment are (UAT, OPS)."
  }

}

variable "prefix" {
  type = string
  description = "Prefix used for resource naming (project name, env name, etc...)"
}

variable "data_buckets" {
  type = set(string)
  description = "Buckets where data to be imaged is stored (cumulus-public, cumulus-protected, etc...)"
  default = []
}

variable "config_bucket" {
  type = string
  description = "Bucket where dataset configuration is stored"
}

variable "config_dir" {
  type = string
  description = "Path relative to config_bucket where dataset configuration is stored"
  default = "big-config"
}

variable "bignbit_audit_bucket" {
  type = string
  description = "S3 bucket where messages exchanged with GIBS will be saved. Typically the cumulus internal bucket"
}

variable "bignbit_audit_path" {
  type = string
  description = "Path relative to bignbit_audit_bucket where messages exchanged with GIBS will be saved."
  default = "bignbit-cnm-output"
}

variable "bignbit_staging_bucket" {
  type = string
  description = "S3 bucket where generated images will be saved. Leave blank to use bucket managed by this module."
  default = ""
}

variable "bignbit_staging_bucket_region_override" {
  type = bool
  description = "Bypass the S3 bucket region check for us-west-2. Warning: This will break Harmony compatibility."
  default = false
}

variable "harmony_staging_path" {
  type = string
  description = "Path relative to bignbit_staging_bucket where harmony results will be saved."
  default = "bignbit-harmony-output"
}

variable "gibs_region" {
  type = string
  description = "Region where GIBS resources are deployed"
}

variable "gibs_queue_name" {
  type = string
  description = "Name of the GIBS SQS queue where outgoing CNM messages will be sent"
}

variable "gibs_account_id" {
  type = string
  description = "AWS account ID for GIBS"
}

variable "create_gibs_mock_queue" {
  type        = bool
  default     = false
  description = "When true, creates an internal SQS FIFO queue to stand in for the external GIBS queue. Use in sandbox/sit environments."
}

variable "edl_user_ssm" {
  type = string
  description = "Name of SSM parameter containing EDL username for querying CMR"
}

variable "edl_pass_ssm" {
  type = string
  description = "Name of SSM parameter containing EDL password for querying CMR"
}

variable "permissions_boundary_arn" {
  type = string
  description = "Permissions boundary ARN to apply to the roles created by this module. If not provided, no permissions boundary will be applied."
}

variable "security_group_ids" {
  type = list(string)
}

variable "subnet_ids" {
  type = list(string)
}

variable "app_name" {
  default = "bignbit"
}

variable "default_tags" {
  type = map(string)
  default = {}
}

variable "lambda_container_image_uri" {
  type = string
  default = ""
}

variable "force_delete_ecr" {
  type        = bool
  description = "Force delete the ECR repository and all its images on destroy. Set to true when migrating resource names to avoid manual cleanup."
  default     = false
}

variable "force_destroy_staging_bucket" {
  type        = bool
  description = "Force destroy the staging S3 bucket and all its contents on destroy. Set to true when migrating resource names to avoid manual cleanup."
  default     = false
}

variable "harmony_job_status_interval_seconds" {
    type = number
    description = "Interval in seconds for checking Harmony job status"
    default = 20
}

variable "harmony_job_status_max_attempts" {
    type = number
    description = "Maximum number of attempts to check Harmony job status"
    default = 15
}

variable "harmony_job_status_backoff_rate" {
    type = number
    description = "Backoff rate for Harmony job status checks"
    default = 1.0
}

variable "harmony_job_status_max_delay_seconds" {
    type = number
    description = "Maximum delay in seconds for Harmony job status checks"
    default = 20
}

variable "lambda_timeouts" {
  type        = map(number)
  description = "Configurable map of lambda timeouts"
  default     = {}
  validation {
    condition = alltrue([for k, v in var.lambda_timeouts : v >= 1 && v <= 900])
    error_message = "All lambda timeouts must be between 1 and 900 inclusive."
  }
}

variable "lambda_memory_sizes" {
  type        = map(number)
  description = "Configurable map of lambda memory sizes"
  default     = {}
  validation {
    condition = alltrue([for k, v in var.lambda_memory_sizes : v >= 128 && v <= 10240])
    error_message = "All lambda memory sizes must be between 128 and 10240 inclusive."
  }
}

variable "scheduled_discovery_enabled" {
  type        = bool
  description = "When true, search CMR on a schedule for new or revised granules of scheduled_discovery_collections and start the browse image workflow for each. A stack runs either Cumulus-triggered or scheduled, not both."
  default     = false
}

variable "scheduled_discovery_state_machine_arn" {
  type        = string
  description = "ARN of the browse image workflow state machine that scheduled discovery starts. Required when scheduled_discovery_enabled is true."
  default     = ""
}

variable "scheduled_discovery_alarm_actions" {
  type        = list(string)
  description = "Actions (such as SNS topic ARNs) for the scheduled discovery alarms: failed discovery executions and messages in the schedule dead letter queue"
  default     = []
}

variable "scheduled_discovery_collections" {
  type = map(object({
    short_name               = string
    version                  = string
    provider                 = string
    collection_concept_id    = optional(string)
    cmr_environment          = optional(string)
    schedule_expression      = optional(string, "rate(1 day)")
    schedule_timezone        = optional(string, "UTC")
    enabled                  = optional(bool, true)
    search_field             = optional(string, "revision_date")
    created_within_days      = optional(number, 30)
    initial_lookback_minutes = optional(number, 1440)
    overlap_minutes          = optional(number, 60)
    settle_minutes           = optional(number, 10)
    max_catchup_hours        = optional(number, 72)
    max_granules_per_run     = optional(number, 2000)
    max_concurrency          = optional(number, 10)
  }))
  description = "Collections to discover on a schedule, keyed by schedule name. Only used when scheduled_discovery_enabled is true. See the README for each setting."
  default     = {}

  validation {
    condition     = alltrue([for name in keys(var.scheduled_discovery_collections) : can(regex("^[0-9A-Za-z_.-]{1,64}$", name))])
    error_message = "scheduled_discovery_collections keys must be 1 to 64 letters, digits, '_', '.' or '-'."
  }

  validation {
    condition     = alltrue([for collection in values(var.scheduled_discovery_collections) : contains(["revision_date", "created_at"], collection.search_field)])
    error_message = "scheduled_discovery_collections search_field must be revision_date or created_at. temporal is only for manual backfills."
  }

  validation {
    condition     = alltrue([for collection in values(var.scheduled_discovery_collections) : collection.cmr_environment == null || contains(["UAT", "OPS"], upper(coalesce(collection.cmr_environment, "UAT")))])
    error_message = "scheduled_discovery_collections cmr_environment must be UAT or OPS, or left out to use the stack's cmr_environment."
  }

  validation {
    condition     = alltrue([for collection in values(var.scheduled_discovery_collections) : collection.created_within_days >= 1])
    error_message = "scheduled_discovery_collections created_within_days must be at least 1."
  }

  validation {
    condition     = alltrue([for collection in values(var.scheduled_discovery_collections) : collection.max_concurrency >= 1 && collection.max_concurrency <= 1000])
    error_message = "scheduled_discovery_collections max_concurrency must be between 1 and 1000."
  }
}
