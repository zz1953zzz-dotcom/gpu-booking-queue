[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false)
$gpuRoot=Resolve-Path (Join-Path $PSScriptRoot '../..')
$gpuResults=@()
foreach($gpuRelative in @('tools/verify-delivery.ps1','tools/handoff.ps1','ops/config.example.ps1')) {
    $gpuPath=Join-Path $gpuRoot $gpuRelative
    $gpuTokens=$null; $gpuErrors=$null
    $gpuActual=[System.Management.Automation.Language.Parser]::ParseFile($gpuPath,[ref]$gpuTokens,[ref]$gpuErrors)
    $gpuExpectedTokens=$null; $gpuExpectedErrors=$null
    $gpuUtf8=[System.IO.File]::ReadAllText($gpuPath,[System.Text.Encoding]::UTF8)
    $gpuExpected=[System.Management.Automation.Language.Parser]::ParseInput($gpuUtf8,[ref]$gpuExpectedTokens,[ref]$gpuExpectedErrors)
    $gpuFilter={param($node) $node -is [System.Management.Automation.Language.StringConstantExpressionAst]}
    $gpuActualValues=@($gpuActual.FindAll($gpuFilter,$true) | ForEach-Object {$_.Value})
    $gpuExpectedValues=@($gpuExpected.FindAll($gpuFilter,$true) | ForEach-Object {$_.Value})
    $gpuChinese=@($gpuExpectedValues | Where-Object {$_ -match '[\u4e00-\u9fff]'}).Count
    $gpuSame=($gpuActualValues.Count -eq $gpuExpectedValues.Count)
    for($gpuIndex=0; $gpuIndex -lt $gpuActualValues.Count -and $gpuSame; $gpuIndex++) {
        $gpuSame=[String]::Equals($gpuActualValues[$gpuIndex],$gpuExpectedValues[$gpuIndex],[StringComparison]::Ordinal)
    }
    $gpuResults+=@{file=$gpuRelative;parse_errors=@($gpuErrors).Count;expected_parse_errors=@($gpuExpectedErrors).Count;chinese_literals_checked=$gpuChinese;all_string_values_equal_utf8=$gpuSame}
}
@{powershell_version=$PSVersionTable.PSVersion.ToString();results=$gpuResults} | ConvertTo-Json -Depth 5
if(@($gpuResults | Where-Object {$_.parse_errors -ne 0 -or $_.expected_parse_errors -ne 0 -or $_.chinese_literals_checked -lt 1 -or -not $_.all_string_values_equal_utf8}).Count -gt 0){exit 1}
