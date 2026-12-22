# Build the distributable folder (PyInstaller onedir) for the local translator.
# Pure ASCII on purpose: Windows PowerShell 5.1 parses .ps1 as ANSI.
#
#   powershell -ExecutionPolicy Bypass -File build.ps1
#   powershell -ExecutionPolicy Bypass -File build.ps1 -SkipRuntime -SkipModel
#
# Output (default):
#   <project>\dist\LocalTranslator\
#     LocalTranslator.exe
#     _internal\            (python runtime + PySide6 + onnxruntime + OCR models)
#     runtime\              (llama-server.exe + CUDA DLLs)   [skipped with -SkipRuntime]
#     models\               (the .gguf translation model)    [skipped with -SkipModel]
param(
    [switch]$SkipRuntime,
    [switch]$SkipModel,
    [string]$RuntimeSource = 'D:\TOOLS\LocalTranslator\runtime',
    [string]$ModelSource   = 'D:\TOOLS\LocalTranslator\models',
    [string]$Dist = ''
)

$ErrorActionPreference = 'Stop'

$proj = Split-Path -Parent $PSScriptRoot
$py   = Join-Path $proj '.venv\Scripts\python.exe'
$app  = Join-Path $proj 'app'
$work = Join-Path $proj 'build\pyi'
$name = 'LocalTranslator'
$sp   = Join-Path $proj '.venv\Lib\site-packages'
$icon = Join-Path $proj 'build\app.ico'
if (-not $Dist) { $Dist = Join-Path $proj 'dist' }

if (-not (Test-Path $py)) { throw "python not found: $py (create .venv first)" }
if (-not (Test-Path (Join-Path $app 'main.py'))) { throw "app sources not found: $app" }

# --- 正在运行的程序会锁住 dist，导致 PermissionError ---
$running = Get-Process LocalTranslator -ErrorAction SilentlyContinue
if ($running) {
    Write-Host "[ERROR] LocalTranslator.exe is running (pid: $($running.Id -join ',')). Close it first." -ForegroundColor Red
    exit 1
}
Get-Process llama-server -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue

Write-Host "=== 1/3 PyInstaller bundle ===" -ForegroundColor Cyan

$pyargs = @(
    '-m', 'PyInstaller',
    '--noconfirm', '--clean',
    '--windowed',
    '--name', $name,
    '--distpath', $Dist,
    '--workpath', $work,
    '--specpath', $work,
    '--hidden-import', 'rapidocr',
    '--collect-all', 'soundcard',
    '--collect-all', 'cffi',
    '--hidden-import', '_cffi_backend',
    '--collect-all', 'sherpa_onnx',
    '--collect-all', 'qfluentwidgets',
    '--collect-all', 'qframelesswindow',
    '--hidden-import', 'win32gui',
    '--hidden-import', 'win32api',
    '--hidden-import', 'win32con',
    '--hidden-import', 'win32print',
    '--collect-binaries', 'pywin32',
    '--collect-data', 'rapidocr',
    '--collect-binaries', 'onnxruntime',
    '--collect-data', 'onnxruntime',
    '--exclude-module', 'PySide6.QtWebEngineCore',
    '--exclude-module', 'PySide6.QtWebEngineWidgets',
    '--exclude-module', 'PySide6.QtWebEngineQuick',
    '--exclude-module', 'PySide6.QtQuick',
    '--exclude-module', 'PySide6.QtQml',
    '--exclude-module', 'PySide6.QtQuickWidgets',
    '--exclude-module', 'PySide6.Qt3DCore',
    '--exclude-module', 'PySide6.Qt3DRender',
    '--exclude-module', 'PySide6.QtMultimedia',
    '--exclude-module', 'PySide6.QtMultimediaWidgets',
    '--exclude-module', 'PySide6.QtCharts',
    '--exclude-module', 'PySide6.QtDataVisualization',
    '--exclude-module', 'torch',
    '--exclude-module', 'transformers',
    '--exclude-module', 'tokenizers',
    '--exclude-module', 'scipy',
    '--exclude-module', 'pandas',
    '--exclude-module', 'matplotlib',
    '--exclude-module', 'IPython',
    '--exclude-module', 'pytest'
)

