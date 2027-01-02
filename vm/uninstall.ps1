# Deletes the VM and its disk; does not touch the API key or the task records. Needs administrator rights.
. (Join-Path $PSScriptRoot 'common.ps1')
Assert-Administrator
$vm = Get-VM -Name $VmName -ErrorAction SilentlyContinue
# The disk may be outside $Work if the VM was installed by an older version.
$disks = @(if ($vm) { Get-VMHardDiskDrive -VM $vm | ForEach-Object { $_.Path } })
Write-Host "To be deleted: the VM '$VmName' and the folder $Work. This cannot be undone."
foreach ($disk in $disks) { Write-Host "Disk: $disk" }
if ((Read-Host "Type 'delete' to confirm") -ne 'delete') { Write-Host 'Cancelled.'; exit 1 }
if ($vm) {
    if ($vm.State -ne 'Off') { Stop-VM -VM $vm -TurnOff -Force }
    Remove-VM -VM $vm -Force
}
foreach ($disk in $disks) { if (Test-Path -LiteralPath $disk) { Remove-Item -Force -LiteralPath $disk } }
if (Test-Path $Work) { Remove-Item -Recurse -Force $Work }
Write-Host 'Deleted.'
