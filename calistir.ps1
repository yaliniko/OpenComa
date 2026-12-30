# Bir görevi çalıştırır: VM'i açar, Rust servisini başlatır, VM'i kapatır. Yönetici ister.
# Örnek: calistir.ps1 -Gorev "Bu tabloyu özetle" -Dosya C:\veri.csv
# -IstekDosyasi: görevi ve dosyaları {"gorev": "...", "dosyalar": [...]} biçimindeki UTF-8 dosyadan alır
# (arayüz kullanır; metin komut satırından geçmez).
[CmdletBinding(DefaultParameterSetName = 'Metin')]
param(
    [Parameter(Mandatory, ParameterSetName = 'Metin')][string]$Gorev,
    [Parameter(ParameterSetName = 'Metin')][string[]]$Dosya = @(),
    [Parameter(Mandatory, ParameterSetName = 'Istek')][string]$IstekDosyasi
)
. (Join-Path $PSScriptRoot 'vm\ortak.ps1')
Assert-Yonetici
Assert-Hazir
if (-not (Get-VM -Name $VmAdi -ErrorAction SilentlyContinue)) { throw 'VM kurulu değil. Önce vm\kur.ps1 çalıştır.' }

# Aynı saniyede başlayan iki görev aynı klasörü paylaşmasın.
do {
    $klasor = Join-Path $PSScriptRoot ('gorevler\' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    $dolu = Test-Path -LiteralPath $klasor
    if ($dolu) { Start-Sleep -Milliseconds 200 }
} while ($dolu)
New-Item -ItemType Directory -Force "$klasor\girdi", "$klasor\cikti" | Out-Null
if ($IstekDosyasi) {
    $istek = Get-Content -Raw -Encoding UTF8 -LiteralPath $IstekDosyasi | ConvertFrom-Json
    $Gorev = $istek.gorev
    # -LiteralPath: addaki [ ] gibi karakterler joker sayılmasın.
    foreach ($d in $istek.dosyalar) { Copy-Item -Recurse -LiteralPath $d -Destination "$klasor\girdi" }
}
foreach ($d in $Dosya) { Copy-Item -Recurse -Path $d -Destination "$klasor\girdi" }
Set-Content -Encoding UTF8 "$klasor\gorev.txt" $Gorev

$kod = Invoke-Gorev $klasor (Join-Path $PSScriptRoot 'ajan\ajan.py') $KuralYolu
Write-Host "Kayıt: $klasor"
exit $kod
