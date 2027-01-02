# Jeden worker My Machines dla OGameBOT: zawsze ogamebot-pc.
# Jak proces zyje, ale Cursor go nie widzi — restart. Inne workery tego folderu sa zamykane.
# Auth: CURSOR_API_KEY albo %USERPROFILE%\.cursor\worker-api-key

$ErrorActionPreference = "Stop"

$AgentRoot = Join-Path $env:LOCALAPPDATA "cursor-agent"
$RepoDir = "C:\Users\panko\Desktop\OGameBOT"
$WorkerName = "ogamebot-pc"
$DataDir = Join-Path $env:USERPROFILE ".cursor\worker-data\ogamebot-pc"
$LogDir = Join-Path $env:USERPROFILE ".cursor\logs"
$LogFile = Join-Path $LogDir "ogamebot-worker.log"
$ErrFile = Join-Path $LogDir "ogamebot-worker.err.log"
$OutFile = Join-Path $LogDir "ogamebot-worker.out.log"
$KeyFile = Join-Path $env:USERPROFILE ".cursor\worker-api-key"

function Write-Log([string]$msg) {
    $line = "[{0}] {1}" -f (Get-Date -Format o), $msg
    [System.IO.File]::AppendAllText($LogFile, $line + [Environment]::NewLine, [System.Text.UTF8Encoding]::new($false))
}

function Parse-VersionString([string]$versionString) {
    $datePart = $versionString.Split("-")[0]
    $parts = $datePart.Split(".")
    if ($parts.Length -ne 3) { throw "Invalid version format: $versionString" }
    return [int]($parts[0] + $parts[1].PadLeft(2, "0") + $parts[2].PadLeft(2, "0"))
}

function Get-WorkerApiKey {
    if ($env:CURSOR_API_KEY -and $env:CURSOR_API_KEY.Trim().Length -gt 0) {
        return $env:CURSOR_API_KEY.Trim()
    }
    if (Test-Path $KeyFile) {
        $fromFile = Get-Content -Path $KeyFile -Raw -ErrorAction SilentlyContinue
        if ($fromFile) {
            $line = ($fromFile -split "`r?`n" | Where-Object { $_.Trim().Length -gt 0 } | Select-Object -First 1)
            if ($line) { return $line.Trim() }
        }
    }
    $procs = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object {
            $_.CommandLine -and
            $_.CommandLine -match "worker start" -and
            $_.CommandLine -match "--api-key\s+(\S+)"
        }
    foreach ($p in $procs) {
        if ($p.CommandLine -match "--api-key\s+(\S+)") {
            $key = $Matches[1].Trim('"')
            if ($key.Length -gt 10) {
                $dir = Split-Path -Parent $KeyFile
                if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
                Set-Content -Path $KeyFile -Value $key -Encoding ascii -NoNewline
                Write-Log "Zapisano worker-api-key z dzialajacego procesu Cursor."
                return $key
            }
        }
    }
    return $null
}

function Get-LatestAgentCli {
    $versionDir = Get-ChildItem -Path (Join-Path $AgentRoot "versions") -Directory -ErrorAction Stop |
        Where-Object { $_.Name -match "^\d{4}\.\d{1,2}\.\d{1,2}(-\d{2}-\d{2}-\d{2})?-[a-f0-9]+$" } |
        Sort-Object { Parse-VersionString $_.Name } -Descending |
        Select-Object -First 1
    if (-not $versionDir) { throw "Brak wersji cursor-agent w $AgentRoot\versions" }
    $nodePath = Join-Path $versionDir.FullName "node.exe"
    $indexPath = Join-Path $versionDir.FullName "index.js"
    if (-not (Test-Path $nodePath) -or -not (Test-Path $indexPath)) {
        throw "Brak node.exe/index.js w $($versionDir.FullName)"
    }
    return @{
        Version = $versionDir.Name
        Node = $nodePath
        Index = $indexPath
    }
}

function Get-NamedWorkerProcesses {
    @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object {
            $_.CommandLine -and
            $_.CommandLine -match "worker start" -and
            $_.CommandLine -match [regex]::Escape($WorkerName)
        })
}

function Stop-ForeignWorkersForRepo {
    $foreign = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object {
            $_.CommandLine -and
            $_.CommandLine -match "worker start" -and
            $_.CommandLine -match [regex]::Escape($RepoDir) -and
            $_.CommandLine -notmatch [regex]::Escape($WorkerName)
        }
    foreach ($p in @($foreign)) {
        Write-Log ("Zatrzymuje obcy worker tego folderu (PID {0})." -f $p.ProcessId)
        Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
    }
}