# rapidocr data files: add only what actually exists, so a dependency bump
# cannot break the build with a missing --add-data path.
$rapid = Join-Path $sp 'rapidocr'
if (Test-Path $rapid) {
    $dataPairs = @(
        @{ src = (Join-Path $rapid 'models'); dst = 'rapidocr\models' },
        @{ src = (Join-Path $rapid 'config.yaml'); dst = 'rapidocr' },
        @{ src = (Join-Path $rapid 'default_models.yaml'); dst = 'rapidocr' },
        @{ src = (Join-Path $rapid 'inference_engine\pytorch\networks\arch_config.yaml'); dst = 'rapidocr\inference_engine\pytorch\networks' }
    )
    foreach ($d in $dataPairs) {
        if (Test-Path $d.src) { $pyargs += @('--add-data', "$($d.src);$($d.dst)") }
    }
}

# Silero VAD model (ONNX): bundled under vad\ so app/vad.py can find it at _MEIPASS\vad
$vadModel = Join-Path $app 'vad\silero_vad.onnx'
if (-not (Test-Path $vadModel)) { Write-Host "WARN: vad model not found: $vadModel" -ForegroundColor Yellow }
if (Test-Path $vadModel) { $pyargs += @('--add-data', "$vadModel;vad") }

# Speaker embedding model (CAM++ zh/en 16k): bundled under spk\
$spkModel = Join-Path $app 'spk\campplus_zh_en_16k.onnx'
if (-not (Test-Path $spkModel)) { Write-Host "WARN: speaker model not found: $spkModel" -ForegroundColor Yellow }
if (Test-Path $spkModel) { $pyargs += @('--add-data', "$spkModel;spk") }
$segModel = Join-Path $app 'spk\pyannote_segmentation_3_0.onnx'
if (-not (Test-Path $segModel)) { Write-Host "WARN: segmentation model not found: $segModel" -ForegroundColor Yellow }
if (Test-Path $segModel) { $pyargs += @('--add-data', "$segModel;spk") }

if (Test-Path $icon) { $pyargs += @('--icon', $icon) }
$verfile = Join-Path $PSScriptRoot 'version_info.txt'
if (Test-Path $verfile) { $pyargs += @('--version-file', $verfile) }
$pyargs += @(Join-Path $app 'main.py')

Write-Host "running: pyinstaller $($pyargs.Count) args"
& $py @pyargs
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with code $LASTEXITCODE" }

$out = Join-Path $Dist $name
if (-not (Test-Path (Join-Path $out "$name.exe"))) { throw "exe not found in $out" }

Write-Host "=== 2/3 runtime (llama-server + CUDA dll) ===" -ForegroundColor Cyan
if (-not $SkipRuntime) {
    if (-not (Test-Path $RuntimeSource)) { throw "runtime source not found: $RuntimeSource" }
    $rt = Join-Path $out 'runtime'
    New-Item -ItemType Directory -Force $rt | Out-Null
    Copy-Item (Join-Path $RuntimeSource '*') $rt -Recurse -Force
}

Write-Host "=== 3/3 model ===" -ForegroundColor Cyan
if (-not $SkipModel) {
    if (-not (Test-Path $ModelSource)) { throw "model source not found: $ModelSource" }
    $md = Join-Path $out 'models'
    New-Item -ItemType Directory -Force $md | Out-Null
    Get-ChildItem (Join-Path $ModelSource '*.gguf') | Copy-Item -Destination $md -Force
}

Get-ChildItem (Join-Path $PSScriptRoot '*.txt') -Exclude 'version_info.txt' |
    Copy-Item -Destination $out -Force

$repoRoot = Split-Path $PSScriptRoot -Parent
foreach ($doc in @('README.md', 'LICENSE', 'THIRD-PARTY-NOTICES.md')) {
    $src = Join-Path $repoRoot $doc
    if (Test-Path $src) { Copy-Item -LiteralPath $src -Destination $out -Force }
}
$licenses = Join-Path $repoRoot 'licenses'
if (Test-Path $licenses) {
    Copy-Item -LiteralPath $licenses -Destination (Join-Path $out 'licenses') -Recurse -Force
}
$iconPng = Join-Path $PSScriptRoot 'app_icon.png'
if (Test-Path $iconPng) { Copy-Item -LiteralPath $iconPng -Destination $out -Force }

$size = (Get-ChildItem $out -Recurse -File | Measure-Object Length -Sum).Sum / 1MB
Write-Host ''
Write-Host "dist: $out" -ForegroundColor Green
Write-Host ("size: {0:N0} MB" -f $size) -ForegroundColor Green
Write-Host "verify: $out\$name.exe --selftest" -ForegroundColor Green
