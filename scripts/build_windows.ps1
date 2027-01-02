param(
  [string]$Python = "python",
  [string]$OutputRoot = "",
  [switch]$Pack,
  [switch]$ResolveOnly,
  [string]$PackVersion = "",
  [string]$Channel = "win",
  [string]$VpkVersion = "1.2.161",
  [switch]$SkipFrontend,
  [switch]$SkipPlaywright,
  [switch]$SkipBuild
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$Root = Split-Path -Parent $PSScriptRoot
$Backend = Join-Path $Root "backend"
$Frontend = Join-Path $Root "frontend"
$AppName = "字幕采集工具"
$PackId = "SubtitleInfoCollection"
$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"
$WorkPath = Join-Path $Root "build\pyinstaller"
$ToolsDir = Join-Path $PSScriptRoot "tools"
$SpecPath = Join-Path $Backend "$AppName.spec"
$IconPath = Join-Path $Backend "assets\head_logo.ico"
Set-Location $Root

function Get-EnvValue {
  param(
    [Parameter(Mandatory = $true)][string]$Path,
    [Parameter(Mandatory = $true)][string]$Key
  )

  if (!(Test-Path $Path)) {
    return ""
  }
  $text = Get-Content $Path -Raw -Encoding UTF8
  $match = [regex]::Match($text, "(?m)^\s*$([regex]::Escape($Key))\s*=\s*(.*?)\s*$")
  if (!$match.Success) {
    return ""
  }
  $raw = $match.Groups[1].Value.Trim()
  if ($raw.Length -ge 2 -and $raw.StartsWith("'") -and $raw.EndsWith("'")) {
    $inner = $raw.Substring(1, $raw.Length - 2)
    return [regex]::Replace($inner, "\\([\\'])", '$1')
  }
  if ($raw.Length -ge 2 -and $raw.StartsWith('"') -and $raw.EndsWith('"')) {
    $inner = $raw.Substring(1, $raw.Length - 2)
    return [regex]::Replace($inner, '\\([\\"])', '$1')
  }
  return $raw
}

# 解析输出根目录，统一相对路径并拒绝磁盘根目录
function Resolve-OutputRoot {
  param(
    [Parameter(Mandatory = $true)][string]$Value,
    [Parameter(Mandatory = $true)][string]$ProjectRoot
  )

  $trimmed = $Value.Trim()
  if ([string]::IsNullOrWhiteSpace($trimmed)) {
    throw "打包输出根目录不能为空"
  }
  if ([System.IO.Path]::IsPathRooted($trimmed)) {
    $resolved = [System.IO.Path]::GetFullPath($trimmed)
  } else {
    $resolved = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot $trimmed))
  }
  $pathRoot = [System.IO.Path]::GetPathRoot($resolved)
  $normalized = $resolved.TrimEnd(
    [System.IO.Path]::DirectorySeparatorChar,
    [System.IO.Path]::AltDirectorySeparatorChar
  )
  if (
    ![string]::IsNullOrEmpty($pathRoot) -and
    $normalized.Equals(
      $pathRoot.TrimEnd(
        [System.IO.Path]::DirectorySeparatorChar,
        [System.IO.Path]::AltDirectorySeparatorChar
      ),
      [System.StringComparison]::OrdinalIgnoreCase
    )
  ) {
    throw "打包输出根目录不能是磁盘根目录：$resolved"
  }
  return $normalized
}

