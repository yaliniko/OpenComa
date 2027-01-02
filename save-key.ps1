# Stores the API key so that only this Windows user can decrypt it (DPAPI).
$ErrorActionPreference = 'Stop'
$path = Join-Path $PSScriptRoot 'secrets\api-key.txt'
New-Item -ItemType Directory -Force (Split-Path $path) | Out-Null
Write-Host 'To paste, RIGHT-CLICK the window (Ctrl+V does not work in some windows), then press Enter.'
$entered = Read-Host 'API key (not shown while typing)' -AsSecureString
$key = (New-Object Net.NetworkCredential '', $entered).Password.Trim()
# Ctrl+V may leave an invisible character instead of the key.
if ($key -notmatch '^[\x21-\x7E]{20,}$') {
    throw "The key was not pasted correctly (got $($key.Length) characters). Nothing was saved, try again."
}
ConvertTo-SecureString $key -AsPlainText -Force | ConvertFrom-SecureString | Set-Content -Encoding ASCII $path
Write-Host "Saved the $($key.Length)-character key, encrypted: $path"
