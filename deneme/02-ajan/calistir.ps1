# VM'i başlatır, görevi ajana verir, sonucu gösterir, VM'i kapatır. Yönetici ister.
param([Parameter(Mandatory)][string]$Gorev)
. (Join-Path $PSScriptRoot 'ortak.ps1')
Assert-Yonetici
if (-not (Test-Path $AnahtarYolu)) { throw 'Önce anahtar.ps1 ile API anahtarını kaydet.' }
$anahtar = (New-Object Net.NetworkCredential '', (Get-Content $AnahtarYolu | ConvertTo-SecureString)).Password
if ($anahtar -notmatch '^[\x21-\x7E]{20,}$') { throw "Kayıtlı API anahtarı geçersiz. anahtar.ps1 ile yeniden kaydet." }
$ayar = Get-Content -Raw -Encoding UTF8 (Join-Path $PSScriptRoot 'ayar.json') | ConvertFrom-Json

$vm = Get-VM -Name $VmAdi
if (Get-VMNetworkAdapter -VM $vm) { throw 'VM ağ kartı içeriyor, durduruldu.' }
if ($vm.State -ne 'Off') { throw "'$VmAdi' zaten açık. Başka bir görev sürüyor olabilir." }
Register-Servis

$klasor = Join-Path $Calisma ('gorevler\' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
New-Item -ItemType Directory -Force $klasor | Out-Null
$gecit = New-Gecit $Gorev $ayar $anahtar
$gecit.LogYolu = Join-Path $klasor 'gunluk.txt'
Set-Content -Encoding UTF8 (Join-Path $klasor 'gorev.txt') $Gorev

$kod = 8
Start-VM -VM $vm
try {
    Write-Host "Model: $($ayar.model)`nVM açılıyor..."
    $kod = $gecit.Calistir($vm.Id, $ServisId)
} finally {
    Stop-VM -VM $vm -Force
}
$ozet = "Çıkış kodu: $kod | adım: $($gecit.Adim) | harcama: `${0:n4}" -f $gecit.Harcama
Set-Content -Encoding UTF8 (Join-Path $klasor 'sonuc.txt') "$($gecit.Sonuc)`n`n$ozet"
Write-Host "`n--- Sonuç ---`n$($gecit.Sonuc)`n`n$ozet`nKayıt: $klasor"
exit $kod
