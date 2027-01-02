# Values and functions shared by run.ps1 and the scripts under vm/.
$ErrorActionPreference = 'Stop'
$Root = Split-Path $PSScriptRoot
$VmName = 'opencoma'
$Work = Join-Path $PSScriptRoot 'work'
$DebianDone = Join-Path $Work 'debian-done.txt'
$KeyPath = Join-Path $Root 'secrets\api-key.txt'
$Service = Join-Path $Root 'service\target\release\service.exe'
$RulesPath = Join-Path $Root 'rules.json'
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
    if (-not (Test-Path $Service)) { throw "The service is not built. In the 'service' folder: cargo build --release" }
    if (-not (Test-Path $KeyPath)) { throw 'Save the API key with save-key.ps1 first.' }
}

function Register-TaskService {
    # Hyper-V refuses connections from the VM to an unregistered service. 0x1389 = 5001, must match service/src/main.rs.
    $path = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Virtualization\GuestCommunicationServices\00001389-facb-11e6-bd58-64006a7986d3'
    New-Item -Path $path -Force | Out-Null
    Set-ItemProperty -Path $path -Name ElementName -Value 'OpenComa hvsocket'
}

# Starts the VM, runs the service until the task ends, stops the VM. Returns the service's exit code.
function Invoke-Task([string]$Folder, [string]$Agent, [string]$Rules) {
    Invoke-TaskService $Rules
    if ($LASTEXITCODE) { throw 'The rules file is invalid, the task was not started.' }
    $vm = Get-VM -Name $VmName
    if (Get-VMNetworkAdapter -VM $vm) { throw 'The VM has a network adapter, stopped.' }
    if ($vm.State -ne 'Off') { throw "'$VmName' is already running. Another task may be in progress." }
    Register-TaskService
    [Console]::OutputEncoding = [Text.Encoding]::UTF8
    $code = 8
    Start-VM -VM $vm
    try {
        Invoke-TaskService $vm.Id (Join-Path $Root 'service\settings.json') $Rules $KeyPath $Agent $Folder
        $code = $LASTEXITCODE
    } finally {
        Stop-VM -VM $vm -Force
    }
    $code
}
