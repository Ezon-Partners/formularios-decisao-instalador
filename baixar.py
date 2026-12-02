#!/usr/bin/env python3
"""FILE-MAP:
purpose: >
  Public bootstrap and updater for the student decision-form package. Login is the GitHub App device flow in two
  commands (entrar prints the code, opens the browser and exits; concluir polls for the token), because coding
  agents only show a command's output after it exits. baixar fetches the latest release of the private
  repository (or a local zip for the CI), checks it against sha256.sum, extracts it into versoes/<version>/,
  points atual.txt at it, keeps one previous version and hands over to that version's instalador/instalar.py.
depends_on:
  - path: ../instalador/instalar.py
    uses: [--raiz, --nome, --sem-exemplo, exit code 2]
    kind: critical
used_by:
  - ../tests/test_baixar_login.py
  - ../tests/test_baixar_release.py
  - ../cli/decision_form.py
  - (entry point)
touches:
  db_tables: []
  env: [EZON_DECISAO_RAIZ]
  config_files: []
  cache_keys: []
effects:
  - POST https://github.com/login/device/code and /login/oauth/access_token
  - GET /repos/{REPO}/releases/latest and the two release assets (zip and sha256.sum)
  - _request/http are the HTTP layer; the default opener drops Authorization on cross-host redirects
  - opens the system browser on the verification URL
  - writes login-pendente.json, credencial.json, atual.txt, anterior.txt and versoes/ under the install root only
  - runs <root>/versoes/<v>/instalador/instalar.py with sys.executable -I -B and returns its exit code
invariants:
  - Python standard library only
  - nothing is written outside the install root (instalar.py writes the skill and the instruction blocks)
  - credencial.json and login-pendente.json are chmod 0600 outside Windows
  - network/parse/5xx failures become GitHubUnreachable (pt-BR), never tracebacks
  - device-flow calls never raise the repository-access message (404 only in http)
  - the token is only sent to api.github.com URLs (asset URLs are checked before the download)
  - a zip is extracted only after its sha256 matches and every entry name passed the checks; extraction goes to a
    temporary folder inside versoes/ that is renamed into place, so a failed install leaves no version folder
  - deleting (prune) never follows a symlink or a Windows junction out of the root; a linked versoes/ makes prune
    and install_zip stop before touching anything
  - atual.txt/anterior.txt only count when they hold a plain version name (VERSION_RE, no ".."); else missing
  - an update whose latest release is already current and intact downloads nothing and only reruns instalar.py
  - concluir with a stale login-pendente.json and a saved credential drops the stale file and uses the credential
  - exit codes: 0 ok, 1 error, 2 missing name (from instalar.py), 3 not authorized yet, 4 no login, 5 no
    repository access, 6 credential rejected
  - student-facing messages are pt-BR
category: tooling
END-FILE-MAP
"""
import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import zipfile
from pathlib import Path, PurePosixPath

CLIENT_ID = "Iv23li4Mupq5J8CCIpn8"
REPO = "Ezon-Partners/formularios-decisao"
API = "https://api.github.com"

DEVICE_CODE_URL = "https://github.com/login/device/code"
TOKEN_URL = "https://github.com/login/oauth/access_token"
GRANT_TYPE = "urn:ietf:params:oauth:grant-type:device_code"

MSG_ACCESS_INACTIVE = (
    "Seu acesso ao repositório não está ativo. Se você acabou de entrar na "
    "mentoria, aceite o convite do repositório que chegou no seu e-mail do "
    "GitHub ou em github.com/notifications; se não, fale com a equipe."
)


MSG_UNREACHABLE = (
    "Não consegui falar com o GitHub (sem conexão ou resposta inválida). "
    "Tente de novo em instantes."
)


class GitHubUnreachable(RuntimeError):
    pass


class AccessInactive(Exception):
    pass


class TokenRejected(Exception):
    pass


class NotAuthorizedYet(Exception):
    pass


class LoginExpired(Exception):
    pass


def default_root() -> Path:
    env = os.environ.get("EZON_DECISAO_RAIZ")
    return Path(env) if env else Path.home() / ".ezon-decisao"


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Never forward Authorization to a different host (signed storage URLs)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None:
            old_host = urllib.parse.urlparse(req.full_url).hostname
            new_host = urllib.parse.urlparse(newurl).hostname
            if old_host != new_host:
                new.remove_header("Authorization")
        return new


