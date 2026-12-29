# Bir görevi çalıştırır: VM'i açar, Rust servisini başlatır, VM'i kapatır. Yönetici ister.
# Örnek: calistir.ps1 -Gorev "Bu tabloyu özetle" -Dosya C:\veri.csv
param(
    [Parameter(Mandatory)][string]$Gorev,
    [string[]]$Dosya = @()
)
$ErrorActionPreference = 'Stop'
$VmAdi = 'ajan-gorev'
$AnahtarYolu = Join-Path $PSScriptRoot 'deneme\02-ajan\calisma\anahtar.txt'

$kimlik = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $kimlik.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Bu script yönetici olarak çalıştırılmalı.'
}
$servis = Join-Path $PSScriptRoot 'servis\target\release\servis.exe'
if (-not (Test-Path $servis)) { throw "Servis derlenmemiş. 'servis' klasöründe: cargo build --release" }
if (-not (Test-Path $AnahtarYolu)) { throw 'Önce deneme\02-ajan\anahtar.ps1 ile API anahtarını kaydet.' }

$vm = Get-VM -Name $VmAdi
if (Get-VMNetworkAdapter -VM $vm) { throw 'VM ağ kartı içeriyor, durduruldu.' }
if ($vm.State -ne 'Off') { throw "'$VmAdi' zaten açık. Başka bir görev sürüyor olabilir." }
# Kayıtlı olmayan servise VM'den gelen bağlantıyı Hyper-V reddeder. 0x1389 = 5001, servis/src/main.rs ile aynı olmalı.
$servisAnahtari = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Virtualization\GuestCommunicationServices\00001389-facb-11e6-bd58-64006a7986d3'
New-Item -Path $servisAnahtari -Force | Out-Null
Set-ItemProperty -Path $servisAnahtari -Name ElementName -Value 'Ajan hvsocket'

$klasor = Join-Path $PSScriptRoot ('gorevler\' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
New-Item -ItemType Directory -Force "$klasor\girdi", "$klasor\cikti" | Out-Null
foreach ($d in $Dosya) { Copy-Item -Recurse -Path $d -Destination "$klasor\girdi" }
Set-Content -Encoding UTF8 "$klasor\gorev.txt" $Gorev

[Console]::OutputEncoding = [Text.Encoding]::UTF8
$kod = 8
Start-VM -VM $vm
try {
    & $servis $vm.Id (Join-Path $PSScriptRoot 'servis\ayar.json') $AnahtarYolu (Join-Path $PSScriptRoot 'ajan\ajan.py') $klasor
    $kod = $LASTEXITCODE
} finally {
    Stop-VM -VM $vm -Force
}
Write-Host "Kayıt: $klasor"
exit $kod
