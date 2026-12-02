#!/bin/sh
# FILE-MAP:
# purpose: >
#   Public macOS bootstrap. Downloads a pinned uv (sha256 checked), installs a pinned Python with it inside the install
#   root and runs publico/baixar.py with that Python (entrar, concluir or local ZIP SOMA). Root precedence: --raiz,
#   then EZON_DECISAO_RAIZ, then $HOME/.ezon-decisao.
# plain: >
#   Primeiro arquivo que o aluno roda no Mac: prepara o Python e chama o baixar.py.
# depends_on:
#   - path: baixar.py
#     uses: [entrar, concluir, baixar, --raiz, --nome, --sem-exemplo, --pacote, --soma]
#     kind: critical
# used_by:
#   - ../tests/test_publico.py
#   - (entry point)
# touches:
#   db_tables: []
#   env: [EZON_DECISAO_RAIZ, UV_PYTHON_INSTALL_DIR, UV_CACHE_DIR, UV_PYTHON_BIN_DIR, UV_NO_CONFIG]
#   config_files: []
#   cache_keys: []
# effects:
#   - GET github.com/astral-sh/uv/releases/download/<UV_VERSAO>/uv-<alvo>.tar.gz
#   - writes <root>/bin/uv, <root>/python and <root>/cache only; no PATH, shell profile or ~/.local/bin
# invariants:
#   - baixar.py must match BAIXAR_SHA256 and uv must match its pinned sha256 before anything runs
#   - the interpreter running baixar.py is the uv-managed Python under <root>/python
#   - never pipes a download into a shell
# category: tooling
# END-FILE-MAP
# Instalador do pacote de formulários de decisão (macOS).
# Uso:
#   sh instalar.sh [entrar] [--raiz PASTA]                       entra com o GitHub e mostra o código
#   sh instalar.sh concluir --nome NOME [--sem-exemplo]          conclui o login e instala
#   sh instalar.sh local ZIP SOMA --nome NOME [--sem-exemplo]    instala de um pacote local (testes)
# Tudo fica dentro da raiz: --raiz, senão EZON_DECISAO_RAIZ, senão $HOME/.ezon-decisao. Nada vai para o PATH nem
# para o perfil do shell.
# Constantes fixadas; trocar de versão exige atualizar o hash conferido abaixo.
UV_VERSAO="0.13.9"
UV_SHA256_AARCH64_DARWIN="5aeca67f2283f75235de40d0bd9c0a5bbc5fce23b6d48b3bf9fa1b2db08382ca"
UV_SHA256_X86_64_DARWIN="617a3211261b0fc739562f0071aa34e9739797c510208ede8e2977c30903d041"
PYTHON_VERSAO="3.12.16"
BAIXAR_SHA256="295a7ff7f834b494c5ba18665eed104845b302c4bf695fa39a5cab13f2d33388"

set -eu

falha() {
  printf '%s\n' "$1" >&2
  exit 1
}

if [ "$(uname -s)" != "Darwin" ]; then
  falha "Este instalador é para macOS. No Windows, use o instalar.ps1."
fi

case "$(uname -m)" in
  arm64) alvo="aarch64-apple-darwin"; uv_soma="$UV_SHA256_AARCH64_DARWIN" ;;
  x86_64) alvo="x86_64-apple-darwin"; uv_soma="$UV_SHA256_X86_64_DARWIN" ;;
  *) falha "Não conheço o processador deste Mac ($(uname -m))." ;;
esac

aqui=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
raiz="${EZON_DECISAO_RAIZ:-$HOME/.ezon-decisao}"

# O modo é a primeira palavra; sem ela, o padrão é entrar. O resto vai direto para o baixar.py,
# menos o --raiz, que o instalador resolve uma vez só (vence EZON_DECISAO_RAIZ).
modo="entrar"
case "${1:-}" in
  entrar|concluir|local) modo="$1"; shift ;;
esac
if [ "$modo" = "local" ]; then
  [ "$#" -ge 2 ] || falha "Uso: sh instalar.sh local ZIP SOMA --nome NOME"
  pacote="$1"; soma="$2"; shift 2
