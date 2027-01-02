# Installs everything: missing programs, the service, the `opencoma` command, the API key and the VM.
# Double-click setup.cmd, or run this file. It can be run again at any time: finished parts are skipped.
#   setup.ps1 -Only Key|Build|Vm   does a single part (the UI uses this for /key, /build and /install)
#   setup.ps1 -Uninstall           deletes the VM and its disk
param([ValidateSet('Key', 'Build', 'Vm')][string]$Only, [switch]$Uninstall)
. (Join-Path $PSScriptRoot 'vm\common.ps1')
$Iso = Join-Path $Root 'debian-13.8.0-amd64-netinst.iso'
# Debian moves a release to the archive when the next one comes out. The content is checked by its hash.
$IsoAddresses = 'https://cdimage.debian.org/debian-cd/13.8.0/amd64/iso-cd', 'https://cdimage.debian.org/cdimage/archive/13.8.0/amd64/iso-cd'
$System32 = Join-Path $env:SystemRoot 'System32'

function Write-Step([string]$Text) { Write-Host "`n== $Text" -ForegroundColor Cyan }

# True if the command exists and succeeds; its output is not shown.
function Test-Program([scriptblock]$Command) {
    $ErrorActionPreference = 'SilentlyContinue'
    $global:LASTEXITCODE = 1
    try { & $Command 2>$null | Out-Null } catch { return $false }
    $LASTEXITCODE -eq 0
}

