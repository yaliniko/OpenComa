# Debian ISO'sunun yanına takılacak küçük otomatik kurulum ISO'sunu üretir. Yönetici yetkisi istemez.
param([Parameter(Mandatory)][string]$DebianIso, [Parameter(Mandatory)][string]$Calisma)
$ErrorActionPreference = "Stop"

Add-Type -TypeDefinition @'
using System; using System.IO; using System.Runtime.InteropServices.ComTypes;
public static class IsoYazici
{
    public static void Kaydet(object akis, string yol)
    {
        var kaynak = (IStream)akis;
        STATSTG bilgi;
        kaynak.Stat(out bilgi, 1);
        long kalan = bilgi.cbSize;
        var tampon = new byte[1 << 20];
        using (var hedef = File.Create(yol))
            while (kalan > 0)
            {
                int n = (int)Math.Min(tampon.Length, kalan);
                kaynak.Read(tampon, n, IntPtr.Zero);
                hedef.Write(tampon, 0, n);
                kalan -= n;
            }
    }
}
'@

# debian-13.8.0-amd64-netinst.iso, cdimage.debian.org SHA256SUMS
$beklenen = '3770c7a54890f7574a68a8b402e553806a81d6bccfb379554caad3a9a857931e'
if ((Get-FileHash $DebianIso -Algorithm SHA256).Hash -ne $beklenen) {
    throw "ISO beklenen debian-13.8.0-amd64-netinst.iso değil: $DebianIso"
}

function Add-Cpio([IO.Stream]$Hedef, [string]$Ad, [int]$Mod, [byte[]]$Veri) {
    $adBayt = [Text.Encoding]::ASCII.GetBytes($Ad + "`0")
    $script:inode++
    $alanlar = $script:inode, $Mod, 0, 0, 1, 0, $Veri.Length, 0, 0, 0, 0, $adBayt.Length, 0
    $baslik = '070701' + (($alanlar | ForEach-Object { '{0:x8}' -f $_ }) -join '')
    foreach ($parca in ([Text.Encoding]::ASCII.GetBytes($baslik) + $adBayt), $Veri) {
        $Hedef.Write($parca, 0, $parca.Length)
        while ($Hedef.Position % 4) { $Hedef.WriteByte(0) }
    }
}

$kok = Join-Path $Calisma 'iso'
if (Test-Path $kok) { Remove-Item -Recurse -Force $kok }
New-Item -ItemType Directory -Force $kok, "$kok\ajan" | Out-Null

& "$env:SystemRoot\System32\tar.exe" -xf $DebianIso -C $kok EFI boot/grub/efi.img install.amd/vmlinuz install.amd/initrd.gz
if ($LASTEXITCODE) { throw 'Debian ISO açılamadı.' }
Get-ChildItem $kok -Recurse -File | ForEach-Object { $_.IsReadOnly = $false }

# İmzalı önyükleyici, diski içindeki işaret dosyasından bulur. Debian ISO'sunu değil bizimkini
# bulsun diye yalnızca aranan yol, aynı uzunlukta başka bir yolla değiştirilir.
$eskiCfg = Get-Content -Raw "$kok\EFI\debian\grub.cfg"
if ($eskiCfg -notmatch '(/\.disk/id/[0-9a-f-]{36})') { throw 'grub.cfg beklenen biçimde değil.' }
$eskiYol = $Matches[1]
$yeniYol = '/ajan/kurulum-isareti'.PadRight($eskiYol.Length, '0')
$latin1 = [Text.Encoding]::GetEncoding(28591)
$efi = $latin1.GetString([IO.File]::ReadAllBytes("$kok\boot\grub\efi.img"))
if (($efi.Split([string[]]@($eskiYol), 'None').Length - 1) -ne 1) { throw 'efi.img beklenen biçimde değil.' }
[IO.File]::WriteAllBytes("$kok\boot\grub\efi.img", $latin1.GetBytes($efi.Replace($eskiYol, $yeniYol)))
[IO.File]::WriteAllText((Join-Path $kok $yeniYol), 'ajan')

$grub = @"
search --file --set=root $yeniYol
set timeout=0
menuentry 'Ajan VM otomatik kurulum' {
    linux /install.amd/vmlinuz auto=true priority=critical vga=788 --- quiet
    initrd /install.amd/initrd.gz /ajan/ek.cpio
}
"@ -replace "`r", ''
New-Item -ItemType Directory -Force "$kok\boot\grub\x86_64-efi" | Out-Null
foreach ($yol in 'EFI\debian\grub.cfg', 'boot\grub\grub.cfg', 'boot\grub\x86_64-efi\grub.cfg') {
    [IO.File]::WriteAllText("$kok\$yol", $grub)
}

# Kurulum cevapları ve VM dosyaları, initrd'ye eklenen ikinci bir arşivle girer.
$script:inode = 0
$cpio = [IO.File]::Create("$kok\ajan\ek.cpio")
try {
    Add-Cpio $cpio 'ajan' 0x41ED @()
    foreach ($dosya in Get-ChildItem (Join-Path $PSScriptRoot "icerik") -File) {
        $metin = [IO.File]::ReadAllText($dosya.FullName) -replace "`r", ''
        $ad = if ($dosya.Name -eq 'preseed.cfg') { 'preseed.cfg' } else { "ajan/$($dosya.Name)" }
        Add-Cpio $cpio $ad 0x81A4 ([Text.Encoding]::UTF8.GetBytes($metin))
    }
    Add-Cpio $cpio 'TRAILER!!!' 0 @()
} finally { $cpio.Close() }

$onyukleme = New-Object -ComObject ADODB.Stream
$onyukleme.Type = 1
$onyukleme.Open()
$onyukleme.LoadFromFile("$kok\boot\grub\efi.img")
$secenek = New-Object -ComObject IMAPI2FS.BootOptions
$secenek.AssignBootImage($onyukleme)
$secenek.PlatformId = 0xEF   # UEFI
$secenek.Emulation = 0
$imaj = New-Object -ComObject IMAPI2FS.MsftFileSystemImage
$imaj.FileSystemsToCreate = 3   # ISO9660 + Joliet
$imaj.VolumeName = 'AJAN_KUR'
$imaj.FreeMediaBlocks = 0
$imaj.BootImageOptions = $secenek
$imaj.Root.AddTree($kok, $false)
$cikti = Join-Path $Calisma 'ajan-kur.iso'
[IsoYazici]::Kaydet($imaj.CreateResultImage().ImageStream, $cikti)
$onyukleme.Close()
Write-Host "Hazır: $cikti"