fi
restam=$#
while [ "$restam" -gt 0 ]; do
  arg="$1"; shift; restam=$((restam - 1))
  case "$arg" in
    --raiz)
      [ "$restam" -ge 1 ] || falha "Falta a pasta depois de --raiz."
      raiz="$1"; shift; restam=$((restam - 1)) ;;
    --raiz=*) raiz="${arg#--raiz=}" ;;
    *) set -- "$@" "$arg" ;;
  esac
done
[ -n "$raiz" ] || falha "A pasta de instalação está vazia."
case "$raiz" in
  /*) ;;
  *) raiz="$PWD/$raiz" ;;
esac
while [ "${raiz%/}" != "$raiz" ] && [ -n "${raiz%/}" ]; do raiz="${raiz%/}"; done

# O baixar.py ao lado do script precisa ser o que este instalador conhece.
[ -f "$aqui/baixar.py" ] || falha "Falta o baixar.py ao lado do instalador. Baixe os dois arquivos de novo pelo link da mentoria."
real=$(shasum -a 256 "$aqui/baixar.py" | cut -d' ' -f1)
if [ "$real" != "$BAIXAR_SHA256" ]; then
  falha "O instalador está corrompido; baixe de novo pelo link da mentoria."
fi

mkdir -p "$raiz/bin"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

# Um uv que já está na raiz só vale se for a versão fixada; senão baixa de novo, com o hash conferido.
uv_ok=0
if [ -x "$raiz/bin/uv" ]; then
  case "$("$raiz/bin/uv" --version 2>/dev/null || true)" in
    "uv $UV_VERSAO "*|"uv $UV_VERSAO") uv_ok=1 ;;
  esac
fi
if [ "$uv_ok" -ne 1 ]; then
  echo "Baixando o uv $UV_VERSAO..."
  arquivo="uv-$alvo.tar.gz"
  curl -fsSL -o "$tmp/$arquivo" "https://github.com/astral-sh/uv/releases/download/$UV_VERSAO/$arquivo" \
    || falha "Não consegui baixar o uv. Confira sua conexão e tente de novo."
  real=$(shasum -a 256 "$tmp/$arquivo" | cut -d' ' -f1)
  if [ "$real" != "$uv_soma" ]; then
    falha "O arquivo do uv baixado não confere com o esperado; nada foi instalado."
  fi
  tar -xzf "$tmp/$arquivo" -C "$tmp" "uv-$alvo/uv"
  mv "$tmp/uv-$alvo/uv" "$raiz/bin/uv"
  chmod 755 "$raiz/bin/uv"
fi

# O Python do uv mora dentro da raiz, junto com o cache, para sair tudo junto na desinstalação.
export UV_PYTHON_INSTALL_DIR="$raiz/python"
export UV_CACHE_DIR="$raiz/cache"
export UV_PYTHON_BIN_DIR="$raiz/python/bin"
export UV_NO_CONFIG=1
# Variáveis do uv que o ambiente do aluno pode trazer e que mudariam de onde o Python vem.
unset UV_PYTHON_DOWNLOADS UV_PYTHON_PREFERENCE UV_PYTHON_INSTALL_MIRROR

echo "Preparando o Python $PYTHON_VERSAO..."
"$raiz/bin/uv" python install --no-bin "$PYTHON_VERSAO" >&2 \
  || falha "Não consegui instalar o Python. Confira sua conexão e tente de novo."
py=$("$raiz/bin/uv" python find --managed-python "$PYTHON_VERSAO") \
  || falha "Não encontrei o Python que acabei de instalar."
case "$py" in
  "$raiz/python/"*) ;;
  *) falha "O Python ficou fora da pasta de instalação ($py); nada foi feito." ;;
esac

codigo=0
case "$modo" in
  local) "$py" -I -B "$aqui/baixar.py" baixar --raiz "$raiz" --pacote "$pacote" --soma "$soma" "$@" || codigo=$? ;;
  *) "$py" -I -B "$aqui/baixar.py" "$modo" --raiz "$raiz" "$@" || codigo=$? ;;
esac
exit "$codigo"
