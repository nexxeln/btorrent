# The same as vpn.sh, on Windows: a session told to use one interface never sends anything through another one, not while
# the interface is off, not after it is gone, and it comes back when the interface does.
#   powershell -ExecutionPolicy Bypass -File session\check\vpn_windows.ps1 CHECK.EXE
# CHECK.EXE is btorrent.vpn_check.main. Needs an administrator. Adds two of Windows' own loopback adapters and takes them
# away again. The machine's own network stays as it is: only routes to 10.9.9.9 and fd09::9, which nobody has, are added.
param([Parameter(Mandatory)][string]$Check)
$ErrorActionPreference = 'Stop'
$Check = (Resolve-Path $Check).Path
$work = Join-Path ([IO.Path]::GetTempPath()) ("vpn-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory $work | Out-Null
$script:failed = $false
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Text;
public static class Adapter {
  [StructLayout(LayoutKind.Sequential)] struct Info { public int size; public Guid kind; public int instance; public IntPtr reserved; }
  [DllImport("setupapi.dll", SetLastError = true)] static extern IntPtr SetupDiCreateDeviceInfoList(ref Guid kind, IntPtr window);
  [DllImport("setupapi.dll", SetLastError = true, CharSet = CharSet.Unicode)] static extern bool SetupDiCreateDeviceInfoW(IntPtr set, string name, ref Guid kind, string about, IntPtr window, int flags, ref Info info);
  [DllImport("setupapi.dll", SetLastError = true, CharSet = CharSet.Unicode)] static extern bool SetupDiSetDeviceRegistryPropertyW(IntPtr set, ref Info info, int property, byte[] value, int size);
  [DllImport("setupapi.dll", SetLastError = true)] static extern bool SetupDiCallClassInstaller(int what, IntPtr set, ref Info info);
  [DllImport("setupapi.dll", SetLastError = true)] static extern bool SetupDiDestroyDeviceInfoList(IntPtr set);
  [DllImport("newdev.dll", SetLastError = true, CharSet = CharSet.Unicode)] static extern bool UpdateDriverForPlugAndPlayDevicesW(IntPtr window, string id, string inf, int flags, out bool restart);
  static void Must(bool ok, string what) { if (!ok) throw new Exception(what + ": error 0x" + Marshal.GetLastWin32Error().ToString("x")); }
  public static void Add(string inf) {
    Guid net = new Guid("4d36e972-e325-11ce-bfc1-08002be10318");
    IntPtr set = SetupDiCreateDeviceInfoList(ref net, IntPtr.Zero);
    Info info = new Info(); info.size = Marshal.SizeOf(typeof(Info));
    try {
      Must(SetupDiCreateDeviceInfoW(set, "Net", ref net, null, IntPtr.Zero, 1, ref info), "SetupDiCreateDeviceInfo");
      byte[] id = Encoding.Unicode.GetBytes("*msloop\0\0");
      Must(SetupDiSetDeviceRegistryPropertyW(set, ref info, 1, id, id.Length), "SetupDiSetDeviceRegistryProperty");
      Must(SetupDiCallClassInstaller(0x19, set, ref info), "SetupDiCallClassInstaller");
      bool restart;
      Must(UpdateDriverForPlugAndPlayDevicesW(IntPtr.Zero, "*msloop", inf, 0, out restart), "UpdateDriverForPlugAndPlayDevices");
    } finally { SetupDiDestroyDeviceInfoList(set); }
  }
}
'@

function Loops { @(Get-NetAdapter -IncludeHidden:$false | Where-Object { $_.InterfaceDescription -like '*KM-TEST Loopback*' }) }
function Add-Loop($name) {
  $before = @(Loops | ForEach-Object InterfaceGuid)
  [Adapter]::Add("$env:windir\inf\netloop.inf")
  foreach ($i in 1..40) {
    $new = @(Loops | Where-Object { $before -notcontains $_.InterfaceGuid })
    if ($new) { break }; Start-Sleep -Milliseconds 500
  }
  if (-not $new) { throw "Windows shows no new loopback adapter" }
  $new[0] | Rename-NetAdapter -NewName $name
}
function Remove-Loop($name) {
  $a = Get-NetAdapter -Name $name -ErrorAction SilentlyContinue
  if ($a) { & pnputil /remove-device $a.PnPDeviceID | Out-Null }
}
# pktmon calls an adapter by its description, and forgets it once it is gone. So this keeps what it has seen.
$script:ids = @{}
$script:about = ''
function Learn {
  $a = Get-NetAdapter -Name vpn0 -ErrorAction SilentlyContinue
  if ($a) { $script:about = $a.InterfaceDescription }
  foreach ($g in (& pktmon list --json | Out-String | ConvertFrom-Json)) { foreach ($c in $g.Components) { $script:ids[[string]$c.Id] = $g.Group } }
}
# Addresses, a router that never answers, and routes to the far addresses. The lower metric wins.
function Set-Up($name, $n, $metric) {
  foreach ($i in 1..40) { if ((Get-NetAdapter -Name $name).Status -eq 'Up') { break }; Start-Sleep -Milliseconds 250 }
  $q = @{ InterfaceAlias = $name; ErrorAction = 'SilentlyContinue' }
  New-NetIPAddress @q -IPAddress "10.$n.0.2" -PrefixLength 24 -PolicyStore ActiveStore | Out-Null
  New-NetIPAddress @q -IPAddress "fd0$($n)::2" -PrefixLength 64 -PolicyStore ActiveStore | Out-Null
  New-NetNeighbor @q -IPAddress "10.$n.0.1" -LinkLayerAddress '02-00-00-00-00-01' -State Permanent -PolicyStore ActiveStore | Out-Null
  New-NetNeighbor @q -IPAddress "fd0$($n)::1" -LinkLayerAddress '02-00-00-00-00-01' -State Permanent -PolicyStore ActiveStore | Out-Null
  New-NetRoute @q -DestinationPrefix '10.9.9.9/32' -NextHop "10.$n.0.1" -RouteMetric $metric -PolicyStore ActiveStore | Out-Null
  New-NetRoute @q -DestinationPrefix 'fd09::9/128' -NextHop "fd0$($n)::1" -RouteMetric $metric -PolicyStore ActiveStore | Out-Null
}

# Counts what leaves in a stretch of time, by adapter. pktmon numbers adapters by itself, so they are found by address.
function Watch($seconds) {
  & pktmon start --capture --comp nics --pkt-size 128 --file-name "$work\p.etl" | Out-Null
  Start-Sleep $seconds
  & pktmon stop | Out-Null
  & pktmon etl2txt "$work\p.etl" --out "$work\p.txt" --brief | Out-Null
  Learn
  $id = '?'
  $seen = @{ vpnTcp = 0; vpnUdp = 0; vpnNear = 0; other = 0; lines = @() }
  foreach ($l in Get-Content "$work\p.txt") {
    # The adapter may be on the line before the packet.
    if ($l -match 'Packet Filter \d') { continue } # pktmon lists its own filters in the file.
    if ($l -match 'Component (\d+)') { $id = $Matches[1] }
    if ($l -notmatch '10\.9\.9\.9|fd09::9|\.1900|\.5351|\.6771|\.6881') { continue }
    $seen.lines += "$($script:ids[$id]) | $l"
    if ($script:ids[$id] -eq $script:about) {
      if ($l -notmatch '10\.9\.9\.9|fd09::9') { $seen.vpnNear++ } elseif ($l -match 'tcp|Flags') { $seen.vpnTcp++ } else { $seen.vpnUdp++ }
    } else { $seen.other++ }
  }
  $seen
}
function Step($what, $want) {
  Start-Sleep 7 # btorrent looks for new addresses every five seconds.
  $s = Watch 4
  "  $($what): $($s.vpnTcp) TCP and $($s.vpnUdp) UDP packets on vpn0 and $($s.vpnNear) to neighbours, $($s.other) on others"
  $some = $s.vpnTcp -gt 0 -and $s.vpnUdp -gt 0
  $none = $s.vpnTcp + $s.vpnUdp + $s.vpnNear -eq 0
  if ($s.other -ne 0 -or ($want -eq 'some' -and -not $some) -or ($want -eq 'none' -and -not $none)) {
    $script:failed = $true
    '  FAILED'; $s.lines | Select-Object -First 25
    Get-NetIPAddress | Format-Table InterfaceAlias, IPAddress, AddressState -AutoSize | Out-String
    Get-NetRoute | Where-Object DestinationPrefix -match '^10\.|^fd|^0\.0|^::/0' | Format-Table InterfaceAlias, DestinationPrefix, NextHop, RouteMetric -AutoSize | Out-String
  }
}
function Name-Of($alias) { (Get-NetAdapter -Name $alias).InterfaceGuid }
function Start-Check($a) { Start-Process $Check -ArgumentList $a -PassThru -NoNewWindow -RedirectStandardError "$work\said.txt" -RedirectStandardOutput "$work\out.txt" }
function Said { Get-Content "$work\said.txt" | Group-Object | ForEach-Object { "$($_.Count) $($_.Name)" } }
function Run($listen, $exits, $far) {
  $guid = Name-Of vpn0
  $listen = $listen.Replace('vpn0', $guid); $exits = $exits.Replace('vpn0', $guid)
  "== listen_interfaces=$listen outgoing_interfaces=$exits to $far"
  $p = Start-Check @("""$listen""", """$exits""", $far, '150')
  try {
    Step 'vpn0 is up' some
    Learn; Disable-NetAdapter vpn0 -Confirm:$false; Step 'vpn0 is off' none
    Enable-NetAdapter vpn0 -Confirm:$false; Set-Up vpn0 2 50; Step 'vpn0 is on again' some
    Remove-Loop vpn0; Step 'vpn0 is gone' none
  } finally { if (-not $p.HasExited) { $p.Kill(); $p.WaitForExit() } }
  Said
  # A new adapter has a new name, so the running session could not know it.
  Add-Loop vpn0; Set-Up vpn0 2 50
}

try {
  '== this machine'; (Get-CimInstance Win32_OperatingSystem | Format-List Caption, Version, BuildNumber | Out-String).Trim()
  Get-NetAdapter | Format-Table Name, InterfaceDescription, Status, ifIndex -AutoSize | Out-String
  & pktmon filter remove | Out-Null
  & pktmon filter add far4 -i 10.9.9.9 | Out-Null
  & pktmon filter add far6 -i fd09::9 | Out-Null
  foreach ($port in 1900, 5351, 6771, 6881) { & pktmon filter add "port$port" -p $port | Out-Null }
  Add-Loop net0; Set-Up net0 1 10
  Add-Loop vpn0; Set-Up vpn0 2 50
  Start-Sleep 3
  '== how pktmon numbers the adapters'; & pktmon list
  '== what btorrent sees'; & $Check names
  # net0 is the way the system prefers.
  Run '0.0.0.0:6881,[::]:6881' 'vpn0' '10.9.9.9'
  Run 'vpn0:6881' 'vpn0' '[fd09::9]'
  Run '0.0.0.0:6881' '10.2.0.2' '10.9.9.9'
  '== without the setting it takes the other way, so the watcher would have seen it'
  $p = Start-Check @("$(Name-Of net0):6881", '""', '10.9.9.9', '20')
  Start-Sleep 3; $s = Watch 5; if (-not $p.HasExited) { $p.Kill(); $p.WaitForExit() }
  "  $($s.other) packets on others"; $s.lines | Select-Object -First 5
  if ($s.other -eq 0) { $script:failed = $true; '  FAILED: the watcher sees nothing' }
} finally {
  & pktmon stop | Out-Null; & pktmon filter remove | Out-Null
  Remove-Loop vpn0; Remove-Loop net0
  Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue
}
if ($script:failed) { 'FAILED'; exit 1 }
'ok: nothing told to use vpn0 went another way'
