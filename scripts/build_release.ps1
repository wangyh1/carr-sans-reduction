<#
.SYNOPSIS
Build and verify a Windows one-folder release. Use -Gui for a GUI ZIP.

.DESCRIPTION
Run from any directory. The project environment must already contain
PyInstaller, Hatchling, pytest, and the project's runtime dependencies.
The script installs the current source without downloading dependencies,
runs the test suite, and refuses to overwrite an existing release.
PyInstaller work files and cache stay under the repository's release folder.

.EXAMPLE
.\scripts\build_release.ps1

.EXAMPLE
.\scripts\build_release.ps1 -Python .venv\Scripts\python.exe

.EXAMPLE
.\scripts\build_release.ps1 -Gui
#>

[CmdletBinding()]
param(
    [string]$Python = ".venv\Scripts\python.exe",
    [switch]$Gui
)

Set-StrictMode -Version Latest

$projectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))
$projectFile = Join-Path $projectRoot "pyproject.toml"
$versionLines = @(
    Select-String -LiteralPath $projectFile `
        -Pattern '^version\s*=\s*"(?<version>[^"]+)"\s*$'
)
if ($versionLines.Count -ne 1) {
    throw "Expected exactly one quoted version in $projectFile."
}
$packageVersion = $versionLines[0].Matches[0].Groups["version"].Value
if ($packageVersion -notmatch '^\d+\.\d+\.\d+$') {
    throw "Release version must be major.minor.patch: $packageVersion"
}

$pythonPath = if ([System.IO.Path]::IsPathRooted($Python)) {
    $Python
} else {
    Join-Path $projectRoot $Python
}
if (-not (Test-Path -LiteralPath $pythonPath -PathType Leaf)) {
    throw "Python interpreter not found: $pythonPath"
}
$pythonPath = (Resolve-Path -LiteralPath $pythonPath).Path

$releaseRoot = Join-Path $projectRoot "release"
$bundleName = if ($Gui) { "sans-reduction" } else { "sans-reduce" }
$versionRoot = Join-Path $releaseRoot $packageVersion
if (Test-Path -LiteralPath $versionRoot) {
    throw "Release output already exists; refusing to overwrite: $versionRoot"
}

$buildRoot = Join-Path $releaseRoot (
    ".build-$packageVersion-" + (Get-Date -Format "yyyyMMdd-HHmmss")
)
$specName = if ($Gui) { "sans-reduce-gui.spec" } else { "sans-reduce.spec" }
$specFile = Join-Path $PSScriptRoot $specName
$previousPyInstallerConfigDir = $env:PYINSTALLER_CONFIG_DIR
$previousQtPlatform = $env:QT_QPA_PLATFORM
New-Item -ItemType Directory -Path $releaseRoot -Force -ErrorAction Stop | Out-Null
New-Item -ItemType Directory -Path $buildRoot -ErrorAction Stop | Out-Null

Push-Location -LiteralPath $projectRoot
try {
    # Keep the installed distribution metadata and bundled source in sync.
    & $pythonPath -m pip install --no-build-isolation --no-deps --no-cache-dir .
    if ($LASTEXITCODE -ne 0) {
        throw "Installing the current source failed."
    }
    $installedVersion = & $pythonPath -c `
        'from importlib.metadata import version; print(version("carr-sans-reduction"))'
    if ($LASTEXITCODE -ne 0 -or $installedVersion.Trim() -ne $packageVersion) {
        throw "Installed package version does not match $packageVersion."
    }

    & $pythonPath -m pytest -q -p no:cacheprovider
    if ($LASTEXITCODE -ne 0) {
        throw "Tests failed; no release was built."
    }

    $env:PYINSTALLER_CONFIG_DIR = Join-Path $releaseRoot ".pyinstaller-cache"
    & $pythonPath -m PyInstaller `
        --distpath $versionRoot `
        --workpath $buildRoot `
        $specFile
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller failed; inspect $buildRoot."
    }

    $bundleRoot = Join-Path $versionRoot $bundleName
    $executable = Join-Path $bundleRoot "$bundleName.exe"
    if (-not (Test-Path -LiteralPath $executable -PathType Leaf)) {
        throw "Bundled executable not found: $executable"
    }

    $configRoot = Join-Path $bundleRoot "config"
    New-Item -ItemType Directory -Path $configRoot -ErrorAction Stop | Out-Null
    foreach ($template in @(
        "carr-sans-30m.yaml",
        "C_rowcol.mask",
        "batch.yaml",
        "sample_info_example.yaml"
    )) {
        Copy-Item -LiteralPath (Join-Path $projectRoot "config\$template") `
            -Destination $configRoot -ErrorAction Stop
    }
    Copy-Item -LiteralPath (Join-Path $projectRoot "LICENSE") `
        -Destination $bundleRoot -ErrorAction Stop
    Copy-Item -LiteralPath (Join-Path $projectRoot "README.md") `
        -Destination $bundleRoot -ErrorAction Stop
    $docsRoot = Join-Path $bundleRoot "docs"
    New-Item -ItemType Directory -Path $docsRoot -ErrorAction Stop | Out-Null
    foreach ($guide in @("task-workflow.md", "developer-guide.md")) {
        Copy-Item -LiteralPath (Join-Path $projectRoot "docs\$guide") `
            -Destination $docsRoot -ErrorAction Stop
    }

    if ($Gui) {
        $env:QT_QPA_PLATFORM = "offscreen"
        $smokeLog = Join-Path $buildRoot "gui-selftest.log"
        $smoke = Start-Process -FilePath $executable -WindowStyle Hidden -Wait -PassThru `
            -ArgumentList ('--selftest --log-file "{0}"' -f $smokeLog) -WorkingDirectory $buildRoot
        if ($smoke.ExitCode -ne 0 -or
            -not (Select-String -LiteralPath $smokeLog -SimpleMatch "GUI selftest completed." -Quiet)) {
            throw "Bundled GUI failed its startup test; inspect $smokeLog."
        }
        $archive = Join-Path $versionRoot "carr-sans-reduction-$packageVersion-windows"
        & $pythonPath -c 'import shutil,sys; shutil.make_archive(sys.argv[1], "zip", root_dir=sys.argv[2], base_dir=sys.argv[3])' `
            $archive $versionRoot $bundleName
        if ($LASTEXITCODE -ne 0) {
            throw "Creating the GUI ZIP failed."
        }
        Write-Host "GUI ZIP: $archive.zip"
    } else {
        & $executable --help | Out-Null
        if ($LASTEXITCODE -ne 0) {
            throw "Bundled executable failed its --help smoke test."
        }
    }
    Write-Host "Release ready: $bundleRoot"
    Write-Host "PyInstaller work files: $buildRoot"
} finally {
    Pop-Location
    if ($null -eq $previousPyInstallerConfigDir) {
        Remove-Item Env:PYINSTALLER_CONFIG_DIR -ErrorAction SilentlyContinue
    } else {
        $env:PYINSTALLER_CONFIG_DIR = $previousPyInstallerConfigDir
    }
    if ($null -eq $previousQtPlatform) {
        Remove-Item Env:QT_QPA_PLATFORM -ErrorAction SilentlyContinue
    } else {
        $env:QT_QPA_PLATFORM = $previousQtPlatform
    }
}
