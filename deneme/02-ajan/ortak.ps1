$Ilk = Join-Path $PSScriptRoot '..\01-hvsocket'
$VmAdi = 'ajan-gorev'
$Calisma = Join-Path $PSScriptRoot 'calisma'

# ayarlar.ps1 HvSoket yüklüyse yeniden derlemez; bu yüzden ikisi önce birlikte derlenir.
if (-not ("Gecit" -as [type])) {
    Add-Type -Path (Join-Path $Ilk "HvSoket.cs"), (Join-Path $PSScriptRoot "Gecit.cs") -ReferencedAssemblies System.Net.Http, System.Web.Extensions
}
. (Join-Path $Ilk "ayarlar.ps1")
$AnahtarYolu = Join-Path $PSScriptRoot 'calisma\anahtar.txt'

function New-Gecit([string]$Gorev, $Ayar, [string]$Anahtar) {
    $g = New-Object Gecit
    $g.Adres = $Ayar.adres; $g.Model = $Ayar.model; $g.Anahtar = $Anahtar; $g.Gorev = $Gorev
    $g.GirisUsd1m = $Ayar.giris_usd_1m; $g.CikisUsd1m = $Ayar.cikis_usd_1m; $g.CevapToken = $Ayar.cevap_token
    $g.SureLimitiSn = 60 * $Ayar.limitler.sure_dk; $g.AdimLimiti = $Ayar.limitler.adim; $g.HarcamaLimiti = $Ayar.limitler.harcama_usd
    $g.AjanKodu = Get-Content -Raw -Encoding UTF8 (Join-Path $PSScriptRoot 'ajan.py')
    $g
}
