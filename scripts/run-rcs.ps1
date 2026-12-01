[CmdletBinding()]
param(
    [switch]$Run,
    [switch]$Autonomous,
    [string]$GrantExpiresAt,
    [switch]$AcceptTestDrafts,
    [switch]$IndependentAttempts,
    [ValidateSet('Compact', 'Normal', 'Verbose')][string]$ConsoleVerbosity = 'Normal',
    [ValidateRange(1, 3)][int]$FirstIteration = 1,
    [Guid[]]$AttemptId = @('0c197905-ea25-44f4-9785-715074ff7db7')
)

$ErrorActionPreference = 'Stop'
$repository = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repository '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    throw "Python virtual environment missing at $python"
}
$arguments = @('-m', 'app.cli', 'rcs',
    '--payload', (Join-Path $repository 'modules\rcs\payload.json'),
    '--approve-payload-sha256', 'd1d6290894497a74f7e370d327a5a2a9146344f056e1583c133362e7f49cc72d',
    '--first-iteration', [string]$FirstIteration,
    '--console-verbosity', $ConsoleVerbosity.ToLowerInvariant())
foreach ($id in $AttemptId) {
    $arguments += @('--attempt-id', [string]$id)
}
if ($IndependentAttempts) {
    $arguments += '--independent-attempts'
}
if ($Autonomous) {
    if (-not $GrantExpiresAt) {
        $GrantExpiresAt = [DateTimeOffset]::UtcNow.AddMinutes(15).ToString('o')
    }
    $arguments += @('--autonomous-campaign', '--launch-tenant', 'bajajfinservmarket', '--launch-expires-at', $GrantExpiresAt)
}
if ($Run) {
    if (-not $AcceptTestDrafts) {
        throw 'Live RCS requires explicit acceptance of the test draft for every supplied UUID.'
    }
    $arguments += @('--authorized-live', '--authorized-inference', '--accept-test-drafts')
} else {
    $arguments += '--check-only'
}

Push-Location -LiteralPath $repository
try {
    & $python @arguments
    $exitCode = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $exitCode
