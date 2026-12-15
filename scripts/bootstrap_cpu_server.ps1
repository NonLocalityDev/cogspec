param(
    [ValidateSet("Check", "DownloadLlamaCpp", "DownloadModel", "StartCpuServer", "WslOpensetGuide")]
    [string]$Action = "Check",
    [ValidateSet("qwen3b", "bonsai27b", "qwen4")]
    [string]$ModelPreset = "qwen3b",
    [string]$ModelPath = "",
    [int]$Threads = 6,
    [int]$CtxSize = 8192,
    [int]$Port = 8080
)

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$CogSpecHome = if ($env:COGSPEC_HOME) { $env:COGSPEC_HOME } else { Join-Path $RepoRoot ".localai" }
$envScript = Join-Path $CogSpecHome "env.ps1"
if (Test-Path $envScript) { . $envScript }
$env:CUDA_VISIBLE_DEVICES = ""

$llamaDir = Join-Path $CogSpecHome "runtimes\llama-cpp"
$modelsDir = Join-Path $CogSpecHome "models"
$tmpDir = Join-Path $CogSpecHome "tmp"
New-Item -ItemType Directory -Force -Path $llamaDir, $modelsDir, $tmpDir | Out-Null

$presetMap = @{
    "qwen3b" = @{
        File = "qwen2.5-coder-3b-instruct-q4_k_m.gguf"
        Url  = "https://huggingface.co/Qwen/Qwen2.5-Coder-3B-Instruct-GGUF/resolve/main/qwen2.5-coder-3b-instruct-q4_k_m.gguf"
    }
    "bonsai27b" = @{
        File = "Ternary-Bonsai-2.5-27B-Q2_0.gguf"
        Url  = "https://huggingface.co/prism-ml/Ternary-Bonsai-2.5-27B-GGUF/resolve/main/Ternary-Bonsai-2.5-27B-Q2_0.gguf"
    }
    "qwen4" = @{
        File = "qwen4\Qwen4-35B-A3B-UD-IQ2_XXS-00001-of-00002.gguf"
        Url  = "https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF/resolve/main/UD-IQ2_XXS/Qwen4-35B-A3B-UD-IQ2_XXS-00001-of-00002.gguf"
        ExtraShards = @(
            @{
                File = "qwen4\Qwen4-35B-A3B-UD-IQ2_XXS-00002-of-00002.gguf"
                Url  = "https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF/resolve/main/UD-IQ2_XXS/Qwen4-35B-A3B-UD-IQ2_XXS-00002-of-00002.gguf"
            }
        )
    }
}

if (-not $ModelPath) {
    $ModelPath = Join-Path $modelsDir $presetMap[$ModelPreset].File
}

$llamaServer = Get-ChildItem -Path $llamaDir -Filter "llama-server.exe" -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1

if ($Action -eq "Check") {
    $cFree = [math]::Round((Get-PSDrive C).Free / 1GB, 3)
    $homeDriveName = (Split-Path -Qualifier $CogSpecHome).TrimEnd(':')
    $homeFree = [math]::Round((Get-PSDrive $homeDriveName).Free / 1GB, 1)
    $ramGb = [math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB, 1)
    Write-Host "=== LoadoutBench 0-GPU CPU Server Check ===" -ForegroundColor Cyan
    Write-Host "CUDA_VISIBLE_DEVICES = '$env:CUDA_VISIBLE_DEVICES' (0-GPU isolated)"
    Write-Host "COGSPEC_HOME         = '$CogSpecHome'"
    Write-Host "System RAM = $ramGb GB | C: Free = $cFree GB | ${homeDriveName}: Free = $homeFree GB"
    Write-Host "llama-server.exe : $(if ($llamaServer) { $llamaServer.FullName } else { 'not installed (run -Action DownloadLlamaCpp)' })"
    Write-Host "Model GGUF       : $(if (Test-Path $ModelPath) { $ModelPath } else { "not found ($ModelPath)" })"
    exit 0
}