# 解析并返回本次构建使用的全部固定路径
function Resolve-BuildPaths {
  param(
    [string]$Override,
    [Parameter(Mandatory = $true)][string]$EnvPath,
    [Parameter(Mandatory = $true)][string]$ProjectRoot
  )

  if (![string]::IsNullOrWhiteSpace($Override)) {
    $configuredValue = $Override
    $source = "命令行参数 -OutputRoot"
  } else {
    $configuredValue = Get-EnvValue $EnvPath "SUBTITLE_COLLECTION_PACKAGE_DIST_DIR"
    if (![string]::IsNullOrWhiteSpace($configuredValue)) {
      $source = ".env 中的 SUBTITLE_COLLECTION_PACKAGE_DIST_DIR"
    } else {
      $configuredValue = Join-Path $ProjectRoot "dist"
      $source = "默认目录"
    }
  }

  $resolvedOutputRoot = Resolve-OutputRoot $configuredValue $ProjectRoot
  $stagingRoot = Join-Path $resolvedOutputRoot ".staging"
  return [pscustomobject]@{
    OutputRoot = $resolvedOutputRoot
    PackagePath = Join-Path $resolvedOutputRoot "app"
    ReleasePath = Join-Path $resolvedOutputRoot "releases"
    StagingRoot = $stagingRoot
    PyInstallerStagingPath = Join-Path $stagingRoot "pyinstaller"
    Source = $source
  }
}

