# Lyra Local Loopback Proxy to Private Cloud Run L4 Service
# Binds strictly to 127.0.0.1 using your local gcloud OAuth identity (zero static keys).

param(
    [Parameter(Mandatory = $true)][string]$ProjectId,
    [string]$Region = 'us-central1',
    [string]$ServiceName = 'lyra-l4-service',
    [int]$Port = 8790
)

$ErrorActionPreference = 'Stop'
gcloud run services proxy $ServiceName `
    --project=$ProjectId `
    --region=$Region `
    --port=$Port
