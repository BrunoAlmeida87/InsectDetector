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

# Hashes SHA-256 conferidos com o banco de checksums do Go (sum.golang.org) e
# com o catálogo do NuGet. Um download diferente interrompe a compilação.
$goVersion = 'v0.0.1-go1.24.6.windows-amd64'
$goHash = 'C6E65E16D62EFA3274B794AB8356FBB2AAB592DF6383311D88122CD539404325'
$pythonHash = '0EB85C2DFCCCCF1B17352DE4C397F69194035B7D37149EACC16F1147D93DE3B8'

function Assert-Hash {
    param([string]$Path, [string]$Expected)
    $actual = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
    if ($actual -ne $Expected) {
        Remove-Item -LiteralPath $Path -Force
        throw "Hash inesperado em $Path ($actual). O arquivo foi apagado; tente novamente."
    }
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
    # Mesmo pacote que o comando go baixa ao trocar de versão, servido pelo
    # proxy oficial de módulos.
    $go = Join-Path $build "tools\golang.org\toolchain@$goVersion\bin\go.exe"
    if (-not (Test-Path $go)) {
        $zip = Join-Path $build 'go.zip'
        Run-Checked 'curl.exe' @('-fL', '--retry', '3', "https://proxy.golang.org/golang.org/toolchain/@v/$goVersion.zip", '-o', $zip)
        Assert-Hash $zip $goHash
        Expand-Archive -LiteralPath $zip -DestinationPath (Join-Path $build 'tools') -Force
    }
}

$pythonZip = Join-Path $build 'python.zip'
if (-not (Test-Path $pythonZip)) {
    Run-Checked 'curl.exe' @('-fL', '--retry', '3', 'https://api.nuget.org/v3-flatcontainer/python/3.12.10/python.3.12.10.nupkg', '-o', $pythonZip)
}
Assert-Hash $pythonZip $pythonHash

# Keep exactly one wheel for each package expected by pack.py.
Get-ChildItem -LiteralPath $wheels -Filter '*.whl' -File | Remove-Item
# --require-hashes recusa qualquer wheel cujo hash não esteja na lista.
Run-Checked $python @(
    '-m', 'pip', 'download', '--only-binary=:all:', '--no-deps', '--require-hashes',
    '--platform', 'win_amd64', '--python-version', '3.12',
    '--implementation', 'cp', '--abi', 'cp312', '-d', $wheels,
    '-r', (Join-Path $repo 'portable\requirements-windows.txt')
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
