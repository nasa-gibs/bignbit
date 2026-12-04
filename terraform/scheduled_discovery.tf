# Scheduled discovery (optional): EventBridge Scheduler starts a discovery state machine for each configured collection,
# which searches CMR for new or revised granules and starts the browse image workflow once per granule revision.
# Nothing here is created unless var.scheduled_discovery_enabled is true. See "Scheduled discovery" in the README.

locals {
  scheduled_discovery_count       = var.scheduled_discovery_enabled ? 1 : 0
  scheduled_discovery_collections = var.scheduled_discovery_enabled ? var.scheduled_discovery_collections : {}

  scheduled_discovery_name            = "${local.aws_resources_name}-ScheduledDiscovery"
  scheduled_discovery_manifest_prefix = "bignbit-scheduled-discovery"
  # Built from the name rather than the resource so that the state machine's own role can refer to it without a cycle
  scheduled_discovery_arn             = "arn:aws:states:${local.current_aws_region}:${local.account_id}:stateMachine:${local.scheduled_discovery_name}"
  scheduled_discovery_execution_arn   = "arn:aws:states:${local.current_aws_region}:${local.account_id}:execution:${local.scheduled_discovery_name}"
  browse_image_workflow_execution_arn = replace(var.scheduled_discovery_state_machine_arn, ":stateMachine:", ":execution:")

  # Settings that only configure the schedule and are not passed to the discovery state machine
  scheduled_discovery_schedule_settings = ["schedule_expression", "schedule_timezone", "enabled"]

  discover_granules_function_name           = substr("${local.aws_resources_name}-discover_granules", 0, 64)
  commit_discovery_checkpoint_function_name = substr("${local.aws_resources_name}-commit_discovery_checkpoint", 0, 64)
}


# State of each collection: its checkpoint and the lease held by the discovery execution in progress

resource "aws_dynamodb_table" "scheduled_discovery_state" {
  count        = local.scheduled_discovery_count
  name         = "${local.aws_resources_name}-scheduled-discovery"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "collection_id"

  attribute {
    name = "collection_id"
    type = "S"
  }

  point_in_time_recovery {
    enabled = true
  }
}

data "aws_iam_policy_document" "scheduled_discovery_state_access" {
  count = local.scheduled_discovery_count

  statement {
    actions = [
      "dynamodb:GetItem",
      "dynamodb:UpdateItem"
    ]
    resources = [aws_dynamodb_table.scheduled_discovery_state[0].arn]
  }
}

resource "aws_iam_role_policy" "scheduled_discovery_state_access" {
  count  = local.scheduled_discovery_count
  name   = "${local.aws_resources_name}_scheduled_discovery_state_access"
  role   = aws_iam_role.bignbit_lambda_role.id
  policy = data.aws_iam_policy_document.scheduled_discovery_state_access[0].json
}


# Lambda functions. They use the module's lambda role, which can already read SSM, the config and audit buckets and
# describe Step Functions executions.

resource "aws_lambda_function" "discover_granules" {
  count = local.scheduled_discovery_count
  depends_on = [
    null_resource.upload_ecr_image
  ]

  package_type = "Image"
  image_uri    = "${aws_ecr_repository.lambda-image-repo.repository_url}:${local.ecr_image_tag}"
  image_config {
    command = ["bignbit.scheduled_discovery.discover_handler"]
  }
  function_name = local.discover_granules_function_name
  role          = aws_iam_role.bignbit_lambda_role.arn
  timeout       = lookup(var.lambda_timeouts, "discover_granules", 300)
  memory_size   = lookup(var.lambda_memory_sizes, "discover_granules", 512)

  environment {
    variables = {
      STACK           = var.prefix
      REGION          = data.aws_region.current.name
      CMR_ENVIRONMENT = local.cmr_environment
      STATE_TABLE     = aws_dynamodb_table.scheduled_discovery_state[0].name
      MANIFEST_BUCKET = var.bignbit_audit_bucket
      MANIFEST_PREFIX = local.scheduled_discovery_manifest_prefix
      CONFIG_BUCKET   = var.config_bucket
      CONFIG_DIR      = var.config_dir
      EDL_USER_SSM    = var.edl_user_ssm
      EDL_PASS_SSM    = var.edl_pass_ssm
    }
  }

  vpc_config {
    subnet_ids         = var.subnet_ids
    security_group_ids = var.security_group_ids
  }
}

