output "config_bucket_name"{
  value = var.config_bucket
}

output "config_path"{
  value = var.config_dir
}

output "pobit_handle_gitc_response_arn" {
  value = aws_lambda_function.handle_gitc_response.arn
}

output "pobit_gibs_topic" {
  value = aws_sns_topic.gibs_response_topic.arn
}

output "pobit_gibs_queue" {
  value = aws_sqs_queue.gibs_response_queue.arn
}

output "bignbit_audit_bucket"{
  value = var.bignbit_audit_bucket
}

output "bignbit_audit_path"{
  value = var.bignbit_audit_path
}

output "get_dataset_configuration_arn" {
  value = aws_lambda_function.get_dataset_configuration.arn
}

output "get_granule_umm_json_arn" {
  value = aws_lambda_function.get_granule_umm_json.arn
}

output "get_collection_concept_id_arn" {
  value = aws_lambda_function.get_collection_concept_id.arn
}

output "identify_image_file_arn" {
  value = aws_lambda_function.identify_image_file.arn
}

output "handle_big_result_arn" {
  value = aws_lambda_function.handle_big_result.arn
}

output "submit_harmony_job_arn" {
  value = aws_lambda_function.submit_harmony_job.arn
}

output "submit_harmony_job_function_name" {
  value = aws_lambda_function.submit_harmony_job.function_name
}

output "get_harmony_job_status_arn" {
  value = aws_lambda_function.get_harmony_job_status.arn
}

output "apply_opera_hls_treatment_arn"{
  value = aws_lambda_function.apply_opera_hls_treatment.arn
}

output "pobit_send_to_gitc_arn" {
  value = aws_lambda_function.send_to_gitc.arn
}

output "workflow_definition" {
  value = templatefile("${path.module}/state_machine_definition.tpl", {
    GetDatasetConfigurationLambda   = aws_lambda_function.get_dataset_configuration.arn,
    ConfigBucket                    = var.config_bucket,
    ConfigDir                       = var.config_dir,
    GetGranuleUmmJsonLambda         = aws_lambda_function.get_granule_umm_json.arn,
    IdentifyImageFileLambda         = aws_lambda_function.identify_image_file.arn,
    ApplyOperaHLSTreatmentLambda    = aws_lambda_function.apply_opera_hls_treatment.arn,
    GetCollectionConceptIdLambda    = aws_lambda_function.get_collection_concept_id.arn,
    SubmitHarmonyJobLambda          = aws_lambda_function.submit_harmony_job.arn,
    GetHarmonyJobStatusLambda       = aws_lambda_function.get_harmony_job_status.arn,
    HandleBigResultLambda           = aws_lambda_function.handle_big_result.arn,
    SendToGITCLambda                = aws_lambda_function.send_to_gitc.arn,
    BignbitAuditBucket              = var.bignbit_audit_bucket,
    BignbitAuditPath                = var.bignbit_audit_path,
    StagingBucket                   = local.staging_bucket_name,
    HarmonyStagingPath              = var.harmony_staging_path,
    PobitCnmUrlsPath                = var.pobit_cnm_urls_path,
    TransferImageSetsResultsPath    = var.transfer_image_sets_results_path,
    HarmonyJobStatusIntervalSeconds = var.harmony_job_status_interval_seconds,
    HarmonyJobStatusMaxAttempts     = var.harmony_job_status_max_attempts,
    HarmonyJobStatusBackoffRate     = var.harmony_job_status_backoff_rate,
    HarmonyJobStatusMaxDelaySeconds = var.harmony_job_status_max_delay_seconds
  })
}

output "bignbit_staging_bucket" {
  value = local.staging_bucket_name
}

output "harmony_staging_path" {
  value = var.harmony_staging_path
}

output "pobit_cnm_urls_path" {
  value = var.pobit_cnm_urls_path
}

output "transfer_image_sets_results_path" {
  value = var.transfer_image_sets_results_path
}

output "bignbit_lambda_role" {
  value = aws_iam_role.bignbit_lambda_role
}