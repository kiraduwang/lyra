# Lyra Cloud Run L4 Emergency Kill Switch (Layer 1 — Immediate Billing Stop)
# Deletes the Cloud Run service right away so idle-tail GPU billing stops immediately.

param(
    [Parameter(Mandatory = $true)][string]$ProjectId,
    [string]$Region = 'us-central1',
    [string]$ServiceName = 'lyra-l4-service'
)

$ErrorActionPreference = 'Stop'
gcloud run services delete $ServiceName --project=$ProjectId --region=$Region --quiet
Write-Output "Deleted $ServiceName in $Region — GPU billing stopped."
