$apps = Get-StartApps | Where-Object { $_.Name -match 'Linked|Helper|LinkedIn' }
$processes = Get-CimInstance Win32_Process | Where-Object {
    $_.Name -eq 'linked-helper.exe'
}
$windows = Get-Process | Where-Object { $_.ProcessName -eq 'linked-helper' }

[pscustomobject]@{
    StartApps = $apps | Select-Object Name, AppID
    Processes = $processes | Select-Object ProcessId, Name, CommandLine
    Windows = $windows | Select-Object Id, ProcessName, MainWindowTitle, Path
} | ConvertTo-Json -Depth 5
