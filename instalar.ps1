# FILE-MAP:
# purpose: >
#   Public Windows bootstrap. Downloads a pinned uv (sha256 checked), installs a pinned Python with it inside the
#   install root and runs publico\baixar.py with that Python (entrar, concluir or local). Root precedence: -Raiz,
#   then EZON_DECISAO_RAIZ, then %USERPROFILE%\.ezon-decisao.
# plain: >
#   Primeiro arquivo que o aluno roda no Windows: prepara o Python e chama o baixar.py.
# depends_on:
#   - path: baixar.py
#     uses: [entrar, concluir, baixar, --raiz, --nome, --sem-exemplo, --pacote, --soma]
#     kind: critical
# used_by:
#   - ../tests/test_publico.py
#   - (entry point)
# touches:
#   db_tables: []
#   env: [EZON_DECISAO_RAIZ, USERPROFILE, UV_PYTHON_INSTALL_DIR, UV_CACHE_DIR, UV_PYTHON_BIN_DIR, UV_NO_CONFIG]
#   config_files: []
#   cache_keys: []
# effects:
#   - GET github.com/astral-sh/uv/releases/download/<UV_VERSAO>/uv-x86_64-pc-windows-msvc.zip
#   - writes <root>\bin\uv.exe, <root>\python and <root>\cache only; no PATH, profile or registry (--no-registry)
# invariants:
#   - baixar.py must match BAIXAR_SHA256 and uv.exe must match its pinned sha256 before anything runs
#   - the interpreter running baixar.py is the uv-managed Python under <root>\python
#   - never pipes a download into a shell; Windows PowerShell 5.1 compatible (no &&, UTF-8 BOM)
# category: tooling
# END-FILE-MAP
# Instalador do pacote de formulários de decisão (Windows PowerShell 5.1 ou mais novo).
# Uso:
#   powershell -ExecutionPolicy Bypass -File instalar.ps1                          (entra com o GitHub e mostra o código)
#   powershell -ExecutionPolicy Bypass -File instalar.ps1 -Modo concluir -Nome "Ana" [-SemExemplo]
#   powershell -ExecutionPolicy Bypass -File instalar.ps1 -Modo local -Pacote ZIP -Soma SHA -Nome "Ana" [-SemExemplo]
# Tudo fica dentro da raiz: -Raiz, senão EZON_DECISAO_RAIZ, senão %USERPROFILE%\.ezon-decisao. Nada vai para o PATH nem
# para o registro.
# Constantes fixadas; trocar de versão exige atualizar o hash conferido abaixo.
param(
    [ValidateSet('entrar', 'concluir', 'local')]
    [string]$Modo = 'entrar',
    [string]$Nome,
    [string]$Pacote,
    [string]$Soma,
    [string]$Raiz,
    [switch]$SemExemplo
)

$UV_VERSAO = '0.13.9'
$UV_SHA256_X86_64_WINDOWS = 'edd61f7f5728a56cc62455386661860bdfc7bab65872f39b0c25bdcc1d8e1beb'
$PYTHON_VERSAO = '3.12.16'
$BAIXAR_SHA256 = '295a7ff7f834b494c5ba18665eed104845b302c4bf695fa39a5cab13f2d33388'

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
# Acentos do caminho do usuário (nome de usuário com acento) e das mensagens passam por pipe: tudo em UTF-8.
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false

function Falhar([string]$mensagem) {
    [Console]::Error.WriteLine($mensagem)
    exit 1
}

# O uv só publica o binário de 64 bits que usamos; em Windows de 32 bits ou ARM sem emulação não há o que fazer.
if (-not [Environment]::Is64BitOperatingSystem) {
    Falhar 'Este instalador precisa de um Windows de 64 bits.'
}
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

