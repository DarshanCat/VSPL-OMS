# VSPL OMS -- SAFE production deploy: backup first, deploy only the new files, keep everything already in production.
#
# Usage (from OMS-port):
#   .\scripts\safe_deploy.ps1 -Files app/services/po_matching_service.py,app/schemas/master_data.py
#   .\scripts\safe_deploy.ps1 -Files ... -Yes          # skip the confirmation prompt
#
# What it does
#   1. Records the revision now serving traffic as the ROLLBACK target and tags it (rollback-<time>) so it is kept.
#   2. Takes a Cloud SQL on-demand backup.
#   3. Extracts the backend source running in production and compares it with your local files: shows exactly which
#      files change, and which local files differ from production but are NOT deployed.
#   4. Builds a new image FROM the current production image and copies ONLY the listed files on top of it, so
#      everything shipped before stays exactly as it is. Config, secrets and database settings are inherited.
#   5. Deploys it with no traffic, health-checks it on a private tag URL, and only then moves traffic.
#   6. Prints the one-line rollback command.
# Frontend changes are not supported by this script (the production image holds no frontend source to compare).

param(
    [string[]]$Files = @(),
    # Source tree that holds backend/ (and frontend/). It must be based on what production runs.
    [string]$SourceRoot = "",
    # Also rebuild the frontend from <SourceRoot>/frontend and put it on top of the production image
    # (the frontend source must be production's source plus the new changes).
    [switch]$Frontend,
    # Python packages to pip-install on top of the production image (e.g. one the image is missing).
    [string[]]$Pip = @(),
    [switch]$Yes
)
$ErrorActionPreference = "Stop"
$PROJECT = "vspl-oms-510015"; $REGION = "asia-south1"; $SERVICE = "vspl-oms"; $SQL = "vspl-oms-db"
$AR = "$REGION-docker.pkg.dev/$PROJECT/vspl-oms/vspl-oms"
$root = Split-Path -Parent $PSScriptRoot
$src = if ($SourceRoot) { $SourceRoot } else { $root }
if (-not $Files -and -not $Frontend -and $Pip.Count -eq 0) { Write-Host "Give -Files and/or -Frontend." -ForegroundColor Red; exit 1 }
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$work = Join-Path $env:TEMP "safe_deploy_$stamp"; New-Item -ItemType Directory -Force $work | Out-Null
$hist = Join-Path $root "deploy-history"; New-Item -ItemType Directory -Force $hist | Out-Null
$Files = $Files | ForEach-Object { $_ -split "," } | ForEach-Object { $_.Trim().Replace("\", "/") } | Where-Object { $_ }

function Fail($m) { Write-Host "ABORTED: $m" -ForegroundColor Red; exit 1 }

# 1. rollback target
# the revision that really serves traffic = the entry with the largest traffic percent (tag-only entries have none)
$svc0 = gcloud run services describe $SERVICE --region=$REGION --project=$PROJECT --format=json | ConvertFrom-Json
$serving = $svc0.status.traffic | Where-Object { $_.revisionName -and $_.percent -gt 0 } | Sort-Object percent -Descending | Select-Object -First 1
$rev = if ($serving) { $serving.revisionName } else { "" }
if (-not $rev) { Fail "could not find the revision that serves traffic." }
# Safety: a deploy must build on the NEWEST revision (every earlier deploy made it the serving one). If another revision
# is serving, someone rolled back or traffic is odd: stop instead of building on the wrong image.
$latestReady = $svc0.status.latestReadyRevisionName
Write-Host "      traffic: $(($svc0.status.traffic | ForEach-Object { "$($_.revisionName) $($_.percent)% [$($_.tag)]" }) -join ' | ') | latest ready: $latestReady"
if ($latestReady -and $rev -ne $latestReady) { Fail "the serving revision ($rev) is not the newest ready revision ($latestReady). Check the traffic split before deploying." }
$prodImage = (gcloud run revisions describe $rev --region=$REGION --project=$PROJECT --format="value(spec.containers[0].image)").Trim()
if (-not $rev -or -not $prodImage) { Fail "could not read the serving revision." }
Write-Host "[1/6] Production now serves $rev`n      image $prodImage" -ForegroundColor Yellow
$tag = "rollback-$stamp"
gcloud run services update-traffic $SERVICE --region=$REGION --project=$PROJECT --set-tags "$tag=$rev" | Out-Null
"revision=$rev`nimage=$prodImage`ntag=$tag`nsaved=$stamp`nfiles=$($Files -join ',')" | Set-Content (Join-Path $hist "rollback-$stamp.txt")
Write-Host "      kept as rollback target (tag $tag)" -ForegroundColor Green

# 2. database backup
Write-Host "[2/6] Cloud SQL backup..." -ForegroundColor Yellow
gcloud sql backups create --instance=$SQL --project=$PROJECT --description="before safe_deploy $stamp (rollback $rev)" | Out-Null
if ($LASTEXITCODE -ne 0) { Fail "Cloud SQL backup failed." }
Write-Host "      backup taken" -ForegroundColor Green

# 3. compare with production
Write-Host "[3/6] Comparing with what is in production..." -ForegroundColor Yellow
$ex = Join-Path $work "extract"; New-Item -ItemType Directory -Force $ex | Out-Null
@"
steps:
- name: '$prodImage'
  entrypoint: 'tar'
  args: ['czf', '/workspace/prod_backend.tgz', '-C', '/app', 'backend']
artifacts:
  objects:
    location: 'gs://${PROJECT}_cloudbuild/prod-extract/$stamp/'
    paths: ['prod_backend.tgz']
"@ | Set-Content (Join-Path $ex "cloudbuild.yaml")
gcloud builds submit --config (Join-Path $ex "cloudbuild.yaml") --project=$PROJECT --no-source | Out-Null
if ($LASTEXITCODE -ne 0) { Fail "could not read the production source." }
gcloud storage cp "gs://${PROJECT}_cloudbuild/prod-extract/$stamp/prod_backend.tgz" (Join-Path $ex "prod_backend.tgz") | Out-Null
tar xzf (Join-Path $ex "prod_backend.tgz") -C $ex
python (Join-Path $PSScriptRoot "deploy_compare.py") (Join-Path $ex "backend") (Join-Path $src "backend") @Files
if ($LASTEXITCODE -ne 0) { Fail "a listed file is missing locally." }
if ($Frontend) { Write-Host "`nFrontend: will be rebuilt from $src/frontend and replace the frontend in the production image." -ForegroundColor Yellow }
if (-not $Yes) {
    $a = Read-Host "`nDeploy ONLY the files marked NEW/CHANGED above? (yes/no)"
    if ($a -ne "yes") { Fail "cancelled. Nothing was deployed (the backup and rollback tag stay)." }
}

# 4. overlay image
Write-Host "[4/6] Building overlay image on top of production..." -ForegroundColor Yellow
$ctx = Join-Path $work "ctx"; New-Item -ItemType Directory -Force $ctx | Out-Null
New-Item -ItemType Directory -Force (Join-Path $ctx "overlay") | Out-Null
foreach ($f in $Files) {
    $dst = Join-Path $ctx "overlay/backend/$f"; New-Item -ItemType Directory -Force (Split-Path $dst) | Out-Null
    Copy-Item (Join-Path $src "backend/$f") $dst
}
if ($Frontend) {
    $fe = Join-Path $ctx "frontend"; New-Item -ItemType Directory -Force $fe | Out-Null
    robocopy (Join-Path $src "frontend") $fe /E /XD node_modules .next /NFL /NDL /NJH /NJS /NP | Out-Null
    $df = @"
FROM node:24-bookworm-slim AS frontend-builder
WORKDIR /app/frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
ENV NEXT_TELEMETRY_DISABLED=1
ENV NEXT_PUBLIC_API_URL=""
RUN npm run build

FROM $prodImage
COPY --from=frontend-builder /app/frontend/.next/standalone /app/frontend/
COPY --from=frontend-builder /app/frontend/.next/static /app/frontend/.next/static
COPY --from=frontend-builder /app/frontend/public /app/frontend/public
"@
    if ($Files.Count -eq 0) { New-Item -ItemType Directory -Force (Join-Path $ctx "overlay") | Out-Null }
    if ($Pip.Count -gt 0) { $df += "`nRUN pip install --no-cache-dir " + ($Pip -join " ") + "`n" }
    $df += "`nCOPY overlay/ /app/`n"
    [System.IO.File]::WriteAllText((Join-Path $ctx "Dockerfile"), $df.Replace("`r`n", "`n"))
} else {
    $pipLine = if ($Pip.Count -gt 0) { "`nRUN pip install --no-cache-dir " + ($Pip -join " ") } else { "" }
    "FROM $prodImage$pipLine`nCOPY overlay/ /app/" | Set-Content (Join-Path $ctx "Dockerfile")
}
$newImage = "${AR}:safe-$stamp"
gcloud builds submit $ctx --tag $newImage --project=$PROJECT | Out-Null
if ($LASTEXITCODE -ne 0) { Fail "image build failed. Production untouched." }

# 5. deploy with no traffic, test, then shift
Write-Host "[5/6] Deploying new revision with NO traffic and testing it..." -ForegroundColor Yellow
gcloud run deploy $SERVICE --image $newImage --region=$REGION --project=$PROJECT --no-traffic --tag candidate | Out-Null
if ($LASTEXITCODE -ne 0) { Fail "deploy failed. Production untouched." }
$svc = gcloud run services describe $SERVICE --region=$REGION --project=$PROJECT --format=json | ConvertFrom-Json
$cand = $svc.status.traffic | Where-Object { $_.tag -eq "candidate" }
if (-not $cand) { Fail "candidate revision not found. Production untouched." }
# the new revision must carry exactly the same environment variables and secrets as the one serving traffic
function Get-RevEnv($r) {
    $j = gcloud run revisions describe $r --region=$REGION --project=$PROJECT --format=json | ConvertFrom-Json
    $o = @{}; foreach ($e in $j.spec.containers[0].env) { $o[$e.name] = if ($e.value) { $e.value } else { ($e.valueFrom | ConvertTo-Json -Compress) } }
    return $o
}
$a = Get-RevEnv $rev; $b = Get-RevEnv $cand.revisionName
$diff = @(); foreach ($k in (@($a.Keys) + @($b.Keys) | Select-Object -Unique)) { if ($a[$k] -ne $b[$k]) { $diff += $k } }
if ($diff.Count -gt 0) { Fail "environment differs from the serving revision ($($diff -join ', ')). Production untouched; fix the service settings first." }
try { $h = Invoke-RestMethod -Uri "$($cand.url)/health" -TimeoutSec 30 } catch { Fail "new revision failed its health check ($_). Production untouched." }
if ($h.status -ne "online") { Fail "new revision health is '$($h.status)'. Production untouched." }
gcloud run services update-traffic $SERVICE --region=$REGION --project=$PROJECT --to-revisions "$($cand.revisionName)=100" | Out-Null
Write-Host "      traffic now on $($cand.revisionName)" -ForegroundColor Green

# 6. done
$live = Invoke-RestMethod -Uri "https://oms.vijayspheroidals.in/health" -TimeoutSec 30
Write-Host "[6/6] Live health: $($live.status)" -ForegroundColor Green
Write-Host "`nROLLBACK (one line):" -ForegroundColor Cyan
Write-Host "  gcloud run services update-traffic $SERVICE --region=$REGION --project=$PROJECT --to-revisions=$rev=100" -ForegroundColor Cyan
