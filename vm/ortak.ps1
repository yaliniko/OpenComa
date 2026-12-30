# calistir.ps1 ve vm/ altındaki script'lerin paylaştığı değerler ve işlevler.
$ErrorActionPreference = 'Stop'
$Kok = Split-Path $PSScriptRoot
$VmAdi = 'opencoma'
$Calisma = Join-Path $PSScriptRoot 'calisma'
$AnahtarYolu = Join-Path $Kok 'gizli\anahtar.txt'
$Servis = Join-Path $Kok 'servis\target\release\servis.exe'
$KuralYolu = Join-Path $Kok 'kurallar.json'
# OPENCOMA_JSON=1: çıktıyı ekran/ arayüzü okur. Hata metinleri de dahil her şey UTF-8 gider.
$JsonModu = $env:OPENCOMA_JSON -eq '1'
if ($JsonModu) { [Console]::OutputEncoding = [Text.Encoding]::UTF8 }

# Out-Host uzun satırları bölebilir; JSON modunda her olay tek satır kalmalı. Çıkış kodu $LASTEXITCODE'da.
function Invoke-Servis {
    if ($JsonModu) { & $Servis @args | ForEach-Object { [Console]::Out.WriteLine($_) } }
    else { & $Servis @args | Out-Host }
}

function Assert-Yonetici {
    $kimlik = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    if (-not $kimlik.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Bu script yönetici olarak çalıştırılmalı.'
    }
}

function Assert-Hazir {
    if (-not (Test-Path $Servis)) { throw "Servis derlenmemiş. 'servis' klasöründe: cargo build --release" }
    if (-not (Test-Path $AnahtarYolu)) { throw 'Önce anahtar.ps1 ile API anahtarını kaydet.' }
}

function Register-Servis {
    # Kayıtlı olmayan servise VM'den gelen bağlantıyı Hyper-V reddeder. 0x1389 = 5001, servis/src/main.rs ile aynı olmalı.
    $yol = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Virtualization\GuestCommunicationServices\00001389-facb-11e6-bd58-64006a7986d3'
    New-Item -Path $yol -Force | Out-Null
    Set-ItemProperty -Path $yol -Name ElementName -Value 'Ajan hvsocket'
}

# VM'i açar, servisi görev bitene kadar çalıştırır, VM'i kapatır. Servisin çıkış kodunu döndürür.
function Invoke-Gorev([string]$Klasor, [string]$Ajan, [string]$Kurallar) {
    Invoke-Servis $Kurallar
    if ($LASTEXITCODE) { throw 'Kural dosyası geçersiz, görev başlatılmadı.' }
    $vm = Get-VM -Name $VmAdi
    if (Get-VMNetworkAdapter -VM $vm) { throw 'VM ağ kartı içeriyor, durduruldu.' }
    if ($vm.State -ne 'Off') { throw "'$VmAdi' zaten açık. Başka bir görev sürüyor olabilir." }
    Register-Servis
    [Console]::OutputEncoding = [Text.Encoding]::UTF8
    $kod = 8
    Start-VM -VM $vm
    try {
        Invoke-Servis $vm.Id (Join-Path $Kok 'servis\ayar.json') $Kurallar $AnahtarYolu $Ajan $Klasor
        $kod = $LASTEXITCODE
    } finally {
        Stop-VM -VM $vm -Force
    }
    $kod
}
