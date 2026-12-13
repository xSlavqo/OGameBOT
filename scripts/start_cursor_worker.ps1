# Start My Machines workera ogamebot-pc (OGameBOT). Bez okna.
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

function Stop-ForeignWorkersForRepo {
    $repoNorm = $RepoDir.Replace("\", "\\")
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

if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}
if (-not (Test-Path $DataDir)) {
    New-Item -ItemType Directory -Path $DataDir -Force | Out-Null
}

Stop-ForeignWorkersForRepo

$existing = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object {
        $_.CommandLine -and
        $_.CommandLine -match "worker start" -and
        $_.CommandLine -match [regex]::Escape($WorkerName)
    }

if ($existing) {
    Write-Log ("Worker juz dziala (PID {0}). Pomijam start." -f $existing.ProcessId)
    exit 0
}

$apiKey = Get-WorkerApiKey
if (-not $apiKey) {
    Write-Log "Brak auth: CURSOR_API_KEY albo plik $KeyFile."
    throw "Brak klucza API dla worker mode."
}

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

Write-Log ("Start workera '{0}' (wersja {1}) dla {2}" -f $WorkerName, $versionDir.Name, $RepoDir)

$argList = @(
    $indexPath,
    "--api-key", $apiKey,
    "worker", "start",
    "--name", $WorkerName,
    "--worker-dir", $RepoDir,
    "--data-dir", $DataDir,
    "--idle-release-timeout", "0"
)

$proc = Start-Process `
    -FilePath $nodePath `
    -ArgumentList $argList `
    -WorkingDirectory $RepoDir `
    -WindowStyle Hidden `
    -RedirectStandardOutput $OutFile `
    -RedirectStandardError $ErrFile `
    -PassThru

Write-Log ("Worker uruchomiony bez okna, PID {0}" -f $proc.Id)
