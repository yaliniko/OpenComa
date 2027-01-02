# Installs the VM: Debian 13, XFCE and Chrome, no network adapter. Needs administrator rights.
# setup.ps1 opens it. If the desktop stage is interrupted, just run it again; Debian is not reinstalled.
# -Remove: deletes the VM and its disk; does not touch the API key or the task records.
param([string]$DebianIso = (Join-Path (Split-Path $PSScriptRoot) 'debian-13.8.0-amd64-netinst.iso'), [switch]$Remove)
. (Join-Path $PSScriptRoot 'common.ps1')

function Add-Cpio([IO.Stream]$Target, [string]$Name, [int]$Mode, [byte[]]$Data) {
    $nameBytes = [Text.Encoding]::ASCII.GetBytes($Name + "`0")
    $script:inode++
    $fields = $script:inode, $Mode, 0, 0, 1, 0, $Data.Length, 0, 0, 0, 0, $nameBytes.Length, 0
    $header = '070701' + (($fields | ForEach-Object { '{0:x8}' -f $_ }) -join '')
    foreach ($part in ([Text.Encoding]::ASCII.GetBytes($header) + $nameBytes), $Data) {
        $Target.Write($part, 0, $part.Length)
        while ($Target.Position % 4) { $Target.WriteByte(0) }
    }
}

# Builds the small automatic setup ISO that is attached next to the Debian ISO.
function New-SetupIso {
    Add-Type -TypeDefinition @'
using System; using System.IO; using System.Runtime.InteropServices.ComTypes;
public static class IsoWriter
{
    public static void Save(object stream, string path)
    {
        var source = (IStream)stream;
        STATSTG info;
        source.Stat(out info, 1);
        long remaining = info.cbSize;
        var buffer = new byte[1 << 20];
        using (var target = File.Create(path))
            while (remaining > 0)
            {
                int n = (int)Math.Min(buffer.Length, remaining);
                source.Read(buffer, n, IntPtr.Zero);
                target.Write(buffer, 0, n);
                remaining -= n;
            }
    }
}
'@

    if ((Get-FileHash $DebianIso -Algorithm SHA256).Hash -ne $IsoHash) {
        throw "The ISO is not the expected debian-13.8.0-amd64-netinst.iso: $DebianIso"
    }

    $tree = Join-Path $Work 'iso'
    if (Test-Path $tree) { Remove-Item -Recurse -Force $tree }
    New-Item -ItemType Directory -Force $tree, "$tree\agent" | Out-Null

    & "$env:SystemRoot\System32\tar.exe" -xf $DebianIso -C $tree EFI boot/grub/efi.img install.amd/vmlinuz install.amd/initrd.gz
    if ($LASTEXITCODE) { throw 'Could not open the Debian ISO.' }
    Get-ChildItem $tree -Recurse -File | ForEach-Object { $_.IsReadOnly = $false }

    # The signed boot loader finds its disc by a marker file on it. To make it find ours instead of the
    # Debian ISO, only the path it looks for is replaced, with another path of the same length.
    $oldCfg = Get-Content -Raw "$tree\EFI\debian\grub.cfg"
    if ($oldCfg -notmatch '(/\.disk/id/[0-9a-f-]{36})') { throw 'grub.cfg is not in the expected format.' }
    $oldPath = $Matches[1]
    $newPath = '/agent/setup-marker'.PadRight($oldPath.Length, '0')
    $latin1 = [Text.Encoding]::GetEncoding(28591)
    $efi = $latin1.GetString([IO.File]::ReadAllBytes("$tree\boot\grub\efi.img"))
    if (($efi.Split([string[]]@($oldPath), 'None').Length - 1) -ne 1) { throw 'efi.img is not in the expected format.' }
    [IO.File]::WriteAllBytes("$tree\boot\grub\efi.img", $latin1.GetBytes($efi.Replace($oldPath, $newPath)))
    [IO.File]::WriteAllText((Join-Path $tree $newPath), 'agent')

    $grub = @"
search --file --set=root $newPath
set timeout=0
menuentry 'Agent VM automatic setup' {
    linux /install.amd/vmlinuz auto=true priority=critical vga=788 --- quiet
    initrd /install.amd/initrd.gz /agent/extra.cpio
}
"@ -replace "`r", ''
    New-Item -ItemType Directory -Force "$tree\boot\grub\x86_64-efi" | Out-Null
    foreach ($path in 'EFI\debian\grub.cfg', 'boot\grub\grub.cfg', 'boot\grub\x86_64-efi\grub.cfg') {
        [IO.File]::WriteAllText("$tree\$path", $grub)
    }

    # The setup answers and the VM files go in through a second archive appended to the initrd.
    $script:inode = 0
    $cpio = [IO.File]::Create("$tree\agent\extra.cpio")
    try {
        Add-Cpio $cpio 'agent' 0x41ED @()
        foreach ($file in Get-ChildItem (Join-Path $PSScriptRoot "payload") -File) {
            $text = [IO.File]::ReadAllText($file.FullName) -replace "`r", ''
            $name = if ($file.Name -eq 'preseed.cfg') { 'preseed.cfg' } else { "agent/$($file.Name)" }
            Add-Cpio $cpio $name 0x81A4 ([Text.Encoding]::UTF8.GetBytes($text))
        }
        Add-Cpio $cpio 'TRAILER!!!' 0 @()
    } finally { $cpio.Close() }

    $boot = New-Object -ComObject ADODB.Stream
    $boot.Type = 1
    $boot.Open()
    $boot.LoadFromFile("$tree\boot\grub\efi.img")
    $option = New-Object -ComObject IMAPI2FS.BootOptions
    $option.AssignBootImage($boot)
    $option.PlatformId = 0xEF   # UEFI
    $option.Emulation = 0
    $image = New-Object -ComObject IMAPI2FS.MsftFileSystemImage
    $image.FileSystemsToCreate = 3   # ISO9660 + Joliet
    $image.VolumeName = 'AGENT_SETUP'
    $image.FreeMediaBlocks = 0
    $image.BootImageOptions = $option
    $image.Root.AddTree($tree, $false)
    $iso = Join-Path $Work 'agent-setup.iso'
    [IsoWriter]::Save($image.CreateResultImage().ImageStream, $iso)
    $boot.Close()
    Write-Host "Ready: $iso"
}

