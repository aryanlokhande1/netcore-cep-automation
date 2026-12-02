[CmdletBinding()]
param(
    [switch]$Run,
    [switch]$Autonomous,
    [string]$GrantExpiresAt,
    [switch]$AcceptTestDrafts,
    [switch]$IndependentAttempts,
    [switch]$LoginOnly,
    [ValidateSet('Compact', 'Normal', 'Verbose')][string]$ConsoleVerbosity = 'Normal',
    [ValidateRange(1, 3)][int]$FirstIteration = 1,
    [ValidateCount(1, 3)][Guid[]]$AttemptId
)

$ErrorActionPreference = 'Stop'
$repository = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repository '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    throw "Python virtual environment missing at $python"
}
$arguments = @('-m', 'app.cli', 'rcs',
    '--payload', (Join-Path $repository 'modules\rcs\payload.json'),
    '--approve-payload-sha256', 'a63d849b70e80213a657686cf2e3b7652891a66ec99ad9edca755b2f2d7dbf3f',
    '--console-verbosity', $ConsoleVerbosity.ToLowerInvariant())
if ($LoginOnly) {
    # Autonomous Login diagnostic: authenticated dashboard only, no campaign entry or attempt UUID.
    if (-not $Autonomous -or $AttemptId -or $IndependentAttempts -or $AcceptTestDrafts) {
        throw 'Login-only requires -Autonomous and takes no attempt UUID, independent attempts or test-draft acceptance.'
    }
    if (-not $GrantExpiresAt) {
        $GrantExpiresAt = [DateTimeOffset]::UtcNow.AddMinutes(15).ToString('o')
    }
    Write-Host "[GRANT] Login-only expiry ceiling $GrantExpiresAt"
    $arguments += @('--autonomous-login-only', '--autonomous-campaign', '--launch-tenant', 'bajajfinservmarket',
        '--launch-expires-at', $GrantExpiresAt)
    $arguments += $(if ($Run) { @('--authorized-live', '--authorized-inference') } else { '--check-only' })
} else {
    # Every campaign attempt requires an explicit, distinct, fresh single-use UUID.
    if (-not $AttemptId) {
        throw 'Supply one to three fresh RCS attempt UUIDs with -AttemptId.'
    }
    if (@($AttemptId | Select-Object -Unique).Count -ne $AttemptId.Count) {
        throw 'Each RCS iteration requires a distinct fresh attempt UUID.'
    }
    $arguments += @('--first-iteration', [string]$FirstIteration)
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
            throw 'Live RCS requires explicit acceptance of the test draft for every supplied UUID.'
        }
        $arguments += @('--authorized-live', '--authorized-inference', '--accept-test-drafts')
    } else {
        $arguments += '--check-only'
    }
}

Push-Location -LiteralPath $repository
try {
    & $python @arguments
    $exitCode = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $exitCode
