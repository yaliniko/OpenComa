# API anahtarını yalnızca bu Windows kullanıcısının çözebileceği biçimde (DPAPI) saklar.
$ErrorActionPreference = 'Stop'
$yol = Join-Path $PSScriptRoot 'calisma\anahtar.txt'
New-Item -ItemType Directory -Force (Split-Path $yol) | Out-Null
Write-Host 'Yapıştırmak için pencereye SAĞ TIKLA (Ctrl+V bazı pencerelerde çalışmaz), sonra Enter.'
$giris = Read-Host 'API anahtarı (yazarken görünmez)' -AsSecureString
$anahtar = (New-Object Net.NetworkCredential '', $giris).Password.Trim()
# Ctrl+V anahtar yerine görünmez bir karakter bırakabilir.
if ($anahtar -notmatch '^[\x21-\x7E]{20,}$') {
    throw "Anahtar doğru yapıştırılmadı ($($anahtar.Length) karakter alındı). Hiçbir şey kaydedilmedi, yeniden dene."
}
ConvertTo-SecureString $anahtar -AsPlainText -Force | ConvertFrom-SecureString | Set-Content -Encoding ASCII $yol
Write-Host "$($anahtar.Length) karakterlik anahtar şifreli kaydedildi: $yol"