if ($Action -eq "DownloadLlamaCpp") {
    Write-Host "Fetching latest llama.cpp Windows CPU x64 release..." -ForegroundColor Cyan
    $rels = Invoke-RestMethod -Uri "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=10"
    $asset = $null
    foreach ($rel in $rels) {
        $asset = $rel.assets | Where-Object { $_.name -match "bin-win-cpu-x64\.zip$" } | Select-Object -First 1
        if ($asset) { break }
    }
    if (-not $asset) { throw "No bin-win-cpu-x64.zip found in recent llama.cpp releases." }
    $zipPath = Join-Path $tmpDir $asset.name
    & curl.exe -L --fail --silent --show-error -o $zipPath $asset.browser_download_url
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    Expand-Archive -Path $zipPath -DestinationPath $llamaDir -Force
    Write-Host "Extracted $($asset.name) to $llamaDir" -ForegroundColor Green
    exit 0
}

if ($Action -eq "DownloadModel") {
    $entry = $presetMap[$ModelPreset]
    $items = @(@{ File = $entry.File; Url = $entry.Url })
    if ($entry.ContainsKey("ExtraShards")) {
        $items += $entry.ExtraShards
    }
    foreach ($it in $items) {
        $dest = Join-Path $modelsDir $it.File
        $parent = Split-Path -Parent $dest
        New-Item -ItemType Directory -Force -Path $parent | Out-Null
        Write-Host "Downloading $ModelPreset ($($it.File)) -> $dest ..." -ForegroundColor Cyan
        & curl.exe -L --fail --continue-at - --silent --show-error -o $dest $it.Url
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        $sizeGb = [math]::Round((Get-Item $dest).Length / 1GB, 3)
        Write-Host "Downloaded $dest ($sizeGb GB)" -ForegroundColor Green
    }
    exit 0
}

if ($Action -eq "StartCpuServer") {
    if (-not $llamaServer) { throw "llama-server.exe not found in $llamaDir. Run -Action DownloadLlamaCpp first." }
    if (-not (Test-Path $ModelPath)) { throw "Model GGUF not found at $ModelPath." }
    if ($ModelPreset -eq "qwen4") {
        Write-Host "Starting Qwen4 0-GPU + SSD-Engram CPU server on http://127.0.0.1:$Port/v1 (-ngl 0 -t $Threads -c $CtxSize -np 1 --load-mode mmap --lazy-mode on -ot per_layer_token_embd=CPU --reasoning off --jinja -fa on --cache-reuse 256 --presence-penalty 0.0)..." -ForegroundColor Green
        & $llamaServer.FullName -m $ModelPath -ngl 0 -t $Threads -c $CtxSize -np 1 --load-mode mmap --lazy-mode on -ot per_layer_token_embd=CPU --reasoning off --jinja -fa on --cache-reuse 256 --presence-penalty 0.0 --host 127.0.0.1 --port $Port
    } else {
        Write-Host "Starting 0-GPU CPU server on http://127.0.0.1:$Port/v1 (-ngl 0 -t $Threads -c $CtxSize -np 1 --jinja -fa on --no-reasoning-preserve --reasoning-budget 0 --cache-reuse 256 --min-p 0)..." -ForegroundColor Green
        & $llamaServer.FullName -m $ModelPath -ngl 0 -t $Threads -c $CtxSize -np 1 --jinja -fa on --no-reasoning-preserve --reasoning-budget 0 --cache-reuse 256 --host 127.0.0.1 --port $Port --min-p 0
    }
    exit $LASTEXITCODE
}

if ($Action -eq "WslOpensetGuide") {
    Write-Host "Inside WSL2 Ubuntu (optional fastest ternary path):" -ForegroundColor Cyan
    Write-Host "  export CUDA_VISIBLE_DEVICES=''"
    Write-Host "  git clone https://github.com/opensetlabs/openset-llm.git && cd openset-llm && ./install.sh"
    Write-Host "  ./serve --threads $Threads --spec"
    exit 0
}
