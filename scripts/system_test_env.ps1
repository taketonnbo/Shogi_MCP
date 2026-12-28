<#
.SYNOPSIS
    Shogi_MCP システムテスト安全実行環境スクリプト (system_test_env.ps1)

.DESCRIPTION
    Windows 実環境上で Shogi_MCP のシステムテストを安全かつ再現可能に実行するため、以下を一貫管理します:
      - Status: 排他退避ロック状態・既存プロセス・MCP ポート (既定 8765) の空き状況確認
      - Setup: 排他ロック取得、ポート・プロセス競合検知、%APPDATA%\Shogi_MCP\ および QSettings の
               SHA-256 記録付きバックアップ退避、クリーン起動環境準備、任意の .kif フィクスチャ自動生成
      - Teardown: テスト用プロセス安全終了 (shogi-mcp / shogi-mcp-engine / shogi-mcp-bridge)、
                  孤立プロセス 0 件確認、ログ回収・errors_summary.txt 生成、
                  %APPDATA%\Shogi_MCP\ および QSettings の SHA-256 検証付き完全復元、ロック解放
      - Restore: 異常中断・ロック破損時のバックアップマニフェストからの安全復旧
      - GenerateFixtures: .agent_logs/system_tests/fixtures/ へのテスト用 .kif フィクスチャ自動生成
    Windows PowerShell 5.1 準拠で実装されています。

.PARAMETER Action
    実行アクション: Status | Setup | Teardown | Restore | GenerateFixtures

.PARAMETER RunId
    実行 ID（既定: yyyyMMdd_HHmmss。Teardown / Restore 時は省略するとロックから自動解決）

.PARAMETER AppDataRoot
    %APPDATA% ルートの差し替えパス（省略時は現在のユーザーの ApplicationData。単体テスト用）

.PARAMETER StateRoot
    バックアップ・ロック・テストログ・フィクスチャのルートディレクトリ（既定: <RepoRoot>\.agent_logs\system_tests）

.PARAMETER RepoRoot
    リポジトリルートパス（省略時は本スクリプトの親ディレクトリ）

.PARAMETER ExePath
    起動対象の Shogi_MCP 実行ファイルパス（省略時は .venv\Scripts\shogi-mcp.exe 等を自動探索）

.PARAMETER AppArgs
    起動時に渡す追加コマンドライン引数

.PARAMETER Port
    内蔵 MCP サーバの検査対象ポート番号（既定: 8765）

.PARAMETER QSettingsRegistryPath
    退避・復元対象の QSettings レジストリキーパス（既定: HKCU:\Software\Shogi_MCP\Shogi_MCP）

.PARAMETER BackupDir
    Restore 時に明示指定するバックアップディレクトリパス（省略時はロックファイルまたは最新バックアップを使用）

.PARAMETER SkipProcessCheck
    Shogi_MCP 関連プロセスの検知および終了処理をスキップする（単体テスト用）

.PARAMETER SkipPortCheck
    MCP ポート使用状況チェックをスキップする（単体テスト用）

.PARAMETER SkipQSettings
    QSettings レジストリキーの退避・復元をスキップする（単体テスト用）

.PARAMETER SkipLaunch
    Setup 時のアプリ起動をスキップする（windows-mcp の App(mode="launch_executable") 連携用）

.PARAMETER GenerateFixtures
    Setup 実行時にテスト用 .kif フィクスチャ生成も同時実行する

.PARAMETER CleanFixtures
    フィクスチャ生成時に既存フィクスチャディレクトリを削除してクリーン再生成する

.PARAMETER Json
    実行結果を構造化 JSON として標準出力へ出力する
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("Status", "Setup", "Teardown", "Restore", "GenerateFixtures")]
    [string]$Action,

    [string]$RunId = "",
    [string]$AppDataRoot = "",
    [string]$StateRoot = "",
    [string]$RepoRoot = "",
    [string]$ExePath = "",
    [string[]]$AppArgs = @(),
    [ValidateRange(1, 65535)]
    [int]$Port = 8765,
    [string]$QSettingsRegistryPath = "HKCU:\Software\Shogi_MCP\Shogi_MCP",
    [string]$BackupDir = "",
    [switch]$SkipProcessCheck,
    [switch]$SkipPortCheck,
    [switch]$SkipQSettings,
    [switch]$SkipLaunch,
    [switch]$GenerateFixtures,
    [switch]$CleanFixtures,
    [switch]$Json
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $OutputEncoding = [System.Text.Encoding]::UTF8
}
catch {
    # 非対話環境で Console が利用できない場合は無視
}

$script:TargetFolderNames = @("Shogi_MCP")
$script:ExactProcessNames = @("shogi-mcp", "shogi-mcp-engine", "shogi-mcp-bridge")
$script:MaxKifFileBytes = 2 * 1024 * 1024

function Resolve-FullPath {
    param(
        [Parameter(Mandatory = $true)][string]$Path
    )
    return $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path)
}

function Write-Utf8NoBomFile {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$Content
    )
    $resolvedPath = Resolve-FullPath -Path $Path
    $parentDir = Split-Path -Parent $resolvedPath
    if (-not [string]::IsNullOrWhiteSpace($parentDir) -and -not (Test-Path -LiteralPath $parentDir)) {
        [void](New-Item -ItemType Directory -Path $parentDir -Force)
    }
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($resolvedPath, $Content, $utf8NoBom)
}

function Try-CreateNewLockFile {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$Content
    )
    $resolvedPath = Resolve-FullPath -Path $Path
    $parentDir = Split-Path -Parent $resolvedPath
    if (-not [string]::IsNullOrWhiteSpace($parentDir) -and -not (Test-Path -LiteralPath $parentDir)) {
        [void](New-Item -ItemType Directory -Path $parentDir -Force)
    }
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    $bytes = $utf8NoBom.GetBytes($Content)
    $stream = $null
    try {
        $stream = [System.IO.File]::Open(
            $resolvedPath,
            [System.IO.FileMode]::CreateNew,
            [System.IO.FileAccess]::Write,
            [System.IO.FileShare]::None
        )
        $stream.Write($bytes, 0, $bytes.Length)
        $stream.Flush()
        return $true
    }
    catch [System.IO.IOException] {
        return $false
    }
    finally {
        if ($null -ne $stream) {
            $stream.Dispose()
        }
    }
}

function Read-JsonFile {
    param(
        [Parameter(Mandatory = $true)][string]$Path
    )
    $resolvedPath = Resolve-FullPath -Path $Path
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    $text = [System.IO.File]::ReadAllText($resolvedPath, $utf8)
    return ($text | ConvertFrom-Json)
}

function Get-OptionalPropertyValue {
    param(
        [object]$InputObject,
        [Parameter(Mandatory = $true)][string]$PropertyName,
        [object]$DefaultValue = $null
    )
    if ($null -eq $InputObject) {
        return $DefaultValue
    }
    if ($InputObject -is [System.Collections.IDictionary]) {
        if ($InputObject.Contains($PropertyName)) {
            return $InputObject[$PropertyName]
        }
        return $DefaultValue
    }
    $prop = $InputObject.PSObject.Properties[$PropertyName]
    if ($null -ne $prop) {
        return $prop.Value
    }
    return $DefaultValue
}

function Try-ReadLockFile {
    param(
        [Parameter(Mandatory = $true)][string]$Path
    )
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        return [ordered]@{
            exists    = $false
            corrupted = $false
            data      = $null
            error     = $null
        }
    }
    try {
        $data = Read-JsonFile -Path $Path
        if ($null -eq $data) {
            return [ordered]@{
                exists    = $true
                corrupted = $true
                data      = $null
                error     = "ロックファイルの内容が空です。"
            }
        }
        return [ordered]@{
            exists    = $true
            corrupted = $false
            data      = $data
            error     = $null
        }
    }
    catch {
        return [ordered]@{
            exists    = $true
            corrupted = $true
            data      = $null
            error     = $_.Exception.Message
        }
    }
}