def _default_open(req, timeout=None):
    return urllib.request.build_opener(_SafeRedirectHandler).open(req, timeout=timeout)


def _request(method, url, *, token=None, data=None, accept="application/json", opener=None):
    """Raw request: returns (status, body) for every HTTP status."""
    opener = opener or _default_open
    headers = {"User-Agent": "ezon-decisao", "Accept": accept}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = None
    if data is not None:
        body = urllib.parse.urlencode(data).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with opener(req, timeout=30) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()
    except OSError:  # URLError, TimeoutError, connection errors
        raise GitHubUnreachable(MSG_UNREACHABLE) from None


def http(method, url, *, token=None, data=None, accept="application/json", opener=None):
    """Repository-access request: maps 404/401 to the student-facing errors."""
    code, body = _request(method, url, token=token, data=data, accept=accept, opener=opener)
    if code == 404:
        raise AccessInactive(MSG_ACCESS_INACTIVE)
    if code == 401:
        raise TokenRejected(
            "O GitHub recusou sua credencial. Rode o login de novo (comando entrar)."
        )
    return code, body


def _login_request(url, data, opener):
    """Device-flow POST: returns the parsed JSON reply, never the repo-access errors."""
    code, raw = _request("POST", url, data=data, opener=opener)
    if code >= 500:
        raise GitHubUnreachable(MSG_UNREACHABLE)
    try:
        reply = json.loads(raw)
    except ValueError:
        raise GitHubUnreachable(MSG_UNREACHABLE) from None
    if not isinstance(reply, dict):
        raise GitHubUnreachable(MSG_UNREACHABLE)
    if code != 200:
        raise RuntimeError(
            f"O GitHub recusou o pedido de login (HTTP {code}, {reply.get('error', 'sem detalhe')}). "
            "A configuração do aplicativo de login pode estar errada. Avise a equipe."
        )
    return reply


def _require_client_id():
    if not CLIENT_ID:
        raise RuntimeError("Instalador sem CLIENT_ID configurado. Avise a equipe.")


def _write_private_json(path, obj):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(obj, fh)
    if os.name != "nt":
        os.chmod(path, 0o600)  # also fixes a pre-existing file with looser mode


def start_login(root, *, opener=None, open_browser=webbrowser.open):
    _require_client_id()
    root = Path(root)
    reply = _login_request(DEVICE_CODE_URL, {"client_id": CLIENT_ID}, opener)
    if not all(k in reply for k in ("device_code", "user_code", "verification_uri", "expires_in")):
        raise RuntimeError(
            f"O GitHub recusou o pedido de login ({reply.get('error', 'resposta incompleta')}). "
            "A configuração do aplicativo de login pode estar errada. Avise a equipe."
        )
    root.mkdir(parents=True, exist_ok=True)
    _write_private_json(root / "login-pendente.json", {
        "device_code": reply["device_code"],
        "interval": reply.get("interval", 5),
        "expires_at": time.time() + reply["expires_in"],
    })
    open_browser(reply["verification_uri"])
    return {"user_code": reply["user_code"], "verification_uri": reply["verification_uri"]}


def finish_login(root, *, max_wait=75, opener=None, sleep=time.sleep, now=time.time):
    _require_client_id()
    root = Path(root)
    pending_path = root / "login-pendente.json"
    again = "Rode o comando entrar de novo."
    try:
        pending = json.loads(pending_path.read_text())
        interval = pending["interval"]
        device_code = pending["device_code"]
        expires_at = pending["expires_at"]
    except (OSError, ValueError, KeyError, TypeError):
        raise LoginExpired(f"Nenhum login em andamento. {again}") from None
    deadline = now() + max_wait

    def expire(message):
        pending_path.unlink(missing_ok=True)
        raise LoginExpired(message)

    while True:
        if now() >= expires_at:
            expire(f"O código expirou. {again}")
        reply = _login_request(TOKEN_URL, {
            "client_id": CLIENT_ID,
            "device_code": device_code,
            "grant_type": GRANT_TYPE,
        }, opener)
        if "access_token" in reply:
            token = reply["access_token"]
            _write_private_json(root / "credencial.json", {"token": token})
            pending_path.unlink(missing_ok=True)
            return token
        error = reply.get("error")
        if error == "slow_down":
            interval += 5
        elif error in ("expired_token", "access_denied"):
            expire(f"O login expirou ou foi negado. {again}")
        elif error != "authorization_pending":
            raise RuntimeError(
                f"O GitHub devolveu um erro inesperado no login ({error}). Avise a equipe."
            )
        if now() + interval > deadline:
            raise NotAuthorizedYet(
                "Ainda não autorizado. Termine a autorização no navegador e rode concluir de novo."
            )
        sleep(interval)


