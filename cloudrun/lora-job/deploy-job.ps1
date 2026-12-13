# Lyra Cloud Run L4 Async LoRA Training Job Template (Rights-Cleared Folders Only)
# Uses Cloud Run Jobs (natively non-zonal) with --max-retries=0 and hard task timeout.

param(
    [Parameter(Mandatory = $true)][string]$ProjectId,
    [string]$Region = 'us-central1',
    [string]$JobName = 'lyra-l4-lora-job',
    [string]$BucketName = 'lyra-models-private',
    [Parameter(Mandatory = $true)][string]$ImageUri
)

$ErrorActionPreference = 'Stop'

gcloud run jobs deploy $JobName `
    --project=$ProjectId `
    --region=$Region `
    --image=$ImageUri `
    --cpu=4 `
    --memory=16Gi `
    --gpu=1 `
    --gpu-type=nvidia-l4 `
    --max-retries=0 `
    --task-timeout=3600s `
    --add-volume="name=models,type=cloud-storage,bucket=$BucketName,readonly=false" `
    --add-volume-mount="volume=models,mount-path=/mnt/models"
