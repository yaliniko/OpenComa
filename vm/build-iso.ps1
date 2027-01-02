# Builds the small automatic setup ISO that is attached next to the Debian ISO. Does not need administrator rights.
param([Parameter(Mandatory)][string]$DebianIso, [Parameter(Mandatory)][string]$Work)
$ErrorActionPreference = "Stop"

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

# debian-13.8.0-amd64-netinst.iso, cdimage.debian.org SHA256SUMS
$expected = '3770c7a54890f7574a68a8b402e553806a81d6bccfb379554caad3a9a857931e'
if ((Get-FileHash $DebianIso -Algorithm SHA256).Hash -ne $expected) {
    throw "The ISO is not the expected debian-13.8.0-amd64-netinst.iso: $DebianIso"
}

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