$BuildPaths = Resolve-BuildPaths `
  -Override $OutputRoot `
  -EnvPath (Join-Path $Root ".env") `
  -ProjectRoot $Root

Write-Host "打包输出根目录：$($BuildPaths.OutputRoot)（来源：$($BuildPaths.Source)）"
Write-Host "程序目录：$($BuildPaths.PackagePath)"
Write-Host "发布目录：$($BuildPaths.ReleasePath)"

if ($ResolveOnly) {
  return
}

function Invoke-CheckedCommand {
  param(
    [Parameter(Mandatory = $true)][string]$CommandPath,
    [string[]]$CommandArguments = @()
  )

  & $CommandPath @CommandArguments | Out-Host
  $exitCode = $LASTEXITCODE
  if ($exitCode -ne 0) {
    throw "命令执行失败（退出码 $exitCode）：$CommandPath $($CommandArguments -join ' ')"
  }
}

function Get-AppVersion {
  $initFile = Join-Path $Backend "src\subtitle_info_collection\__init__.py"
  $text = Get-Content $initFile -Raw -Encoding UTF8
  $match = [regex]::Match($text, '__version__\s*=\s*"([^"]+)"')
  if (!$match.Success) {
    throw "无法从 $initFile 读取 __version__"
  }
  return $match.Groups[1].Value
}

function Assert-PathUnderDirectory {
  param(
    [Parameter(Mandatory = $true)][string]$CandidatePath,
    [Parameter(Mandatory = $true)][string]$DirectoryPath
  )

  $candidate = [System.IO.Path]::GetFullPath($CandidatePath).TrimEnd(
    [System.IO.Path]::DirectorySeparatorChar,
    [System.IO.Path]::AltDirectorySeparatorChar
  )
  $directory = [System.IO.Path]::GetFullPath($DirectoryPath).TrimEnd(
    [System.IO.Path]::DirectorySeparatorChar,
    [System.IO.Path]::AltDirectorySeparatorChar
  )
  if (
    $candidate.Equals($directory, [System.StringComparison]::OrdinalIgnoreCase) -or
    !$candidate.StartsWith(
      "$directory$([System.IO.Path]::DirectorySeparatorChar)",
      [System.StringComparison]::OrdinalIgnoreCase
    )
  ) {
    throw "拒绝操作预期目录之外的路径：$candidate"
  }
}

function Remove-SafeDirectory {
  param(
    [Parameter(Mandatory = $true)][string]$Path,
    [Parameter(Mandatory = $true)][string]$ParentPath
  )

  if (!(Test-Path $Path)) {
    return
  }
  Assert-PathUnderDirectory $Path $ParentPath
  Remove-Item -LiteralPath $Path -Recurse -Force
}

function Test-PlaywrightBrowserCache {
  param(
    [Parameter(Mandatory = $true)][string]$BrowsersPath,
    [switch]$RequireFullChromium
  )

  if (!(Test-Path $BrowsersPath)) {
    return $false
  }
  $headless = Get-ChildItem -Path $BrowsersPath -Filter "chrome-headless-shell.exe" -Recurse -ErrorAction SilentlyContinue |
    Select-Object -First 1
  if (!$headless) {
    return $false
  }
  if ($RequireFullChromium) {
    $chromium = Get-ChildItem -Path $BrowsersPath -Filter "chrome.exe" -Recurse -ErrorAction SilentlyContinue |
      Select-Object -First 1
    return [bool]$chromium
  }
  return $true
}

function Copy-PlaywrightBrowsers {
  param(
    [Parameter(Mandatory = $true)][string]$SourcePath,
    [Parameter(Mandatory = $true)][string]$PackagePath
  )

  $targetPath = Join-Path $PackagePath "_internal\playwright\driver\package\.local-browsers"
  $copyScriptPath = Join-Path $PSScriptRoot "copy_playwright_browsers.ps1"
  Invoke-CheckedCommand "powershell" @(
    "-NoProfile",
    "-ExecutionPolicy", "Bypass",
    "-File", $copyScriptPath,
    $SourcePath,
    $targetPath
  )
  if (!(Test-PlaywrightBrowserCache $targetPath)) {
    throw "复制 Playwright 浏览器失败：$targetPath"
  }

  # 只保留无头浏览器，删除完整 Chromium 与 MCP 浏览器以控制体积
  Get-ChildItem -LiteralPath $targetPath -Directory -ErrorAction SilentlyContinue |
    Where-Object {
      $_.Name -like "chromium-*" -or $_.Name -like "mcp-chrome-*"
    } |
    ForEach-Object {
      Remove-Item -LiteralPath $_.FullName -Recurse -Force
      Write-Host "  - 已精简 $($_.Name)"
    }
}

function Resolve-Vpk {
  $command = Get-Command "vpk" -ErrorAction SilentlyContinue
  if ($command) {
    return @{ Kind = "exe"; Path = $command.Source }
  }

  $dotnetInstaller = Join-Path $ToolsDir "dotnet-install.ps1"
  $dotnetDir = Join-Path $ToolsDir "dotnet"
  $dotnetExe = Join-Path $dotnetDir "dotnet.exe"
  if (!(Test-Path $dotnetExe)) {
    New-Item -ItemType Directory -Force -Path $ToolsDir | Out-Null
    if (!(Test-Path $dotnetInstaller)) {
      Invoke-WebRequest -Uri "https://dot.net/v1/dotnet-install.ps1" -OutFile $dotnetInstaller -UseBasicParsing -TimeoutSec 120
    }
    Write-Host "安装本地 .NET 8 运行时（仅用于 vpk）..."
    Invoke-CheckedCommand "powershell" @(
      "-NoProfile",
      "-ExecutionPolicy", "Bypass",
      "-File", $dotnetInstaller,
      "-Runtime", "dotnet",
      "-Channel", "8.0",
      "-InstallDir", $dotnetDir
    )
  }

  $vpkRoot = Join-Path $ToolsDir "vpk\$VpkVersion"
  $vpkDll = Join-Path $vpkRoot "tools\net8.0\any\vpk.dll"
  if (!(Test-Path $vpkDll)) {
    New-Item -ItemType Directory -Force -Path $ToolsDir | Out-Null
    $nupkgPath = Join-Path $ToolsDir "vpk.$VpkVersion.nupkg"
    if (!(Test-Path $nupkgPath)) {
      $url = "https://github.com/velopack/velopack/releases/download/$VpkVersion/vpk.$VpkVersion.nupkg"
      Write-Host "下载 vpk $VpkVersion：$url"
      Invoke-WebRequest -Uri $url -OutFile $nupkgPath -UseBasicParsing -TimeoutSec 300
    }
    $zipPath = Join-Path $ToolsDir "vpk.$VpkVersion.zip"
    Copy-Item -LiteralPath $nupkgPath -Destination $zipPath -Force
    Expand-Archive -Path $zipPath -DestinationPath $vpkRoot -Force
  }
  if (!(Test-Path $vpkDll)) {
    throw "vpk 解压失败，未找到：$vpkDll"
  }
  return @{ Kind = "dotnet"; Dotnet = $dotnetExe; Dll = $vpkDll }
}

function Invoke-VpkPack {
  param(
    [Parameter(Mandatory = $true)][hashtable]$Vpk,
    [Parameter(Mandatory = $true)][string]$Version,
    [Parameter(Mandatory = $true)][string]$PackagePath,
    [Parameter(Mandatory = $true)][string]$ReleasePath
  )

  $arguments = @(
    "--yes", "pack",
    "--packId", $PackId,
    "--packVersion", $Version,
    "--packDir", $PackagePath,
    "--mainExe", "$AppName.exe",
    "--packTitle", $AppName,
    "--packAuthors", "jingge007",
    "--icon", $IconPath,
    "--outputDir", $ReleasePath,
    "--channel", $Channel,
    "--runtime", "win-x64",
    "--skipVeloAppCheck"
  )
  $releaseNotes = Join-Path $Root "CHANGELOG.md"
  if (Test-Path $releaseNotes) {
    $arguments += @("--releaseNotes", $releaseNotes)
  }

  if ($Vpk.Kind -eq "exe") {
    Invoke-CheckedCommand $Vpk.Path $arguments
  } else {
    Invoke-CheckedCommand $Vpk.Dotnet (@("exec", $Vpk.Dll) + $arguments)
  }
}

# 把 Velopack Portable 压缩包展开成便携目录，使便携目录成为可自更新的 Velopack 应用
function Install-PortablePackage {
  param(
    [Parameter(Mandatory = $true)][string]$PortableZipPath,
    [Parameter(Mandatory = $true)][string]$PackagePath,
    [Parameter(Mandatory = $true)][string]$OutputRoot,
    [Parameter(Mandatory = $true)][string]$StagingRoot
  )

  if (!(Test-Path $PortableZipPath)) {
    throw "缺少 Portable 压缩包：$PortableZipPath"
  }

  $running = Get-Process -Name $AppName -ErrorAction SilentlyContinue
  if ($running) {
    throw "检测到正在运行的 $AppName.exe，请先关闭后再重新打包（便携目录将被整体替换）。"
  }

  # 在同一卷内暂存，避免跨盘复制大体积产物
  $staging = Join-Path $StagingRoot "portable"
  Remove-SafeDirectory $staging $OutputRoot
  New-Item -ItemType Directory -Path $staging -Force | Out-Null
  try {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::ExtractToDirectory($PortableZipPath, $staging)

    $required = @(
      ".portable",
      "Update.exe",
      "current\sq.version",
      "current\$AppName.exe"
    )
    foreach ($item in $required) {
      if (!(Test-Path (Join-Path $staging $item))) {
        throw "Portable 压缩包结构不完整，缺少：$item"
      }
    }

    Remove-SafeDirectory $PackagePath $OutputRoot
    New-Item -ItemType Directory -Path $PackagePath -Force | Out-Null
    Get-ChildItem -LiteralPath $staging -Force | ForEach-Object {
      Move-Item -LiteralPath $_.FullName -Destination $PackagePath -Force
    }
  } finally {
    Remove-SafeDirectory $staging $OutputRoot
  }
}

if (!(Test-Path $VenvPython)) {
  Invoke-CheckedCommand $Python @("-m", "venv", (Join-Path $Root ".venv"))
}
Invoke-CheckedCommand $VenvPython @("-m", "pip", "install", "--upgrade", "pip")
Invoke-CheckedCommand $VenvPython @(
  "-m", "pip", "install", "-e", "${Backend}[dev]"
)

if (!$SkipFrontend) {
  if (!(Test-Path (Join-Path $Frontend "package-lock.json"))) {
    throw "缺少 frontend/package-lock.json，无法执行 npm ci"
  }
  Push-Location $Frontend
  try {
    Invoke-CheckedCommand "npm" @("ci")
    Invoke-CheckedCommand "npm" @("run", "build")
  } finally {
    Pop-Location
  }
}
if (!(Test-Path (Join-Path $Frontend "dist\index.html"))) {
  throw "缺少前端构建产物：frontend\dist\index.html"
}

$appVersion = Get-AppVersion
if ([string]::IsNullOrWhiteSpace($PackVersion)) {
  $PackVersion = $appVersion
}
if ($PackVersion -ne $appVersion) {
  Write-Warning "PackVersion=$PackVersion 与 __version__=$appVersion 不一致"
}
if ($PackVersion -notmatch '^\d+\.\d+\.\d+([.-][0-9A-Za-z.-]+)?$') {
  throw "PackVersion 不是有效 SemVer：$PackVersion"
}

$playwrightCache = Join-Path $env:LOCALAPPDATA "ms-playwright"
if (!$SkipPlaywright) {
  if (!(Test-PlaywrightBrowserCache $playwrightCache -RequireFullChromium)) {
    Invoke-CheckedCommand $VenvPython @("-m", "playwright", "install", "chromium")
  }
  if (!(Test-PlaywrightBrowserCache $playwrightCache -RequireFullChromium)) {
    throw "Playwright Chromium 未完整安装：$playwrightCache"
  }
}

if (!$SkipBuild) {
  New-Item -ItemType Directory -Force -Path $BuildPaths.OutputRoot | Out-Null
  Remove-SafeDirectory $BuildPaths.StagingRoot $BuildPaths.OutputRoot
  try {
    New-Item -ItemType Directory -Force -Path $BuildPaths.PyInstallerStagingPath | Out-Null
    Invoke-CheckedCommand $VenvPython @(
      "-m", "PyInstaller",
      "--clean",
      "--noconfirm",
      "--distpath", $BuildPaths.PyInstallerStagingPath,
      "--workpath", $WorkPath,
      $SpecPath
    )

    $builtPackage = Join-Path $BuildPaths.PyInstallerStagingPath $AppName
    if (!(Test-Path (Join-Path $builtPackage "$AppName.exe"))) {
      throw "PyInstaller 未生成主程序：$builtPackage\$AppName.exe"
    }

    Remove-SafeDirectory $BuildPaths.PackagePath $BuildPaths.OutputRoot
    Move-Item -LiteralPath $builtPackage -Destination $BuildPaths.PackagePath
  } finally {
    Remove-SafeDirectory $BuildPaths.StagingRoot $BuildPaths.OutputRoot
  }
} elseif (!(Test-Path (Join-Path $BuildPaths.PackagePath "$AppName.exe"))) {
  throw "指定了 -SkipBuild，但现有产物不存在：$($BuildPaths.PackagePath)\$AppName.exe"
}

if (!(Test-Path (Join-Path $BuildPaths.PackagePath "$AppName.exe"))) {
  throw "PyInstaller 未生成主程序：$($BuildPaths.PackagePath)\$AppName.exe"
}
if (!(Test-Path (Join-Path $BuildPaths.PackagePath "_internal\webui\index.html"))) {
  throw "产物缺少前端页面：_internal\webui\index.html"
}
if (!(Test-Path (Join-Path $BuildPaths.PackagePath "_internal\assets\head_logo.ico"))) {
  throw "产物缺少图标：_internal\assets\head_logo.ico"
}

if (!$SkipPlaywright) {
  Copy-PlaywrightBrowsers $playwrightCache $BuildPaths.PackagePath
}

Write-Host "清理运行时无关文件..."
Get-ChildItem -Path $BuildPaths.PackagePath -Filter "*.pyi" -Recurse -File -ErrorAction SilentlyContinue |
  Remove-Item -Force
Get-ChildItem -Path $BuildPaths.PackagePath -Filter "__pycache__" -Recurse -Directory -ErrorAction SilentlyContinue |
  Remove-Item -Recurse -Force
Get-ChildItem -Path $BuildPaths.PackagePath -Filter "*.dist-info" -Recurse -Directory -ErrorAction SilentlyContinue |
  Remove-Item -Recurse -Force
Get-ChildItem -Path $BuildPaths.PackagePath -Filter "*.egg-info" -Recurse -Directory -ErrorAction SilentlyContinue |
  Remove-Item -Recurse -Force

$playwrightTypes = Join-Path $BuildPaths.PackagePath "_internal\playwright\driver\package\types"
if (Test-Path $playwrightTypes) {
  Remove-Item -LiteralPath $playwrightTypes -Recurse -Force
}
$leakedEnv = Get-ChildItem -Path $BuildPaths.PackagePath -Recurse -Force -Filter ".env" -ErrorAction SilentlyContinue |
  Select-Object -First 1
if ($leakedEnv) {
  throw "打包目录中出现真实 .env，已阻止发布：$($leakedEnv.FullName)"
}

$secretPattern = "(ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN (RSA |EC )?PRIVATE KEY-----)"
$textExtensions = @(".json", ".txt", ".log", ".js", ".py", ".html", ".css", ".md", ".yaml", ".yml")
$secretHits = Get-ChildItem -Path $BuildPaths.PackagePath -Recurse -File -ErrorAction SilentlyContinue |
  Where-Object {
    $_.Length -lt 2MB -and
    $textExtensions -contains $_.Extension.ToLowerInvariant() -and
    $_.FullName -notmatch '\\(SelfTest|tests?)\\'
  } |
  Select-String -Pattern $secretPattern -ErrorAction SilentlyContinue
if ($secretHits) {
  $first = $secretHits | Select-Object -First 1
  throw "产物文本中发现疑似密钥：$($first.Path):$($first.LineNumber)"
}

if (!$Pack) {
  Write-Host "便携目录打包完成（原始 onedir，不支持自更新）：$($BuildPaths.PackagePath)"
}

if ($Pack) {
  try {
    $vpk = Resolve-Vpk
    Write-Host "使用 vpk 生成 Velopack 发布包（版本 $PackVersion）..."
    Invoke-VpkPack `
      $vpk `
      $PackVersion `
      -PackagePath $BuildPaths.PackagePath `
      -ReleasePath $BuildPaths.ReleasePath

    $requiredAssets = @(
      "releases.win.json",
      "$PackId-$PackVersion-full.nupkg",
      "$PackId-win-Setup.exe",
      "$PackId-win-Portable.zip"
    )
    foreach ($asset in $requiredAssets) {
      $assetPath = Join-Path $BuildPaths.ReleasePath $asset
      if (!(Test-Path $assetPath)) {
        throw "缺少发布资产：$assetPath"
      }
    }

    Write-Host "展开 Portable 压缩包到便携目录..."
    Install-PortablePackage `
      -PortableZipPath (Join-Path $BuildPaths.ReleasePath "$PackId-win-Portable.zip") `
      -PackagePath $BuildPaths.PackagePath `
      -OutputRoot $BuildPaths.OutputRoot `
      -StagingRoot $BuildPaths.StagingRoot

    Write-Host "便携目录打包完成（Velopack 便携版，支持自更新）：$($BuildPaths.PackagePath)"
    Write-Host "Velopack 发布目录：$($BuildPaths.ReleasePath)"
    Get-ChildItem -LiteralPath $BuildPaths.ReleasePath |
      Select-Object Name, Length, LastWriteTime
  } finally {
    Remove-SafeDirectory $BuildPaths.StagingRoot $BuildPaths.OutputRoot
  }
}
