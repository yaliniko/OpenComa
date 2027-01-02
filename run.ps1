# Runs one task: starts the VM, runs the Rust service, stops the VM. Needs administrator rights.
# Example: run.ps1 -Task "Summarize this table" -File C:\data.csv
# -RequestFile: takes the task and the files from a UTF-8 file like {"task": "...", "files": [...]}
# (used by the UI; the text does not go through the command line).
[CmdletBinding(DefaultParameterSetName = 'Text')]
param(
    [Parameter(Mandatory, ParameterSetName = 'Text')][string]$Task,
    [Parameter(ParameterSetName = 'Text')][string[]]$File = @(),
    [Parameter(Mandatory, ParameterSetName = 'Request')][string]$RequestFile
)
. (Join-Path $PSScriptRoot 'vm\common.ps1')
Assert-Administrator
Assert-Ready
if (-not (Get-VM -Name $VmName -ErrorAction SilentlyContinue)) { throw 'The VM is not installed. Run vm\install.ps1 first.' }
# A VM without this mark is half-installed or from an older version that speaks another protocol.
if (-not (Test-Path $DebianDone)) { throw 'The VM is half-installed or from an older version. Run vm\uninstall.ps1, then vm\install.ps1.' }

# Two tasks started in the same second must not share a folder.
do {
    $folder = Join-Path $PSScriptRoot ('tasks\' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    $taken = Test-Path -LiteralPath $folder
    if ($taken) { Start-Sleep -Milliseconds 200 }
} while ($taken)
New-Item -ItemType Directory -Force "$folder\input", "$folder\output" | Out-Null
if ($RequestFile) {
    $request = Get-Content -Raw -Encoding UTF8 -LiteralPath $RequestFile | ConvertFrom-Json
    $Task = $request.task
    # -LiteralPath: characters such as [ ] in a name must not act as wildcards.
    foreach ($f in $request.files) { Copy-Item -Recurse -LiteralPath $f -Destination "$folder\input" }
}
foreach ($f in $File) { Copy-Item -Recurse -Path $f -Destination "$folder\input" }
Set-Content -Encoding UTF8 "$folder\task.txt" $Task

$code = Invoke-Task $folder (Join-Path $PSScriptRoot 'agent\agent.py') $RulesPath
Write-Host "Record: $folder"
exit $code
