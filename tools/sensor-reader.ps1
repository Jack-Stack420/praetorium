# Praetorium's sensor reader. Reads temperatures, fans, power and voltages with
# LibreHardwareMonitorLib and writes them to sensors.json once a second.
#
# setup-sensors.ps1 copies this next to the DLLs in C:\Program Files\Praetorium-Sensors; the
# scheduled task runs that copy, elevated. Edits here take effect only after running setup again.
#
# READ ONLY: it reads Sensor.Value and nothing else. Never add a use of a sensor's .Control,
# SetSoftware, SetDefault or any other write to the hardware. No network, no input from anywhere.
#
# It runs until its task is ended (it also stops when the process that started it goes away).
param(
    [string]$Lib = $PSScriptRoot,
    [string]$Out = "$env:ProgramData\Praetorium\sensors.json",
    [int]$Count = 0  # stop after this many writes (testing); 0 = run until ended
)

# First: this runs elevated, so modules must never load from a folder the user can write to.
$env:PSModulePath = "$PSHOME\Modules"
$ErrorActionPreference = 'Stop'

$INTERVAL_MS = 1000
$EVERY = @{ Storage = 10; Memory = 5 }  # seconds between updates; everything else every second
$TYPES = 'Temperature', 'Fan', 'Power', 'Voltage', 'Control'  # "Control" = the fan duty %, read as a number
# Drive health, from what the library already read for a drive's sensors (its SMART data): nothing more is
# asked of the drive. Only these few values; never the serial number.
$STORAGE_SENSORS = 'Life', 'Power On Hours', 'Power On Count', 'Data Written', 'Data Read'
$HEALTH_ATTRIBUTES = 5, 196, 197, 198, 241, 242  # reallocated, reallocation events, pending, uncorrectable, LBAs written / read
$DLLS = 'System.Runtime.CompilerServices.Unsafe', 'System.Buffers', 'System.Numerics.Vectors', 'System.Memory',
    'BlackSharp.Core', 'HidSharp', 'RAMSPDToolkit-NDD', 'DiskInfoToolkit', 'LibreHardwareMonitorLib'

$utf8 = New-Object System.Text.UTF8Encoding($false)
$temp = "$Out.tmp"

function Write-Readings($hardware, $errors, $state) {
    $data = [ordered]@{
        v        = 1
        time     = [Math]::Round(([DateTime]::UtcNow - [DateTime]'1970-01-01').TotalSeconds, 1)
        state    = $state
        errors   = @($errors)
        hardware = @($hardware)
    }
    [IO.File]::WriteAllText($temp, (ConvertTo-Json -InputObject $data -Depth 6 -Compress), $utf8)
    try {
        if ([IO.File]::Exists($Out)) { [IO.File]::Replace($temp, $Out, [NullString]::Value) }
        else { [IO.File]::Move($temp, $Out) }
    } catch {
        # the file is open for reading this instant: the next second's write replaces it
    }
}

function Get-Now { [Math]::Round(([DateTime]::UtcNow - [DateTime]'1970-01-01').TotalSeconds, 1) }

# Windows' own running count of reads and writes on a physical drive. Asking touches no disk.
$diskCounters = @{}
function Get-DiskTransfers($number) {
    if (-not $diskCounters.ContainsKey($number)) {
        $category = New-Object Diagnostics.PerformanceCounterCategory 'PhysicalDisk'
        foreach ($name in $category.GetInstanceNames()) {
            if ($name -match "^$number(\s|$)") {
                $diskCounters[$number] = New-Object Diagnostics.PerformanceCounter(
                    'PhysicalDisk', 'Disk Transfers/sec', $name, $true)
            }
        }
    }
    if (-not $diskCounters.ContainsKey($number)) { throw "no activity counter for drive $number" }
    return $diskCounters[$number].RawValue
}

# A hard disk is asked once at the start and after that only when something has read or written it
# since the last look, so the reader never keeps it from sleeping. If that can't be told, it is not
# asked again.
$transfersSeen = @{}
$readAt = @{}  # hardware id -> when it was last asked
function Update-HardDisk($item, $id) {
    $number = [int]$id.Substring($id.LastIndexOf('/') + 1)
    try { $transfers = Get-DiskTransfers $number } catch { $transfers = $null }
    if ($readAt.ContainsKey($id) -and ($null -eq $transfers -or $transfers -eq $transfersSeen[$id])) { return }
    $item.Update()
    $readAt[$id] = Get-Now
    # counted again, so that anything the asking itself caused doesn't look like use
    try { $transfersSeen[$id] = Get-DiskTransfers $number } catch { $transfersSeen[$id] = $transfers }
}

