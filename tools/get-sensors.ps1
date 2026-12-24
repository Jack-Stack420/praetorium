# Everything temperatures, fans and drive health need, in one go. Praetorium's "Set up..." button (Hardware tab,
# beside the Sensors switch) opens it; by hand, in a normal PowerShell:
#
#   powershell -ExecutionPolicy Bypass -File "<Praetorium folder>\tools\get-sensors.ps1"
#   ... -Check    only says what is there and what is missing; changes nothing
#
# 1. Installs what is missing with winget, from the makers: LibreHardwareMonitor (its library reads the sensors)
#    and the PawnIO driver (how it reaches the chips). Neither comes with Praetorium.
# 2. Runs setup-sensors.ps1 as administrator (Windows asks): it installs the read-only sensor reader.
# It never changes a hardware setting. Exit code 0: the reader is installed.
param([switch]$Check)

$ErrorActionPreference = 'Stop'
$LHM = 'LibreHardwareMonitor.LibreHardwareMonitor'
$PAWNIO = 'namazso.PawnIO'
$TASK = 'Praetorium-Sensors'

function Test-Lhm {
    [bool](Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages" -Directory -Filter "${LHM}_*" -ErrorAction SilentlyContinue |
        Where-Object { Test-Path -LiteralPath "$($_.FullName)\LibreHardwareMonitorLib.dll" })
}
function Test-PawnIO { [bool](Get-Service -Name PawnIO -ErrorAction SilentlyContinue) }
function Test-Reader {
    if (-not (Test-Path -LiteralPath "$env:ProgramFiles\Praetorium-Sensors\sensor-reader.ps1")) { return $false }
    $ErrorActionPreference = 'Continue'  # schtasks writes to the error stream when there is no such task
    & "$env:SystemRoot\System32\schtasks.exe" /query /tn $TASK 2>&1 | Out-Null
    return $LASTEXITCODE -eq 0
}
function Stop-Here($text, $code) {
    Write-Host ''
    Write-Host $text -ForegroundColor Yellow
    [void](Read-Host 'Press Enter to close this window')
    exit $code
}

if ($Check) {
    "LibreHardwareMonitor: $(if (Test-Lhm) { 'installed' } else { 'missing' })"
    "PawnIO: $(if (Test-PawnIO) { 'installed' } else { 'missing' })"
    "Sensor reader: $(if (Test-Reader) { 'installed' } else { 'missing' })"
    exit 0
}

try {
    $Host.UI.RawUI.WindowTitle = 'Praetorium: sensor setup'
    Write-Host 'Setting up temperatures, fans and drive health for Praetorium.' -ForegroundColor Cyan
    Write-Host 'Windows will ask for permission once or twice: choose Yes. To stop, close this window.'
    $setup = Join-Path $PSScriptRoot 'setup-sensors.ps1'
    if (-not (Test-Path -LiteralPath $setup)) { Stop-Here "Missing: $setup. Extract the whole Praetorium zip again." 1 }

    $parts = @(@($LHM, 'LibreHardwareMonitor', ${function:Test-Lhm}, 'https://github.com/LibreHardwareMonitor/LibreHardwareMonitor'),
        @($PAWNIO, 'PawnIO', ${function:Test-PawnIO}, 'https://pawnio.eu/'))
    foreach ($part in $parts) {
        $id, $name, $there, $page = $part
        Write-Host ''
        if (& $there) { Write-Host "$name is already installed."; continue }
        if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
            Stop-Here ("$name is needed, and Windows' own installer (winget) isn't on this PC. Get ""App Installer"" from the " +
                'Microsoft Store, then press Set up in Praetorium again.') 1
        }
        Write-Host "Installing $name from its maker ($page)..." -ForegroundColor Cyan
        # nothing is accepted for you: if its maker asks something, the question shows here
        & winget.exe install --id $id --exact --source winget
        if (-not (& $there)) {
            Stop-Here "$name wasn't installed. If it asked for a restart, restart Windows; then press Set up in Praetorium again." 1
        }
    }

    Write-Host ''
    Write-Host 'Installing the sensor reader (Windows asks for permission)...' -ForegroundColor Cyan
    $me = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    try {
        Start-Process -FilePath "$PSHOME\powershell.exe" -Verb RunAs -Wait -ArgumentList (
            "-NoProfile -ExecutionPolicy Bypass -File `"$setup`" -ForUser $me -Ask")
    } catch {
        Stop-Here 'Permission was not given, so the sensor reader was not installed. Press Set up in Praetorium to try again.' 1
    }
    if (-not (Test-Reader)) { Stop-Here 'The sensor reader was not installed. Press Set up in Praetorium to try again.' 1 }
    Write-Host 'Done. Praetorium turns the sensors on by itself now.' -ForegroundColor Green
    Start-Sleep -Seconds 3
    exit 0
} catch {
    Stop-Here "The setup stopped: $($_.Exception.Message)" 1
}
