[CmdletBinding()]
param(
    [switch]$Run,
    [switch]$Autonomous,
    [string]$GrantExpiresAt,
    [switch]$AcceptTestDrafts,
    [Parameter(Mandatory = $true)][ValidateCount(1, 3)][Guid[]]$AttemptId,
    [ValidateSet('Compact', 'Normal', 'Verbose')][string]$ConsoleVerbosity = 'Normal'
)

$ErrorActionPreference = 'Stop'
$repository = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repository '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    throw "Python virtual environment missing at $python"
}
# One fresh, distinct single-use UUID per authorized iteration (maximum three).
if (@($AttemptId | Select-Object -Unique).Count -ne $AttemptId.Count) {
    throw 'Each SMS iteration requires a distinct fresh attempt UUID.'
}
$arguments = @('-u', '-m', 'app.cli', 'sms-preflight', '--through-preview', '--iterations', [string]$AttemptId.Count,
    '--payload', (Join-Path $repository 'modules\sms\payload.json'),
    '--approve-payload-sha256', '2d7e720e9c458edaf12307e7edbce6c2583037b89cc1acee03c00bc68e2c0c7c',
    '--console-verbosity', $ConsoleVerbosity.ToLowerInvariant())
foreach ($id in $AttemptId) {
    $arguments += @('--independent-attempt-id', [string]$id)
}
if ($Autonomous) {
    if (-not $GrantExpiresAt) {
        # One explicit batch ceiling: 15 minutes per supplied iteration, never renewed.
        $GrantExpiresAt = [DateTimeOffset]::UtcNow.AddMinutes(15 * $AttemptId.Count).ToString('o')
    }
    Write-Host "[GRANT] Autonomous batch expiry ceiling $GrantExpiresAt for $($AttemptId.Count) iteration(s)"
    $arguments += @('--autonomous-campaign', '--launch-tenant', 'bajajfinservmarket', '--launch-expires-at', $GrantExpiresAt)
}
if ($Run) {
    if (-not $AcceptTestDrafts) {
        throw 'Live SMS requires explicit acceptance of a possible additional same-name test draft.'
    }
    $arguments += @('--authorized-live', '--authorized-inference', '--authorized-teacher-screenshots')
} else {
    $arguments += '--check-only'
}
if ($AcceptTestDrafts) {
    $arguments += '--accept-test-drafts'
}

Push-Location -LiteralPath $repository
try {
    & $python @arguments
    $exitCode = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $exitCode
