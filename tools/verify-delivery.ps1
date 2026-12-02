$ErrorActionPreference='Stop'
$gpuRoot=Split-Path $PSScriptRoot -Parent
$gpuFailures=0
function Get-DeliveryFileHash {
    param([string]$LiteralPath,[string]$Algorithm='SHA256')
    if($Algorithm -ne 'SHA256') {throw 'Only SHA256 is supported.'}
    $gpuStream=[System.IO.File]::OpenRead($LiteralPath)
    $gpuHasher=[System.Security.Cryptography.SHA256]::Create()
    try {
        $gpuBytes=$gpuHasher.ComputeHash($gpuStream)
        [PSCustomObject]@{Hash=([System.BitConverter]::ToString($gpuBytes)).Replace('-','')}
    } finally {$gpuStream.Dispose();$gpuHasher.Dispose()}
}
function Check-Artifact([string]$Name,[bool]$Pass) {
    if($Pass) {Write-Host ('PASS  '+$Name) -ForegroundColor Green}
    else {$script:gpuFailures++;Write-Host ('FAIL  '+$Name) -ForegroundColor Red}
}
$gpuRequired=@('frontend/src/App.vue','frontend/src/ReservationSchedule.vue','frontend/src/ModuleFinder.vue','frontend/public/fonts/NotoSansSC-Variable.ttf','frontend/src/ManagementTable.vue','frontend/package-lock.json','backend/manage.py','database/schema.sql','database/gpu_reservation_demo.sql','README.md','01-test.cmd','02-start-demo.cmd','03-export-database.cmd','04-full-test.cmd','sprint-status.yaml','iteration-plan.md','decision-log.md','retrospective.md','00-要求逐项验收.md','demo/10分钟系统演示.mp4','demo/video-verification.json','docs/v23-validation.json','readMe.docx')
# Offline course archives also ship the built frontend and a restorable Git bundle.
if ((Test-Path -LiteralPath (Join-Path $gpuRoot 'MANIFEST.json')) -or (Test-Path -LiteralPath (Join-Path $gpuRoot 'process/gpu-system-v2.bundle'))) {
    $gpuRequired += @('MANIFEST.json','frontend/dist/index.html','process/gpu-system-v2.bundle')
}
foreach($gpuName in $gpuRequired) {Check-Artifact $gpuName (Test-Path -LiteralPath (Join-Path $gpuRoot $gpuName) -PathType Leaf)}
if($gpuFailures -eq 0) {
    $gpuValidation=Get-Content -LiteralPath (Join-Path $gpuRoot 'docs/v23-validation.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    Check-Artifact 'V2.3 actual validation report' ($gpuValidation.status -eq 'PASS' -and $gpuValidation.version -eq '2.3.0')
    $gpuVideo=Get-Content -LiteralPath (Join-Path $gpuRoot 'demo/video-verification.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    Check-Artifact '600-second normal-speed video; zero audio/subtitle tracks' ($gpuVideo.status -eq 'PASS' -and $gpuVideo.duration_seconds -eq 600 -and $gpuVideo.audio_tracks -eq 0 -and $gpuVideo.subtitle_tracks -eq 0 -and $gpuVideo.speed_multiplier -eq 1)
    $gpuActualVideo=(Get-DeliveryFileHash -LiteralPath (Join-Path $gpuRoot $gpuVideo.file) -Algorithm SHA256).Hash.ToLowerInvariant()
    Check-Artifact 'Video SHA256 matches inspected artifact' ($gpuActualVideo -eq $gpuVideo.sha256)
    $gpuSql=Get-Content -LiteralPath (Join-Path $gpuRoot 'database/export-verification.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    Check-Artifact 'Database SQL SHA256 matches restored snapshot' ((Get-DeliveryFileHash -LiteralPath (Join-Path $gpuRoot 'database/gpu_reservation_demo.sql') -Algorithm SHA256).Hash.ToLowerInvariant() -eq $gpuSql.snapshot_sha256)
    Check-Artifact 'Database schema SHA256 matches restored schema' ((Get-DeliveryFileHash -LiteralPath (Join-Path $gpuRoot 'database/schema.sql') -Algorithm SHA256).Hash.ToLowerInvariant() -eq $gpuSql.schema_sha256)
    $gpuExpectedSources = @{}
    foreach ($gpuFile in $gpuValidation.source_sha256.PSObject.Properties) {
        $gpuExpectedSources[$gpuFile.Name] = $gpuFile.Value
    }
    foreach ($gpuFile in $gpuValidation.course_delivery.source_sha256.PSObject.Properties) {
        $gpuExpectedSources[$gpuFile.Name] = $gpuFile.Value
    }
    foreach ($gpuName in ($gpuExpectedSources.Keys | Sort-Object)) {
        $gpuActualHash = (Get-DeliveryFileHash -LiteralPath (Join-Path $gpuRoot $gpuName)).Hash.ToLowerInvariant()
        Check-Artifact ('Source hash ' + $gpuName) ($gpuActualHash -eq $gpuExpectedSources[$gpuName])
    }
    $gpuRootStatus=Get-DeliveryFileHash -LiteralPath (Join-Path $gpuRoot 'sprint-status.yaml') -Algorithm SHA256
    $gpuOriginalStatus=Get-DeliveryFileHash -LiteralPath (Join-Path $gpuRoot '_bmad-output/implementation-artifacts/sprint-status.yaml') -Algorithm SHA256
    Check-Artifact 'Sprint status copies agree' ($gpuRootStatus.Hash -eq $gpuOriginalStatus.Hash)
}
Write-Host ''
Write-Host 'This checks files and hashes. Run 01-test.cmd for actual API/browser tests.'
Write-Host 'See readMe.docx for the roster and retrospective.md for the recorded experiment conditions.'
if($gpuFailures -gt 0) {Write-Host ('DELIVERY AUDIT FAILED: '+$gpuFailures);exit 1}
Write-Host 'DELIVERY ARTIFACT AUDIT PASS' -ForegroundColor Green
exit 0