resource "aws_lambda_function" "commit_discovery_checkpoint" {
  count = local.scheduled_discovery_count
  depends_on = [
    null_resource.upload_ecr_image
  ]

  package_type = "Image"
  image_uri    = "${aws_ecr_repository.lambda-image-repo.repository_url}:${local.ecr_image_tag}"
  image_config {
    command = ["bignbit.scheduled_discovery.commit_handler"]
  }
  function_name = local.commit_discovery_checkpoint_function_name
  role          = aws_iam_role.bignbit_lambda_role.arn
  timeout       = lookup(var.lambda_timeouts, "commit_discovery_checkpoint", 30)
  memory_size   = lookup(var.lambda_memory_sizes, "commit_discovery_checkpoint", 256)

  environment {
    variables = {
      REGION      = data.aws_region.current.name
      STATE_TABLE = aws_dynamodb_table.scheduled_discovery_state[0].name
    }
  }

  vpc_config {
    subnet_ids         = var.subnet_ids
    security_group_ids = var.security_group_ids
  }
}


# Discovery state machine

data "aws_iam_policy_document" "scheduled_discovery_assume_role" {
  count = local.scheduled_discovery_count

  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["states.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "scheduled_discovery" {
  count                = local.scheduled_discovery_count
  name                 = "${local.aws_resources_name}-discovery-sfn-role"
  assume_role_policy   = data.aws_iam_policy_document.scheduled_discovery_assume_role[0].json
  permissions_boundary = var.permissions_boundary_arn
}

data "aws_iam_policy_document" "scheduled_discovery" {
  count = local.scheduled_discovery_count

  statement {
    sid     = "InvokeDiscoveryLambdas"
    actions = ["lambda:InvokeFunction"]
    resources = [
      aws_lambda_function.discover_granules[0].arn,
      aws_lambda_function.commit_discovery_checkpoint[0].arn
    ]
  }

  # The browse image workflow, and the discovery state machine itself for the Distributed Map's child executions
  statement {
    sid     = "StartExecutions"
    actions = ["states:StartExecution"]
    resources = [
      var.scheduled_discovery_state_machine_arn,
      local.scheduled_discovery_arn
    ]
  }

  statement {
    sid = "ManageExecutions"
    actions = [
      "states:DescribeExecution",
      "states:StopExecution"
    ]
    resources = [
      "${local.browse_image_workflow_execution_arn}:*",
      "${local.scheduled_discovery_execution_arn}:*",
      "${local.scheduled_discovery_execution_arn}/*"
    ]
  }

  # Needed by startExecution.sync to be told when the browse image workflow finishes
  statement {
    sid = "SyncExecutionEvents"
    actions = [
      "events:PutTargets",
      "events:PutRule",
      "events:DescribeRule"
    ]
    resources = ["arn:aws:events:${local.current_aws_region}:${local.account_id}:rule/StepFunctionsGetEventsForStepFunctionsExecutionRule"]
  }

  statement {
    sid       = "ReadManifests"
    actions   = ["s3:GetObject"]
    resources = ["arn:aws:s3:::${var.bignbit_audit_bucket}/${local.scheduled_discovery_manifest_prefix}/*"]
  }

  statement {
    sid = "WriteMapRunResults"
    actions = [
      "s3:PutObject",
      "s3:ListMultipartUploadParts",
      "s3:AbortMultipartUpload"
    ]
    resources = ["arn:aws:s3:::${var.bignbit_audit_bucket}/${local.scheduled_discovery_manifest_prefix}/map-results/*"]
  }
}

resource "aws_iam_role_policy" "scheduled_discovery" {
  count  = local.scheduled_discovery_count
  name   = "${local.aws_resources_name}_scheduled_discovery_policy"
  role   = aws_iam_role.scheduled_discovery[0].id
  policy = data.aws_iam_policy_document.scheduled_discovery[0].json
}

resource "aws_sfn_state_machine" "scheduled_discovery" {
  count = local.scheduled_discovery_count
  depends_on = [
    aws_iam_role_policy.scheduled_discovery
  ]

  name     = local.scheduled_discovery_name
  role_arn = aws_iam_role.scheduled_discovery[0].arn
  definition = templatefile("${path.module}/scheduled_discovery_definition.tpl", {
    DiscoverGranulesLambda = aws_lambda_function.discover_granules[0].arn,
    CommitCheckpointLambda = aws_lambda_function.commit_discovery_checkpoint[0].arn,
    BrowseImageWorkflowArn = var.scheduled_discovery_state_machine_arn,
    ManifestBucket         = var.bignbit_audit_bucket,
    ManifestPrefix         = local.scheduled_discovery_manifest_prefix
  })

  lifecycle {
    precondition {
      condition     = var.scheduled_discovery_state_machine_arn != ""
      error_message = "scheduled_discovery_state_machine_arn must be set to the browse image workflow's ARN when scheduled_discovery_enabled is true."
    }
  }
}


# One schedule per collection

resource "aws_scheduler_schedule_group" "scheduled_discovery" {
  count = local.scheduled_discovery_count
  name  = "${local.aws_resources_name}-discovery"
}

resource "aws_sqs_queue" "scheduled_discovery_dlq" {
  count                     = local.scheduled_discovery_count
  name                      = "${local.aws_resources_name}-scheduled-discovery-dlq"
  message_retention_seconds = 1209600
}

data "aws_iam_policy_document" "scheduled_discovery_scheduler_assume_role" {
  count = local.scheduled_discovery_count

  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
  }
}

