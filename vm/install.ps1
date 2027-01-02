# Installs the VM: Debian 13, XFCE and Chrome, no network adapter. Needs administrator rights.
# If the desktop stage is interrupted, just run it again; Debian is not reinstalled.
param([string]$DebianIso = (Join-Path (Split-Path $PSScriptRoot) 'debian-13.8.0-amd64-netinst.iso'))
. (Join-Path $PSScriptRoot 'common.ps1')

function Install-Debian {
    $disk = Join-Path $Work 'opencoma.vhdx'
    if (Test-Path $disk) { throw "The disk already exists: $disk" }
    & (Join-Path $PSScriptRoot 'build-iso.ps1') -DebianIso $DebianIso -Work $Work

    $vm = New-VM -Name $VmName -Generation 2 -MemoryStartupBytes 6GB -NewVHDPath $disk -NewVHDSizeBytes 40GB -Path $Work
    Set-VM -VM $vm -ProcessorCount 4 -StaticMemory -AutomaticCheckpointsEnabled $false -CheckpointType Disabled -AutomaticStartAction Nothing
    Get-VMNetworkAdapter -VM $vm | Remove-VMNetworkAdapter   # New-VM adds an adapter by itself
    if (Get-VMNetworkAdapter -VM $vm) { throw 'Could not remove the network adapter of the VM.' }
    Set-VMVideo -VM $vm -ResolutionType Single -HorizontalResolution 1600 -VerticalResolution 900
    $setupDvd = Add-VMDvdDrive -VM $vm -Path (Join-Path $Work 'agent-setup.iso') -Passthru
    Add-VMDvdDrive -VM $vm -Path $DebianIso
    Set-VMFirmware -VM $vm -EnableSecureBoot On -SecureBootTemplate MicrosoftUEFICertificateAuthority -FirstBootDevice $setupDvd

    Start-VM -VM $vm
    $clock = [Diagnostics.Stopwatch]::StartNew()
    while ((Get-VM -Name $VmName).State -ne 'Off') {
        if ($clock.Elapsed.TotalMinutes -gt 40) { throw 'Debian was not installed within 40 minutes. There may be a question or an error on the VM screen.' }
        Start-Sleep -Seconds 3
    }
    # A VM that shuts down this early cannot have finished the installation.
    if ((Get-Item $disk).Length -lt 700MB) { throw 'The VM shut down before the installation finished.' }
    Get-VMDvdDrive -VMName $VmName | Remove-VMDvdDrive
    Set-VMFirmware -VMName $VmName -FirstBootDevice (Get-VMHardDiskDrive -VMName $VmName)
    Set-Content -Encoding ASCII $DebianDone 'done'
    Write-Host ('Debian was installed in {0:n1} minutes.' -f $clock.Elapsed.TotalMinutes)
}

# Runs a fixed script in the VM the same way as tasks; the model is not used.
function Invoke-VmScript([string]$Script, [string]$Folder) {
    if (Test-Path $Folder) { Remove-Item -Recurse -Force $Folder }
    New-Item -ItemType Directory -Force "$Folder\input", "$Folder\output" | Out-Null
    Copy-Item (Join-Path $PSScriptRoot $Script) "$Folder\input\run.sh"
    Set-Content -Encoding UTF8 "$Folder\task.txt" $Script

    $utf8 = New-Object Text.UTF8Encoding $false
    $agent = [IO.File]::ReadAllText((Join-Path $Root 'agent\agent.py')) -replace "`r", ''
    $ending = "`nif __name__ == `"__main__`":`n    main(work)`n"
    if (-not $agent.EndsWith($ending)) { throw 'agent.py does not end with the expected lines.' }
    $runner = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'script.py')) -replace "`r", ''
    [IO.File]::WriteAllText("$Folder\agent.py", $agent.Substring(0, $agent.Length - $ending.Length) + "`n" + $runner, $utf8)

    # The installation must work even if the user's rules are strict; the home network block is fixed in code.
    $rules = '{"version": 1, "default": "allow", "limits": {"time_min": 90, "steps": 0, "cost_usd": 0, "output_mb": 1024}, "rules": [], "approval": {"timeout_min": 0, "no_answer": "deny"}}'
    [IO.File]::WriteAllText("$Folder\rules.json", $rules, $utf8)
    Invoke-Task $Folder "$Folder\agent.py" "$Folder\rules.json"
}

New-Item -ItemType Directory -Force $Work | Out-Null
Start-Transcript -Path (Join-Path $Work 'install.log') | Out-Null
$result = 1
try {
    Assert-Administrator
    Assert-Ready
    if (-not (Test-Path $DebianDone)) {
        if (Get-VM -Name $VmName -ErrorAction SilentlyContinue) { throw "There is an old or half-installed VM named '$VmName'. Run vm\uninstall.ps1 first." }
        Write-Host "1/3 Installing Debian. To watch: vmconnect localhost $VmName"
        Install-Debian
    }
    Write-Host '2/3 Installing the desktop and Chrome.'
    $result = Invoke-VmScript 'desktop.sh' (Join-Path $Work 'desktop')
    if ($result) { throw 'Could not install the desktop. This script can be run again.' }
    Write-Host '3/3 Checking the desktop and Chrome.'
    $result = Invoke-VmScript 'check.sh' (Join-Path $Work 'check')
    if ($result) { throw 'The VM was installed but the check failed.' }
    Write-Host "Ready. Screenshot: $Work\check\output\screen.png"
} catch {
    if (-not $result) { $result = 1 }
    Write-Host "ERROR: $($_.Exception.Message)" -ForegroundColor Red
} finally {
    Stop-Transcript | Out-Null
}
exit $result
