param(
    [string]$PythonEnvironment = "..\DeepSeekCompanion\.venv",
    [string]$InnoCompiler = "",
    [switch]$SkipPyInstaller
)

$ErrorActionPreference = "Stop"
$projectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$pythonEnvironmentPath = [System.IO.Path]::GetFullPath((Join-Path $projectDir $PythonEnvironment))
$pyinstaller = Join-Path $pythonEnvironmentPath "Scripts\pyinstaller.exe"
if (-not (Test-Path -LiteralPath $pyinstaller)) {
    throw "PyInstaller was not found: $pyinstaller"
}

Push-Location $projectDir
try {
    if (-not $SkipPyInstaller) {
        & $pyinstaller --noconfirm --clean DeepSeekCompanionOnedir.spec
        if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }
    }

    $releaseDir = Join-Path $projectDir "dist\DeepSeekCompanionMultiProvider"
    Copy-Item -LiteralPath "installer\INSTALL.txt" -Destination $releaseDir -Force

    $zipPath = Join-Path $projectDir "dist-installer\DeepSeekCompanionMultiProvider-Portable-0.5.1.zip"
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $zipPath) | Out-Null
    if (Test-Path -LiteralPath $zipPath) { Remove-Item -LiteralPath $zipPath -Force }
    Compress-Archive -Path $releaseDir -DestinationPath $zipPath -CompressionLevel Optimal

    if (-not $InnoCompiler) {
        $command = Get-Command iscc -ErrorAction SilentlyContinue
        if ($command) { $InnoCompiler = $command.Source }
    }
    if ($InnoCompiler -and (Test-Path -LiteralPath $InnoCompiler)) {
        & $InnoCompiler "installer\DeepSeekCompanionMultiProvider.iss"
        if ($LASTEXITCODE -ne 0) { throw "Inno Setup build failed." }
    } else {
        Write-Warning "Inno Setup was not found. The portable ZIP was created without Setup.exe."
    }
} finally {
    Pop-Location
}
