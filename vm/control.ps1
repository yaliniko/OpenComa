# The only part that runs as administrator while OpenComa is used: starts and stops the VM.
# run.ps1 opens it through UAC. It accepts two words, "start" and "stop", over a pipe that only the given
# Windows user can open. One connection is one task: when it breaks, the VM is stopped.
# It exits when the program that owns it (the UI, or run.ps1 itself) exits.
param(
    [Parameter(Mandatory)][ValidatePattern('^opencoma-[0-9a-f]{32}$')][string]$Pipe,
    [Parameter(Mandatory)][ValidatePattern('^S-1-[0-9-]+$')][string]$User,
    [Parameter(Mandatory)][int]$Owner
)
. (Join-Path $PSScriptRoot 'common.ps1')
Assert-Administrator
$ownerProcess = Get-Process -Id $Owner
$null = $ownerProcess.Handle   # keeps the process id from being reused

$access = New-Object IO.Pipes.PipeSecurity
$network = New-Object Security.Principal.SecurityIdentifier 'S-1-5-2'
$access.AddAccessRule((New-Object IO.Pipes.PipeAccessRule $network, 'FullControl', 'Deny'))
$access.AddAccessRule((New-Object IO.Pipes.PipeAccessRule ([Security.Principal.WindowsIdentity]::GetCurrent().User), 'FullControl', 'Allow'))
$access.AddAccessRule((New-Object IO.Pipes.PipeAccessRule (New-Object Security.Principal.SecurityIdentifier $User), 'ReadWrite', 'Allow'))
$server = New-Object IO.Pipes.NamedPipeServerStream $Pipe, 'InOut', 1, 'Byte', 'Asynchronous', 4096, 4096, $access
$utf8 = New-Object Text.UTF8Encoding $false

while (-not $ownerProcess.HasExited) {
    $connection = $server.WaitForConnectionAsync()
    while (-not $connection.Wait(500)) { if ($ownerProcess.HasExited) { exit 0 } }
    $vm = $null
    try {
        $reader = New-Object IO.StreamReader $server, $utf8
        $writer = New-Object IO.StreamWriter $server, $utf8
        $writer.AutoFlush = $true
        while ($null -ne ($line = $reader.ReadLine())) {
            try {
                if ($line -eq 'start' -and -not $vm) {
                    $vm = Start-TaskVm
                    $reply = "ok $($vm.Id)"
                } elseif ($line -eq 'stop' -and $vm) {
                    Stop-VM -VM $vm -Force
                    $vm = $null
                    $reply = 'ok'
                } else { $reply = 'error Unexpected request.' }
            } catch { $reply = 'error ' + ($_.Exception.Message -replace '\s+', ' ') }
            $writer.WriteLine($reply)
        }
    } catch [IO.IOException] {
        # The other side is gone; the VM is stopped below.
    } finally {
        if ($vm) { Stop-VM -VM $vm -Force -ErrorAction Continue }
        $server.Disconnect()
    }
}