$aqui = Split-Path -Parent $MyInvocation.MyCommand.Path
$raiz = $Raiz
if (-not $raiz) { $raiz = $env:EZON_DECISAO_RAIZ }
if (-not $raiz) { $raiz = Join-Path $env:USERPROFILE '.ezon-decisao' }
# Caminho absoluto e sem barra final, para a conferência do prefixo do Python.
$raiz = [IO.Path]::GetFullPath($raiz).TrimEnd('\', '/')

if ($Modo -eq 'local' -and (-not $Pacote -or -not $Soma)) {
    Falhar 'Uso: instalar.ps1 -Modo local -Pacote ZIP -Soma SHA -Nome NOME'
}

# O baixar.py ao lado do script precisa ser o que este instalador conhece.
$baixar = Join-Path $aqui 'baixar.py'
if (-not (Test-Path -LiteralPath $baixar)) {
    Falhar 'Falta o baixar.py ao lado do instalador. Baixe os dois arquivos de novo pelo link da mentoria.'
}
$real = (Get-FileHash -LiteralPath $baixar -Algorithm SHA256).Hash.ToLower()
if ($real -ne $BAIXAR_SHA256) {
    Falhar 'O instalador está corrompido; baixe de novo pelo link da mentoria.'
}

$pastaBin = Join-Path $raiz 'bin'
New-Item -ItemType Directory -Force -Path $pastaBin | Out-Null
$uv = Join-Path $pastaBin 'uv.exe'
$tmp = Join-Path ([IO.Path]::GetTempPath()) ('ezon-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Force -Path $tmp | Out-Null

try {
    # Um uv que já está na raiz só vale se for a versão fixada; senão baixa de novo, com o hash conferido.
    $uvOk = $false
    if (Test-Path -LiteralPath $uv) {
        $ErrorActionPreference = 'Continue'
        $versaoUv = & $uv --version
        $ErrorActionPreference = 'Stop'
        if ($LASTEXITCODE -eq 0 -and ([string]@($versaoUv)[0]).StartsWith("uv $UV_VERSAO")) { $uvOk = $true }
    }
    if (-not $uvOk) {
        Write-Host "Baixando o uv $UV_VERSAO..."
        $arquivo = Join-Path $tmp 'uv-x86_64-pc-windows-msvc.zip'
        try {
            Invoke-WebRequest -UseBasicParsing -ErrorAction Stop -OutFile $arquivo `
                -Uri "https://github.com/astral-sh/uv/releases/download/$UV_VERSAO/uv-x86_64-pc-windows-msvc.zip"
        } catch {
            Falhar 'Não consegui baixar o uv. Confira sua conexão e tente de novo.'
        }
        $real = (Get-FileHash -LiteralPath $arquivo -Algorithm SHA256).Hash.ToLower()
        if ($real -ne $UV_SHA256_X86_64_WINDOWS) {
            Falhar 'O arquivo do uv baixado não confere com o esperado; nada foi instalado.'
        }
        $extraido = Join-Path $tmp 'uv'
        Expand-Archive -LiteralPath $arquivo -DestinationPath $extraido -Force
        Copy-Item -LiteralPath (Join-Path $extraido 'uv.exe') -Destination $uv -Force
    }

    # O Python do uv mora dentro da raiz, junto com o cache, para sair tudo junto na desinstalação.
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $raiz 'python'
    $env:UV_CACHE_DIR = Join-Path $raiz 'cache'
    $env:UV_PYTHON_BIN_DIR = Join-Path (Join-Path $raiz 'python') 'bin'
    $env:UV_NO_CONFIG = '1'
    # Variáveis do uv que o ambiente do aluno pode trazer e que mudariam de onde o Python vem.
    Remove-Item Env:UV_PYTHON_DOWNLOADS, Env:UV_PYTHON_PREFERENCE, Env:UV_PYTHON_INSTALL_MIRROR -ErrorAction SilentlyContinue

    # Em Windows PowerShell 5.1 o stderr de um programa nativo pode virar erro terminante com 'Stop': nas chamadas
    # nativas vale só o código de saída.
    Write-Host "Preparando o Python $PYTHON_VERSAO..."
    $ErrorActionPreference = 'Continue'
    & $uv python install --no-bin --no-registry $PYTHON_VERSAO
    $codigoInstalar = $LASTEXITCODE
    if ($codigoInstalar -eq 0) {
        $saida = & $uv python find --managed-python $PYTHON_VERSAO
        $codigoAchar = $LASTEXITCODE
    }
    $ErrorActionPreference = 'Stop'
    if ($codigoInstalar -ne 0) {
        Falhar 'Não consegui instalar o Python. Confira sua conexão e tente de novo.'
    }
    $py = [string]@($saida)[0]
    if ($codigoAchar -ne 0 -or -not $py) {
        Falhar 'Não encontrei o Python que acabei de instalar.'
    }
    $pastaPython = (Join-Path $raiz 'python') + [IO.Path]::DirectorySeparatorChar
    if (-not ([string]$py).StartsWith($pastaPython, [StringComparison]::OrdinalIgnoreCase)) {
        Falhar "O Python ficou fora da pasta de instalação ($py); nada foi feito."
    }

    $argumentos = @('-I', '-B', $baixar)
    if ($Modo -eq 'local') {
        $argumentos += @('baixar', '--raiz', $raiz, '--pacote', $Pacote, '--soma', $Soma)
    } else {
        $argumentos += @($Modo, '--raiz', $raiz)
    }
    if ($Nome) { $argumentos += @('--nome', $Nome) }
    if ($SemExemplo) { $argumentos += '--sem-exemplo' }

    $ErrorActionPreference = 'Continue'
    & $py @argumentos
    $codigo = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
} finally {
    Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
exit $codigo