# A drive's health as the library holds it since its last update (no new question to the drive).
function Get-Health($item) {
    try {
        $smart = $item.Storage.Smart
        if ($null -eq $smart) { return $null }
        $raw = [ordered]@{}
        foreach ($a in $smart.SmartAttributes) {
            $number = [int]$a.Info.ID
            if ($HEALTH_ATTRIBUTES -contains $number) { $raw["$number"] = [double]$a.Attribute.RawValueULong }
        }
        return [ordered]@{ status = [string]$smart.DiskStatus; ssd = [bool]$item.Storage.IsSSD
            nvme = [bool]$item.Storage.IsNVMe; raw = $raw }
    } catch { return $null }
}

function Add-Hardware($item, $parent, $list, $due) {
    $type = [string]$item.HardwareType
    $id = [string]$item.Identifier
    # not "$every": names ignore case, so it would hide $EVERY from the sub-hardware calls below
    $seconds = if ($EVERY.ContainsKey($type)) { $EVERY[$type] } else { 1 }
    if ($due % $seconds -eq 0) {
        if ($id -like '/hdd/*') { Update-HardDisk $item $id }
        else { $item.Update(); $readAt[$id] = Get-Now }
    }
    $sensors = New-Object System.Collections.Generic.List[object]
    foreach ($s in $item.Sensors) {
        $kind = [string]$s.SensorType
        if ($TYPES -notcontains $kind -and -not ($type -eq 'Storage' -and $STORAGE_SENSORS -contains [string]$s.Name)) {
            continue
        }
        $value = $s.Value
        if ($null -ne $value -and ([float]::IsNaN($value) -or [float]::IsInfinity($value))) { $value = $null }
        if ($null -ne $value) { $value = [Math]::Round([double]$value, 3) }
        $sensors.Add(@{ type = $kind; name = [string]$s.Name; id = [string]$s.Identifier; value = $value })
    }
    $entry = [ordered]@{ type = $type; name = [string]$item.Name; id = $id
        parent = $parent; read = $readAt[$id]; sensors = $sensors.ToArray() }
    if ($type -eq 'Storage') { $entry.health = Get-Health $item }
    $list.Add($entry)
    foreach ($sub in $item.SubHardware) { Add-Hardware $sub $id $list $due }
}

$computer = $null
try {
    # Load the shipped DLLs, and answer requests for another version of one of them with the copy
    # shipped (LibreHardwareMonitor.exe does this with its .config, which PowerShell can't use).
    $loaded = @{}
    foreach ($name in $DLLS) { $loaded[$name] = [Reflection.Assembly]::LoadFrom("$Lib\$name.dll") }
    [AppDomain]::CurrentDomain.add_AssemblyResolve([ResolveEventHandler] {
            param($sender, $e)
            return $loaded[$e.Name.Split(',')[0]]
        })

    # the process that started this one (the task's conhost): when it goes, so does the reader
    $starter = $null
    try {
        $parentId = ([wmi]"Win32_Process.Handle='$PID'").ParentProcessId
        $starter = [Diagnostics.Process]::GetProcessById($parentId)
        $null = $starter.Handle
    } catch { $starter = $null }

    Write-Readings @() @() 'starting'
    $computer = New-Object LibreHardwareMonitor.Hardware.Computer
    $computer.Open()
    # one part at a time, so one that fails doesn't take the others with it
    $errors = New-Object System.Collections.Generic.List[string]
    foreach ($part in 'IsCpuEnabled', 'IsMotherboardEnabled', 'IsStorageEnabled', 'IsMemoryEnabled') {
        try { $computer.$part = $true }
        catch { $errors.Add("$part failed: $($_.Exception.GetBaseException().Message)") }
    }

    $watch = [Diagnostics.Stopwatch]::StartNew()
    $n = 0
    while ($true) {
        $started = $watch.ElapsedMilliseconds
        $list = New-Object System.Collections.Generic.List[object]
        $problems = New-Object System.Collections.Generic.List[string]
        $problems.AddRange($errors)
        foreach ($item in $computer.Hardware) {
            try { Add-Hardware $item '' $list $n }
            # the id, not the name: a name read from a memory stick can come through garbled
            catch { $problems.Add("$($item.Identifier): $($_.Exception.GetBaseException().Message)") }
        }
        Write-Readings $list.ToArray() $problems.ToArray() 'running'
        $n++
        if ($Count -and $n -ge $Count) { break }
        if ($starter -and $starter.HasExited) { break }
        Start-Sleep -Milliseconds ([Math]::Max(100, $INTERVAL_MS - ($watch.ElapsedMilliseconds - $started)))
    }
} catch {
    Write-Readings @() @($_.Exception.GetBaseException().Message) 'error'
    exit 1
} finally {
    if ($computer) { $computer.Close() }
}