def read_token(root):
    path = Path(root) / "credencial.json"
    try:
        token = json.loads(path.read_text()).get("token")
    except (OSError, ValueError, AttributeError):  # missing or damaged file: same as never logged in
        return None
    return token if isinstance(token, str) and token else None


# --- Release download and local install ---------------------------------------------------------------------

ZIP_NAME = re.compile(r"formularios-decisao-(.+)\.zip")
SUMS_NAME = "sha256.sum"
VERSION_RE = re.compile(r"[0-9][0-9A-Za-z.+-]{0,40}")
MSG_BAD_SUM = "o pacote baixado não confere com o sha256.sum; nada foi instalado"
MSG_NO_LOGIN = "Você ainda não entrou no GitHub por este instalador. Rode o comando entrar."


def _ensure_ok(code, what):
    if code != 200:
        raise RuntimeError(
            f"O GitHub respondeu HTTP {code} ao {what}. Tente de novo em instantes; se continuar, avise a equipe."
        )


def latest_release(token: str, *, opener=None) -> dict:
    code, body = http("GET", f"{API}/repos/{REPO}/releases/latest", token=token,
                      accept="application/vnd.github+json", opener=opener)
    _ensure_ok(code, "buscar a versão mais nova")
    try:
        release = json.loads(body)
    except ValueError:
        raise GitHubUnreachable(MSG_UNREACHABLE) from None
    if not isinstance(release, dict):
        raise GitHubUnreachable(MSG_UNREACHABLE)
    return release


def download_asset(token: str, asset: dict, *, opener=None) -> bytes:
    url = asset.get("url", "")
    if not url.startswith(f"{API}/"):  # the token only goes to the API host; storage is reached by redirect
        raise RuntimeError(f"O release tem um arquivo com endereço inesperado ({url}). Avise a equipe.")
    code, body = http("GET", url, token=token, accept="application/octet-stream", opener=opener)
    _ensure_ok(code, f"baixar {asset.get('name', 'o pacote')}")
    return body


def _pick_assets(release: dict) -> tuple[dict, dict]:
    assets = [a for a in release.get("assets") or [] if isinstance(a, dict)]
    zips = [a for a in assets if ZIP_NAME.fullmatch(str(a.get("name", "")))]
    sums = [a for a in assets if a.get("name") == SUMS_NAME]
    if len(zips) != 1 or len(sums) != 1:
        raise RuntimeError("A versão mais nova não traz o pacote e o sha256.sum como esperado. Avise a equipe.")
    return zips[0], sums[0]


def verify(zip_bytes: bytes, sums_text: str, name: str) -> None:
    digest = hashlib.sha256(zip_bytes).hexdigest()
    for line in sums_text.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and parts[1].lstrip("*") == name:
            if parts[0].lower() == digest:
                return
            break
    raise ValueError(MSG_BAD_SUM)


def _bad_entry(info: zipfile.ZipInfo, dest: Path) -> bool:
    name = info.filename
    if not name or "\\" in name or ":" in name or "\x00" in name or name.startswith("/"):
        return True  # backslash, drive letter (C:), Windows stream (a:b), absolute path
    if ".." in PurePosixPath(name).parts:
        return True
    if (info.external_attr >> 16) & 0o170000 == 0o120000:  # symlink entry
        return True
    target = (dest / name).resolve()
    return target != dest and dest not in target.parents


def safe_extract(zip_bytes: bytes, dest: Path) -> None:
    """Extract into dest only after every entry name passed the checks; nothing is written otherwise."""
    dest = Path(dest).resolve()
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile:
        raise ValueError("o pacote baixado não é um zip válido; nada foi instalado") from None
    with zf:
        infos = zf.infolist()
        for info in infos:
            if _bad_entry(info, dest):
                raise ValueError(f"o pacote tem um caminho inválido ({info.filename!r}); nada foi instalado")
        for info in infos:
            target = dest / info.filename
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)


