# Bir görevi çalıştırır: VM'i açar, Rust servisini başlatır, VM'i kapatır. Yönetici ister.
# Örnek: calistir.ps1 -Gorev "Bu tabloyu özetle" -Dosya C:\veri.csv
param(
    [Parameter(Mandatory)][string]$Gorev,
    [string[]]$Dosya = @()
)
. (Join-Path $PSScriptRoot 'vm\ortak.ps1')
Assert-Yonetici
Assert-Hazir
if (-not (Get-VM -Name $VmAdi -ErrorAction SilentlyContinue)) { throw 'VM kurulu değil. Önce vm\kur.ps1 çalıştır.' }

$klasor = Join-Path $PSScriptRoot ('gorevler\' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
New-Item -ItemType Directory -Force "$klasor\girdi", "$klasor\cikti" | Out-Null
foreach ($d in $Dosya) { Copy-Item -Recurse -Path $d -Destination "$klasor\girdi" }
Set-Content -Encoding UTF8 "$klasor\gorev.txt" $Gorev

$kod = Invoke-Gorev $klasor (Join-Path $PSScriptRoot 'ajan\ajan.py') (Join-Path $PSScriptRoot 'servis\ayar.json')
Write-Host "Kayıt: $klasor"
exit $kod