function Test-ValidRunId {
    param(
        [Parameter(Mandatory = $true)][string]$Value
    )
    if ([string]::IsNullOrWhiteSpace($Value)) {
        return $false
    }
    if ($Value -eq "." -or $Value -eq ".." -or $Value.Contains("..")) {
        return $false
    }
    if ($Value.IndexOfAny([char[]]@('\', '/')) -ge 0) {
        return $false
    }
    $invalidChars = [System.IO.Path]::GetInvalidFileNameChars()
    if ($Value.IndexOfAny($invalidChars) -ge 0) {
        return $false
    }
    return $true
}

function Get-FileSha256Hex {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath
    )
    $sha256 = [System.Security.Cryptography.SHA256]::Create()
    $stream = $null
    try {
        $stream = [System.IO.File]::OpenRead($FilePath)
        $hashBytes = $sha256.ComputeHash($stream)
        return ([System.BitConverter]::ToString($hashBytes) -replace "-", "").ToLowerInvariant()
    }
    finally {
        if ($null -ne $stream) {
            $stream.Dispose()
        }
        $sha256.Dispose()
    }
}

function Get-RelativePathNormalized {
    param(
        [Parameter(Mandatory = $true)][string]$BaseDir,
        [Parameter(Mandatory = $true)][string]$TargetPath
    )
    $baseNormalized = $BaseDir.TrimEnd('\', '/') + [System.IO.Path]::DirectorySeparatorChar
    if ($TargetPath.StartsWith($baseNormalized, [System.StringComparison]::OrdinalIgnoreCase)) {
        return $TargetPath.Substring($baseNormalized.Length).Replace('\', '/')
    }
    throw "パス '$TargetPath' は基準ディレクトリ '$BaseDir' 配下ではありません。"
}

function Read-LogLinesShared {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath
    )
    $lines = New-Object System.Collections.Generic.List[string]
    $stream = $null
    $reader = $null
    try {
        $stream = [System.IO.File]::Open(
            $FilePath,
            [System.IO.FileMode]::Open,
            [System.IO.FileAccess]::Read,
            ([System.IO.FileShare]::ReadWrite -bor [System.IO.FileShare]::Delete)
        )
        $reader = New-Object System.IO.StreamReader($stream, [System.Text.Encoding]::UTF8, $true)
        while (-not $reader.EndOfStream) {
            $lines.Add($reader.ReadLine())
        }
    }
    finally {
        if ($null -ne $reader) {
            $reader.Dispose()
        }
        elseif ($null -ne $stream) {
            $stream.Dispose()
        }
    }
    return $lines.ToArray()
}

function Get-UniqueDestinationPath {
    param(
        [Parameter(Mandatory = $true)][string]$Directory,
        [Parameter(Mandatory = $true)][string]$FileName
    )
    $candidate = Join-Path $Directory $FileName
    if (-not (Test-Path -LiteralPath $candidate)) {
        return $candidate
    }
    $baseName = [System.IO.Path]::GetFileNameWithoutExtension($FileName)
    $ext = [System.IO.Path]::GetExtension($FileName)
    $suffix = 2
    while ($true) {
        $candidate = Join-Path $Directory "${baseName}_${suffix}${ext}"
        if (-not (Test-Path -LiteralPath $candidate)) {
            return $candidate
        }
        $suffix++
    }
}

function Write-ResultAndExit {
    param(
        [Parameter(Mandatory = $true)][System.Collections.IDictionary]$Payload,
        [Parameter(Mandatory = $true)][int]$ExitCode
    )
    if ($Json) {
        $jsonText = ConvertTo-Json -InputObject $Payload -Depth 12
        Write-Output $jsonText
    }
    else {
        $statusLabel = if ($ExitCode -eq 0) { "OK" } else { "ERROR" }
        Write-Output "[$statusLabel] Action=$($Payload['action']) Message=$($Payload['message'])"
    }
    exit $ExitCode
}

function Get-RunningShogiProcesses {
    $results = New-Object System.Collections.Generic.List[object]
    $seenPids = New-Object 'System.Collections.Generic.HashSet[int]'
    $selfPid = $PID

    foreach ($name in $script:ExactProcessNames) {
        $procs = @(Get-Process -Name $name -ErrorAction SilentlyContinue)
        foreach ($p in $procs) {
            if ($p.Id -eq $selfPid) {
                continue
            }
            if ($seenPids.Add([int]$p.Id)) {
                $results.Add([ordered]@{
                        pid  = [int]$p.Id
                        name = [string]$p.ProcessName
                    })
            }
        }
    }

    # python / pythonw 経由で起動された Shogi_MCP もコマンドライン一致で検出
    try {
        $wmiProcs = @(Get-CimInstance -ClassName Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction SilentlyContinue)
        foreach ($wp in $wmiProcs) {
            $wpPid = [int]$wp.ProcessId
            if ($wpPid -eq $selfPid) {
                continue
            }
            $cmdLine = [string]$wp.CommandLine
            if ([string]::IsNullOrWhiteSpace($cmdLine)) {
                continue
            }
            if ($cmdLine -match '(?i)(?:^|\s)-m\s+shogi_mcp(?:\.(?:main|mcp_server\.stdio_bridge))?(?:\s|$)' -or
                $cmdLine -match '(?i)(?:^|\s)[^\s"''-]*[\\/](?:shogi-mcp|shogi-mcp-bridge)(?:\.exe)?(?:\s|$)' -or
                $cmdLine -match '(?i)(?:^|\s)"[^"]*[\\/](?:shogi-mcp|shogi-mcp-bridge)(?:\.exe)?"(?:\s|$)') {
                if ($seenPids.Add($wpPid)) {
                    $results.Add([ordered]@{
                            pid  = $wpPid
                            name = [string]$wp.Name
                        })
                }
            }
        }
    }
    catch {
        # CIM 利用不可環境では実行ファイル名検査のみで継続
    }

    return $results.ToArray()
}

function Test-TcpPortInUse {
    param(
        [Parameter(Mandatory = $true)][int]$TargetPort
    )
    try {
        $listeners = @(Get-NetTCPConnection -LocalPort $TargetPort -State Listen -ErrorAction Stop)
        if ($listeners.Count -gt 0) {
            $owningPids = @($listeners | ForEach-Object { [int]$_.OwningProcess } | Select-Object -Unique)
            return [ordered]@{
                in_use      = $true
                owning_pids = $owningPids
                method      = "Get-NetTCPConnection"
            }
        }
        return [ordered]@{
            in_use      = $false
            owning_pids = @()
            method      = "Get-NetTCPConnection"
        }
    }
    catch {
        $tcp = $null
        try {
            $tcp = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, $TargetPort)
            $tcp.Start()
            return [ordered]@{
                in_use      = $false
                owning_pids = @()
                method      = "TcpListener"
            }
        }
        catch {
            return [ordered]@{
                in_use      = $true
                owning_pids = @()
                method      = "TcpListener"
            }
        }
        finally {
            if ($null -ne $tcp) {
                $tcp.Stop()
            }
        }
    }
}

function Stop-ShogiProcessesSafely {
    param(
        [int]$PreferredPid = 0,
        [int]$GracefulTimeoutMs = 5000
    )

    $stoppedPids = New-Object System.Collections.Generic.List[int]
    $parentPids = New-Object System.Collections.Generic.List[int]
    $childPids = New-Object System.Collections.Generic.List[int]
    $seenPids = New-Object 'System.Collections.Generic.HashSet[int]'

    if ($PreferredPid -gt 0 -and $PreferredPid -ne $PID) {
        if ($seenPids.Add($PreferredPid)) {
            $parentPids.Add($PreferredPid)
        }
    }

    foreach ($entry in (Get-RunningShogiProcesses)) {
        $entryPid = [int]$entry.pid
        if ($entryPid -eq $PID -or -not $seenPids.Add($entryPid)) {
            continue
        }
        $entryName = [string]$entry.name
        if ($entryName -match '(?i)^(shogi-mcp-engine|shogi-mcp-bridge)(\.exe)?$') {
            $childPids.Add($entryPid)
        }
        else {
            $parentPids.Add($entryPid)
        }
    }

    # 第 1 段階: GUI 親プロセス（PreferredPid / shogi-mcp）を先に Graceful 終了
    # 第 2 段階: 残存する子プロセス（shogi-mcp-engine / shogi-mcp-bridge）を回収
    $orderedPids = New-Object System.Collections.Generic.List[int]
    foreach ($p in $parentPids) { $orderedPids.Add($p) }
    foreach ($c in $childPids) { $orderedPids.Add($c) }

    foreach ($procId in $orderedPids) {
        $proc = $null
        try {
            $proc = Get-Process -Id $procId -ErrorAction Stop
        }
        catch {
            continue
        }
        try {
            if (-not $proc.HasExited) {
                if ($proc.MainWindowHandle -ne [System.IntPtr]::Zero) {
                    [void]$proc.CloseMainWindow()
                    [void]$proc.WaitForExit($GracefulTimeoutMs)
                }
                if (-not $proc.HasExited) {
                    $proc.Kill()
                    [void]$proc.WaitForExit(3000)
                }
            }
            $stoppedPids.Add($procId)
        }
        catch {
            if ($null -ne $proc -and -not $proc.HasExited) {
                throw
            }
        }
    }

    # 子プロセス (shogi-mcp-engine / shogi-mcp-bridge) 残留チェック＆最終回収
    $remaining = @(Get-RunningShogiProcesses)
    foreach ($entry in $remaining) {
        try {
            $proc = Get-Process -Id ([int]$entry.pid) -ErrorAction Stop
            if (-not $proc.HasExited) {
                $proc.Kill()
                [void]$proc.WaitForExit(3000)
            }
            if (-not $stoppedPids.Contains([int]$entry.pid)) {
                $stoppedPids.Add([int]$entry.pid)
            }
        }
        catch {
            # 既に終了済みなら無視
        }
    }

    $stillRemaining = @(Get-RunningShogiProcesses)
    return [ordered]@{
        stopped_pids           = @($stoppedPids.ToArray())
        remaining_process_pids = @($stillRemaining | ForEach-Object { [int]$_.pid })
        orphan_count           = $stillRemaining.Count
    }
}

function Resolve-AppExePath {
    param(
        [Parameter(Mandatory = $true)][string]$ResolvedRepoRoot,
        [string]$ExplicitExePath
    )
    if (-not [string]::IsNullOrWhiteSpace($ExplicitExePath)) {
        return Resolve-FullPath -Path $ExplicitExePath
    }

    $candidates = @(
        (Join-Path $ResolvedRepoRoot ".venv\Scripts\shogi-mcp.exe"),
        (Join-Path $ResolvedRepoRoot "dist\Shogi_MCP\Shogi_MCP.exe")
    )
    foreach ($cand in $candidates) {
        if (Test-Path -LiteralPath $cand -PathType Leaf) {
            return $cand
        }
    }
    return $candidates[0]
}

function Backup-TargetDirectory {
    param(
        [Parameter(Mandatory = $true)][string]$FolderName,
        [Parameter(Mandatory = $true)][string]$SourceDir,
        [Parameter(Mandatory = $true)][string]$BackupDataRoot
    )

    $destDir = Join-Path $BackupDataRoot $FolderName
    $dirsList = New-Object System.Collections.Generic.List[string]
    $filesList = New-Object System.Collections.Generic.List[object]

    if (-not (Test-Path -LiteralPath $SourceDir -PathType Container)) {
        return [ordered]@{
            folder_name = $FolderName
            source_path = $SourceDir
            backup_path = $destDir
            existed     = $false
            directories = @()
            files       = @()
        }
    }

    [void](New-Item -ItemType Directory -Path $destDir -Force)

    # 空ディレクトリを含め全サブディレクトリを保持
    $subDirs = @(Get-ChildItem -LiteralPath $SourceDir -Directory -Recurse -Force -ErrorAction Stop | Sort-Object FullName)
    foreach ($d in $subDirs) {
        $relDir = Get-RelativePathNormalized -BaseDir $SourceDir -TargetPath $d.FullName
        $dirsList.Add($relDir)
        $destSubDir = Join-Path $destDir ($relDir.Replace('/', [System.IO.Path]::DirectorySeparatorChar))
        if (-not (Test-Path -LiteralPath $destSubDir)) {
            [void](New-Item -ItemType Directory -Path $destSubDir -Force)
        }
    }

    # 全ファイルをバイナリコピーし SHA-256 を記録
    $allFiles = @(Get-ChildItem -LiteralPath $SourceDir -File -Recurse -Force -ErrorAction Stop | Sort-Object FullName)
    foreach ($f in $allFiles) {
        $relFile = Get-RelativePathNormalized -BaseDir $SourceDir -TargetPath $f.FullName
        $destFile = Join-Path $destDir ($relFile.Replace('/', [System.IO.Path]::DirectorySeparatorChar))
        $destFileParent = Split-Path -Parent $destFile
        if (-not (Test-Path -LiteralPath $destFileParent)) {
            [void](New-Item -ItemType Directory -Path $destFileParent -Force)
        }
        [System.IO.File]::Copy($f.FullName, $destFile, $true)
        $srcHash = Get-FileSha256Hex -FilePath $f.FullName
        $dstHash = Get-FileSha256Hex -FilePath $destFile
        if ($srcHash -ne $dstHash) {
            throw "バックアップコピーの SHA-256 検証に失敗しました: $relFile (src=$srcHash, dst=$dstHash)"
        }
        $filesList.Add([ordered]@{
                relative_path = $relFile
                size_bytes    = [int64]$f.Length
                sha256        = $srcHash
            })
    }

    return [ordered]@{
        folder_name = $FolderName
        source_path = $SourceDir
        backup_path = $destDir
        existed     = $true
        directories = @($dirsList.ToArray())
        files       = @($filesList.ToArray())
    }
}

function Convert-RegistryKeyPathToDotNet {
    param(
        [Parameter(Mandatory = $true)][string]$RegistryPath
    )
    if ($RegistryPath -match '^HKCU:\\(.+)$') {
        return [ordered]@{
            hive   = [Microsoft.Win32.Registry]::CurrentUser
            subkey = $Matches[1]
        }
    }
    if ($RegistryPath -match '^Registry::HKEY_CURRENT_USER\\(.+)$') {
        return [ordered]@{
            hive   = [Microsoft.Win32.Registry]::CurrentUser
            subkey = $Matches[1]
        }
    }
    throw "QSettings レジストリパスは HKCU:\ 配下のみサポートしています: $RegistryPath"
}

function Export-QSettingsSnapshotRecursive {
    param(
        [Parameter(Mandatory = $true)][Microsoft.Win32.RegistryKey]$Key,
        [Parameter(Mandatory = $true)][AllowEmptyString()][string]$RelativeKeyPath
    )
    $values = New-Object System.Collections.Generic.List[object]
    foreach ($valName in ($Key.GetValueNames() | Sort-Object)) {
        $kind = $Key.GetValueKind($valName)
        $kindStr = $kind.ToString()
        $rawValue = $Key.GetValue($valName, $null, [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
        # switch 式代入は配列をアンロールするため if / elseif で型・配列性を保持する
        $entry = [ordered]@{
            name  = [string]$valName
            kind  = $kindStr
            value = $null
        }
        if ($kindStr -eq "Binary") {
            if ($null -eq $rawValue) {
                $entry["value"] = ""
            }
            else {
                $byteArr = [byte[]]$rawValue
                $entry["value"] = [Convert]::ToBase64String($byteArr)
            }
        }
        elseif ($kindStr -eq "MultiString") {
            $strList = New-Object System.Collections.Generic.List[string]
            if ($null -ne $rawValue) {
                foreach ($item in $rawValue) {
                    $strList.Add([string]$item)
                }
            }
            $entry["value"] = @($strList.ToArray())
        }
        else {
            $entry["value"] = $rawValue
        }
        $values.Add($entry)
    }

    $subkeys = New-Object System.Collections.Generic.List[object]
    foreach ($subName in ($Key.GetSubKeyNames() | Sort-Object)) {
        $childKey = $Key.OpenSubKey($subName, $false)
        if ($null -ne $childKey) {
            try {
                $childRel = if ([string]::IsNullOrEmpty($RelativeKeyPath)) { $subName } else { "$RelativeKeyPath\$subName" }
                $subkeys.Add((Export-QSettingsSnapshotRecursive -Key $childKey -RelativeKeyPath $childRel))
            }
            finally {
                $childKey.Dispose()
            }
        }
    }

    return [ordered]@{
        relative_path = $RelativeKeyPath
        values        = @($values.ToArray())
        subkeys       = @($subkeys.ToArray())
    }
}

function Convert-MultiStringValueToArray {
    param(
        [object]$RawValue
    )
    $strList = New-Object System.Collections.Generic.List[string]
    if ($null -ne $RawValue) {
        if ($RawValue -is [string]) {
            $strList.Add($RawValue)
        }
        else {
            foreach ($item in $RawValue) {
                $strList.Add([string]$item)
            }
        }
    }
    return [string[]]$strList.ToArray()
}

function Assert-QSettingsSnapshotValid {
    param(
        [Parameter(Mandatory = $true)][object]$Node
    )
    foreach ($val in @($Node.values)) {
        $kindStr = [string]$val.kind
        [void][System.Enum]::Parse([Microsoft.Win32.RegistryValueKind], $kindStr)
        if ($kindStr -eq "Binary") {
            [void][Convert]::FromBase64String([string]$val.value)
        }
        elseif ($kindStr -eq "MultiString") {
            [void](Convert-MultiStringValueToArray -RawValue $val.value)
        }
        elseif ($kindStr -eq "DWord") {
            [void][int]$val.value
        }
        elseif ($kindStr -eq "QWord") {
            [void][long]$val.value
        }
    }
    foreach ($sub in @($Node.subkeys)) {
        Assert-QSettingsSnapshotValid -Node $sub
    }
}

function Backup-QSettingsRegistry {
    param(
        [Parameter(Mandatory = $true)][string]$RegistryPath,
        [Parameter(Mandatory = $true)][string]$BackupDirPath
    )
    $parsed = Convert-RegistryKeyPathToDotNet -RegistryPath $RegistryPath
    $snapshotFile = Join-Path $BackupDirPath "qsettings_backup.json"
    $key = $parsed.hive.OpenSubKey($parsed.subkey, $false)
    if ($null -eq $key) {
        return [ordered]@{
            registry_path = $RegistryPath
            backup_file   = $snapshotFile
            existed       = $false
            sha256        = $null
        }
    }
    try {
        $snapshot = Export-QSettingsSnapshotRecursive -Key $key -RelativeKeyPath ""
        $json = (ConvertTo-Json -InputObject $snapshot -Depth 12) + "`r`n"
        Write-Utf8NoBomFile -Path $snapshotFile -Content $json
        $hash = Get-FileSha256Hex -FilePath $snapshotFile
        return [ordered]@{
            registry_path = $RegistryPath
            backup_file   = $snapshotFile
            existed       = $true
            sha256        = $hash
        }
    }
    finally {
        $key.Dispose()
    }
}

function Import-QSettingsSnapshotRecursive {
    param(
        [Parameter(Mandatory = $true)][Microsoft.Win32.RegistryKey]$TargetKey,
        [Parameter(Mandatory = $true)][object]$Node
    )
    foreach ($val in @($Node.values)) {
        $valName = [string]$val.name
        $kindStr = [string]$val.kind
        $kind = [System.Enum]::Parse([Microsoft.Win32.RegistryValueKind], $kindStr)
        # PowerShell パイプラインによる [byte[]] / [string[]] アンロール防止のため SetValue を直接呼ぶ
        if ($kindStr -eq "Binary") {
            [byte[]]$bytesVal = if ([string]::IsNullOrEmpty([string]$val.value)) {
                [byte[]]@()
            }
            else {
                [Convert]::FromBase64String([string]$val.value)
            }
            $TargetKey.SetValue($valName, $bytesVal, $kind)
        }
        elseif ($kindStr -eq "MultiString") {
            $strList = New-Object System.Collections.Generic.List[string]
            if ($null -ne $val.value) {
                if ($val.value -is [string]) {
                    $strList.Add($val.value)
                }
                else {
                    foreach ($item in $val.value) {
                        $strList.Add([string]$item)
                    }
                }
            }
            $multiVal = [string[]]$strList.ToArray()
            if ($null -eq $multiVal) {
                $multiVal = [string[]]([System.Array]::CreateInstance([string], 0))
            }
            $TargetKey.SetValue($valName, $multiVal, $kind)
        }
        elseif ($kindStr -eq "DWord") {
            $TargetKey.SetValue($valName, [int]$val.value, $kind)
        }
        elseif ($kindStr -eq "QWord") {
            $TargetKey.SetValue($valName, [long]$val.value, $kind)
        }
        else {
            $TargetKey.SetValue($valName, [string]$val.value, $kind)
        }
    }
    foreach ($sub in @($Node.subkeys)) {
        $subRel = [string]$sub.relative_path
        $subName = Split-Path -Leaf $subRel
        if ([string]::IsNullOrWhiteSpace($subName)) {
            $subName = $subRel
        }
        $childKey = $TargetKey.CreateSubKey($subName, $true)
        try {
            Import-QSettingsSnapshotRecursive -TargetKey $childKey -Node $sub
        }
        finally {
            $childKey.Dispose()
        }
    }
}

function Restore-QSettingsFromManifest {
    param(
        [Parameter(Mandatory = $true)][object]$QSettingsEntry
    )
    $regPath = [string]$QSettingsEntry.registry_path
    $parsed = Convert-RegistryKeyPathToDotNet -RegistryPath $regPath
    $existed = [bool]$QSettingsEntry.existed

    $snapshot = $null
    if ($existed) {
        $backupFile = [string]$QSettingsEntry.backup_file
        $expectedSha = [string]$QSettingsEntry.sha256
        if (-not (Test-Path -LiteralPath $backupFile -PathType Leaf)) {
            throw "QSettings バックアップファイルが欠損しています: $backupFile"
        }
        $actualSha = Get-FileSha256Hex -FilePath $backupFile
        if ($actualSha -ne $expectedSha) {
            throw "QSettings バックアップの SHA-256 検証に失敗しました: $backupFile"
        }
        $snapshot = Read-JsonFile -Path $backupFile
        # 既存キー削除前に全値の型・エンコード妥当性を事前検証
        Assert-QSettingsSnapshotValid -Node $snapshot
    }

    # 万一の復元失敗時に既存キーへロールバックできるようインメモリ退避
    $rollbackExisted = $false
    $rollbackSnapshot = $null
    $existingKey = $parsed.hive.OpenSubKey($parsed.subkey, $false)
    if ($null -ne $existingKey) {
        try {
            $rollbackSnapshot = Export-QSettingsSnapshotRecursive -Key $existingKey -RelativeKeyPath ""
            $rollbackExisted = $true
        }
        finally {
            $existingKey.Dispose()
        }
        $parsed.hive.DeleteSubKeyTree($parsed.subkey, $false)
    }

    if (-not $existed) {
        $check = $parsed.hive.OpenSubKey($parsed.subkey, $false)
        $verified = ($null -eq $check)
        if ($null -ne $check) {
            $check.Dispose()
        }
        return [ordered]@{
            folder_name    = "QSettings"
            path           = $regPath
            existed_before = $false
            restored_files = 0
            verified       = $verified
        }
    }

    try {
        $newKey = $parsed.hive.CreateSubKey($parsed.subkey, $true)
        try {
            Import-QSettingsSnapshotRecursive -TargetKey $newKey -Node $snapshot
        }
        finally {
            $newKey.Dispose()
        }
    }
    catch {
        # 途中失敗時は削除前の状態へベストエフォートでロールバックしてから再例外
        try {
            $partialKey = $parsed.hive.OpenSubKey($parsed.subkey, $false)
            if ($null -ne $partialKey) {
                $partialKey.Dispose()
                $parsed.hive.DeleteSubKeyTree($parsed.subkey, $false)
            }
            if ($rollbackExisted -and $null -ne $rollbackSnapshot) {
                $rbKey = $parsed.hive.CreateSubKey($parsed.subkey, $true)
                try {
                    Import-QSettingsSnapshotRecursive -TargetKey $rbKey -Node $rollbackSnapshot
                }
                finally {
                    $rbKey.Dispose()
                }
            }
        }
        catch {
            # ロールバック副次例外は元例外の報告を優先して抑止
        }
        throw
    }

    # 復元後スナップショットと元 JSON を再比較して完全一致を検証
    $verifyKey = $parsed.hive.OpenSubKey($parsed.subkey, $false)
    if ($null -eq $verifyKey) {
        throw "復元後の QSettings キーが存在しません: $regPath"
    }
    try {
        $actualSnapshot = Export-QSettingsSnapshotRecursive -Key $verifyKey -RelativeKeyPath ""
        $expectedJson = ConvertTo-Json -InputObject $snapshot -Depth 12 -Compress
        $actualJson = ConvertTo-Json -InputObject $actualSnapshot -Depth 12 -Compress
        if ($expectedJson -ne $actualJson) {
            throw "復元後の QSettings 内容がバックアップと一致しません: $regPath"
        }
    }
    finally {
        $verifyKey.Dispose()
    }

    return [ordered]@{
        folder_name    = "QSettings"
        path           = $regPath
        existed_before = $true
        restored_files = 1
        verified       = $true
    }
}

function Restore-FromManifest {
    param(
        [Parameter(Mandatory = $true)][string]$ManifestPath,
        [string]$OverrideAppDataRoot = ""
    )

    if (-not (Test-Path -LiteralPath $ManifestPath -PathType Leaf)) {
        throw "復元マニフェストが見つかりません: $ManifestPath"
    }

    $manifest = Read-JsonFile -Path $ManifestPath
    $manifestAppDataRoot = [string](Get-OptionalPropertyValue -InputObject $manifest -PropertyName "app_data_root" -DefaultValue "")
    if (-not [string]::IsNullOrWhiteSpace($OverrideAppDataRoot) -and -not [string]::IsNullOrWhiteSpace($manifestAppDataRoot)) {
        $normOverride = (Resolve-FullPath -Path $OverrideAppDataRoot).TrimEnd('\', '/')
        $normManifest = (Resolve-FullPath -Path $manifestAppDataRoot).TrimEnd('\', '/')
        if (-not [string]::Equals($normOverride, $normManifest, [System.StringComparison]::OrdinalIgnoreCase)) {
            throw "APPDATA_ROOT_MISMATCH: 指定された -AppDataRoot ('$normOverride') がバックアップ元 ('$normManifest') と一致しません。誤上書き防止のため中止しました。"
        }
    }
    $targets = @($manifest.targets)
    if ($targets.Count -eq 0) {
        throw "復元マニフェストに対象ディレクトリ定義がありません: $ManifestPath"
    }

    # Phase 1: 復元前に全バックアップファイルの SHA-256 整合性を事前検証
    foreach ($target in $targets) {
        if (-not [bool]$target.existed) {
            continue
        }
        $backupPath = [string]$target.backup_path
        if (-not (Test-Path -LiteralPath $backupPath -PathType Container)) {
            throw "バックアップディレクトリが見つかりません: $backupPath"
        }
        foreach ($fileEntry in @($target.files)) {
            $relPath = [string]$fileEntry.relative_path
            $expectedSha = [string]$fileEntry.sha256
            $backupFile = Join-Path $backupPath ($relPath.Replace('/', [System.IO.Path]::DirectorySeparatorChar))
            if (-not (Test-Path -LiteralPath $backupFile -PathType Leaf)) {
                throw "バックアップファイルが欠損しています: $backupFile"
            }
            $actualSha = Get-FileSha256Hex -FilePath $backupFile
            if ($actualSha -ne $expectedSha) {
                throw "バックアップファイルの整合性検証に失敗しました: $backupFile (expected=$expectedSha, actual=$actualSha)"
            }
        }
    }

    # QSettings 事前検証
    $qsettingsEntry = Get-OptionalPropertyValue -InputObject $manifest -PropertyName "qsettings" -DefaultValue $null
    if ($null -ne $qsettingsEntry -and [bool]$qsettingsEntry.existed) {
        $qsFile = [string]$qsettingsEntry.backup_file
        $qsExpectedSha = [string]$qsettingsEntry.sha256
        if (-not (Test-Path -LiteralPath $qsFile -PathType Leaf)) {
            throw "QSettings バックアップファイルが欠損しています: $qsFile"
        }
        $qsActualSha = Get-FileSha256Hex -FilePath $qsFile
        if ($qsActualSha -ne $qsExpectedSha) {
            throw "QSettings バックアップの整合性検証に失敗しました: $qsFile"
        }
    }

    # Phase 2: テスト用ディレクトリをクリーン削除し、バックアップから完全復元
    $restoredSummary = New-Object System.Collections.Generic.List[object]
    foreach ($target in $targets) {
        $folderName = [string]$target.folder_name
        $destPath = if (-not [string]::IsNullOrWhiteSpace($OverrideAppDataRoot)) {
            Join-Path $OverrideAppDataRoot $folderName
        }
        else {
            [string]$target.source_path
        }

        if (Test-Path -LiteralPath $destPath) {
            Remove-Item -LiteralPath $destPath -Recurse -Force -ErrorAction Stop
        }

        if (-not [bool]$target.existed) {
            $restoredSummary.Add([ordered]@{
                    folder_name    = $folderName
                    path           = $destPath
                    existed_before = $false
                    restored_files = 0
                    verified       = (-not (Test-Path -LiteralPath $destPath))
                })
            continue
        }

        $backupPath = [string]$target.backup_path
        [void](New-Item -ItemType Directory -Path $destPath -Force)

        foreach ($relDir in @($target.directories)) {
            if ([string]::IsNullOrWhiteSpace([string]$relDir)) {
                continue
            }
            $destSubDir = Join-Path $destPath (([string]$relDir).Replace('/', [System.IO.Path]::DirectorySeparatorChar))
            if (-not (Test-Path -LiteralPath $destSubDir)) {
                [void](New-Item -ItemType Directory -Path $destSubDir -Force)
            }
        }

        $expectedFiles = @($target.files)
        foreach ($fileEntry in $expectedFiles) {
            $relPath = [string]$fileEntry.relative_path
            $backupFile = Join-Path $backupPath ($relPath.Replace('/', [System.IO.Path]::DirectorySeparatorChar))
            $destFile = Join-Path $destPath ($relPath.Replace('/', [System.IO.Path]::DirectorySeparatorChar))
            $destFileParent = Split-Path -Parent $destFile
            if (-not (Test-Path -LiteralPath $destFileParent)) {
                [void](New-Item -ItemType Directory -Path $destFileParent -Force)
            }
            [System.IO.File]::Copy($backupFile, $destFile, $true)
        }

        # Phase 3: 復元結果の完全一致検証（ファイル数・相対パス・SHA-256）
        $actualFiles = @(Get-ChildItem -LiteralPath $destPath -File -Recurse -Force -ErrorAction Stop | Sort-Object FullName)
        if ($actualFiles.Count -ne $expectedFiles.Count) {
            throw "復元後のファイル数が一致しません ($folderName): expected=$($expectedFiles.Count), actual=$($actualFiles.Count)"
        }

        foreach ($fileEntry in $expectedFiles) {
            $relPath = [string]$fileEntry.relative_path
            $expectedSha = [string]$fileEntry.sha256
            $destFile = Join-Path $destPath ($relPath.Replace('/', [System.IO.Path]::DirectorySeparatorChar))
            if (-not (Test-Path -LiteralPath $destFile -PathType Leaf)) {
                throw "復元先ファイルが存在しません: $destFile"
            }
            $actualSha = Get-FileSha256Hex -FilePath $destFile
            if ($actualSha -ne $expectedSha) {
                throw "復元後ファイルの SHA-256 が一致しません: $destFile (expected=$expectedSha, actual=$actualSha)"
            }
        }

        $restoredSummary.Add([ordered]@{
                folder_name    = $folderName
                path           = $destPath
                existed_before = $true
                restored_files = $expectedFiles.Count
                verified       = $true
            })
    }

    if ($null -ne $qsettingsEntry) {
        $restoredSummary.Add((Restore-QSettingsFromManifest -QSettingsEntry $qsettingsEntry))
    }

    return $restoredSummary.ToArray()
}

function New-KifFixtures {
    param(
        [Parameter(Mandatory = $true)][string]$FixturesDir,
        [bool]$Clean = $false
    )

    if ($Clean -and (Test-Path -LiteralPath $FixturesDir)) {
        Remove-Item -LiteralPath $FixturesDir -Recurse -Force -ErrorAction Stop
    }
    [void](New-Item -ItemType Directory -Path $FixturesDir -Force)

    $validUtf8Content = (@(
            "#KIF version=2.0 encoding=UTF-8",
            "棋戦：システムテスト平手（UTF-8）",
            "手合割：平手",
            "先手：テスト先手",
            "後手：テスト後手",
            "手数----指手---------消費時間--",
            "   1 ７六歩(77)   ( 0:01/00:00:01)",
            "   2 ３四歩(33)   ( 0:01/00:00:01)",
            "   3 ２六歩(27)   ( 0:01/00:00:02)",
            "   4 ８四歩(83)   ( 0:01/00:00:02)"
        ) -join "`r`n") + "`r`n"

    $validSjisContent = (@(
            "#KIF version=2.0 encoding=Shift_JIS",
            "棋戦：システムテスト平手（Shift_JIS）",
            "手合割：平手",
            "先手：テスト先手",
            "後手：テスト後手",
            "手数----指手---------消費時間--",
            "   1 ７六歩(77)   ( 0:01/00:00:01)",
            "   2 ３四歩(33)   ( 0:01/00:00:01)",
            "   3 ２六歩(27)   ( 0:01/00:00:02)",
            "   4 ８四歩(83)   ( 0:01/00:00:02)"
        ) -join "`r`n") + "`r`n"

    $invalidNifuContent = (@(
            "#KIF version=2.0 encoding=UTF-8",
            "手合割：平手",
            "手数----指手---------消費時間--",
            "   1 ２六歩(27)",
            "   2 ３四歩(33)",
            "   3 ２五歩(26)",
            "   4 ８四歩(83)",
            "   5 ２四歩(25)",
            "   6 同　歩(23)",
            "   7 同　飛(28)",
            "   8 ８五歩(84)",
            "   9 ７五歩打"
        ) -join "`r`n") + "`r`n"

    $invalidHandicapContent = (@(
            "#KIF version=2.0 encoding=UTF-8",
            "手合割：二枚落ち",
            "下手：テスト下手",
            "上手：テスト上手",
            "手数----指手---------消費時間--",
            "   1 ６二銀(71)"
        ) -join "`r`n") + "`r`n"

    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    $utf8Bom = New-Object System.Text.UTF8Encoding($true)
    $cp932 = [System.Text.Encoding]::GetEncoding(932)

    $defs = @(
        @{ name = "valid_utf8_nobom.kif"; category = "valid_utf8_nobom"; bytes = $utf8NoBom.GetBytes($validUtf8Content) },
        @{ name = "valid_utf8_bom.kif";   category = "valid_utf8_bom";   bytes = ($utf8Bom.GetPreamble() + $utf8Bom.GetBytes($validUtf8Content)) },
        @{ name = "valid_shift_jis.kif";  category = "valid_shift_jis";  bytes = $cp932.GetBytes($validSjisContent) },
        @{ name = "invalid_nifu.kif";     category = "invalid_nifu";     bytes = $utf8NoBom.GetBytes($invalidNifuContent) },
        @{ name = "invalid_handicap.kif"; category = "invalid_handicap"; bytes = $utf8NoBom.GetBytes($invalidHandicapContent) },
        @{ name = "invalid_empty.kif";    category = "invalid_empty";    bytes = [byte[]]@() }
    )

    $entries = New-Object System.Collections.Generic.List[object]
    foreach ($def in $defs) {
        $filePath = Join-Path $FixturesDir $def.name
        [System.IO.File]::WriteAllBytes($filePath, [byte[]]$def.bytes)
        $entries.Add([ordered]@{
                file_name  = $def.name
                category   = $def.category
                size_bytes = [int64]$def.bytes.Length
                sha256     = Get-FileSha256Hex -FilePath $filePath
            })
    }

    # 2 MiB 超ファイル（MAX_KIF_FILE_BYTES + 1024 bytes）
    $oversizePath = Join-Path $FixturesDir "invalid_oversize.kif"
    $oversizeHeaderBytes = $utf8NoBom.GetBytes($validUtf8Content)
    $targetSize = $script:MaxKifFileBytes + 1024
    $paddingLine = $utf8NoBom.GetBytes("*" + ("あ" * 30) + "`r`n")
    $fs = [System.IO.File]::Create($oversizePath)
    try {
        $fs.Write($oversizeHeaderBytes, 0, $oversizeHeaderBytes.Length)
        while ($fs.Length -lt $targetSize) {
            $fs.Write($paddingLine, 0, $paddingLine.Length)
        }
    }
    finally {
        $fs.Dispose()
    }
    $oversizeInfo = Get-Item -LiteralPath $oversizePath
    $entries.Add([ordered]@{
            file_name  = "invalid_oversize.kif"
            category   = "invalid_oversize"
            size_bytes = [int64]$oversizeInfo.Length
            sha256     = Get-FileSha256Hex -FilePath $oversizePath
        })

    $manifest = [ordered]@{
        schema_version = "1.0"
        generated_at   = [DateTimeOffset]::Now.ToString("yyyy-MM-ddTHH:mm:sszzz")
        fixtures_dir   = $FixturesDir
        file_count     = $entries.Count
        files          = @($entries.ToArray())
    }
    $manifestPath = Join-Path $FixturesDir "manifest.json"
    Write-Utf8NoBomFile -Path $manifestPath -Content ((ConvertTo-Json -InputObject $manifest -Depth 8) + "`r`n")
    return $manifest
}

function Collect-TestLogsAndSummarize {
    param(
        [Parameter(Mandatory = $true)][string]$DestinationLogDir,
        [Parameter(Mandatory = $true)][string[]]$AdditionalLogDirs
    )

    if (-not (Test-Path -LiteralPath $DestinationLogDir)) {
        [void](New-Item -ItemType Directory -Path $DestinationLogDir -Force)
    }

    $resolvedDst = Resolve-FullPath -Path $DestinationLogDir
    $collectedFiles = New-Object System.Collections.Generic.List[string]
    $seenDestPaths = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)

    $existingLogs = @(Get-ChildItem -LiteralPath $resolvedDst -File -Recurse -ErrorAction SilentlyContinue |
        Where-Object { ($_.Extension -in @(".log", ".txt")) -and ($_.Name -ne "errors_summary.txt") } |
        Sort-Object FullName)
    foreach ($f in $existingLogs) {
        if ($seenDestPaths.Add($f.FullName)) {
            $collectedFiles.Add($f.FullName)
        }
    }

    $sourceIndex = 0
    foreach ($srcDir in $AdditionalLogDirs) {
        if ([string]::IsNullOrWhiteSpace($srcDir) -or -not (Test-Path -LiteralPath $srcDir -PathType Container)) {
            continue
        }
        $resolvedSrc = Resolve-FullPath -Path $srcDir
        if ([string]::Equals($resolvedSrc.TrimEnd('\'), $resolvedDst.TrimEnd('\'), [System.StringComparison]::OrdinalIgnoreCase)) {
            continue
        }

        $sourceIndex++
        $srcLogs = @(Get-ChildItem -LiteralPath $resolvedSrc -File -Recurse -ErrorAction SilentlyContinue |
            Where-Object { ($_.Extension -in @(".log", ".txt")) -and ($_.Name -ne "errors_summary.txt") } |
            Sort-Object FullName)
        foreach ($logFile in $srcLogs) {
            $relLogPath = Get-RelativePathNormalized -BaseDir $resolvedSrc -TargetPath $logFile.FullName
            $flattenedName = $relLogPath.Replace('/', '_')
            $targetName = "collected_${sourceIndex}_${flattenedName}"
            $destPath = Get-UniqueDestinationPath -Directory $resolvedDst -FileName $targetName
            [System.IO.File]::Copy($logFile.FullName, $destPath, $true)
            if ($seenDestPaths.Add($destPath)) {
                $collectedFiles.Add($destPath)
            }
        }
    }

    $errors = New-Object System.Collections.Generic.List[string]
    $warnings = New-Object System.Collections.Generic.List[string]
    $tracebacks = New-Object System.Collections.Generic.List[string]
    $collectedDetails = New-Object System.Collections.Generic.List[string]

    foreach ($filePath in ($collectedFiles | Sort-Object)) {
        $relDisplayName = Get-RelativePathNormalized -BaseDir $resolvedDst -TargetPath $filePath
        $fileInfo = Get-Item -LiteralPath $filePath -ErrorAction Stop
        $lines = @(Read-LogLinesShared -FilePath $filePath)
        $collectedDetails.Add("${relDisplayName} (size=$($fileInfo.Length) bytes, lines=$($lines.Count))")
        $lineNo = 0
        foreach ($line in $lines) {
            $lineNo++
            if ([string]::IsNullOrWhiteSpace($line)) {
                continue
            }
            if ($line -match 'Traceback \(most recent call last\):') {
                $tracebacks.Add("${relDisplayName}:${lineNo}: $line")
            }
            elseif ($line -match '(\bERROR\b|\bCRITICAL\b|\bFATAL\b)') {
                $errors.Add("${relDisplayName}:${lineNo}: $line")
            }
            elseif ($line -match '(\bWARNING\b|\bWARN\b)') {
                $warnings.Add("${relDisplayName}:${lineNo}: $line")
            }
        }
    }

    $summaryLines = New-Object System.Collections.Generic.List[string]
    $summaryLines.Add("# Shogi_MCP System Test Log Summary")
    $summaryLines.Add("GeneratedAt: $([DateTimeOffset]::Now.ToString('yyyy-MM-ddTHH:mm:sszzz'))")
    $summaryLines.Add("CollectedLogFiles: $($collectedFiles.Count)")
    $summaryLines.Add("ErrorCount: $($errors.Count)")
    $summaryLines.Add("WarningCount: $($warnings.Count)")
    $summaryLines.Add("TracebackCount: $($tracebacks.Count)")
    $summaryLines.Add("")
    $summaryLines.Add("## Collected Log Files")
    if ($collectedDetails.Count -eq 0) {
        $summaryLines.Add("(none)")
    }
    else {
        foreach ($detail in $collectedDetails) {
            $summaryLines.Add($detail)
        }
    }
    $summaryLines.Add("")
    $summaryLines.Add("## ERROR / CRITICAL / FATAL")
    if ($errors.Count -eq 0) {
        $summaryLines.Add("(none)")
    }
    else {
        foreach ($entry in $errors) {
            $summaryLines.Add($entry)
        }
    }
    $summaryLines.Add("")
    $summaryLines.Add("## WARNING")
    if ($warnings.Count -eq 0) {
        $summaryLines.Add("(none)")
    }
    else {
        foreach ($entry in $warnings) {
            $summaryLines.Add($entry)
        }
    }
    $summaryLines.Add("")
    $summaryLines.Add("## Traceback")
    if ($tracebacks.Count -eq 0) {
        $summaryLines.Add("(none)")
    }
    else {
        foreach ($entry in $tracebacks) {
            $summaryLines.Add($entry)
        }
    }

    $summaryFilePath = Join-Path $DestinationLogDir "errors_summary.txt"
    Write-Utf8NoBomFile -Path $summaryFilePath -Content (($summaryLines -join "`r`n") + "`r`n")

    return [ordered]@{
        logs_dir            = $DestinationLogDir
        errors_summary_file = "logs/errors_summary.txt"
        errors_summary_path = $summaryFilePath
        collected_files     = @($collectedFiles.ToArray())
        error_count         = $errors.Count
        warning_count       = $warnings.Count
        traceback_count     = $tracebacks.Count
    }
}

# --- メイン処理 ---
$resolvedRepoRoot = if (-not [string]::IsNullOrWhiteSpace($RepoRoot)) {
    Resolve-FullPath -Path $RepoRoot
}
else {
    Split-Path -Parent $PSScriptRoot
}

$resolvedAppDataRoot = if (-not [string]::IsNullOrWhiteSpace($AppDataRoot)) {
    Resolve-FullPath -Path $AppDataRoot
}
else {
    [Environment]::GetFolderPath("ApplicationData")
}

$resolvedStateRoot = if (-not [string]::IsNullOrWhiteSpace($StateRoot)) {
    Resolve-FullPath -Path $StateRoot
}
else {
    Join-Path $resolvedRepoRoot ".agent_logs\system_tests"
}

$lockFilePath = Join-Path $resolvedStateRoot "active_env.lock.json"
$backupsRoot = Join-Path $resolvedStateRoot "backups"
$fixturesDir = Join-Path $resolvedStateRoot "fixtures"

try {
    switch ($Action) {
        "Status" {
            $lockInfo = Try-ReadLockFile -Path $lockFilePath
            $isLocked = [bool]$lockInfo["exists"]
            $isCorrupted = [bool]$lockInfo["corrupted"]
            $runningProcs = if ($SkipProcessCheck) { @() } else { @(Get-RunningShogiProcesses) }
            $runningPids = @($runningProcs | ForEach-Object { [int]$_.pid })
            $portStatus = if ($SkipPortCheck) {
                [ordered]@{ in_use = $false; owning_pids = @(); method = "skipped" }
            }
            else {
                Test-TcpPortInUse -TargetPort $Port
            }

            $statusMsg = if (-not $isLocked) {
                "退避ロックはありません。"
            }
            elseif ($isCorrupted) {
                "破損した退避ロックが存在します。-Action Restore で復旧してください。"
            }
            else {
                "アクティブな退避ロックが存在します。"
            }

            $payload = [ordered]@{
                action               = "Status"
                ok                   = $true
                message              = $statusMsg
                locked               = $isLocked
                lock_corrupted       = $isCorrupted
                lock_error           = $lockInfo["error"]
                lock_file            = $lockFilePath
                lock_data            = $lockInfo["data"]
                app_data_root        = $resolvedAppDataRoot
                state_root           = $resolvedStateRoot
                port                 = $Port
                port_in_use          = [bool]$portStatus["in_use"]
                port_owning_pids     = @($portStatus["owning_pids"])
                running_process_pids = $runningPids
                running_processes    = $runningProcs
            }
            Write-ResultAndExit -Payload $payload -ExitCode 0
        }

        "GenerateFixtures" {
            $fixtureManifest = New-KifFixtures -FixturesDir $fixturesDir -Clean ([bool]$CleanFixtures)
            $payload = [ordered]@{
                action       = "GenerateFixtures"
                ok           = $true
                message      = "テスト用 .kif フィクスチャを生成しました ($($fixtureManifest.file_count) 件)。"
                fixtures_dir = $fixturesDir
                manifest     = $fixtureManifest
            }
            Write-ResultAndExit -Payload $payload -ExitCode 0
        }

        "Setup" {
            # 1. RunId バリデーション
            $effectiveRunId = if (-not [string]::IsNullOrWhiteSpace($RunId)) {
                $RunId.Trim()
            }
            else {
                Get-Date -Format "yyyyMMdd_HHmmss"
            }
            if (-not (Test-ValidRunId -Value $effectiveRunId)) {
                $payload = [ordered]@{
                    action     = "Setup"
                    ok         = $false
                    error_code = "INVALID_RUN_ID"
                    message    = "RunId に無効な文字またはパス区切りが含まれています: $effectiveRunId"
                    run_id     = $effectiveRunId
                }
                Write-ResultAndExit -Payload $payload -ExitCode 1
            }

            # 2. 起動中プロセス検知ガード
            if (-not $SkipProcessCheck) {
                $running = @(Get-RunningShogiProcesses)
                if ($running.Count -gt 0) {
                    $pids = @($running | ForEach-Object { [int]$_.pid })
                    $payload = [ordered]@{
                        action               = "Setup"
                        ok                   = $false
                        error_code           = "PROCESS_ALREADY_RUNNING"
                        message              = "Shogi_MCP 関連プロセスが既に起動中です (PID: $($pids -join ', '))。競合防止のため終了してから再実行してください。"
                        running_process_pids = $pids
                        running_processes    = $running
                    }
                    Write-ResultAndExit -Payload $payload -ExitCode 1
                }
            }

            # 3. MCP ポート空き確認
            if (-not $SkipPortCheck) {
                $portStatus = Test-TcpPortInUse -TargetPort $Port
                if ([bool]$portStatus["in_use"]) {
                    $payload = [ordered]@{
                        action           = "Setup"
                        ok               = $false
                        error_code       = "PORT_IN_USE"
                        message          = "MCP ポート $Port は既に使用中です。競合プロセスを終了するか -Port を変更してください。"
                        port             = $Port
                        port_owning_pids = @($portStatus["owning_pids"])
                    }
                    Write-ResultAndExit -Payload $payload -ExitCode 1
                }
            }

            # 4. 実行ファイル確認（起動スキップでない場合）
            $resolvedExePath = Resolve-AppExePath -ResolvedRepoRoot $resolvedRepoRoot -ExplicitExePath $ExePath
            if (-not $SkipLaunch -and -not (Test-Path -LiteralPath $resolvedExePath -PathType Leaf)) {
                $payload = [ordered]@{
                    action     = "Setup"
                    ok         = $false
                    error_code = "EXE_NOT_FOUND"
                    message    = "Shogi_MCP 実行ファイルが見つかりません: $resolvedExePath"
                    exe_path   = $resolvedExePath
                }
                Write-ResultAndExit -Payload $payload -ExitCode 1
            }

            # 5. 排他ロックの原子的取得（CreateNew / FileShare.None で二重 Setup・並列衝突を絶対防止）
            $pendingLockObj = [ordered]@{
                schema_version = "1.0"
                run_id         = $effectiveRunId
                phase          = "initializing"
                created_at     = [DateTimeOffset]::Now.ToString("yyyy-MM-ddTHH:mm:sszzz")
                owner_pid      = $PID
                app_data_root  = $resolvedAppDataRoot
                state_root     = $resolvedStateRoot
                port           = $Port
            }
            $acquired = Try-CreateNewLockFile -Path $lockFilePath -Content ((ConvertTo-Json -InputObject $pendingLockObj -Depth 10) + "`r`n")
            if (-not $acquired) {
                $existingLock = (Try-ReadLockFile -Path $lockFilePath)["data"]
                $payload = [ordered]@{
                    action        = "Setup"
                    ok            = $false
                    error_code    = "ALREADY_LOCKED"
                    message       = "既に退避ロックが存在するため二重 Setup を中止しました。先に Teardown または Restore を実行してください。"
                    lock_file     = $lockFilePath
                    existing_lock = $existingLock
                }
                Write-ResultAndExit -Payload $payload -ExitCode 1
            }

            # 以降、退避完了前にエラーが起きた場合は確実にロックを解放してロールバックする
            $backupCommitted = $false
            try {
                $timestamp = Get-Date -Format "yyyyMMdd_HHmmss_fff"
                $backupDirPath = Join-Path $backupsRoot "${effectiveRunId}_${timestamp}"
                $backupDataRoot = Join-Path $backupDirPath "appdata"
                [void](New-Item -ItemType Directory -Path $backupDataRoot -Force)

                $targetRecords = New-Object System.Collections.Generic.List[object]
                foreach ($folderName in $script:TargetFolderNames) {
                    $sourceDir = Join-Path $resolvedAppDataRoot $folderName
                    $rec = Backup-TargetDirectory -FolderName $folderName -SourceDir $sourceDir -BackupDataRoot $backupDataRoot
                    $targetRecords.Add($rec)
                }

                $qsettingsBackup = $null
                if (-not $SkipQSettings) {
                    $qsettingsBackup = Backup-QSettingsRegistry -RegistryPath $QSettingsRegistryPath -BackupDirPath $backupDirPath
                }

                $manifestPath = Join-Path $backupDirPath "manifest.json"
                $manifestObj = [ordered]@{
                    schema_version = "1.0"
                    run_id         = $effectiveRunId
                    created_at     = [DateTimeOffset]::Now.ToString("yyyy-MM-ddTHH:mm:sszzz")
                    app_data_root  = $resolvedAppDataRoot
                    backup_dir     = $backupDirPath
                    targets        = @($targetRecords.ToArray())
                    qsettings      = $qsettingsBackup
                }
                Write-Utf8NoBomFile -Path $manifestPath -Content ((ConvertTo-Json -InputObject $manifestObj -Depth 12) + "`r`n")

                $runDir = Join-Path $resolvedStateRoot $effectiveRunId
                $testLogDir = Join-Path $runDir "logs"
                $evidenceDir = Join-Path $runDir "evidence"
                [void](New-Item -ItemType Directory -Path $testLogDir -Force)
                [void](New-Item -ItemType Directory -Path $evidenceDir -Force)

                # ロックファイルを確定情報で更新（これ以降の中断は Restore で完全復元可能）
                $lockObj = [ordered]@{
                    schema_version = "1.0"
                    run_id         = $effectiveRunId
                    phase          = "active"
                    created_at     = [DateTimeOffset]::Now.ToString("yyyy-MM-ddTHH:mm:sszzz")
                    owner_pid      = $PID
                    app_data_root  = $resolvedAppDataRoot
                    state_root     = $resolvedStateRoot
                    backup_dir     = $backupDirPath
                    manifest_path  = $manifestPath
                    run_dir        = $runDir
                    test_log_dir   = $testLogDir
                    evidence_dir   = $evidenceDir
                    port           = $Port
                    exe_path       = $resolvedExePath
                    launched_pid   = 0
                }
                Write-Utf8NoBomFile -Path $lockFilePath -Content ((ConvertTo-Json -InputObject $lockObj -Depth 12) + "`r`n")
                $backupCommitted = $true

                # %APPDATA%\Shogi_MCP をクリーン状態に準備
                foreach ($folderName in $script:TargetFolderNames) {
                    $targetDir = Join-Path $resolvedAppDataRoot $folderName
                    if (Test-Path -LiteralPath $targetDir) {
                        Remove-Item -LiteralPath $targetDir -Recurse -Force -ErrorAction Stop
                    }
                    [void](New-Item -ItemType Directory -Path $targetDir -Force)
                }

                # QSettings をクリーン状態に準備（テスト実行中のみ）
                if (-not $SkipQSettings) {
                    $qsParsed = Convert-RegistryKeyPathToDotNet -RegistryPath $QSettingsRegistryPath
                    $existingQs = $qsParsed.hive.OpenSubKey($qsParsed.subkey, $false)
                    if ($null -ne $existingQs) {
                        $existingQs.Dispose()
                        $qsParsed.hive.DeleteSubKeyTree($qsParsed.subkey, $false)
                    }
                }

                # 任意のテスト用 .kif フィクスチャ生成
                $fixtureManifest = $null
                if ($GenerateFixtures) {
                    $fixtureManifest = New-KifFixtures -FixturesDir $fixturesDir -Clean ([bool]$CleanFixtures)
                }

                $launchedPid = 0
                if (-not $SkipLaunch) {
                    $startParams = @{
                        FilePath         = $resolvedExePath
                        WorkingDirectory = $resolvedRepoRoot
                        PassThru         = $true
                    }
                    if ($AppArgs.Count -gt 0) {
                        $startParams["ArgumentList"] = $AppArgs
                    }
                    $proc = Start-Process @startParams
                    $launchedPid = $proc.Id
                    $lockObj["launched_pid"] = $launchedPid
                    Write-Utf8NoBomFile -Path $lockFilePath -Content ((ConvertTo-Json -InputObject $lockObj -Depth 12) + "`r`n")
                }

                $payload = [ordered]@{
                    action        = "Setup"
                    ok            = $true
                    message       = "Shogi_MCP システムテスト環境のセットアップが完了しました (RunId=$effectiveRunId)。"
                    run_id        = $effectiveRunId
                    backup_dir    = $backupDirPath
                    manifest_path = $manifestPath
                    lock_file     = $lockFilePath
                    run_dir       = $runDir
                    test_log_dir  = $testLogDir
                    evidence_dir  = $evidenceDir
                    fixtures_dir  = $fixturesDir
                    port          = $Port
                    exe_path      = $resolvedExePath
                    launched_pid  = $launchedPid
                    fixtures      = $fixtureManifest
                }
                Write-ResultAndExit -Payload $payload -ExitCode 0
            }
            catch {
                if (-not $backupCommitted -and (Test-Path -LiteralPath $lockFilePath -PathType Leaf)) {
                    Remove-Item -LiteralPath $lockFilePath -Force -ErrorAction SilentlyContinue
                }
                throw
            }
        }

        "Teardown" {
            $lockInfo = Try-ReadLockFile -Path $lockFilePath
            if (-not [bool]$lockInfo["exists"]) {
                $payload = [ordered]@{
                    action     = "Teardown"
                    ok         = $false
                    error_code = "LOCK_NOT_FOUND"
                    message    = "アクティブな退避ロックが見つかりません: $lockFilePath"
                    lock_file  = $lockFilePath
                }
                Write-ResultAndExit -Payload $payload -ExitCode 1
            }
            if ([bool]$lockInfo["corrupted"]) {
                $payload = [ordered]@{
                    action     = "Teardown"
                    ok         = $false
                    error_code = "LOCK_CORRUPTED"
                    message    = "退避ロックファイルが破損しています。-Action Restore で復旧してください: $($lockInfo['error'])"
                    lock_file  = $lockFilePath
                }
                Write-ResultAndExit -Payload $payload -ExitCode 1
            }

            $lockData = $lockInfo["data"]
            $lockRunId = [string](Get-OptionalPropertyValue -InputObject $lockData -PropertyName "run_id" -DefaultValue "")
            $effectiveRunId = if (-not [string]::IsNullOrWhiteSpace($RunId)) { $RunId.Trim() } else { $lockRunId }
            if (-not (Test-ValidRunId -Value $effectiveRunId)) {
                $payload = [ordered]@{
                    action     = "Teardown"
                    ok         = $false
                    error_code = "INVALID_RUN_ID"
                    message    = "RunId が無効です: $effectiveRunId"
                    run_id     = $effectiveRunId
                }
                Write-ResultAndExit -Payload $payload -ExitCode 1
            }

            $rawPid = Get-OptionalPropertyValue -InputObject $lockData -PropertyName "launched_pid" -DefaultValue 0
            $preferredPid = if ($null -ne $rawPid) { [int]$rawPid } else { 0 }

            # 1. プロセス安全終了・孤立プロセス 0 件確認
            $cleanupSummary = if ($SkipProcessCheck) {
                [ordered]@{
                    stopped_pids           = @()
                    remaining_process_pids = @()
                    orphan_count           = 0
                }
            }
            else {
                Stop-ShogiProcessesSafely -PreferredPid $preferredPid
            }

            # 2. ログ回収・errors_summary.txt 生成
            $lockTestLogDir = [string](Get-OptionalPropertyValue -InputObject $lockData -PropertyName "test_log_dir" -DefaultValue "")
            $destLogDir = if (-not [string]::IsNullOrWhiteSpace($RunId) -or [string]::IsNullOrWhiteSpace($lockTestLogDir)) {
                Join-Path (Join-Path $resolvedStateRoot $effectiveRunId) "logs"
            }
            else {
                $lockTestLogDir
            }

            $hasExplicitAppDataRoot = $PSBoundParameters.ContainsKey("AppDataRoot") -and -not [string]::IsNullOrWhiteSpace($AppDataRoot)
            $overrideAppDataRoot = if ($hasExplicitAppDataRoot) { $resolvedAppDataRoot } else { "" }
            $lockAppDataRoot = [string](Get-OptionalPropertyValue -InputObject $lockData -PropertyName "app_data_root" -DefaultValue "")
            $effectiveLogAppDataRoot = if ($hasExplicitAppDataRoot) {
                $resolvedAppDataRoot
            }
            elseif (-not [string]::IsNullOrWhiteSpace($lockAppDataRoot)) {
                $lockAppDataRoot
            }
            else {
                $resolvedAppDataRoot
            }

            $additionalLogDirs = New-Object System.Collections.Generic.List[string]
            if (-not [string]::IsNullOrWhiteSpace($lockTestLogDir)) {
                $additionalLogDirs.Add($lockTestLogDir)
            }
            foreach ($folderName in $script:TargetFolderNames) {
                $additionalLogDirs.Add((Join-Path (Join-Path $effectiveLogAppDataRoot $folderName) "logs"))
            }

            $logSummary = Collect-TestLogsAndSummarize `
                -DestinationLogDir $destLogDir `
                -AdditionalLogDirs @($additionalLogDirs.ToArray())

            # 3. %APPDATA%\Shogi_MCP および QSettings 完全復元・SHA-256 検証
            $manifestPath = [string](Get-OptionalPropertyValue -InputObject $lockData -PropertyName "manifest_path" -DefaultValue "")
            $restoredTargets = @(Restore-FromManifest -ManifestPath $manifestPath -OverrideAppDataRoot $overrideAppDataRoot)

            # 4. 復元検証・孤立プロセス 0 件を確認できた場合のみロック解放
            $restoredVerified = (@($restoredTargets | Where-Object { -not [bool]$_.verified }).Count -eq 0)
            $orphanCount = [int]$cleanupSummary["orphan_count"]
            $cleanupSummary["restored_verified"] = $restoredVerified

            if (-not $restoredVerified) {
                $cleanupSummary["lock_released"] = $false
                $payload = [ordered]@{
                    action           = "Teardown"
                    ok               = $false
                    error_code       = "RESTORE_VERIFICATION_FAILED"
                    message          = "復元検証に失敗したため排他ロックを保持しました。"
                    run_id           = $effectiveRunId
                    cleanup_summary  = $cleanupSummary
                    log_summary      = $logSummary
                    restored_targets = $restoredTargets
                    lock_released    = $false
                }
                Write-ResultAndExit -Payload $payload -ExitCode 1
            }

            if ($orphanCount -gt 0) {
                $cleanupSummary["lock_released"] = $false
                $payload = [ordered]@{
                    action           = "Teardown"
                    ok               = $false
                    error_code       = "TEARDOWN_INCOMPLETE"
                    message          = "孤立プロセスが残存しています ($orphanCount 件)。排他ロックを保持しました。"
                    run_id           = $effectiveRunId
                    cleanup_summary  = $cleanupSummary
                    log_summary      = $logSummary
                    restored_targets = $restoredTargets
                    lock_released    = $false
                }
                Write-ResultAndExit -Payload $payload -ExitCode 1
            }

            Remove-Item -LiteralPath $lockFilePath -Force -ErrorAction Stop
            $lockReleased = (-not (Test-Path -LiteralPath $lockFilePath))
            $cleanupSummary["lock_released"] = $lockReleased

            $payload = [ordered]@{
                action           = "Teardown"
                ok               = $true
                message          = "Shogi_MCP システムテスト環境のクリーンアップと完全復元が完了しました (RunId=$effectiveRunId)。"
                run_id           = $effectiveRunId
                cleanup_summary  = $cleanupSummary
                log_summary      = $logSummary
                restored_targets = $restoredTargets
                lock_released    = $lockReleased
            }
            Write-ResultAndExit -Payload $payload -ExitCode 0
        }

        "Restore" {
            $lockInfo = Try-ReadLockFile -Path $lockFilePath
            $lockData = $lockInfo["data"]
            $rawPid = Get-OptionalPropertyValue -InputObject $lockData -PropertyName "launched_pid" -DefaultValue 0
            $preferredPid = if ($null -ne $rawPid) { [int]$rawPid } else { 0 }

            $cleanupSummary = if ($SkipProcessCheck) {
                [ordered]@{
                    stopped_pids           = @()
                    remaining_process_pids = @()
                    orphan_count           = 0
                }
            }
            else {
                Stop-ShogiProcessesSafely -PreferredPid $preferredPid
            }

            $manifestPath = ""
            $lockManifestPath = [string](Get-OptionalPropertyValue -InputObject $lockData -PropertyName "manifest_path" -DefaultValue "")
            if (-not [string]::IsNullOrWhiteSpace($BackupDir)) {
                $resolvedBackupDir = Resolve-FullPath -Path $BackupDir
                $manifestPath = Join-Path $resolvedBackupDir "manifest.json"
            }
            elseif (-not [string]::IsNullOrWhiteSpace($lockManifestPath)) {
                $manifestPath = $lockManifestPath
            }
            elseif (Test-Path -LiteralPath $backupsRoot -PathType Container) {
                $latestManifest = @(Get-ChildItem -LiteralPath $backupsRoot -Filter "manifest.json" -Recurse -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTimeUtc -Descending)
                if ($latestManifest.Count -gt 0) {
                    $manifestPath = $latestManifest[0].FullName
                }
            }

            if ([string]::IsNullOrWhiteSpace($manifestPath) -or -not (Test-Path -LiteralPath $manifestPath -PathType Leaf)) {
                $payload = [ordered]@{
                    action     = "Restore"
                    ok         = $false
                    error_code = "MANIFEST_NOT_FOUND"
                    message    = "復旧可能なバックアップマニフェストが見つかりません。"
                }
                Write-ResultAndExit -Payload $payload -ExitCode 1
            }

            $hasExplicitAppDataRoot = $PSBoundParameters.ContainsKey("AppDataRoot") -and -not [string]::IsNullOrWhiteSpace($AppDataRoot)
            $overrideAppDataRoot = if ($hasExplicitAppDataRoot) { $resolvedAppDataRoot } else { "" }
            $restoredTargets = @(Restore-FromManifest -ManifestPath $manifestPath -OverrideAppDataRoot $overrideAppDataRoot)

            $restoredVerified = (@($restoredTargets | Where-Object { -not [bool]$_.verified }).Count -eq 0)
            $orphanCount = [int]$cleanupSummary["orphan_count"]
            $cleanupSummary["restored_verified"] = $restoredVerified

            if (-not $restoredVerified) {
                $cleanupSummary["lock_released"] = $false
                $payload = [ordered]@{
                    action           = "Restore"
                    ok               = $false
                    error_code       = "RESTORE_VERIFICATION_FAILED"
                    message          = "復元検証に失敗したため排他ロックを保持しました。"
                    manifest_path    = $manifestPath
                    cleanup_summary  = $cleanupSummary
                    restored_targets = $restoredTargets
                    lock_released    = $false
                }
                Write-ResultAndExit -Payload $payload -ExitCode 1
            }

            if ($orphanCount -gt 0) {
                $cleanupSummary["lock_released"] = $false
                $payload = [ordered]@{
                    action           = "Restore"
                    ok               = $false
                    error_code       = "TEARDOWN_INCOMPLETE"
                    message          = "孤立プロセスが残存しています ($orphanCount 件)。排他ロックを保持しました。"
                    manifest_path    = $manifestPath
                    cleanup_summary  = $cleanupSummary
                    restored_targets = $restoredTargets
                    lock_released    = $false
                }
                Write-ResultAndExit -Payload $payload -ExitCode 1
            }

            if (Test-Path -LiteralPath $lockFilePath -PathType Leaf) {
                Remove-Item -LiteralPath $lockFilePath -Force -ErrorAction Stop
            }
            $lockReleased = (-not (Test-Path -LiteralPath $lockFilePath))
            $cleanupSummary["lock_released"] = $lockReleased

            $payload = [ordered]@{
                action           = "Restore"
                ok               = $true
                message          = "バックアップマニフェストから環境を完全復旧しました。"
                manifest_path    = $manifestPath
                cleanup_summary  = $cleanupSummary
                restored_targets = $restoredTargets
                lock_released    = $lockReleased
            }
            Write-ResultAndExit -Payload $payload -ExitCode 0
        }
    }
}
catch {
    $payload = [ordered]@{
        action     = $Action
        ok         = $false
        error_code = "UNHANDLED_ERROR"
        message    = $_.Exception.Message
    }
    Write-ResultAndExit -Payload $payload -ExitCode 1
}
