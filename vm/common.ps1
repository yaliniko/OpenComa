# Values and functions shared by setup.ps1, run.ps1 and the scripts under vm/.
$ErrorActionPreference = 'Stop'
$Root = Split-Path $PSScriptRoot
$VmName = 'opencoma'
$Work = Join-Path $PSScriptRoot 'work'
$DebianDone = Join-Path $Work 'debian-done.txt'
$KeyPath = Join-Path $Root 'secrets\api-key.txt'
$Service = Join-Path $Root 'service\target\release\service.exe'
$RulesPath = Join-Path $Root 'rules.json'
# debian-13.8.0-amd64-netinst.iso, cdimage.debian.org SHA256SUMS
$IsoHash = '3770c7a54890f7574a68a8b402e553806a81d6bccfb379554caad3a9a857931e'
# OPENCOMA_JSON=1: the output is read by the UI in ui/. Everything, error messages included, is sent as UTF-8.
$JsonMode = $env:OPENCOMA_JSON -eq '1'
if ($JsonMode) { [Console]::OutputEncoding = [Text.Encoding]::UTF8 }

# Out-Host may wrap long lines; in JSON mode every event must stay on one line. The exit code is in $LASTEXITCODE.
function Invoke-TaskService {
    if ($JsonMode) { & $Service @args | ForEach-Object { [Console]::Out.WriteLine($_) } }
    else { & $Service @args | Out-Host }
}

function Assert-Administrator {
    $identity = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    if (-not $identity.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'This script must be run as administrator.'
    }
}

function Assert-Ready {
    if (-not (Test-Path $Service)) { throw 'The service is not built. Run setup.cmd.' }
    if (-not (Test-Path $KeyPath)) { throw 'The API key is not saved. Run setup.cmd.' }
}

function Register-TaskService {
    # Hyper-V refuses connections from the VM to an unregistered service. 0x1389 = 5001, must match service/src/main.rs.
    $path = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Virtualization\GuestCommunicationServices\00001389-facb-11e6-bd58-64006a7986d3'
    New-Item -Path $path -Force | Out-Null
    Set-ItemProperty -Path $path -Name ElementName -Value 'OpenComa hvsocket'
}

function Assert-Rules([string]$Rules) {
    Invoke-TaskService $Rules
    if ($LASTEXITCODE) { throw 'The rules file is invalid, the task was not started.' }
}

# Needs administrator rights. Returns the VM once it is running.
function Start-TaskVm {
    $vm = Get-VM -Name $VmName -ErrorAction SilentlyContinue
    if (-not $vm) { throw 'The VM is not installed. Run setup.cmd.' }
    if (Get-VMNetworkAdapter -VM $vm) { throw 'The VM has a network adapter, stopped.' }
    if ($vm.State -ne 'Off') { throw "'$VmName' is already running. Another task may be in progress." }
    Register-TaskService
    Start-VM -VM $vm
    $vm
}

# Runs the service until the task ends; the VM must be running. Returns the service's exit code.
function Invoke-TaskInVm([string]$VmId, [string]$Folder, [string]$Agent, [string]$Rules) {
    [Console]::OutputEncoding = [Text.Encoding]::UTF8
    Invoke-TaskService $VmId (Join-Path $Root 'service\settings.json') $Rules $KeyPath $Agent $Folder
    $LASTEXITCODE
}

# The whole task in one administrator process; only vm\install.ps1 uses it.
function Invoke-Task([string]$Folder, [string]$Agent, [string]$Rules) {
    Assert-Rules $Rules
    $vm = Start-TaskVm
    try { Invoke-TaskInVm $vm.Id $Folder $Agent $Rules } finally { Stop-VM -VM $vm -Force }
}
