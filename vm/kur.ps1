# Debian 13, XFCE ve Chrome kurulu, ağ kartsız VM'i kurar. Yönetici ister.
# Masaüstü aşaması yarıda kalırsa yeniden çalıştırmak yeterlidir; Debian baştan kurulmaz.
param([string]$DebianIso = (Join-Path (Split-Path $PSScriptRoot) 'debian-13.8.0-amd64-netinst.iso'))
. (Join-Path $PSScriptRoot 'ortak.ps1')

function Install-Debian {
    $disk = Join-Path $Calisma 'opencoma.vhdx'
    if (Test-Path $disk) { throw "Disk zaten var: $disk" }
    & (Join-Path $PSScriptRoot 'iso-olustur.ps1') -DebianIso $DebianIso -Calisma $Calisma

    $vm = New-VM -Name $VmAdi -Generation 2 -MemoryStartupBytes 6GB -NewVHDPath $disk -NewVHDSizeBytes 40GB -Path $Calisma
    Set-VM -VM $vm -ProcessorCount 4 -StaticMemory -AutomaticCheckpointsEnabled $false -CheckpointType Disabled -AutomaticStartAction Nothing
    Get-VMNetworkAdapter -VM $vm | Remove-VMNetworkAdapter   # New-VM kendiliğinden bir kart ekler
    if (Get-VMNetworkAdapter -VM $vm) { throw 'VM ağ kartı kaldırılamadı.' }
    Set-VMVideo -VM $vm -ResolutionType Single -HorizontalResolution 1600 -VerticalResolution 900
    $kurulumDvd = Add-VMDvdDrive -VM $vm -Path (Join-Path $Calisma 'ajan-kur.iso') -Passthru
    Add-VMDvdDrive -VM $vm -Path $DebianIso
    Set-VMFirmware -VM $vm -EnableSecureBoot On -SecureBootTemplate MicrosoftUEFICertificateAuthority -FirstBootDevice $kurulumDvd

    Start-VM -VM $vm
    $saat = [Diagnostics.Stopwatch]::StartNew()
    while ((Get-VM -Name $VmAdi).State -ne 'Off') {
        if ($saat.Elapsed.TotalMinutes -gt 40) { throw 'Debian 40 dakikada kurulamadı. VM ekranında soru veya hata olabilir.' }
        Start-Sleep -Seconds 3
    }
    # Bu kadar kısa sürede kapanan VM kurulumu bitirmiş olamaz.
    if ((Get-Item $disk).Length -lt 700MB) { throw 'VM kurulum bitmeden kapandı.' }
    Get-VMDvdDrive -VMName $VmAdi | Remove-VMDvdDrive
    Set-VMFirmware -VMName $VmAdi -FirstBootDevice (Get-VMHardDiskDrive -VMName $VmAdi)
    Set-Content -Encoding ASCII $temelTamam 'tamam'
    Write-Host ('Debian {0:n1} dakikada kuruldu.' -f $saat.Elapsed.TotalMinutes)
}

# Sabit bir script'i VM'de, görevlerle aynı yoldan çalıştırır; model kullanılmaz.
function Invoke-VmScript([string]$Script, [string]$Kayit) {
    if (Test-Path $Kayit) { Remove-Item -Recurse -Force $Kayit }
    New-Item -ItemType Directory -Force "$Kayit\girdi", "$Kayit\cikti" | Out-Null
    Copy-Item (Join-Path $PSScriptRoot $Script) "$Kayit\girdi\calistir.sh"
    Set-Content -Encoding UTF8 "$Kayit\gorev.txt" $Script

    $utf8 = New-Object Text.UTF8Encoding $false
    $ajan = [IO.File]::ReadAllText((Join-Path $Kok 'ajan\ajan.py')) -replace "`r", ''
    $son = "`nif __name__ == `"__main__`":`n    ana(calis)`n"
    if (-not $ajan.EndsWith($son)) { throw 'ajan.py beklenen satırlarla bitmiyor.' }
    $betik = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'betik.py')) -replace "`r", ''
    [IO.File]::WriteAllText("$Kayit\ajan.py", $ajan.Substring(0, $ajan.Length - $son.Length) + "`n" + $betik, $utf8)

    # Kullanıcının kuralları sıkıysa da kurulum yapılabilsin; ev ağı engeli kodda sabittir.
    $kurallar = '{"surum": 1, "varsayilan": "izin", "limitler": {"sure_dk": 90, "adim": 0, "harcama_usd": 0, "cikti_mb": 1024}, "kurallar": [], "onay": {"sure_dk": 0, "cevap_yoksa": "reddet"}}'
    [IO.File]::WriteAllText("$Kayit\kurallar.json", $kurallar, $utf8)
    Invoke-Gorev $Kayit "$Kayit\ajan.py" "$Kayit\kurallar.json"
}

New-Item -ItemType Directory -Force $Calisma | Out-Null
Start-Transcript -Path (Join-Path $Calisma 'kur.log') | Out-Null
$sonuc = 1
try {
    Assert-Yonetici
    Assert-Hazir
    $temelTamam = Join-Path $Calisma 'debian-tamam.txt'
    if (-not (Test-Path $temelTamam)) {
        if (Get-VM -Name $VmAdi -ErrorAction SilentlyContinue) { throw "Yarım kalmış '$VmAdi' VM'i var. Önce vm\kaldir.ps1 çalıştır." }
        Write-Host "1/3 Debian kuruluyor. İzlemek için: vmconnect localhost $VmAdi"
        Install-Debian
    }
    Write-Host '2/3 Masaüstü ve Chrome kuruluyor.'
    $sonuc = Invoke-VmScript 'masaustu.sh' (Join-Path $Calisma 'masaustu')
    if ($sonuc) { throw 'Masaüstü kurulamadı. Bu script yeniden çalıştırılabilir.' }
    Write-Host '3/3 Masaüstü ve Chrome deneniyor.'
    $sonuc = Invoke-VmScript 'dene.sh' (Join-Path $Calisma 'deneme')
    if ($sonuc) { throw 'VM kuruldu ama deneme başarısız.' }
    Write-Host "Hazır. Ekran görüntüsü: $Calisma\deneme\cikti\ekran.png"
} catch {
    if (-not $sonuc) { $sonuc = 1 }
    Write-Host "HATA: $($_.Exception.Message)" -ForegroundColor Red
} finally {
    Stop-Transcript | Out-Null
}
exit $sonuc
