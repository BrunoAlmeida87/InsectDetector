param(
    [switch]$SkipSelfTest
)

$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$build = Join-Path $repo '.build'
$wheels = Join-Path $build 'wheels'
$python = Join-Path $repo '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) {
    $command = Get-Command python -ErrorAction SilentlyContinue
    if (-not $command) { throw 'Instale o Python com pip ou execute instalar.bat.' }
    $python = $command.Source
}

function Run-Checked {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Program terminou com código $LASTEXITCODE"
    }
}

New-Item -ItemType Directory -Path $build, $wheels -Force | Out-Null
$goCommand = Get-Command go -ErrorAction SilentlyContinue
if ($goCommand) {
    $go = $goCommand.Source
} else {
    $go = Join-Path $build 'tools\go\bin\go.exe'
    if (-not (Test-Path $go)) {
        $zip = Join-Path $build 'go.zip'
        Run-Checked 'curl.exe' @('-fL', '--retry', '3', 'https://go.dev/dl/go1.24.6.windows-amd64.zip', '-o', $zip)
        Expand-Archive -LiteralPath $zip -DestinationPath (Join-Path $build 'tools') -Force
    }
}

$pythonZip = Join-Path $build 'python.zip'
if (-not (Test-Path $pythonZip)) {
    Run-Checked 'curl.exe' @('-fL', '--retry', '3', 'https://api.nuget.org/v3-flatcontainer/python/3.12.10/python.3.12.10.nupkg', '-o', $pythonZip)
}

# Keep exactly one wheel for each package expected by pack.py.
Get-ChildItem -LiteralPath $wheels -Filter '*.whl' -File | Remove-Item
Run-Checked $python @(
    '-m', 'pip', 'download', '--only-binary=:all:', '--no-deps',
    '--platform', 'win_amd64', '--python-version', '3.12',
    '--implementation', 'cp', '--abi', 'cp312', '-d', $wheels,
    'numpy==2.4.6', 'opencv-python-headless==4.14.0.94',
    'PySide6-Essentials==6.8.3', 'shiboken6==6.8.3',
    'av==17.1.0', 'psutil==7.2.2'
)

Push-Location $build
$oldPath = $env:PATH
try {
    $env:PATH = (Split-Path $go -Parent) + ';' + $oldPath
    Run-Checked $python @((Join-Path $repo 'portable\pack.py'))
} finally {
    $env:PATH = $oldPath
    Pop-Location
}

$output = Join-Path $repo 'InsectDetector.exe'
Copy-Item -LiteralPath (Join-Path $build 'InsectDetector.exe') -Destination $output -Force
if (-not $SkipSelfTest) {
    $process = Start-Process -FilePath $output -ArgumentList '--self-test' -Wait -PassThru -WindowStyle Hidden
    if ($process.ExitCode -ne 0) {
        throw "Self-test falhou. Consulte $env:LOCALAPPDATA\InsectDetector\inicializacao.log"
    }
}
Write-Output "Executável pronto: $output"
