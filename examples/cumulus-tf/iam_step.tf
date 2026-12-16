data "aws_iam_policy_document" "states_assume_role_policy" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["states.${data.aws_region.current.name}.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "step" {
  name                 = "${local.ec2_resources_name}-sfn-steprole"
  assume_role_policy   = data.aws_iam_policy_document.states_assume_role_policy.json
  permissions_boundary = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:policy/NGAPShRoleBoundary"
}

data "aws_iam_policy_document" "step_policy" {
  statement {
    actions = [
      "lambda:InvokeFunction",
      "ecr:*",
      "cloudtrail:LookupEvents",
      "ecs:RunTask",
      "ecs:StopTask",
      "ecs:DescribeTasks",
      "autoscaling:Describe*",
      "cloudwatch:*",
      "logs:*",
      "sns:*",
      "iam:GetPolicy",
      "iam:GetPolicyVersion",
      "iam:GetRole",
    ]
    resources = ["*"]
  }

  statement {
    actions = [
      "states:StartExecution",
    ]
    resources = [
      "arn:aws:states:${data.aws_region.current.name}:${local.account_id}:stateMachine:${local.browse_image_workflow_name}",
    ]
  }

  statement {
    actions = [
      "states:DescribeExecution",
    ]
    resources = [
      "arn:aws:states:${data.aws_region.current.name}:${local.account_id}:execution:${local.browse_image_workflow_name}:*",
      "arn:aws:states:${data.aws_region.current.name}:${local.account_id}:execution:${local.browse_image_workflow_name}/*",
    ]
  }

  statement {
    actions = [
      "s3:GetObject",
    ]
    resources = [
      "arn:aws:s3:::${module.bignbit_module[0].bignbit_staging_bucket}/${module.bignbit_module[0].pobit_cnm_urls_path}/*",
    ]
  }

  statement {
    actions = [
      "s3:PutObject",
      "s3:GetObject",
      "s3:ListMultipartUploadParts",
      "s3:AbortMultipartUpload",
    ]
    resources = [
      "arn:aws:s3:::${module.bignbit_module[0].bignbit_audit_bucket}/${module.bignbit_module[0].transfer_image_sets_results_path}/*",
    ]
  }
}

resource "aws_iam_role_policy" "step" {
  name   = "${var.prefix}_step_policy"
  role   = aws_iam_role.step.id
  policy = data.aws_iam_policy_document.step_policy.json
}