def _read_marker(path: Path) -> str | None:
    """A version name from atual.txt/anterior.txt; anything unreadable or not a plain version counts as missing."""
    try:
        value = path.read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return None
    return value if VERSION_RE.fullmatch(value) and ".." not in value else None


def _write_marker(path: Path, value: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(value, encoding="utf-8")  # no line break: the .cmd launcher reads it with set /p
    os.replace(tmp, path)


def current(root: Path) -> str | None:
    return _read_marker(Path(root) / "atual.txt")


def previous(root: Path) -> str | None:
    return _read_marker(Path(root) / "anterior.txt")


def set_current(root: Path, version: str) -> None:
    root = Path(root)
    old = current(root)
    if old and old != version:
        _write_marker(root / "anterior.txt", old)
    _write_marker(root / "atual.txt", version)


def _is_link(path: Path) -> bool:
    """Symlink or Windows junction (Path.is_symlink misses junctions; is_junction only exists from 3.12)."""
    if os.path.islink(path):
        return True
    is_junction = getattr(path, "is_junction", None)
    if is_junction and is_junction():
        return True
    try:
        return bool(getattr(os.lstat(path), "st_file_attributes", 0) & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT
    except OSError:
        return False


def _remove(path: Path) -> None:
    """Delete path without ever following a link or junction out of it."""
    if _is_link(path):
        try:
            os.unlink(path)
        except OSError:
            os.rmdir(path)  # a Windows junction is removed as a directory entry
    elif path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def _refuse_linked_versoes(root: Path) -> None:
    if _is_link(root / "versoes"):
        raise RuntimeError(f"A pasta {root / 'versoes'} é um atalho para outro lugar, então não mexi em nada. "
                           "Apague esse atalho e rode o instalador de novo.")


def prune(root: Path) -> None:
    root = Path(root)
    _refuse_linked_versoes(root)
    keep = {current(root), previous(root)} - {None}
    folder = root / "versoes"
    if not folder.is_dir():
        return
    for entry in folder.iterdir():
        if entry.name not in keep:
            _remove(entry)


def rollback(root: Path) -> str:
    root = Path(root)
    now, before = current(root), previous(root)
    if not before or not (root / "versoes" / before).is_dir():
        raise RuntimeError("Não há versão anterior guardada para voltar.")
    _write_marker(root / "atual.txt", before)
    if now:
        _write_marker(root / "anterior.txt", now)
    return before


def _zip_version(zip_bytes: bytes, name: str) -> str:
    match = ZIP_NAME.fullmatch(name)
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            inside = zf.read("VERSION").decode("utf-8").strip()
    except (zipfile.BadZipFile, KeyError, UnicodeDecodeError):
        raise ValueError("o pacote baixado não tem um arquivo VERSION legível; nada foi instalado") from None
    if not match or match.group(1) != inside or not VERSION_RE.fullmatch(inside):
        raise ValueError(f"o nome do pacote ({name}) não bate com a versão dentro dele; nada foi instalado")
    return inside


def install_zip(root: Path, zip_bytes: bytes, sums_text: str, name: str) -> str:
    """Verify, extract into versoes/<version>/ through a temporary folder, point atual.txt at it and prune."""
    root = Path(root)
    _refuse_linked_versoes(root)
    verify(zip_bytes, sums_text, name)
    version = _zip_version(zip_bytes, name)
    folder = root / "versoes"
    folder.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".novo-", dir=folder))
    final, aside = folder / version, None
    try:
        safe_extract(zip_bytes, staging)
        if os.path.lexists(final):  # same version again: move the old copy aside, never delete it first
            aside = staging.with_name(staging.name.replace(".novo-", ".velho-", 1))
            os.rename(final, aside)
        try:
            staging.rename(final)
        except OSError:
            if aside and not os.path.lexists(final):
                os.rename(aside, final)
                aside = None
            raise
    finally:
        if os.path.lexists(staging):
            _remove(staging)
    if aside:
        try:
            _remove(aside)
        except OSError:
            pass  # not in atual/anterior, so the next prune removes it
    set_current(root, version)
    prune(root)
    return version


def _intact(root: Path, version: str) -> bool:
    folder = Path(root) / "versoes" / version
    if _is_link(folder):
        return False
    try:
        inside = (folder / "VERSION").read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return False
    return inside == version and all((folder / rel).is_file() for rel in
                                     ("cli/decision_form.py", "instalador/instalar.py", "instalador/agentes.py"))


