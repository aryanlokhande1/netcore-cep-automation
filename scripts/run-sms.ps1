[CmdletBinding()]
param(
    [switch]$Run,
    [switch]$Autonomous,
    [string]$GrantExpiresAt,
    [switch]$AcceptTestDrafts,
    [Parameter(Mandatory = $true)][Guid]$AttemptId,
    [ValidateSet('Compact', 'Normal', 'Verbose')][string]$ConsoleVerbosity = 'Normal'
)

$ErrorActionPreference = 'Stop'
$repository = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repository '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    throw "Python virtual environment missing at $python"
}
$arguments = @('-u', '-m', 'app.cli', 'sms-preflight', '--through-preview', '--iterations', '1',
    '--payload', (Join-Path $repository 'modules\sms\payload.json'),
    '--approve-payload-sha256', 'aeebe367b8c3ab4ea5e0b304725886ddfb5abc67ef32c4374cbe0aee46f72b7a',
    '--independent-attempt-id', [string]$AttemptId,
    '--console-verbosity', $ConsoleVerbosity.ToLowerInvariant())
if ($Autonomous) {
    if (-not $GrantExpiresAt) {
        $GrantExpiresAt = [DateTimeOffset]::UtcNow.AddMinutes(15).ToString('o')
    }
    $arguments += @('--autonomous-campaign', '--launch-tenant', 'bajajfinservmarket', '--launch-expires-at', $GrantExpiresAt)
}
if ($Run) {
    if (-not $AcceptTestDrafts) {
        throw 'Live SMS requires explicit acceptance of a possible additional same-name test draft.'
    }
    $arguments += @('--authorized-live', '--authorized-inference', '--authorized-teacher-screenshots', '--accept-test-drafts')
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
