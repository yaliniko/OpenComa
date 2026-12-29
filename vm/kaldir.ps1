# VM'i ve diskini siler; API anahtarına ve görev kayıtlarına dokunmaz. Yönetici ister.
. (Join-Path $PSScriptRoot 'ortak.ps1')
Assert-Yonetici
Write-Host "Silinecek: '$VmAdi' VM'i ve $Calisma klasörü. Geri alınamaz."
if ((Read-Host "Onaylamak için 'sil' yaz") -ne 'sil') { Write-Host 'Vazgeçildi.'; exit 1 }
$vm = Get-VM -Name $VmAdi -ErrorAction SilentlyContinue
if ($vm) {
    if ($vm.State -ne 'Off') { Stop-VM -VM $vm -TurnOff -Force }
    Remove-VM -VM $vm -Force
}
if (Test-Path $Calisma) { Remove-Item -Recurse -Force $Calisma }
Write-Host 'Silindi.'
