# About

bignbit is a Cumulus module that can be installed as a post-ingest workflow to generate browse imagery via Harmony and then transfer that imagery to GIBS.

In general, the high level steps are:

1. For each requested output projection and configured variable within the granule, generate browse imagery via Harmony and store it in S3.
2. Generate a browse image metadata file for GIBS for each image produced by Harmony.
3. Construct a CNM message for each image that includes the image, metadata, and optional world file
4. Send the CNM messages to GIBS via SQS.
5. Wait for GIBS to process the CNM messages and send a success or failure response back to an SNS topic.
6. Record the result of GIBS processing in S3.

_Visual representation of the bignbit step function state machine:_

<img src="stepfunctions_graph.png" width="512">

# Installing this module

1. Add a post-ingest workflow to the cumulus ingest workflow. For example:
    ```
   {
              "StartAt":"BIGChoice",
              "States":{
                 "BIGChoice":{
                    "Type":"Choice",
                    "Choices":[
                       {
                          "And":[
                             {
                                "Variable":"$.meta.collection.meta.workflowChoice.browseimage",
                                "IsPresent":true
                             },
                             {
                                "Variable":"$.meta.collection.meta.workflowChoice.browseimage",
                                "BooleanEquals":true
                             }
                          ],
                          "Next":"QueueGranulesToBIG"
                       }
                    ],
                    "Default":"BIGSucceed"
                 },
                 "QueueGranulesToBIG":{
                    "Parameters":{
                       "cma":{
                          "event.$":"$",
                          "task_config":{
                             "provider":"{$.meta.provider}",
                             "internalBucket":"{$.meta.buckets.internal.name}",
                             "stackName":"{$.meta.stack}",
                             "granuleIngestWorkflow":"BrowseImageWorkflow",
                             "queueUrl": "${aws_sqs_queue.big_background_job_queue.id}"
                          }
                       }
                    },
                    "Type":"Task",
                    "Resource":"${module.cumulus.queue_granules_task.task_arn}",
                    "Retry":[
                       {
                          "ErrorEquals":[
                             "States.ALL"
                          ],
                          "IntervalSeconds":5,
                          "MaxAttempts":3
                       }
                    ],
                    "Catch":[
                       {
                          "ErrorEquals":[
                             "States.ALL"
                          ],
                          "ResultPath":"$.exception",
                          "Next":"BIGFail"
                       }
                    ],
                    "Next": "BIGSucceed"
                 },
                 "BIGFail":{
                    "Type":"Fail"
                 },
                 "BIGSucceed":{
                    "Type":"Succeed"
                 }
              }
   ```
2. Add a new terraform script to the `cumulus-deploy-tf` scripts used to deploy cumulus. This script
should define the bignbit module and the bignbit step function state machine. See an example in [browse_image_workflow.tf](/examples/cumulus-tf/browse_image_workflow.tf).

> [!NOTE]
> bignbit requires its staging bucket to be placed in the `us-west-2` region for Harmony compatibility. You will need to
> pass a separate provider to the bignbit Terraform module via `aws.staging` if your other resources are placed outside the
> `us-west-2` region. If your installation is already being placed in the `us-west-2` region, you may pass the same AWS
> provider for `aws.staging` as the rest of your installation.

