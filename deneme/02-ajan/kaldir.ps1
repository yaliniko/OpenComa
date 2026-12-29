# Ajanın VM'ini, görev kayıtlarını ve kayıtlı API anahtarını siler. Yönetici ister.
& (Join-Path $PSScriptRoot '..\01-hvsocket\kaldir.ps1') -VmAdi 'ajan-gorev' -Calisma (Join-Path $PSScriptRoot 'calisma')
exit $LASTEXITCODE
