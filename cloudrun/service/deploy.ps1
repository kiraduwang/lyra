# Lyra Cloud Run L4 Service Deployment Template
# Enforces: --min-instances=0, --max-instances=1, --no-gpu-zonal-redundancy,
# --no-allow-unauthenticated, HTTP/2 streaming, and read-only GCS FUSE model weights.

param(
    [Parameter(Mandatory = $true)][string]$ProjectId,
    [string]$Region = 'us-central1',
    [string]$ServiceName = 'lyra-l4-service',
    [string]$BucketName = 'lyra-models-private',
    [Parameter(Mandatory = $true)][string]$ImageUri
)

$ErrorActionPreference = 'Stop'

gcloud run deploy $ServiceName `
    --project=$ProjectId `
    --region=$Region `
    --image=$ImageUri `
    --cpu=4 `
    --memory=16Gi `
    --gpu=1 `
    --gpu-type=nvidia-l4 `
    --no-gpu-zonal-redundancy `
    --no-cpu-throttling `
    --min-instances=0 `
    --max-instances=1 `
    --concurrency=1 `
    --timeout=900 `
    --use-http2 `
    --no-allow-unauthenticated `
    --add-volume="name=models,type=cloud-storage,bucket=$BucketName,readonly=true" `
    --add-volume-mount="volume=models,mount-path=/mnt/models"