3. [Configure one or more collections](#configuring-a-collection)

## Module Inputs

This module uses the following input variables:

| Name                                   | Type         | Description                                                                                                                                                         | Default Value                                            |
|----------------------------------------|--------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------|----------------------------------------------------------|
| stage                                  | string       | Environment used for resource tagging (dev, int, ops, etc...)                                                                                                       |                                                          |
| cmr_environment                        | string       | Environment used when querying CMR during GIBS response handling (UAT or OPS)                                                                                       |                                                          |
| prefix                                 | string       | Prefix used for resource naming (project name, env name, etc...)                                                                                                    |                                                          |
| data_buckets                           | list(string) | List of buckets where data is stored. Lambdas will be given read/write access to these buckets.                                                                     | []                                                       |
| config_bucket                          | string       | Bucket where dataset configuration is stored                                                                                                                        |                                                          |
| config_dir                             | string       | Path relative to `config_bucket` where dataset configuration is stored                                                                                              | "big-config"                                             |
| bignbit_audit_bucket                   | string       | S3 bucket where messages exchanged with GITC will be saved. Typically the cumulus internal bucket                                                                   |                                                          |
| bignbit_audit_path                     | string       | Path relative to `bignbit_audit_bucket` where messages exchanged with GITC will be saved.                                                                           | "bignbit-cnm-output"                                     |
| bignbit_staging_bucket                 | string       | S3 bucket where generated images will be saved. Leave blank to use bucket managed by this module.                                                                   | _new bucket named ${var.prefix}-${var.app_name}-staging_ |
| bignbit_staging_bucket_region_override | bool         | Skip the check that the `aws.staging` provider is in `us-west-2`. Overriding this will break Harmony compatibility.                                                 | false                                                    |
| harmony_staging_path                   | string       | Path relative to `bignbit_staging_bucket` where harmony results will be saved.                                                                                      | "bignbit-harmony-output"                                 |
| gibs_region                            | string       | Region where GIBS resources are deployed                                                                                                                            |                                                          |
| gibs_queue_name                        | string       | Name of the GIBS SQS queue where outgoing CNM messages will be sent                                                                                                 |                                                          |
| gibs_account_id                        | string       | AWS account ID for GIBS                                                                                                                                             |                                                          |
| create_gibs_mock_queue                 | bool         | Create an internal SQS FIFO queue in place of the external GIBS queue (testing only; nothing consumes or responds to it).                                           | false                                                    |
| edl_user_ssm                           | string       | Name of SSM parameter containing EDL username for querying CMR                                                                                                      |                                                          |
| edl_pass_ssm                           | string       | Name of SSM parameter containing EDL password for querying CMR                                                                                                      |                                                          |
| permissions_boundary_arn               | string       | Permissions boundary ARN to apply to the roles created by this module. If not provided, no permissions boundary will be applied.                                    |                                                          |
| security_group_ids                     | list(string) |                                                                                                                                                                     |                                                          |
| subnet_ids                             | list(string) |                                                                                                                                                                     |                                                          |
| app_name                               | string       |                                                                                                                                                                     | "bignbit"                                                |
| default_tags                           | map(string)  |                                                                                                                                                                     | {}                                                       |
| lambda_container_image_uri             | string       |                                                                                                                                                                     | ""                                                       |
| force_delete_ecr                       | bool         | Force delete the ECR repository and all its images on destroy. Set to true when migrating resource names to avoid manual cleanup.                                   | false                                                    |
| force_destroy_staging_bucket           | bool         | Force destroy the staging S3 bucket and all its contents on destroy. Set to true when migrating resource names to avoid manual cleanup.                             | false                                                    |
| harmony_job_status_interval_seconds    | number       | Interval in seconds for checking Harmony job status                                                                                                                 | 20                                                       |
| harmony_job_status_max_attempts        | number       | Maximum number of attempts to check Harmony job status                                                                                                              | 15                                                       |
| harmony_job_status_backoff_rate        | number       | Backoff rate for Harmony job status checks                                                                                                                          | 1.0                                                      |
| harmony_job_status_max_delay_seconds   | number       | Maximum delay in seconds for Harmony job status checks                                                                                                              | 20                                                       |
| lambda_timeouts                        | map(number)  | Configurable map of lambda timeouts whose keys are the unprefixed lambda name and the value is a number of seconds between 1 and 900 inclusive                      | {}                                                       |
| lambda_memory_sizes                    | map(number)  | Configurable map of lambda memory whose keys are the unprefixed lambda name and the value is a number of megabytes of memory sizes between  128 and 10240 inclusive | {}                                                       |
| scheduled_discovery_enabled            | bool         | Search CMR on a schedule for new or revised granules and start the browse image workflow for each. See [Scheduled discovery](#scheduled-discovery).                 | false                                                    |
| scheduled_discovery_state_machine_arn  | string       | ARN of the browse image workflow state machine that scheduled discovery starts. Required when `scheduled_discovery_enabled` is true.                                | ""                                                       |
| scheduled_discovery_collections        | map(object)  | Collections to discover, keyed by schedule name. See [Scheduled discovery](#scheduled-discovery).                                                                   | {}                                                       |
| scheduled_discovery_alarm_actions      | list(string) | Actions (such as SNS topic ARNs) for the scheduled discovery alarms                                                                                                 | []                                                       |

### Module Inputs Deep Dive

- `lambda_timeouts` is a configurable map variable aimed at providing more flexibility in the deployed timeout settings made to various lambdas. An example of this map with the available lambdas and their default values is provided below:
  ```
  lambda_timeouts = {
      "get_dataset_configuration" = 30
      "get_granule_umm_json" = 30
      "get_collection_concept_id" = 30
      "identify_image_file" = 30
      "submit_harmony_job" = 60
      "handle_big_result" = 300
      "get_harmony_job_status" = 60
      "apply_opera_hls_treatment" = 30
      "send_to_gitc" = 15
      "handle_gitc_response" = 45
      "discover_granules" = 300
      "commit_discovery_checkpoint" = 30
  }
  ```
- `lambda_memory_sizes` is a configurable map variable aimed at providing more flexibility in the deployed memory size settings made to various lambdas. An example of this map with the available lambdas and their default values is provided below:
  ```
  lambda_memory_sizes = {
      "get_dataset_configuration" = 256
      "get_granule_umm_json" = 256
      "get_collection_concept_id" = 256
      "identify_image_file" = 256
      "submit_harmony_job" = 256
      "handle_big_result" = 1024
      "get_harmony_job_status" = 256
      "apply_opera_hls_treatment" = 512
      "send_to_gitc" = 256
      "handle_gitc_response" = 256
      "discover_granules" = 512
      "commit_discovery_checkpoint" = 256
  }
  ```


## Module Outputs

This module supplies the following outputs:

| Name                             | Description                                                       | Value                                                |
|----------------------------------|-------------------------------------------------------------------|------------------------------------------------------|
| config_bucket_name               | Bucket containing dataset configs                                 | var.config_bucket                                    |
| config_path                      | Path relative to config bucket where configs reside               | var.config_dir                                       |
| pobit_handle_gitc_response_arn   | ARN of the lambda function                                        | aws_lambda_function.handle_gitc_response.arn         |
| pobit_gibs_topic                 | ARN of SNS topic GIBS replies to                                  | aws_sns_topic.gibs_response_topic.arn                |
| pobit_gibs_queue                 | ARN of SQS queue GIBS replies are published to                    | aws_sqs_queue.gibs_response_queue.arn                |
| bignbit_audit_bucket             | Name of bucket where messages exchanged with GIBS are stored      | var.bignbit_audit_bucket                             |
| bignbit_audit_path               | Path relative to audit bucket where messages with GIBS are stored | var.bignbit_audit_path                               |
| get_dataset_configuration_arn    | ARN of the lambda function                                        | aws_lambda_function.get_dataset_configuration.arn    |
| get_granule_umm_json_arn         | ARN of the lambda function                                        | aws_lambda_function.get_granule_umm_json.arn         |
| get_collection_concept_id_arn    | ARN of the lambda function                                        | aws_lambda_function.get_collection_concept_id.arn    |
| identify_image_file_arn          | ARN of the lambda function                                        | aws_lambda_function.identify_image_file.arn          |
| generate_image_metadata_arn      | ARN of the lambda function                                        | aws_lambda_function.generate_image_metadata.arn      |
| submit_harmony_job_arn           | ARN of the lambda function                                        | aws_lambda_function.submit_harmony_job.arn           |
| submit_harmony_job_function_name | Name of the lambda function                                       | aws_lambda_function.submit_harmony_job.function_name |
| get_harmony_job_status_arn       | ARN of the lambda function                                        | aws_lambda_function.get_harmony_job_status.arn       |
| process_harmony_results_arn      | ARN of the lambda function                                        | aws_lambda_function.process_harmony_results.arn      |
| apply_opera_hls_treatment_arn    | ARN of the lambda function                                        | aws_lambda_function.apply_opera_hls_treatment.arn    |
| pobit_build_image_sets_arn       | ARN of the lambda function                                        | aws_lambda_function.build_image_sets.arn             |
| pobit_send_to_gitc_arn           | ARN of the lambda function                                        | aws_lambda_function.send_to_gitc.arn                 |
| pobit_save_cnm_message_arn       | ARN of the lambda function                                        | aws_lambda_function.save_cnm_message.arn             |
| workflow_definition              | Rendered state machine definition                                 | rendered version of state_machine_definition.tpl     |
| bignbit_staging_bucket           | Name of bignbit staging bucket                                    | var.bignbit_staging_bucket                           |
| harmony_staging_path             | Path to harmony requests relative to harmony staging bucket       | var.harmony_staging_path                             |
| bignbit_lambda_role              | Role created by the module applied to lambda functions            | aws_iam_role.bignbit_lambda_role                     |


# Configuring a collection
**NEW**: A script is now available to aid with dataset configuration creation. Please see `scripts/CONFIGURATION.md` for more information.

In order to configure a collection for use with bignbit the following must be done:

1. Add config file to the `config_bucket`. The file should be named "_collection shortname_.cfg" and the contents should be JSON
2. Associate the UMM-C record to the appropriate Harmony service (HyBIG, net2cog, etc...)

The contents of the configuration file should be a valid json object with the following attributes:

| Name               | Type         | Description                                                                                                                                                                                                                                                          |
|--------------------|--------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| sendToHarmony      | boolean      | true/false if this collection should be processed using Harmony to generate browse images                                                                                                                                                                            |
| operaHLSTreatment  | boolean      | true/false if this collection should have special OPERA_L3_DSWX-HLS processing applied to it (see [apply_opera_hls_treatment](bignbit/apply_opera_hls_treatment.py))                                                                                                 |
| imageFilenameRegex | string       | Regular expression used to identify which file in a granule should be used as the image file. Uses first if multiple files match                                                                                                                                     |
| nrtFilenameRegex   | string       | Regular expression used to identify whether a granule should be treated as NRT or standard. All files are assumed standard if not specified.                                                                                                                         |
| imgVariables       | list(object) | List of JSON objects with at least one attribute called `id` whose value is the name of a variable to generate an image for. `all` can be used in cases where the collection does not have variables or all variables in the collection should have images generated |
| height             | int          | [OPTIONAL] Controls the height of the output image from Harmony (see https://github.com/nasa/harmony-browse-image-generator?tab=readme-ov-file#dimensions--scale-sizes)                                                                                              |
| width              | int          | [OPTIONAL] Controls the width of the output image from Harmony (see https://github.com/nasa/harmony-browse-image-generator?tab=readme-ov-file#dimensions--scale-sizes)                                                                                               |
| scaleExtentPolar   | list(int)    | [OPTIONAL] Controls the geographic extent of polar-projected browse image outputs. This keyword is ignored if `outputCrs` does not contain EPSG:3413 or EPSG:3031 (polar stereographic projections used by GIBS)                                                     |
| dataDayStrategy    | string       | [OPTIONAL] (Default: "") If this keyword is set to "single_day_of_year", bignbit will override the date from the granule metadata with the one specified in "singleDayNumber"                                                                                        |
| singleDayNumber    | string       | [OPTIONAL] (Default: "") If using the "dataDayStrategy" keyword, all granules in this dataset will use the day of year specified in this keyword. ex: "001" for January 1st                                                                                          |
| subdaily           | boolean      | [OPTIONAL] (Default: False) Set to true if granules contain subdaily data. This will send `DataDateTime` metadata to GIBS as described in the GIBS ICD                                                                                                               |
| outputCrs          | list(string) | [OPTIONAL] (Default: ["EPSG:4326"]) Specifies a list of output projections or coordinate reference systems for which to produce browse images. Applies to all variables in granule. GIBS-compatible values are EPSG:4326, EPSG:3413, or EPSG:3031                    |
| reprojection       | boolean      | [OPTIONAL] (Default: False) Set to true to force Harmony jobs to use the outputCrs parameter. If the service (chain) used by the job does not support reprojection, then the job will fail.                                                                          |
| concept_id         | string       | [OPTIONAL] (Default: "") Overrides the concept id derived from the granule metadata with this value. ex: "C1996881146-POCLOUD"                                                                                                                                       |

A few example configurations can be found in the [podaac/bignbit-config](https://github.com/podaac/bignbit-config) repository. NOTE: some of the example configurations have other options specified (e.g. `variables`, `latVar`, `lonVar`, etc...) that are no longer supported by this module. The table above are the attributes that are still in use.

## Harmony requests

> [!IMPORTANT]
> bignbit uses the [user owned bucket](https://harmony.earthdata.nasa.gov/docs#user-owned-buckets-for-harmony-output) parameter
> when making Harmony requests. If an existing bucket is configured for the `bignbit_staging_bucket` parameter, it must
> have a bucket policy that allows Harmony write permission and GIBS read permission. If `bignbit_staging_bucket` is left blank, bignbit will
> create a new S3 bucket (named `svc-${var.app_name}-${var.prefix}-staging`) and apply the correct permissions automatically.
> This bucket will also automatically expire objects older than 30 days.

bignbit uses the harmony-py library to construct the Harmony requests for generating images. Most of the parameters
are extracted from the CMA message as a granule is being processed but the `width` and `height` parameters
can be set via configuration. **Each variable** configured for imaging will result in a unique call to Harmony.

See `bignbit.submit_harmony_job.generate_harmony_request` for details on how the Harmony request is constructed.

When a request has a scale extent (every EPSG:3413 and EPSG:3031 request does, from `scaleExtentPolar` or the GIBS
default), the granule's UMM-G spatial extent is projected into the output CRS and compared with it first. If the
granule lies entirely outside of the scale extent, the image would be empty, so no Harmony job is submitted for that
variable and projection. For example, a granule near the south pole only produces an EPSG:3031 image. The check is
conservative: the job is submitted whenever an overlap can not be ruled out, such as for granules without a spatial
extent or whose geometry encircles a pole.

### Harmony status check policy

The frequency of checking the Harmony job status is controlled by the `harmony_job_status_*` parameters in the module inputs.
The default policy will check the Harmony job status every 20 seconds for a maximum of 15 attempts, essentially giving a
maximum wait time of 5 minutes for the Harmony job to complete. If the job does not complete within this time, it will be
considered a failure.

For more details of what each of these parameters does, see the [AWS documentation](https://docs.aws.amazon.com/step-functions/latest/dg/concepts-error-handling.html#error-handling-retrying-after-an-error)

### Behavior for Harmony requests that complete with no data

Occasionally, a harmony request will complete and report success but no data files will be generated, this can occur for a number of reasons,
one of which is when a variable subsetting/filtering step completely filters all data from a granule. In these cases, the
"Process Harmony Job Output" workflow step, defined in the code as the `process_harmony_results.py` lambda, will raise
a HarmonyJobNoDataError. This exception does not trigger a failure in the whole workflow, as other variables associated with the granule may succeed.
To track Harmony jobs that return no data in CloudWatch, the following warning can be tracked:
```
"Harmony job {job_id} completed successfully but returned no data for variable '{variable}' and CRS '{crs}'"
```

# Scheduled discovery

Instead of being started by a Cumulus post-ingest workflow, bignbit can find granules itself. When
`scheduled_discovery_enabled` is true, the module creates an EventBridge Scheduler schedule for each collection in
`scheduled_discovery_collections`. Each schedule starts a discovery state machine (`<prefix>-bignbit-ScheduledDiscovery`),
which:

1. Takes the collection's lease in a DynamoDB table (`<prefix>-bignbit-scheduled-discovery`), so that only one run per
   collection is in progress. A run that finds the previous one still running ends successfully without doing anything.
2. Searches CMR for the collection's granules revised (or created, see `search_field`) between the end of the last
   run's window (the checkpoint) and the run's scheduled time.
3. Writes a manifest to `s3://<bignbit_audit_bucket>/bignbit-scheduled-discovery/<collection>/<execution name>/manifest.json`
   and starts the browse image workflow once per granule revision with a Distributed Map, at most `max_concurrency` at
   a time. Executions are named `sched-<granule concept id>-r<revision id>`, so a revision that was already imaged is
   not started again. Map Run results are written under `bignbit-scheduled-discovery/map-results/`.
4. Moves the checkpoint to the end of the window and releases the lease.

A browse image workflow that fails does not cause the checkpoint to stop being updated, but it should be retried manually
with redrive (see [Operations](#operations)). In the long term, this system will be replaced with an operator dashboard.
If discovery itself fails (CMR errors, too many granules, an unsupported collection, a configured concept id that is not in
the collection's CMR environment), the lease is released and the checkpoint
stays where it was so that the next run searches the same period again, and the `<prefix>-bignbit-scheduled-discovery-failed`
alarm fires.

Scheduled discorvery only works on collections that get processed by Harmony (`sendToHarmony` is `true` in the [dataset configuration](#configuring-a-collection)).
In other words, OPERA DSWx-HLS and similar collections are not supported with this type of deployment.

> [!IMPORTANT]
> **A bignbit stack can either run in scheduled discovery mode or post-ingestion mode, but not both.**
> If a Cumulus post-ingest workflow also sends granules to the browse image workflow, they are imaged twice.
> Only enable scheduled discovery in a stack whose Cumulus deployment does not queue granules to bignbit.
> This is not enforced by the module.

Each collection is discovered in its own `cmr_environment` setting (UAT or OPS), or the stack's `cmr_environment`
module input when the setting is left out. The browse image workflow then uses that environment for CMR and Harmony for
the collection's granules. Set it to the environment that has the collection's current granules: for example, current
OSCAR NRT granules are only in CMR OPS, so a UAT stack discovers OSCAR NRT with `cmr_environment = "OPS"`. Its granules
are then imaged with Harmony production, and the stack's Earthdata Login credentials (`edl_user_ssm` and `edl_pass_ssm`)
must be valid in OPS.

To enable it, set the following module inputs (see the [example deployment](examples/cumulus-tf/browse_image_workflow.tf)):

- `scheduled_discovery_enabled = true`
- `scheduled_discovery_state_machine_arn`: the ARN of the browse image workflow state machine. The module does not
  create that state machine; see [Installing this module](#installing-this-module).
- `scheduled_discovery_collections`: the collections to discover, keyed by schedule name (1 to 64 letters, digits,
  `_`, `.` or `-`). The key also identifies the collection's state and manifests.
- `scheduled_discovery_alarm_actions`: where to send the alarms, for example an SNS topic ARN.

Each collection accepts the following settings:

| Setting                  | Default         | Description                                                                                                                                                                                                   |
|--------------------------|-----------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| short_name               | _required_      | Collection short name. The dataset configuration `<short_name>.cfg` must exist in the config bucket.                                                                                                          |
| version                  | _required_      | Collection version                                                                                                                                                                                            |
| provider                 | _required_      | CMR provider                                                                                                                                                                                                  |
| collection_concept_id    | _looked up_     | Collection concept id. Concept ids differ between CMR UAT and OPS: the id must exist in the collection's CMR environment and belong to `short_name` and `version`, or the run fails. When not set it is looked up in CMR by short name, version and provider, which must match exactly one collection. |
| cmr_environment          | _the stack's_   | CMR environment to discover the collection in, `UAT` or `OPS`. The browse image workflow uses it for CMR and Harmony for the collection's granules. Defaults to the module's `cmr_environment`.                    |
| schedule_expression      | `rate(1 day)`   | EventBridge Scheduler [schedule expression](https://docs.aws.amazon.com/scheduler/latest/UserGuide/schedule-types.html), `rate(...)` or `cron(...)`                                                           |
| schedule_timezone        | `UTC`           | Time zone of the schedule expression                                                                                                                                                                          |
| enabled                  | `true`          | `false` pauses the schedule                                                                                                                                                                                   |
| search_field             | `revision_date` | `revision_date` images every new revision of a granule, so each re-ingest is imaged again (for example MUR moving from NRT to final values). `created_at` images each granule once, when it is first created. A third value, `temporal`, is only for [backfills](#backfills). |
| created_within_days      | `30`            | With `revision_date`, granules that CMR first created more than this many days before the run are ignored, so that a bulk metadata update of the archive is not re-imaged. At least 1.                        |
| initial_lookback_minutes | `1440`          | Length of a collection's first window                                                                                                                                                                         |
| overlap_minutes          | `60`            | Each window starts this long before the checkpoint                                                                                                                                                            |
| settle_minutes           | `10`            | Each window ends this long before the run's scheduled time, to give CMR time to index recent changes                                                                                                          |
| max_catchup_hours        | `72`            | Longest window. After a longer outage the window is clamped and a warning logged; anything revised before it needs a [backfill](#backfills).                                                                 |
| max_granules_per_run     | `2000`          | A run that finds more granules than this fails without starting any workflow, and the checkpoint does not move. Raise it, or backfill in smaller windows.                                                     |
| max_concurrency          | `10`            | Most browse image workflows run at the same time for the collection, 1 to 1000                                                                                                                                |

For example, OSCAR re-ingests its whole recent record every day, so a daily run can find around 30 revised granules:

```hcl
scheduled_discovery_enabled = true
scheduled_discovery_collections = {
  "oscar-nrt" = {
    short_name            = "OSCAR_L4_OC_NRT_V2.0"
    version               = "2.0"
    provider              = "POCLOUD"
    collection_concept_id = "C2102958977-POCLOUD"
    cmr_environment       = "OPS"
    schedule_expression   = "cron(23 8 * * ? *)"
    max_granules_per_run  = 100
    max_concurrency       = 5
  }
}
```

## Operations

- **Pause a collection** by setting its `enabled = false`. Its checkpoint is kept, so when it is enabled again the
  next run catches up, up to `max_catchup_hours`. It is recommended to pause collections after testing in the GITC Sandbox.
- **Turning `scheduled_discovery_enabled` off destroys the state table** and with it every collection's checkpoint.
  When it is turned back on, each collection starts over with an `initial_lookback_minutes` window.
- **Backfill** granules that scheduled runs did not image; see [Backfills](#backfills).
- **Reprocess** granules that were already imaged by adding a `rerun_tag` (for example `"rerun_tag": "cmap2"`) to a
  manual run. Execution names end with the tag, so revisions that already have an execution are started again.
  Without a tag, a revision whose execution name was used in the last 90 days is not started again.
- **Retry failed browse image workflows** with Step Functions redrive, within 14 days of the failure. Executions
  started by scheduled discovery are the browse image workflow's executions whose names start with `sched-`:

  ```bash
  aws stepfunctions list-executions --state-machine-arn <browse image workflow ARN> --status-filter FAILED \
    --query "executions[?starts_with(name, 'sched-')].executionArn" --output text \
    | xargs -n 1 aws stepfunctions redrive-execution --execution-arn
  ```
- **Monitoring**: the `discover_granules` Lambda logs one JSON line per run with `collection_id`, `cmr_environment`,
  `collection_concept_id`, `search_field`, `granules_discovered` and the `window`. The `<prefix>-bignbit-scheduled-discovery-failed` alarm fires when a discovery
  execution fails, and `<prefix>-bignbit-scheduled-discovery-dlq` when EventBridge Scheduler could not start one
  within an hour; the undelivered event is kept in the dead letter queue for 14 days.
- Manifests and Map Run results stay in the audit bucket under `bignbit-scheduled-discovery/` and do not age out.

## Backfills

To image granules that scheduled runs did not, start the discovery state machine yourself with an explicit `window`.
A manual run does not read the collection's settings from Terraform: pass them in `collection`, including its
`cmr_environment` and `collection_concept_id` if it has them (settings left out get their defaults, so without
`cmr_environment` the run searches the stack's CMR environment). A manual run takes the
collection's lease, so it is skipped while a scheduled run is in progress, and the other way round.

The window is matched against the `search_field` given in `collection`:

| search_field              | The window selects granules whose                                                   | Use it to                                                                                  |
|---------------------------|-------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------|
| `temporal`                | data dates overlap the window, which is what Earthdata Search shows                 | image particular days of data                                                              |
| `revision_date` (default) | latest revision in CMR falls in the window                                          | catch up on a period the scheduled runs missed, such as an outage longer than `max_catchup_hours` |
| `created_at`              | first version was created in CMR within the window                                  | catch up for a collection scheduled with `created_at`                                      |

To image particular days, use `temporal`. A revision date window does not select data dates, and CMR only matches a
granule's latest revision: OSCAR NRT's granules for November 1 to 8, 2026 were last revised on November 12, so a
`revision_date` window of November 1 to 8 finds none of them. Creation dates trail data dates too, by about two days
for OSCAR NRT.

```bash
aws stepfunctions start-execution \
  --state-machine-arn arn:aws:states:<region>:<account id>:stateMachine:<prefix>-bignbit-ScheduledDiscovery \
  --input '{
    "collection_id": "oscar-nrt",
    "collection": {"short_name": "OSCAR_L4_OC_NRT_V2.0", "version": "2.0", "provider": "POCLOUD",
                   "collection_concept_id": "C2102958977-POCLOUD", "cmr_environment": "OPS",
                   "search_field": "temporal", "max_granules_per_run": 500},
    "window": {"start": "2026-11-01T00:00:00Z", "end": "2026-11-08T00:00:00Z"}
  }'
```

- `temporal` is only accepted for manual runs: it needs a `window`, and the run never moves the checkpoint. Leave
  `commit_checkpoint` out or set it to `false`. `created_within_days` does not apply.
- With `revision_date` or `created_at`, set `"commit_checkpoint": false` so that the checkpoint of the scheduled runs is
  left alone. With `revision_date`, `created_within_days` still applies, so raise it if the granules you need were
  created earlier.
- `temporal` and `revision_date` runs name executions after the granule's revision, as scheduled runs do, so a revision
  that was already imaged is not started again. Add a `rerun_tag` to image it again.
- A run that finds more than `max_granules_per_run` granules fails without starting any workflow. Raise it, or split
  the window.

# GIBS Integration

This module implements delivery of browse images to GIBS via [Cloud Notification Message](https://github.com/podaac/cloud-notification-message-schema)(CNM)

## ImageMetadata-v1.2 xml

Image metadata is generated from a combination of configuration options and granule metadata information from UMM-G. See https://github.com/podaac/bignbit/blob/develop/bignbit/generate_image_metadata.py

## CNM-S

- CNM schema version 1.5.1
- `identifier` is a combination of the filename, the data day of the image, the output crs, and the original granule concept id
- `collection` is a combination of collection shortname, variable name, output crs suffix
- Using `ContentBasedDeduplication` strategy for GITC input queue

> [!NOTE]
> Each output CRS supported by bignbit has a unique suffix appended to the collection name when sent to GIBS:
> - EPSG:4326 will have '_LL' suffix
> - EPSG:3413 will have '_N' suffix
> - EPSG:3031 will have '_S' suffix

An example CNM-S message produced by this module:
```
{
  "version": "1.5.1",
  "duplicationid": "PREFIRE_SAT2_2B-FLX_R01_P00_20240909235401_01627.nc.G00.r04c08_2024254_EPSG:4326!G1273309032-LARC_CLOUD",
  "collection": "PREFIRE_SAT2_2B-FLX_COG_none_LL",
  "submissionTime": "2025-09-25T16:21:17.804Z",
  "identifier": "PREFIRE_SAT2_2B-FLX_R01_P00_20240909235401_01627.nc.G00.r04c08_2024254_EPSG:4326!G1273309032-LARC_CLOUD",
  "product": {
    "name": "PREFIRE_SAT2_2B-FLX_R01_P00_20240909235401_01627.nc.G00.r04c08_2024254_EPSG:4326!G1273309032-LARC_CLOUD",
    "dataVersion": "1.5",
    "files": [
      {
        "fileName": "PREFIRE_SAT2_2B-FLX_R01_P00_20240909235401_01627.nc.G00.r04c08.png",
        "bucket": "svc-bignbit-podaac-sit-svc-staging",
        "key": "bignbit-harmony-output/prefire_sat2_2b-flx_cog/20250925/81b4e796-40fb-4628-a042-6ed6d2930c7e/8069175/PREFIRE_SAT2_2B-FLX_R01_P00_20240909235401_01627.nc.G00.r04c08.png",
        "checksum": "7009c28839a8ec7cd1227f3c8c1ebe5d",
        "checksumType": "MD5",
        "output_crs": "EPSG:4326",
        "type": "browse",
        "subtype": "png",
        "variable": "none",
        "dataday": "2024254",
        "uri": "s3://svc-bignbit-podaac-sit-svc-staging/bignbit-harmony-output/prefire_sat2_2b-flx_cog/20250925/81b4e796-40fb-4628-a042-6ed6d2930c7e/8069175/PREFIRE_SAT2_2B-FLX_R01_P00_20240909235401_01627.nc.G00.r04c08.png",
        "name": "PREFIRE_SAT2_2B-FLX_R01_P00_20240909235401_01627.nc.G00.r04c08.png"
      },
      {
        "fileName": "PREFIRE_SAT2_2B-FLX_R01_P00_20240909235401_01627.nc.G00.r04c08.xml",
        "bucket": "svc-bignbit-podaac-sit-svc-staging",
        "key": "bignbit-harmony-output/prefire_sat2_2b-flx_cog/20250925/81b4e796-40fb-4628-a042-6ed6d2930c7e/8069175/PREFIRE_SAT2_2B-FLX_R01_P00_20240909235401_01627.nc.G00.r04c08.xml",
        "checksum": "8a6e153e71444b0ccff45ae9fe69e9ad080ea3313afc8367af64f568f36a86eb99b73b9d9d43ce4798091272f99e1d8b3d4f3e6699092b00e4dd74a56f4e912f",
        "checksumType": "SHA512",
        "output_crs": "EPSG:4326",
        "type": "metadata",
        "subtype": "ImageMetadata-v1.2",
        "variable": "none",
        "dataday": "2024254",
        "size": 335,
        "uri": "s3://svc-bignbit-podaac-sit-svc-staging/bignbit-harmony-output/prefire_sat2_2b-flx_cog/20250925/81b4e796-40fb-4628-a042-6ed6d2930c7e/8069175/PREFIRE_SAT2_2B-FLX_R01_P00_20240909235401_01627.nc.G00.r04c08.xml",
        "name": "PREFIRE_SAT2_2B-FLX_R01_P00_20240909235401_01627.nc.G00.r04c08.xml"
      },
      {
        "fileName": "PREFIRE_SAT2_2B-FLX_R01_P00_20240909235401_01627.nc.G00.r04c08.pgw",
        "bucket": "svc-bignbit-podaac-sit-svc-staging",
        "key": "bignbit-harmony-output/prefire_sat2_2b-flx_cog/20250925/81b4e796-40fb-4628-a042-6ed6d2930c7e/8069175/PREFIRE_SAT2_2B-FLX_R01_P00_20240909235401_01627.nc.G00.r04c08.pgw",
        "checksum": "ff3cff2d09e0c04fd38210fa63644eff",
        "checksumType": "MD5",
        "output_crs": "EPSG:4326",
        "type": "metadata",
        "subtype": "world file",
        "variable": "none",
        "dataday": "2024254",
        "uri": "s3://svc-bignbit-podaac-sit-svc-staging/bignbit-harmony-output/prefire_sat2_2b-flx_cog/20250925/81b4e796-40fb-4628-a042-6ed6d2930c7e/8069175/PREFIRE_SAT2_2B-FLX_R01_P00_20240909235401_01627.nc.G00.r04c08.pgw",
        "name": "PREFIRE_SAT2_2B-FLX_R01_P00_20240909235401_01627.nc.G00.r04c08.pgw"
      }
    ]
  },
  "provider": "LARC_CLOUD"
 }
```

# Local Development
## MacOS

1. Install miniconda (or conda) and [poetry](https://python-poetry.org/). On MacOS, you can `brew install miniconda` and `brew install poetry`.
2. Run `conda env create -f conda-environment.yaml` to install GDAL
3. **(For MacOS users)** If you have a MacOS system and use zsh, you will need to run `conda init zsh`, close your terminal, and re-open before activating the environment in the next step.
4. Activate the bignbit conda environment `conda activate bignbit`
5. Install python package and dependencies `poetry install`
6. Verify tests pass `poetry run pytest tests/`

## MacOS (pyenv)

An alternative to the conda-based setup above. Conda normally provides GDAL, so with pyenv GDAL is installed
separately via Homebrew.

1. Install pyenv, poetry and GDAL: `brew install pyenv poetry gdal`
2. Add pyenv to your shell, then close your terminal and re-open it. Run `echo $SHELL` to see which shell you use.
   - zsh: `echo 'eval "$(pyenv init -)"' >> ~/.zshrc`
   - bash: `echo 'eval "$(pyenv init -)"' >> ~/.bash_profile`
3. Install Python 3.12 and pin it for this repo:
   ```bash
   pyenv install 3.12
   pyenv local 3.12
   ```
4. Create the virtual environment with poetry, using the pyenv python: `poetry env use "$(pyenv which python)"`
   Activate it: `eval $(poetry env activate)`
5. Check the installed GDAL version with `gdal-config --version`. The `gdal` python package version in `pyproject.toml`
   must match the installed `libgdal` version.
6. Install python package and dependencies, including the optional GDAL bindings: `poetry install -E gdal`
7. Verify tests pass `poetry run pytest tests/`

> [!IMPORTANT]
> If developing on a `darwin_arm64` based mac, running terraform locally may result
> in an error message during `terraform init`: "Provider registry.terraform.io/hashicorp/null v2.1.2
> does not have a package available for your current platform, darwin_arm64."
> One workaround for this is to use https://github.com/kreuzwerker/m1-terraform-provider-helper
> to compile a local arm-based version of the hashicorp/null provider.
>
> This is only necessary as long as cumulus core requires `~>2.1` version of hashicorp/null because
> v3.x of the provider does have support for `darwin_arm64` platforms

# Regression Testing

The regression suite in [regression/](regression) runs the deployed bignbit step function state machine in a venue
for each test case listed in `regression/test_cases.csv` and compares the CNM messages it produces against stored
reference CNMs. It exercises a real deployment, including the Harmony requests, so it complements the unit tests in
`tests/` rather than replacing them.

## Running from GitHub Actions

The [Regression Tests](.github/workflows/regression-tests.yml) workflow runs every Monday at 10:00 UTC against
SANDBOX. It can also be run manually from the Actions tab with the following inputs:

| Name            | Description                                                                                                 | Default Value |
|-----------------|-------------------------------------------------------------------------------------------------------------|---------------|
| venue           | Venue to test: `SANDBOX`, `SIT` or `UAT`                                                                    | `SANDBOX`     |
| collections     | Space or comma separated collection short names to restrict the run to. Leave empty to run every test case. | _empty_       |
| max_parallel    | Number of test cases to run at the same time                                                                | `8`           |
| publish_to_wiki | Publish the report to the repository wiki                                                                   | `true`        |

The run fails if any test case fails or does not match its reference. The report is available in three places:

- The summary of the workflow run
- The `regression-report-<VENUE>` artifact of the workflow run (`report.md` and `results.json`)
- The wiki page for the venue, for example https://github.com/nasa-gibs/bignbit/wiki/Regression-Test-Report-SANDBOX.
  Each run overwrites the page; previous reports are available from the page's history.

## Running locally

From the repository root, in the development environment described in [Local Development](#local-development) and
with AWS credentials for the venue's account in the environment:

```bash
poetry run python -m regression run --venue sandbox
```

Use `--only SHORT_NAME [SHORT_NAME ...]` to restrict the run to specific collections. Test cases run 8 at a time; use
`--max-parallel N` to change that, or `--max-parallel 1` to run them one at a time. The report is written to
`build/regression/report` unless `--report-dir` is given, and each case's input, output and CNM messages are written
to `build/regression/workdir`.

### Earthdata Login credentials

Some collections and granules in CMR are restricted by an access control list and are only returned to an
authenticated search. At the start of a run the suite gets a CMR token for the deployment's CMR environment (UAT or
OPS) and sends it with each granule search. The Earthdata Login account must exist in that environment and have
access to every collection in the test cases. Credentials are taken from, in order:

1. The `EDL_USER` and `EDL_PASS` environment variables, if set:

   ```bash
   export EDL_USER=<username>
   export EDL_PASS=<password>
   poetry run python -m regression run --venue sandbox
   ```

2. Otherwise, the `~/.netrc` entry for the environment's Earthdata Login host: `uat.urs.earthdata.nasa.gov` for UAT
   or `urs.earthdata.nasa.gov` for OPS:

   ```
   machine uat.urs.earthdata.nasa.gov login <username> password <password>
   ```

If neither is available, CMR is searched anonymously and a warning is logged; test cases for access controlled
collections then fail because their granule is not found. If credentials are found but a token cannot be obtained
with them, the run does not start. The suite reuses one of the account's existing tokens if it is valid for at least
another day; otherwise it creates one, revoking the token that expires first if the account already has the maximum
of two. The GitHub Actions workflow supplies the credentials from the `EDL_USER` and `EDL_PASS` repository secrets.

## Prerequisites in the target venue

The following are managed outside of the suite and must already exist in the venue being tested:

- The dataset configuration for each collection in `regression/test_cases.csv`, in the deployment's config bucket
  under `big-config/` (see [Configuring a collection](#configuring-a-collection))
- For the OPERA test case, its source browse file in the `<prefix>-private` bucket

## Adding or updating a test case

1. Add a row to `regression/test_cases.csv` and make sure the [prerequisites](#prerequisites-in-the-target-venue)
   are in place for its collection.
2. Run the new case with `poetry run python -m regression run --only SHORT_NAME`. It is reported as a mismatch because it has
   no reference yet.
3. Copy the CNMs from that run into `regression/reference_data` with
   `poetry run python -m regression update-reference SHORT_NAME`. Use the same two steps to refresh existing references after
   an intentional change in output (`--all` updates every collection in the workdir).
   Reference data is kept per CMR environment, in `regression/reference_data/<short_name>/<granule_ur>/<cmr_env>/cnm`,
   because the same collection may use different granules, or produce different results, in UAT and OPS.
4. Review the reference changes before committing them, since they become the expected output for future runs.