function Stop-NamedWorkerProcesses([string]$reason) {
    foreach ($p in @(Get-NamedWorkerProcesses)) {
        Write-Log ("Zatrzymuje {0} (PID {1}): {2}" -f $WorkerName, $p.ProcessId, $reason)
        Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
    }
}

function Test-WorkerHttps([int]$processId) {
    $conns = Get-NetTCPConnection -OwningProcess $processId -ErrorAction SilentlyContinue |
        Where-Object { $_.State -eq "Established" -and $_.RemotePort -eq 443 }
    return [bool]$conns
}

function Test-WorkerVisibleOnline([string]$apiKey, [string]$nodePath, [string]$indexPath) {
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $raw = & $nodePath $indexPath --api-key $apiKey worker --name $WorkerName --worker-dir $RepoDir --data-dir $DataDir debug 2>&1
        $text = ($raw | ForEach-Object { "$_" }) -join "`n"
    } catch {
        Write-Log ("Debug workera nieudany: {0}" -f $_.Exception.Message)
        return $null
    } finally {
        $ErrorActionPreference = $prev
    }
    $idx = $text.IndexOf("Visibility")
    if ($idx -lt 0) {
        Write-Log "Debug workera bez sekcji Visibility."
        return $null
    }
    $vis = $text.Substring($idx)
    return [bool]($vis -match [regex]::Escape($WorkerName))
}

function Start-NamedWorker([string]$apiKey, $cli) {
    Write-Log ("Start workera '{0}' (wersja {1}) dla {2}" -f $WorkerName, $cli.Version, $RepoDir)
    $argList = @(
        $cli.Index,
        "--api-key", $apiKey,
        "worker", "start",
        "--name", $WorkerName,
        "--worker-dir", $RepoDir,
        "--data-dir", $DataDir,
        "--idle-release-timeout", "0"
    )
    $proc = Start-Process `
        -FilePath $cli.Node `
        -ArgumentList $argList `
        -WorkingDirectory $RepoDir `
        -WindowStyle Hidden `
        -RedirectStandardOutput $OutFile `
        -RedirectStandardError $ErrFile `
        -PassThru
    Write-Log ("Worker uruchomiony bez okna, PID {0}" -f $proc.Id)
    return $proc
}

if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}
if (-not (Test-Path $DataDir)) {
    New-Item -ItemType Directory -Path $DataDir -Force | Out-Null
}

Stop-ForeignWorkersForRepo

$apiKey = Get-WorkerApiKey
if (-not $apiKey) {
    Write-Log "Brak auth: CURSOR_API_KEY albo plik $KeyFile."
    throw "Brak klucza API dla worker mode."
}

$cli = Get-LatestAgentCli
$named = @(Get-NamedWorkerProcesses)

if ($named.Count -gt 1) {
    Write-Log ("Za duzo procesow {0}: {1}. Zostawiam jeden." -f $WorkerName, $named.Count)
    $keep = $named[0].ProcessId
    foreach ($p in $named) {
        if ($p.ProcessId -ne $keep) {
            Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
        }
    }
    $named = @(Get-NamedWorkerProcesses)
}

if ($named.Count -eq 1) {
    $pidNow = [int]$named[0].ProcessId
    $visible = Test-WorkerVisibleOnline $apiKey $cli.Node $cli.Index
    $https = Test-WorkerHttps $pidNow
    if ($visible -eq $true) {
        Write-Log ("Worker online (PID {0}). Pomijam start." -f $pidNow)
        exit 0
    }
    if ($visible -eq $null -and $https) {
        Write-Log ("Debug niedostepny, ale PID {0} ma HTTPS. Zostawiam." -f $pidNow)
        exit 0
    }
    Stop-NamedWorkerProcesses "offline albo niewidoczny w Cursor"
    Start-Sleep -Seconds 1
}

$started = Start-NamedWorker $apiKey $cli
Start-Sleep -Seconds 6
$visibleAfter = Test-WorkerVisibleOnline $apiKey $cli.Node $cli.Index
if ($visibleAfter -eq $true) {
    Write-Log ("Worker online po starcie (PID {0})." -f $started.Id)
} else {
    Write-Log ("Worker wystartowal (PID {0}), ale Cursor jeszcze go nie widzi." -f $started.Id)
}
