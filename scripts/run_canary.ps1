$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$venvPy = Join-Path $Root ".venv\Scripts\python.exe"
$Py = if ($env:COGSPEC_PYTHON -and (Test-Path $env:COGSPEC_PYTHON)) {
    $env:COGSPEC_PYTHON
} elseif (Test-Path $venvPy) {
    $venvPy
} else {
    (Get-Command python -ErrorAction Stop).Source
}

$env:CUDA_VISIBLE_DEVICES = ""
$env:PYTHONPATH = Join-Path $Root "src"

Set-Location $Root
New-Item -ItemType Directory -Force -Path (Join-Path $Root "build") | Out-Null

Write-Host "[1/3] Running CogSpec v2.0 Microkernel Unit Tests..." -ForegroundColor Cyan
& $Py -m unittest discover -s tests -v
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[2/3] Packing 16 KiB-aligned .cgx.pack cartridges & running 20 Canary Oracles..." -ForegroundColor Cyan
& $Py -m cogspec.cgx_pack "cartridges\ue5-cpp-hygiene.cgx" "build\ue5-cpp-hygiene.cgx.pack"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

& $Py -m cogspec.cgx_pack "cartridges\blender5-bpy-drift.cgx" "build\blender5-bpy-drift.cgx.pack"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

& $Py "scripts\generate_20_canaries.py" --verify
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[3/3] FrameProfile receipts written to build\canary_frame_profiles.json" -ForegroundColor Green