function Install-Debian {
    $disk = Join-Path $Work 'opencoma.vhdx'
    if (Test-Path $disk) { throw "The disk already exists: $disk" }
    New-SetupIso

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

function Remove-TaskVm {
    $vm = Get-VM -Name $VmName -ErrorAction SilentlyContinue
    # The disk may be outside $Work if the VM was installed by an older version.
    $disks = @(if ($vm) { Get-VMHardDiskDrive -VM $vm | ForEach-Object { $_.Path } })
    Write-Host "To be deleted: the VM '$VmName' and the folder $Work. This cannot be undone."
    foreach ($disk in $disks) { Write-Host "Disk: $disk" }
    if ((Read-Host "Type 'delete' to confirm") -ne 'delete') { Write-Host 'Cancelled.'; return }
    if ($vm) {
        if ($vm.State -ne 'Off') { Stop-VM -VM $vm -TurnOff -Force }
        Remove-VM -VM $vm -Force
    }
    foreach ($disk in $disks) { if (Test-Path -LiteralPath $disk) { Remove-Item -Force -LiteralPath $disk } }
    if (Test-Path $Work) { Remove-Item -Recurse -Force $Work }
    Write-Host 'Deleted.'
}

if ($Remove) {
    try { Assert-Administrator; Remove-TaskVm } catch { Write-Host "ERROR: $($_.Exception.Message)" -ForegroundColor Red }
    Read-Host 'Press Enter to close' | Out-Null
    exit
}

New-Item -ItemType Directory -Force $Work | Out-Null
Start-Transcript -Path (Join-Path $Work 'install.log') | Out-Null
$result = 1
try {
    Assert-Administrator
    Assert-Ready
    if (-not (Get-Command Get-VM -ErrorAction SilentlyContinue) -or -not (Get-Service vmms -ErrorAction SilentlyContinue)) {
        Write-Host 'Turning on Hyper-V.'
        $feature = Enable-WindowsOptionalFeature -Online -FeatureName Microsoft-Hyper-V -All -NoRestart
        $result = 3010   # setup.ps1 asks for a restart
        if ($feature.RestartNeeded) { exit $result }
        $result = 1
    }
    if (-not (Test-Path $DebianDone)) {
        if (Get-VM -Name $VmName -ErrorAction SilentlyContinue) { throw "There is an old or half-installed VM named '$VmName'. Run setup.ps1 -Uninstall first." }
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
if ($result -and $result -ne 3010) { Read-Host 'Press Enter to close' | Out-Null }
exit $result