resource "aws_iam_role" "scheduled_discovery_scheduler" {
  count                = local.scheduled_discovery_count
  name                 = "${local.aws_resources_name}-discovery-scheduler-role"
  assume_role_policy   = data.aws_iam_policy_document.scheduled_discovery_scheduler_assume_role[0].json
  permissions_boundary = var.permissions_boundary_arn
}

data "aws_iam_policy_document" "scheduled_discovery_scheduler" {
  count = local.scheduled_discovery_count

  statement {
    actions   = ["states:StartExecution"]
    resources = [aws_sfn_state_machine.scheduled_discovery[0].arn]
  }

  statement {
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.scheduled_discovery_dlq[0].arn]
  }
}

resource "aws_iam_role_policy" "scheduled_discovery_scheduler" {
  count  = local.scheduled_discovery_count
  name   = "${local.aws_resources_name}_scheduled_discovery_scheduler_policy"
  role   = aws_iam_role.scheduled_discovery_scheduler[0].id
  policy = data.aws_iam_policy_document.scheduled_discovery_scheduler[0].json
}

resource "aws_scheduler_schedule" "scheduled_discovery" {
  for_each = local.scheduled_discovery_collections

  name       = each.key
  group_name = aws_scheduler_schedule_group.scheduled_discovery[0].name
  state      = each.value.enabled ? "ENABLED" : "DISABLED"

  schedule_expression          = each.value.schedule_expression
  schedule_expression_timezone = each.value.schedule_timezone

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = aws_sfn_state_machine.scheduled_discovery[0].arn
    role_arn = aws_iam_role.scheduled_discovery_scheduler[0].arn

    # jsonencode escapes < and > as < and >, which EventBridge Scheduler would not recognise as its
    # scheduled-time context attribute, so that placeholder is restored after encoding
    input = replace(jsonencode({
      collection_id  = each.key
      collection     = { for name, value in each.value : name => value if !contains(local.scheduled_discovery_schedule_settings, name) }
      scheduled_time = "<aws.scheduler.scheduled-time>"
    }), "\\u003caws.scheduler.scheduled-time\\u003e", "<aws.scheduler.scheduled-time>")

    retry_policy {
      maximum_event_age_in_seconds = 3600
      maximum_retry_attempts       = 5
    }

    dead_letter_config {
      arn = aws_sqs_queue.scheduled_discovery_dlq[0].arn
    }
  }
}


# Alarms

resource "aws_cloudwatch_metric_alarm" "scheduled_discovery_failed" {
  count               = local.scheduled_discovery_count
  alarm_name          = "${local.aws_resources_name}-scheduled-discovery-failed"
  alarm_description   = "A scheduled discovery execution failed. Its lease was released and its checkpoint not moved."
  namespace           = "AWS/States"
  metric_name         = "ExecutionsFailed"
  dimensions          = { StateMachineArn = aws_sfn_state_machine.scheduled_discovery[0].arn }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = var.scheduled_discovery_alarm_actions
}

resource "aws_cloudwatch_metric_alarm" "scheduled_discovery_dlq" {
  count               = local.scheduled_discovery_count
  alarm_name          = "${local.aws_resources_name}-scheduled-discovery-dlq"
  alarm_description   = "EventBridge Scheduler could not start a scheduled discovery execution; see the dead letter queue."
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = aws_sqs_queue.scheduled_discovery_dlq[0].name }
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = var.scheduled_discovery_alarm_actions
}
