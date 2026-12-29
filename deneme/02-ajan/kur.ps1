# Ajanın VM'ini kurar. Yönetici ister.
$ilk = Join-Path $PSScriptRoot '..\01-hvsocket'
& (Join-Path $ilk 'kur.ps1') -VmAdi 'ajan-gorev' -Calisma (Join-Path $PSScriptRoot 'calisma') `
    -VmDosyalari (Join-Path $ilk 'vm'), (Join-Path $PSScriptRoot 'vm') -DenemeYok
exit $LASTEXITCODE
