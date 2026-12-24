# One-time setup of Praetorium's sensor reader. Run in an ADMIN PowerShell:
#
#   powershell -ExecutionPolicy Bypass -File "<Praetorium folder>\tools\setup-sensors.ps1"
#   powershell -ExecutionPolicy Bypass -File "<Praetorium folder>\tools\setup-sensors.ps1" -Remove
#
# get-sensors.ps1 (the "Set up..." button) does everything in one go: it also installs what this needs, then runs this.
#
# It copies the LibreHardwareMonitor library and sensor-reader.ps1 to
# C:\Program Files\Praetorium-Sensors (only administrators can change them), makes
# C:\ProgramData\Praetorium for the readings (everyone can read, only administrators write) and a
# scheduled task "Praetorium-Sensors": your user only, on demand (no triggers), highest
# privileges, only while you are logged on. It does not start the task.
# It also removes the helper installed under the app's old name (its task and both folders).
#
# -Remove deletes the task and both folders (old name too). LibreHardwareMonitor and PawnIO stay installed.
# Run setup again after updating either of those or sensor-reader.ps1.
#Requires -RunAsAdministrator
# -ForUser and -Ask are what get-sensors.ps1 passes: whose reader it is, and to wait for Enter after a problem.
param([switch]$Remove, [string]$ForUser, [switch]$Ask)

$env:PSModulePath = "$PSHOME\Modules;$env:ProgramFiles\WindowsPowerShell\Modules"
$ErrorActionPreference = 'Stop'
trap {
    if ($Ask) {
        Write-Host "Nothing more was done: $($_.Exception.Message)" -ForegroundColor Yellow
        [void](Read-Host 'Press Enter to close this window')
        exit 1
    }
    break
}

$TASK = 'Praetorium-Sensors'
$CODE = "$env:ProgramFiles\Praetorium-Sensors"
$DATA = "$env:ProgramData\Praetorium"
# the names before the app was renamed
$OLD_TASK = 'LocalAIHub-Sensors'
$OLD_CODE = "$env:ProgramFiles\LocalAIHub-Sensors"
$OLD_DATA = "$env:ProgramData\LocalAIHub"
$DLLS = 'System.Runtime.CompilerServices.Unsafe', 'System.Buffers', 'System.Numerics.Vectors', 'System.Memory',
    'BlackSharp.Core', 'HidSharp', 'RAMSPDToolkit-NDD', 'DiskInfoToolkit', 'LibreHardwareMonitorLib'

$ADMINS = New-Object Security.Principal.SecurityIdentifier 'S-1-5-32-544'
$SYSTEM = New-Object Security.Principal.SecurityIdentifier 'S-1-5-18'
$USERS = New-Object Security.Principal.SecurityIdentifier 'S-1-5-32-545'

# A folder made by someone else (or a link pointing elsewhere) is not ours to fill or empty.
function Test-Folder($path) {
    if (-not (Test-Path -LiteralPath $path)) { return }
    $item = Get-Item -LiteralPath $path -Force
    $owner = (Get-Acl -LiteralPath $path).GetOwner([Security.Principal.SecurityIdentifier])
    if (-not $item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        ($owner -ne $ADMINS -and $owner -ne $SYSTEM)) {
        throw "$path already exists and was not made by this script (owner or type is wrong). Delete or rename it, then run this again."
    }
}

# Administrators and SYSTEM full control, Users read only, nothing inherited from above.
function New-LockedFolder($path) {
    Test-Folder $path
    $acl = New-Object Security.AccessControl.DirectorySecurity
    $acl.SetOwner($ADMINS)
    $acl.SetAccessRuleProtection($true, $false)
    foreach ($rule in @(@($ADMINS, 'FullControl'), @($SYSTEM, 'FullControl'), @($USERS, 'ReadAndExecute'))) {
        $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule(
                    $rule[0], $rule[1], 'ContainerInherit,ObjectInherit', 'None', 'Allow')))
    }
    if (-not (Test-Path -LiteralPath $path)) { [void][IO.Directory]::CreateDirectory($path, $acl) }
    Set-Acl -LiteralPath $path -AclObject $acl
}

function Stop-Reader($taskName, $codeDir) {
    if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $taskName
    }
    $mine = "*$codeDir\sensor-reader.ps1*"
    Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" |
        Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine -like $mine } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 1  # let it release the DLLs
}

function Remove-Helper($taskName, $codeDir, $dataDir) {
    Stop-Reader $taskName $codeDir
    if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
        "Deleted the task $taskName."
    }
    foreach ($path in $codeDir, $dataDir) {
        if (Test-Path -LiteralPath $path) {
            Test-Folder $path
            Remove-Item -LiteralPath $path -Recurse -Force
            "Deleted $path."
        }
    }
}

if ($Remove) {
    Remove-Helper $TASK $CODE $DATA
    Remove-Helper $OLD_TASK $OLD_CODE $OLD_DATA
    'Done. LibreHardwareMonitor and PawnIO are still installed.'
    return
}

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
if ($ForUser -and $ForUser -ne $identity.User.Value) {
    throw 'This was allowed with another account. The sensor reader needs your own Windows account to be an administrator.'
}
$source = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages" -Directory -Filter 'LibreHardwareMonitor.LibreHardwareMonitor_*' |
    Where-Object { Test-Path "$($_.FullName)\LibreHardwareMonitorLib.dll" } | Select-Object -First 1
if (-not $source) { throw "LibreHardwareMonitor not found under $env:LOCALAPPDATA\Microsoft\WinGet\Packages (winget install LibreHardwareMonitor.LibreHardwareMonitor)." }
$reader = Join-Path $PSScriptRoot 'sensor-reader.ps1'
$files = @($DLLS | ForEach-Object { "$($source.FullName)\$_.dll" }) + $reader
$missing = @($files | Where-Object { -not (Test-Path -LiteralPath $_) })
if ($missing) { throw "Missing: $($missing -join ', ')" }

Remove-Helper $OLD_TASK $OLD_CODE $OLD_DATA
Stop-Reader $TASK $CODE
New-LockedFolder $CODE
New-LockedFolder $DATA
Copy-Item -LiteralPath $files -Destination $CODE -Force
Get-ChildItem -LiteralPath $CODE | Unblock-File
"Copied $($files.Count) files to $CODE."

# conhost --headless: the console program gets no window, not even for a moment.
$system32 = [Environment]::SystemDirectory
$arguments = "--headless `"$system32\WindowsPowerShell\v1.0\powershell.exe`" -NoProfile -NonInteractive " +
    "-ExecutionPolicy Bypass -File `"$CODE\sensor-reader.ps1`""
$action = New-ScheduledTaskAction -Execute "$system32\conhost.exe" -Argument $arguments -WorkingDirectory $CODE
$principal = New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType Interactive -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $TASK -Action $action -Principal $principal -Settings $settings `
    -Description 'Praetorium: reads temperatures and fans (read only). Started and stopped by Praetorium.' -Force | Out-Null

# Without this only an elevated program may start the task. Your user may see, run and end it,
# but not change it. (16 = don't add any other permission for the task's user.)
$service = New-Object -ComObject Schedule.Service
$service.Connect()
$registered = $service.GetFolder('\').GetTask($TASK)  # not "$task": the same name as $TASK
$registered.SetSecurityDescriptor("D:P(A;;FA;;;BA)(A;;FA;;;SY)(A;;GRGX;;;$($identity.User.Value))", 16)

"Registered the task $TASK for $($identity.Name) (on demand, highest privileges, no triggers)."
"Task permissions: $($registered.GetSecurityDescriptor(4))"
"Done. Nothing was started."
