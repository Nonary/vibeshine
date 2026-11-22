# Exercise the production writer on NTFS under the current account.
$ErrorActionPreference = 'Stop'
$source = Join-Path $PSScriptRoot '../../packaging/windows/vibe-speakers/Setup/Invoke-AdminSetup.ps1'
$tokens = $null
$errors = $null
$ast = [Management.Automation.Language.Parser]::ParseFile((Resolve-Path $source).Path, [ref]$tokens, [ref]$errors)
if ($errors) { throw 'Cannot parse the setup writer' }
$writer = $ast.Find({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'SaveProtected'}, $true)
. ([scriptblock]::Create($writer.Extent.Text))
$stateDir = [IO.Directory]::CreateDirectory([IO.Path]::Combine([IO.Path]::GetTempPath(), 'vibe-journal-' + [guid]::NewGuid().ToString('N'))).FullName
function CheckJournalDirectory($path) { if ($path -ne $stateDir) { throw 'Unexpected fixture directory' } }
function NoLinks($path) {
    if ((Get-Item -LiteralPath $path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Unexpected fixture link' }
}
function ProtectedAcl($directory) {
    $acl = [Security.AccessControl.FileSecurity]::new()
    $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
        [Security.Principal.WindowsIdentity]::GetCurrent().User, 'FullControl', 'Allow'))
    return $acl
}
try {
    $current = Join-Path $stateDir 'setup.json'
    $previous = $current + '.previous.json'
    $legacy = $current + '.previous-' + [guid]::NewGuid().ToString('N') + '.json'
    [IO.File]::WriteAllText($legacy, 'legacy')
    foreach ($n in 1..8) { SaveProtected 'setup.json' @{generation=$n} }
    if ((Get-ChildItem -LiteralPath $stateDir -File).Count -ne 3) { throw 'Journal history grows with successive writes' }
    if ((Get-Content -Raw $current | ConvertFrom-Json).generation -ne 8 -or
        (Get-Content -Raw $previous | ConvertFrom-Json).generation -ne 7 -or
        [IO.File]::ReadAllText($legacy) -ne 'legacy') { throw 'Unexpected journal generations' }
    $lock = [IO.File]::Open($current, 'Open', 'Read', 'Read')
    try {
        $failed = $false
        try { SaveProtected 'setup.json' @{generation=9} } catch [IO.IOException] { $failed = $true }
        if (!$failed) { throw 'Expected replacement to fail on a locked current journal' }
    } finally { $lock.Dispose() }
    if ((Get-Content -Raw $current | ConvertFrom-Json).generation -ne 8 -or
        @(Get-ChildItem -LiteralPath $stateDir -Filter '*.tmp').Count) { throw 'Failed replacement lost state or left staging data' }
    SaveProtected 'setup.json' @{generation=9}
    if ((Get-Content -Raw $previous | ConvertFrom-Json).generation -ne 8) { throw 'Failed retry recovery' }
    Write-Output 'PASS bounded journal, previous generation, preserved legacy state, sharing failure and retry'
} finally {
    foreach ($item in [IO.Directory]::GetFiles($stateDir)) { [IO.File]::Delete($item) }
    [IO.Directory]::Delete($stateDir)
}
