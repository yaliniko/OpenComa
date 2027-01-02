# Runs one task with normal rights. Only vm\control.ps1, which starts and stops the VM, runs as administrator;
# Windows asks for permission when it is opened.
# Example: run.ps1 -Task "Summarize this table" -File C:\data.csv
# -RequestFile: takes the task and the files from a UTF-8 file like {"task": "...", "files": [...]}
# (used by the UI; the text does not go through the command line).
# -Pipe, -Owner, -HelperRunning: the UI keeps one vm\control.ps1 open for all its tasks, so Windows asks only once.
[CmdletBinding(DefaultParameterSetName = 'Text')]
param(
    [Parameter(Mandatory, ParameterSetName = 'Text')][string]$Task,
    [Parameter(ParameterSetName = 'Text')][string[]]$File = @(),
    [Parameter(Mandatory, ParameterSetName = 'Request')][string]$RequestFile,
    [string]$Pipe = 'opencoma-' + [guid]::NewGuid().ToString('N'),
    [int]$Owner = $PID,
    [switch]$HelperRunning
)
. (Join-Path $PSScriptRoot 'vm\common.ps1')
# The UI shows only the message, not PowerShell's error report.
trap {
    if (-not $JsonMode) { break }
    [Console]::Out.WriteLine((@{ event = 'error'; text = $_.Exception.Message } | ConvertTo-Json -Compress))
    exit 1
}
Assert-Ready
# A VM without this mark is not installed, half-installed or from an older version that speaks another protocol.
if (-not (Test-Path $DebianDone)) { throw 'The VM is not ready. Run setup.cmd; if it is half-installed or from an older version, run setup.cmd -Uninstall first.' }
Assert-Rules $RulesPath

function Write-Stage([string]$Stage) {
    if ($JsonMode) { [Console]::Out.WriteLine((@{ event = 'stage'; stage = $Stage } | ConvertTo-Json -Compress)) }
}

function Send-VmRequest([string]$Request) {
    $writer.WriteLine($Request)
    $reply = $reader.ReadLine()
    if ($null -eq $reply) { throw 'The administrator part closed unexpectedly.' }
    if ($reply -notmatch '^ok ?(.*)$') { throw ($reply -replace '^error ', '') }
    $Matches[1]
}

if (-not $HelperRunning) {
    Write-Stage 'administrator'
    $user = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $arguments = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$(Join-Path $PSScriptRoot 'vm\control.ps1')`" -Pipe $Pipe -User $user -Owner $Owner"
    try { Start-Process -FilePath "$PSHOME\powershell.exe" -Verb RunAs -WindowStyle Hidden -ArgumentList $arguments }
    catch { throw 'Administrator permission was not given, so the VM cannot be started.' }
}
Write-Stage 'vm'
$connection = New-Object IO.Pipes.NamedPipeClientStream '.', $Pipe, 'InOut'
try { $connection.Connect(60000) } catch { throw 'The administrator part (vm\control.ps1) did not start.' }
$utf8 = New-Object Text.UTF8Encoding $false
$reader = New-Object IO.StreamReader $connection, $utf8
$writer = New-Object IO.StreamWriter $connection, $utf8
$writer.AutoFlush = $true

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

$vmId = Send-VmRequest 'start'
try { $code = Invoke-TaskInVm $vmId $folder (Join-Path $PSScriptRoot 'agent\agent.py') $RulesPath }
finally {
    Send-VmRequest 'stop' | Out-Null
    $connection.Dispose()
}
Write-Host "Record: $folder"
exit $code