# A program installed a moment ago is not on this window's search path yet.
function Update-SearchPath {
    $saved = [Environment]::GetEnvironmentVariable('Path', 'Machine'), [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = (@($env:Path) + $saved + (Join-Path $env:USERPROFILE '.cargo\bin')) -join ';'
}

function Test-CppTools {
    $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
    (Test-Path $vswhere) -and [bool](& $vswhere -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath)
}

function Get-MissingPrograms {
    if (-not (Test-CppTools)) {
        @{ Name = 'Visual Studio C++ Build Tools (several GB)'; Id = 'Microsoft.VisualStudio.2022.BuildTools'
           Options = @('--override', '--quiet --wait --norestart --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended') }
    }
    if (-not (Test-Program { cargo --version })) { @{ Name = 'Rust'; Id = 'Rustlang.Rustup'; Options = @() } }
    if (-not (Test-Program { py -3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' })) { @{ Name = 'Python 3.13'; Id = 'Python.Python.3.13'; Options = @() } }
}

function Test-VmInstalled {
    $result = Join-Path $Work 'check\result.txt'   # written by the last stage of vm\install.ps1
    (Test-Path $DebianDone) -and (Test-Path $result) -and [bool](Select-String -Quiet -Path $result -Pattern '^Exit code: 0 ')
}

function Assert-Computer {
    if ($env:PROCESSOR_ARCHITECTURE -ne 'AMD64') { throw 'OpenComa needs a 64-bit Intel or AMD computer.' }
    $edition = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion').EditionID
    if ($edition -like 'Core*') { throw 'Windows Home has no Hyper-V. OpenComa needs Windows Pro, Enterprise or Education.' }
    $computer = Get-CimInstance Win32_ComputerSystem
    if (-not $computer.HypervisorPresent -and -not (Get-CimInstance Win32_Processor | Select-Object -First 1).VirtualizationFirmwareEnabled) {
        throw 'Virtualization is off. Turn it on in the BIOS/UEFI settings (Intel VT-x or AMD-V), then run the setup again.'
    }
    if ($computer.TotalPhysicalMemory -lt 11GB) { Write-Host 'Warning: the VM uses 6 GB of memory; it may not start on this computer.' -ForegroundColor Yellow }
    $free = (New-Object IO.DriveInfo ([IO.Path]::GetPathRoot($Root))).AvailableFreeSpace
    if ($free -lt 30GB) { throw ('At least 30 GB of free disk space is needed, there is {0:n0} GB.' -f ($free / 1GB)) }
}

# Stores the API key so that only this Windows user can decrypt it (DPAPI).
function Save-Key {
    New-Item -ItemType Directory -Force (Split-Path $KeyPath) | Out-Null
    Write-Host 'To paste, RIGHT-CLICK the window (Ctrl+V does not work in some windows), then press Enter.'
    while ($true) {
        $entered = Read-Host 'API key (not shown while typing)' -AsSecureString
        $key = (New-Object Net.NetworkCredential '', $entered).Password.Trim()
        # Ctrl+V may leave an invisible character instead of the key.
        if ($key -match '^[\x21-\x7E]{20,}$') { break }
        Write-Host "The key was not pasted correctly (got $($key.Length) characters). Try again." -ForegroundColor Yellow
    }
    ConvertTo-SecureString $key -AsPlainText -Force | ConvertFrom-SecureString | Set-Content -Encoding ASCII $KeyPath
    Write-Host "Saved the $($key.Length)-character key, encrypted: $KeyPath"
}

function Install-Programs($Programs) {
    foreach ($program in $Programs) {
        Write-Step "Installing $($program.Name)"
        $options = $program.Options
        winget install --exact --id $program.Id --source winget --accept-package-agreements --accept-source-agreements @options | Out-Host
    }
    Update-SearchPath
    # rustup may be present without a toolchain.
    if (-not (Test-Program { cargo --version }) -and (Get-Command rustup -ErrorAction SilentlyContinue)) { rustup default stable | Out-Host }
    $missing = @(Get-MissingPrograms)
    if ($missing) { throw "Not installed: $(($missing | ForEach-Object { $_.Name }) -join ', '). Look at the messages above. If Windows asks for a restart, restart and run the setup again." }
}

function Invoke-Build {
    Write-Step 'Building the service'
    cargo build --release --locked --manifest-path (Join-Path $Root 'service\Cargo.toml') | Out-Host
    if ($LASTEXITCODE) { throw 'The service was not built. If a task is running, wait for it to end.' }
    Write-Step 'Installing the opencoma command'
    cargo install --locked --path (Join-Path $Root 'cli') | Out-Host
    if ($LASTEXITCODE) { throw 'The opencoma command was not installed. If OpenComa is open, close it and run the setup again.' }
}

function Save-DebianIso {
    if (Test-Path $Iso) { return }   # vm\install.ps1 checks its hash
    Write-Step 'Downloading Debian (760 MB)'
    $part = "$Iso.part"
    foreach ($address in $IsoAddresses) {
        & "$System32\curl.exe" --fail --location --proto '=https' --proto-redir '=https,http' --continue-at - --output $part "$address/$(Split-Path -Leaf $Iso)"
        if (-not $LASTEXITCODE) { break }
    }
    if ($LASTEXITCODE) { throw 'Debian was not downloaded. Check the internet connection and run the setup again; it continues where it stopped.' }
    if ((Get-FileHash $part -Algorithm SHA256).Hash -ne $IsoHash) {
        Remove-Item $part
        throw 'The downloaded Debian file is damaged and was deleted. Run the setup again.'
    }
    Move-Item $part $Iso
}

# Opens vm\install.ps1 as administrator in its own window and waits for it.
function Invoke-VmInstaller([string]$Options = '') {
    $arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$(Join-Path $PSScriptRoot 'vm\install.ps1')`" $Options"
    try { $process = Start-Process -FilePath "$PSHOME\powershell.exe" -Verb RunAs -Wait -PassThru -ArgumentList $arguments }
    catch { throw 'Administrator permission was not given.' }
    $process.ExitCode
}

function Install-Vm {
    Save-DebianIso
    Write-Step 'Installing the VM: Windows asks for permission, then it continues in a new window'
    $code = Invoke-VmInstaller
    if ($code -eq 3010) {
        Write-Host "`nHyper-V was turned on. Restart the computer, then open setup.cmd again; it continues from here." -ForegroundColor Yellow
        exit 0
    }
    if ($code) { throw "The VM was not installed. Details: $(Join-Path $Work 'install.log')" }
}

trap { Write-Host "`nERROR: $($_.Exception.Message)" -ForegroundColor Red; exit 1 }

if ($Uninstall) { exit (Invoke-VmInstaller '-Remove') }
Update-SearchPath
if ($Only -eq 'Key') { Save-Key; exit 0 }
if ($Only -eq 'Vm') { Assert-Ready; Assert-Computer; Install-Vm; exit 0 }

$programs = @(Get-MissingPrograms)
$needKey = -not $Only -and -not (Test-Path $KeyPath)
$needVm = -not $Only -and -not (Test-VmInstalled)
if ($needVm) { Assert-Computer }

Write-Host "OpenComa setup`n"
foreach ($program in $programs) { Write-Host "  - Install $($program.Name) with winget, accepting its license" }
Write-Host '  - Build the service and install the opencoma command'
if ($needKey) { Write-Host '  - Save your API key' }
if ($needVm) { Write-Host '  - Turn on Hyper-V if it is off, download Debian, install the VM (at most 40 GB of disk)' }
if ($programs -or $needVm) { Read-Host "`nPress Enter to start, Ctrl+C to cancel" | Out-Null }
if ($programs -and -not (Get-Command winget -ErrorAction SilentlyContinue)) { throw "winget was not found. Install 'App Installer' from the Microsoft Store and run the setup again." }

# The key first: everything after it runs without typing.
if ($needKey) { Write-Step 'API key'; Save-Key }
if ($programs) { Install-Programs $programs }
Invoke-Build
if ($needVm) { Install-Vm }
Write-Host "`nReady. To open it from any terminal: opencoma" -ForegroundColor Green
