[CmdletBinding()]
param(
    [switch]$Run,
    [switch]$Autonomous,
    [string]$GrantExpiresAt,
    [switch]$AcceptTestDrafts,
    [switch]$IndependentAttempts,
    [ValidateSet('Compact', 'Normal', 'Verbose')][string]$ConsoleVerbosity = 'Normal',
    [ValidateRange(1, 3)][int]$FirstIteration = 1,
    [ValidateCount(1, 3)][Guid[]]$AttemptId
)
# Migrated WhatsApp campaign on the shared continuous runtime (Setup -> Preview; never Save & Publish).
# Without -Run this is a read-only check: payload grant, schedule, eligibility and the strategy the Doer loads.

$ErrorActionPreference = 'Stop'
$repository = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repository '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    throw "Python virtual environment missing at $python"
}
if (-not $AttemptId) {
    throw 'Supply one to three fresh WhatsApp attempt UUIDs with -AttemptId.'
}
if (@($AttemptId | Select-Object -Unique).Count -ne $AttemptId.Count) {
    throw 'Each WhatsApp iteration requires a distinct fresh attempt UUID.'
}
$arguments = @('-m', 'app.cli', 'whatsapp-campaign',
    '--payload', (Join-Path $repository 'credentials\whatsapp-campaign-payload.json'),
    '--approve-payload-sha256', 'c8980aaadc38eef6e634f166579c029f705c0118da5b2b31c4076abc7e455481',
    '--console-verbosity', $ConsoleVerbosity.ToLowerInvariant(),
    '--first-iteration', [string]$FirstIteration)
foreach ($id in $AttemptId) {
    $arguments += @('--attempt-id', [string]$id)
}
if ($IndependentAttempts) {
    $arguments += '--independent-attempts'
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
        throw 'Live WhatsApp requires explicit acceptance of the test draft for every supplied UUID.'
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