def install_release(root: Path, *, token: str | None = None, package: Path | None = None,
                    sums: Path | None = None, opener=None) -> str:
    if package:
        package = Path(package)
        version = install_zip(root, package.read_bytes(), Path(sums).read_text(encoding="utf-8"), package.name)
        print(f"Versão {version} conferida e instalada.")
        return version
    token = token or read_token(root)
    if not token:
        raise LoginExpired(MSG_NO_LOGIN)
    asset, sums_asset = _pick_assets(latest_release(token, opener=opener))
    version = ZIP_NAME.fullmatch(asset["name"]).group(1)
    if version == current(root) and _intact(root, version):
        print(f"Você já está na versão mais nova ({version}); só regravei a skill e os blocos.")
        return version
    zip_bytes = download_asset(token, asset, opener=opener)
    sums_text = download_asset(token, sums_asset, opener=opener).decode("utf-8", "replace")
    version = install_zip(root, zip_bytes, sums_text, asset["name"])
    print(f"Versão {version} baixada e conferida.")
    return version


def run_installer(root: Path, version: str, nome: str | None, sem_exemplo: bool) -> int:
    script = Path(root) / "versoes" / version / "instalador" / "instalar.py"
    if not script.is_file():
        raise RuntimeError(f"A versão {version} está incompleta (falta {script}). Rode o instalador de novo.")
    cmd = [sys.executable, "-I", "-B", str(script), "--raiz", str(root)]
    if nome:
        cmd += ["--nome", nome]
    if sem_exemplo:
        cmd.append("--sem-exemplo")
    sys.stdout.flush()  # our lines first, then the installer's
    return subprocess.run(cmd, check=False).returncode


def _baixar(root: Path, args, token: str | None = None) -> int:
    if getattr(args, "voltar", False):
        version = rollback(root)
        print(f"Voltei para a versão {version}.")
        return run_installer(root, version, args.nome, True)
    version = install_release(root, token=token, package=getattr(args, "pacote", None),
                              sums=getattr(args, "soma", None))
    return run_installer(root, version, args.nome, args.sem_exemplo)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="baixar.py")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_in = sub.add_parser("entrar")
    p_in.add_argument("--raiz")
    # Accepted and ignored: a student who passes the concluir flags to entrar must not hit an argparse error (exit 2).
    p_in.add_argument("--nome")
    p_in.add_argument("--sem-exemplo", action="store_true")
    p_out = sub.add_parser("concluir")
    p_out.add_argument("--raiz")
    p_out.add_argument("--esperar", type=float, default=75)
    p_get = sub.add_parser("baixar")
    p_get.add_argument("--raiz")
    p_get.add_argument("--voltar", action="store_true")
    p_get.add_argument("--pacote")
    p_get.add_argument("--soma")
    for p in (p_out, p_get):
        p.add_argument("--nome")
        p.add_argument("--sem-exemplo", action="store_true")
    args = parser.parse_args(argv)
    if args.cmd == "baixar" and bool(args.pacote) != bool(args.soma):
        parser.error("--pacote e --soma andam juntos")
    root = Path(args.raiz) if args.raiz else default_root()

    try:
        if args.cmd == "entrar":
            info = start_login(root)
            print(f"Abra {info['verification_uri']} e digite o código: {info['user_code']}")
            print('Depois que autorizar, rode o mesmo comando trocando "entrar" por "concluir".')
            return 0
        if args.cmd == "baixar":
            return _baixar(root, args)
        token, saved = None, read_token(root)
        pending = root / "login-pendente.json"
        if pending.exists() or not saved:
            try:
                token = finish_login(root, max_wait=args.esperar)
                print("Login concluído.")
            except LoginExpired:
                if not saved:
                    raise
                pending.unlink(missing_ok=True)  # stale code from an old entrar; the saved credential still works
                print("O login que estava pendente expirou; sigo com a credencial que já estava salva.")
        return _baixar(root, args, token)
    except NotAuthorizedYet as exc:
        print(exc, file=sys.stderr)
        return 3
    except LoginExpired as exc:
        print(exc, file=sys.stderr)
        return 4
    except AccessInactive as exc:
        print(exc, file=sys.stderr)
        return 5
    except TokenRejected as exc:
        print(exc, file=sys.stderr)
        return 6
    except (RuntimeError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"Não consegui gravar ou ler um arquivo da instalação: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
