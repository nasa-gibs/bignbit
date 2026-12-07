{
  "Comment": "Discover new or revised granules of a collection in CMR and run the browse image workflow for each",
  "StartAt": "Discover Granules",
  "States": {
    "Discover Granules": {
      "Type": "Task",
      "Resource": "arn:aws:states:::lambda:invoke",
      "Parameters": {
        "FunctionName": "${DiscoverGranulesLambda}",
        "Payload": {
          "execution_arn.$": "$$.Execution.Id",
          "request.$": "$"
        }
      },
      "ResultSelector": {
        "skipped.$": "$.Payload.skipped",
        "count.$": "$.Payload.count",
        "window.$": "$.Payload.window",
        "manifest.$": "$.Payload.manifest",
        "max_concurrency.$": "$.Payload.max_concurrency",
        "commit_checkpoint.$": "$.Payload.commit_checkpoint"
      },
      "ResultPath": "$.discovery",
      "Retry": [
        {
          "ErrorEquals": [
            "Lambda.ServiceException",
            "Lambda.AWSLambdaException",
            "Lambda.SdkClientException",
            "Lambda.TooManyRequestsException",
            "ReadTimeout",
            "HTTPError",
            "ConnectionError"
          ],
          "IntervalSeconds": 30,
          "MaxAttempts": 3,
          "BackoffRate": 2
        }
      ],
      "Catch": [
        {
          "ErrorEquals": [
            "States.ALL"
          ],
          "ResultPath": "$.error",
          "Next": "Release Lease"
        }
      ],
      "Next": "Granules Discovered?"
    },
    "Granules Discovered?": {
      "Type": "Choice",
      "Choices": [
        {
          "Variable": "$.discovery.skipped",
          "BooleanEquals": true,
          "Next": "Previous Run Still Active"
        },
        {
          "Variable": "$.discovery.count",
          "NumericEquals": 0,
          "Next": "Commit Checkpoint"
        }
      ],
      "Default": "Run Browse Image Workflows"
    },
    "Previous Run Still Active": {
      "Type": "Succeed"
    },
    "Run Browse Image Workflows": {
      "Type": "Map",
      "ItemReader": {
        "Resource": "arn:aws:states:::s3:getObject",
        "ReaderConfig": {
          "InputType": "JSON"
        },
        "Parameters": {
          "Bucket.$": "$.discovery.manifest.bucket",
          "Key.$": "$.discovery.manifest.key"
        }
      },
      "MaxConcurrencyPath": "$.discovery.max_concurrency",
      "ToleratedFailurePercentage": 100,
      "ItemProcessor": {
        "ProcessorConfig": {
          "Mode": "DISTRIBUTED",
          "ExecutionType": "STANDARD"
        },
        "StartAt": "Run Browse Image Workflow",
        "States": {
          "Run Browse Image Workflow": {
            "Type": "Task",
            "Resource": "arn:aws:states:::states:startExecution.sync:2",
            "Parameters": {
              "StateMachineArn": "${BrowseImageWorkflowArn}",
              "Name.$": "$.name",
              "Input.$": "$.input"
            },
            "Retry": [
              {
                "ErrorEquals": [
                  "StepFunctions.ExecutionLimitExceededException",
                  "StepFunctions.ThrottlingException",
                  "StepFunctions.SdkClientException"
                ],
                "IntervalSeconds": 5,
                "MaxAttempts": 8,
                "BackoffRate": 2,
                "MaxDelaySeconds": 300,
                "JitterStrategy": "FULL"
              }
            ],
            "Catch": [
              {
                "ErrorEquals": [
                  "StepFunctions.ExecutionAlreadyExistsException"
                ],
                "ResultPath": "$.error",
                "Next": "Already Started"
              }
            ],
            "End": true
          },
          "Already Started": {
            "Type": "Pass",
            "End": true
          }
        }
      },
      "ResultWriter": {
        "Resource": "arn:aws:states:::s3:putObject",
        "Parameters": {
          "Bucket": "${ManifestBucket}",
          "Prefix": "${ManifestPrefix}/map-results"
        }
      },
      "ResultPath": "$.map_run",
      "Catch": [
        {
          "ErrorEquals": [
            "States.ALL"
          ],
          "ResultPath": "$.error",
          "Next": "Release Lease"
        }
      ],
      "Next": "Commit Checkpoint"
    },
    "Commit Checkpoint": {
      "Type": "Task",
      "Resource": "arn:aws:states:::lambda:invoke",
      "Parameters": {
        "FunctionName": "${CommitCheckpointLambda}",
        "Payload": {
          "collection_id.$": "$$.Execution.Input.collection_id",
          "execution_arn.$": "$$.Execution.Id",
          "window_end.$": "$.discovery.window.end",
          "count.$": "$.discovery.count",
          "commit_checkpoint.$": "$.discovery.commit_checkpoint"
        }
      },
      "ResultSelector": {
        "checkpoint_moved.$": "$.Payload.checkpoint_moved"
      },
      "ResultPath": "$.commit",
      "Retry": [
        {
          "ErrorEquals": [
            "States.ALL"
          ],
          "IntervalSeconds": 5,
          "MaxAttempts": 5,
          "BackoffRate": 2
        }
      ],
      "End": true
    },
    "Release Lease": {
      "Type": "Task",
      "Resource": "arn:aws:states:::lambda:invoke",
      "Parameters": {
        "FunctionName": "${CommitCheckpointLambda}",
        "Payload": {
          "collection_id.$": "$$.Execution.Input.collection_id",
          "execution_arn.$": "$$.Execution.Id",
          "window_end": null,
          "count": 0,
          "commit_checkpoint": false
        }
      },
      "ResultPath": null,
      "Retry": [
        {
          "ErrorEquals": [
            "States.ALL"
          ],
          "IntervalSeconds": 5,
          "MaxAttempts": 5,
          "BackoffRate": 2
        }
      ],
      "Next": "Scheduled Discovery Failed"
    },
    "Scheduled Discovery Failed": {
      "Type": "Fail",
      "Error": "ScheduledDiscoveryFailed",
      "Cause": "Scheduled discovery failed. The lease was released and the checkpoint not moved; see the error caught before Release Lease."
    }
  }
}
