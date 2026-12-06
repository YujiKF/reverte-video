"""reverte-video: cole o link de um vídeo e receba um prompt para recriá-lo com IA.

Uso: python app.py [--port N] [--no-browser]

Servidor local (http.server) + yt-dlp (download) + Gemini (análise) + ffmpeg (quadros).
Inspirado no vidreverse (MIT): https://github.com/filiksyos/vidreverse
"""

import argparse
import ipaddress
import json
import mimetypes
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import uuid
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import yt_dlp

import analysis

BASE_DIR = Path(__file__).resolve().parent
LANG_CODES = tuple(analysis.LANGS)
MAX_BODY = 4096
MAX_URL_LEN = 2048
MAX_JOBS_KEPT = 50
DEFAULT_MAX_MB = 200
DEFAULT_MAX_MINUTES = 10
FRAME_MAX_PX = 576
KEY_ENV = "GEMINI_API_KEY"
_PARTIAL_SUFFIXES = (".part", ".ytdl", ".temp", ".tmp")
_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_FILE_RE = re.compile(r"^(?:frame-[0-9]{1,2}\.jpg|prompt\.md)$")
_KEY_RE = re.compile(r"^[A-Za-z0-9_.\-]{20,400}$")  # chaves novas ("AQ.…") têm ponto
_QUOTES = "\"'“”‘’`"
BROWSERS = ("firefox", "chrome", "edge", "safari", "brave", "chromium", "opera", "vivaldi")
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home", ".corp", ".intranet")

JOBS: dict[str, dict] = {}
_LOCK = threading.Lock()


class InvalidURL(ValueError):
    """Link rejeitado; a mensagem já é legível para o usuário (pt-BR)."""


class VideoRejected(Exception):
    """Vídeo fora dos limites (tamanho/duração); mensagem legível."""


# --------------------------------------------------------------------------- config


def output_dir() -> Path:
    path = Path(os.environ.get("REVERTE_DIR") or BASE_DIR / "saida").expanduser()
    path.mkdir(parents=True, exist_ok=True)
    return path.resolve()


def env_file() -> Path:
    return Path(os.environ.get("REVERTE_ENV_FILE") or BASE_DIR / ".env")


def _int_env(name: str, default: int) -> int:
    try:
        value = int(os.environ.get(name, "").strip())
    except ValueError:
        return default
    return value if value > 0 else default


def max_bytes() -> int:
    return _int_env("MAX_MB", DEFAULT_MAX_MB) * 1024 * 1024


def max_seconds() -> int:
    return _int_env("MAX_MINUTES", DEFAULT_MAX_MINUTES) * 60


def ffmpeg_location() -> str | None:
    """Caminho do ffmpeg embutido (imageio-ffmpeg) se não houver um no PATH; senão None."""
    if shutil.which("ffmpeg"):
        return None
    try:
        import imageio_ffmpeg

        exe = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001 - pacote ausente ou binário indisponível: sem ffmpeg
        return None
    return exe if exe and Path(exe).is_file() else None


def ffmpeg_exe() -> str | None:
    return shutil.which("ffmpeg") or ffmpeg_location()


def has_ffmpeg() -> bool:
    return ffmpeg_exe() is not None


# --------------------------------------------------------------------------- chave (.env)


def _parse_env_line(line: str) -> tuple[str, str] | None:
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        return None
    name, _, value = line.removeprefix("export ").partition("=")
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    return name.strip(), value


def load_env_file() -> None:
    """Carrega o .env para os.environ sem sobrescrever variáveis já definidas."""
    try:
        text = env_file().read_text(encoding="utf-8")
    except OSError:
        return
    for line in text.splitlines():
        pair = _parse_env_line(line)
        if pair and pair[0] and pair[1] and pair[0] != KEY_ENV:  # a chave é tratada à parte
            os.environ.setdefault(*pair)


def _file_key() -> str:
    """Chave salva pela página no .env (vale sobre a variável de ambiente)."""
    try:
        text = env_file().read_text(encoding="utf-8")
    except OSError:
        return ""
    for line in text.splitlines():
        pair = _parse_env_line(line)
        if pair and pair[0] == KEY_ENV:
            return pair[1].strip()
    return ""


def get_api_key() -> str:
    return _file_key() or os.environ.get(KEY_ENV, "").strip()


def key_source() -> str:
    """"file" (salva pela página/.env), "env" (variável de ambiente do sistema) ou ""."""
    if _file_key():
        return "file"
    return "env" if os.environ.get(KEY_ENV, "").strip() else ""


def clean_api_key(key: object) -> str:
    """Tira espaços e aspas das pontas; ValueError se o formato não for de uma chave."""
    text = key.strip().strip(_QUOTES).strip() if isinstance(key, str) else ""
    if not _KEY_RE.match(text):
        raise ValueError("Chave inválida. Copie a chave inteira, sem espaços nem aspas.")
    return text


def save_api_key(key: object) -> None:
    """Grava no .env (permissão 600); a chave da página passa a valer. Nunca ecoa a chave."""
    key = clean_api_key(key)
    path = env_file()
    try:
        old = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        old = []
    kept = [ln for ln in old if (_parse_env_line(ln) or ("",))[0] != KEY_ENV]
    text = "\n".join([*kept, f"{KEY_ENV}={key}"]) + "\n"
    tmp = path.with_name(path.name + f".{uuid.uuid4().hex[:8]}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    try:
        path.chmod(0o600)
    except OSError:
        pass  # Windows: sem permissões POSIX


def env_browser() -> str:
    value = os.environ.get("REVERTE_COOKIES_BROWSER", "").strip().lower()
    return value if value in BROWSERS else ""


def config_view() -> dict:
    return {
        "cookies_browser": env_browser(),
        "browsers": list(BROWSERS),
        "ffmpeg": has_ffmpeg(),
        "gemini_configured": bool(get_api_key()),
        "key_source": key_source(),
        "model": analysis.model_name(),
        "max_mb": max_bytes() // (1024 * 1024),
        "max_minutes": max_seconds() // 60,
        "languages": list(LANG_CODES),
    }


# --------------------------------------------------------------------------- validação


def _blocked_ip(ip: ipaddress._BaseAddress) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return not ip.is_global or ip.is_multicast


def _literal_ip(host: str) -> ipaddress._BaseAddress | None:
    """IP escrito no host, inclusive formas antigas (2130706433, 0x7f.1, 127.1)."""
    try:
        return ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        pass
    if re.fullmatch(r"[0-9a-fx.]+", host) and re.search(r"[0-9]", host):
        try:
            return ipaddress.IPv4Address(socket.inet_aton(host))
        except OSError:
            return None
    return None


def validate_url(raw: object) -> str:
    """Devolve a URL limpa ou levanta InvalidURL. Aceita qualquer site público."""
    if not isinstance(raw, str) or not raw.strip():
        raise InvalidURL("Cole o link do vídeo.")
    url = raw.strip()
    if len(url) > MAX_URL_LEN or any(c.isspace() or ord(c) < 32 or c == "\\" for c in url):
        raise InvalidURL("Link inválido.")
    try:
        parts = urlsplit(url)
        host = parts.hostname
        port = parts.port
    except ValueError:
        raise InvalidURL("Link inválido.") from None
    if parts.scheme not in ("http", "https") or not host:
        raise InvalidURL("O link deve começar com http:// ou https://.")
    if parts.username or parts.password or port not in (None, 80, 443):
        raise InvalidURL("Link inválido.")
    host = host.lower().rstrip(".")
    ip = _literal_ip(host)
    if ip is not None:
        if _blocked_ip(ip):
            raise InvalidURL("Links para endereços locais ou de rede privada não são aceitos.")
    elif "." not in host or host == "localhost" or host.endswith(_BLOCKED_SUFFIXES):
        raise InvalidURL("Links para endereços locais ou de rede privada não são aceitos.")
    return url


def resolves_private(host: str) -> bool:
    """True se o nome resolve para endereço local/privado (checagem extra contra SSRF)."""
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except OSError:
        return False  # sem DNS: deixa o yt-dlp falhar com a mensagem dele
    for info in infos:
        try:
            if _blocked_ip(ipaddress.ip_address(info[4][0].split("%")[0])):
                return True
        except ValueError:
            continue
    return False


def resolve_output(rel: str) -> Path | None:
    """Arquivo `<id>/<nome>` dentro de saida/ (só frame-N.jpg e prompt.md), ou None."""
    parts = rel.split("/")
    if len(parts) != 2 or not _ID_RE.match(parts[0]) or not _FILE_RE.match(parts[1]):
        return None
    root = output_dir()
    path = (root / parts[0] / parts[1]).resolve()
    if path.parent.parent != root or not path.is_file():
        return None
    return path


# --------------------------------------------------------------------------- jobs


def _update(job_id: str, **fields) -> None:
    with _LOCK:
        job = JOBS[job_id]
        if "progress" in fields:  # só avança
            fields["progress"] = max(job["progress"], fields["progress"])
        job.update(fields)


def _redact(text: str) -> str:
    for key in (get_api_key(), os.environ.get(KEY_ENV, "").strip()):
        if key:
            text = text.replace(key, "***")
    return text


def friendly_error(exc: Exception) -> str:
    if isinstance(exc, analysis.KeyRejected):
        if key_source() == "env":
            return (
                "O Google recusou a chave do Gemini. Ela vem da variável de ambiente "
                "GEMINI_API_KEY do sistema. Cole uma chave nova no campo da página (a chave "
                "salva pela página passa a valer sobre a do ambiente) ou corrija a variável."
            )
        return (
            "O Google recusou a chave do Gemini salva neste app. Cole uma chave nova no campo "
            "abaixo (confira se copiou inteira em aistudio.google.com/apikey)."
        )
    if isinstance(exc, VideoRejected | analysis.AnalysisError):
        return str(exc)
    msg = re.sub(r"\x1b\[[0-9;]*m", "", str(exc))
    msg = re.sub(r"^(ERROR:\s*)+", "", msg.strip())
    low = msg.lower()
    if "unsupported url" in low:
        return (
            "Não encontrei um vídeo nesse link, ou o site não é suportado pelo yt-dlp. "
            "Confira se o link abre um vídeo público."
        )
    if any(k in low for k in ("cookies database", "decrypt", "keyring", "cookie database")):
        return (
            "Não consegui ler os cookies do navegador escolhido. Feche o navegador e tente de "
            "novo, ou use o Firefox (o mais confiável) ou um cookies.txt em REVERTE_COOKIES."
        )
    if any(k in low for k in ("login", "cookies", "sign in", "rate-limit", "empty media", "bot")):
        return (
            "A plataforma exigiu login ou limitou o acesso. Escolha \"Usar login do navegador\" "
            "na página (Firefox é o mais confiável) ou configure REVERTE_COOKIES_BROWSER / "
            "REVERTE_COOKIES com um cookies.txt (veja o README)."
        )
    if "private" in low:
        return "Este vídeo é privado."
    if "unavailable" in low or "not available" in low or "does not exist" in low:
        return "Vídeo indisponível (removido, privado ou bloqueado na sua região)."
    if "no video" in low or "requested format" in low:
        return "Não encontrei um vídeo nesse link (talvez seja só imagem ou texto)."
    if isinstance(exc, FileNotFoundError):
        return str(exc)
    return "Não foi possível baixar: " + (_redact(msg)[:200] or "erro desconhecido")


def build_ydl_opts(outtmpl: str, hook=None, browser: str = "") -> dict:
    opts: dict = {
        "outtmpl": outtmpl,
        "noplaylist": True,
        "playlist_items": "1",
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "max_filesize": max_bytes(),
        "restrictfilenames": True,
    }
    if hook:
        opts["progress_hooks"] = [hook]
    ffmpeg = ffmpeg_location()
    if ffmpeg:
        opts["ffmpeg_location"] = ffmpeg
    if has_ffmpeg():  # até 720p, mp4 com áudio (junta vídeo+áudio quando preciso)
        opts["format"] = (
            "bv*[height<=720][ext=mp4]+ba[ext=m4a]/b[height<=720][ext=mp4]"
            "/bv*[height<=720]+ba/b[height<=720]/w"
        )
        opts["format_sort"] = ["res:720", "vcodec:h264", "ext:mp4:m4a"]
        opts["merge_output_format"] = "mp4"
    else:  # sem ffmpeg não dá para juntar vídeo+áudio: usa um formato único
        opts["format"] = "b[height<=720][ext=mp4]/b[ext=mp4]/b"
    cookies = os.environ.get("REVERTE_COOKIES")
    if cookies:
        if not Path(cookies).expanduser().is_file():
            raise FileNotFoundError("REVERTE_COOKIES aponta para um arquivo que não existe.")
        opts["cookiefile"] = str(Path(cookies).expanduser())
    browser = browser or os.environ.get("REVERTE_COOKIES_BROWSER", "").strip().lower()
    if browser:
        if browser not in BROWSERS:
            raise ValueError(
                "REVERTE_COOKIES_BROWSER inválido. Use um destes: " + ", ".join(BROWSERS) + "."
            )
        opts["cookiesfrombrowser"] = (browser,)
    return opts


def _estimated_size(info: dict) -> int:
    formats = info.get("requested_formats") or [info]
    return sum(int(f.get("filesize") or f.get("filesize_approx") or 0) for f in formats)


def check_limits(info: dict) -> None:
    if info.get("is_live"):
        raise VideoRejected("Transmissões ao vivo não são suportadas.")
    duration = info.get("duration")
    if isinstance(duration, int | float) and duration > max_seconds():
        mins, secs = divmod(int(duration), 60)
        raise VideoRejected(
            f"O vídeo tem {mins}:{secs:02d} e o limite é {max_seconds() // 60} min. "
            "Aumente MAX_MINUTES se quiser (veja o README)."
        )
    if _estimated_size(info) > max_bytes():
        raise VideoRejected(
            f"O vídeo é maior que o limite de {max_bytes() // (1024 * 1024)} MB. "
            "Aumente MAX_MB se quiser (veja o README)."
        )


def _find_video(tmp: Path) -> Path | None:
    files = [
        p for p in tmp.glob("video.*") if p.is_file() and not p.name.endswith(_PARTIAL_SUFFIXES)
    ]
    return max(files, key=lambda p: p.stat().st_size) if files else None


def download_video(url: str, tmp: Path, hook=None, browser: str = "") -> tuple[Path, dict]:
    """Baixa só o primeiro vídeo para `tmp`. Devolve (arquivo, info)."""
    host = urlsplit(url).hostname or ""
    if resolves_private(host):
        raise InvalidURL("Links para endereços locais ou de rede privada não são aceitos.")
    opts = build_ydl_opts(str(tmp / "video.%(ext)s"), hook, browser)
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False) or {}
        if info.get("entries"):  # playlist/carrossel: só o primeiro item
            info = next(iter(info["entries"]), None) or {}
        if not info:
            raise VideoRejected("Não encontrei um vídeo nesse link.")
        check_limits(info)
        ydl.process_ie_result(info, download=True)
    path = _find_video(tmp)
    if path is None:
        raise VideoRejected("Não consegui baixar o vídeo (nenhum arquivo foi gerado).")
    if path.stat().st_size > max_bytes():
        raise VideoRejected(
            f"O vídeo é maior que o limite de {max_bytes() // (1024 * 1024)} MB. "
            "Aumente MAX_MB se quiser (veja o README)."
        )
    return path, info


def extract_frames(video: Path, timestamps: list[float], dest: Path) -> list[tuple[float, str]]:
    """Extrai um JPEG (até 576px) por instante. Devolve [(segundos, nome)] dos que deram certo."""
    exe = ffmpeg_exe()
    if not exe:
        return []
    scale = (
        f"scale=w='min({FRAME_MAX_PX},iw)':h='min({FRAME_MAX_PX},ih)'"
        ":force_original_aspect_ratio=decrease"
    )
    out: list[tuple[float, str]] = []
    for seconds in timestamps:
        name = f"frame-{len(out) + 1}.jpg"
        cmd = [exe, "-v", "error", "-y", "-ss", f"{seconds:.3f}", "-i", str(video),
               "-frames:v", "1", "-vf", scale, "-q:v", "4", str(dest / name)]
        try:
            subprocess.run(cmd, check=True, capture_output=True, timeout=60)
        except (OSError, subprocess.SubprocessError):
            (dest / name).unlink(missing_ok=True)
            continue
        if (dest / name).is_file() and (dest / name).stat().st_size > 0:
            out.append((seconds, name))
    return out


def run_job(job_id: str, url: str, lang: str, browser: str = "") -> None:
    tmp = Path(tempfile.mkdtemp(prefix="reverte-"))
    dest = output_dir() / job_id

    def hook(d: dict) -> None:
        downloaded = d.get("downloaded_bytes") or 0
        if downloaded > max_bytes():
            raise VideoRejected(
                f"O vídeo é maior que o limite de {max_bytes() // (1024 * 1024)} MB."
            )
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            if total:
                pct = min(int(downloaded * 30 / total), 29)
                _update(job_id, status="downloading", progress=pct)

    def on_stage(status: str, message: str) -> None:
        _update(job_id, status=status, message=message, progress={"uploading": 32}.get(status, 55))

    try:
        _update(job_id, status="downloading", message="Baixando o vídeo…", progress=1)
        video, info = download_video(url, tmp, hook, browser)
        duration = info.get("duration") if isinstance(info.get("duration"), int | float) else None
        data = analysis.analyze_video(get_api_key(), video, duration, lang, on_stage)

        _update(job_id, status="analyzing", message="Extraindo quadros de referência…", progress=90)
        dest.mkdir(parents=True, exist_ok=True)
        references = extract_frames(video, data["reference_timestamps"], dest)
        markdown = analysis.build_markdown(data, lang, references)
        (dest / "prompt.md").write_text(markdown, encoding="utf-8")
        frames = [
            {"seconds": sec, "time": analysis.format_timestamp(sec), "url": f"/saida/{job_id}/{n}"}
            for sec, n in references
        ]
        _update(
            job_id, status="done", progress=100, message="Pronto!", prompt=markdown, frames=frames
        )
    except Exception as exc:  # noqa: BLE001 - qualquer falha vira mensagem para o usuário
        shutil.rmtree(dest, ignore_errors=True)
        _update(
            job_id,
            status="error",
            message=friendly_error(exc),
            key_rejected=isinstance(exc, analysis.KeyRejected),
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def start_job(url: str, lang: str, browser: str = "") -> str:
    job_id = uuid.uuid4().hex
    with _LOCK:
        finished = [k for k, j in JOBS.items() if j["status"] in ("done", "error")]
        for old in finished[: max(0, len(JOBS) - MAX_JOBS_KEPT)]:
            del JOBS[old]
        JOBS[job_id] = {
            "id": job_id,
            "status": "queued",
            "progress": 0,
            "message": "Na fila…",
            "key_rejected": False,
            "prompt": None,
            "frames": [],
        }
    threading.Thread(target=run_job, args=(job_id, url, lang, browser), daemon=True).start()
    return job_id


def job_view(job_id: str) -> dict | None:
    with _LOCK:
        job = JOBS.get(job_id)
        return dict(job) if job else None


# --------------------------------------------------------------------------- HTTP


class Handler(BaseHTTPRequestHandler):
    server_version = "ReverteVideo/1.0"

    def log_message(self, format, *args):  # noqa: A002 - assinatura da stdlib
        if "/api/status/" not in self.path:
            super().log_message(format, *args)

    # -- helpers
    def _json(self, data: dict, status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _host_ok(self) -> bool:
        # Bloqueia DNS rebinding: só aceita acesso via localhost.
        host = self.headers.get("Host", "")
        host = host.split("]")[0] + "]" if host.startswith("[") else host.split(":")[0]
        return host.lower() in ("127.0.0.1", "localhost", "[::1]")

    def _guard(self) -> bool:
        if self._host_ok():
            return True
        self._json({"error": "Host não permitido."}, HTTPStatus.FORBIDDEN)
        return False

    def _read_json(self) -> dict | None:
        """Corpo JSON (objeto) ou None, já respondendo com o erro."""
        # Exigir JSON impede que outros sites disparem ações via <form>.
        if not self.headers.get("Content-Type", "").lower().startswith("application/json"):
            self._json({"error": "Content-Type deve ser application/json."}, 415)
            return None
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = -1
        if not 0 < length <= MAX_BODY:
            self._json({"error": "Corpo da requisição inválido."}, HTTPStatus.BAD_REQUEST)
            return None
        try:
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError
        except ValueError:
            self._json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
            return None
        return data

    # -- rotas
    def do_GET(self):  # noqa: N802
        if not self._guard():
            return
        path = urlsplit(self.path).path
        if path in ("/", "/index.html"):
            self._serve_index()
        elif path == "/api/config":
            self._json(config_view())
        elif path.startswith("/api/status/"):
            view = job_view(path[len("/api/status/"):])
            if view is None:
                self._json({"error": "Tarefa não encontrada."}, HTTPStatus.NOT_FOUND)
            else:
                self._json(view)
        elif path.startswith("/saida/"):
            self._serve_output(unquote(path[len("/saida/"):]))
        else:
            self._json({"error": "Não encontrado."}, HTTPStatus.NOT_FOUND)

    def do_POST(self):  # noqa: N802
        if not self._guard():
            return
        route = urlsplit(self.path).path
        if route not in ("/api/generate", "/api/key"):
            self._json({"error": "Não encontrado."}, HTTPStatus.NOT_FOUND)
            return
        data = self._read_json()
        if data is None:
            return
        if route == "/api/key":
            self._post_key(data)
        else:
            self._post_generate(data)

    def _post_key(self, data: dict) -> None:
        try:
            key = clean_api_key(data.get("key"))
        except ValueError as exc:
            self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        verdict = analysis.check_api_key(key)  # chamada barata ao Gemini, antes de gravar
        if verdict == "rejected":
            self._json(
                {
                    "error": "O Google recusou essa chave. Confira se copiou inteira em "
                    "aistudio.google.com/apikey."
                },
                HTTPStatus.BAD_REQUEST,
            )
            return
        try:
            save_api_key(key)
        except OSError:
            self._json({"error": "Não consegui gravar o arquivo .env."}, 500)
            return
        view = {"gemini_configured": True, "verified": verdict == "ok"}
        if verdict != "ok":
            view["warning"] = (
                "Chave salva, mas não consegui conferi-la com o Google agora (rede ou "
                "instabilidade). Se a geração falhar, confira a chave."
            )
        self._json(view)

    def _post_generate(self, data: dict) -> None:
        lang = data.get("lang", "en")
        if lang not in LANG_CODES:
            self._json({"error": "Idioma inválido."}, HTTPStatus.BAD_REQUEST)
            return
        browser = data.get("browser") or ""
        if browser not in ("", "none", *BROWSERS):
            self._json({"error": "Navegador inválido."}, HTTPStatus.BAD_REQUEST)
            return
        browser = "" if browser == "none" else browser
        try:
            url = validate_url(data.get("url"))
        except InvalidURL as exc:
            self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        if not get_api_key():
            self._json(
                {"error": "Cole a chave do Gemini antes de gerar o prompt."},
                HTTPStatus.BAD_REQUEST,
            )
            return
        self._json({"id": start_job(url, lang, browser)}, HTTPStatus.ACCEPTED)

    def _serve_index(self) -> None:
        body = (BASE_DIR / "index.html").read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _serve_output(self, rel: str) -> None:
        path = resolve_output(rel)
        if path is None:
            self._json({"error": "Arquivo não encontrado."}, HTTPStatus.NOT_FOUND)
            return
        ctype = (
            "text/markdown; charset=utf-8"
            if path.suffix == ".md"
            else mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        )
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(path.stat().st_size))
        self.send_header("Content-Disposition", f"inline; filename=\"{quote(path.name)}\"")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        with path.open("rb") as fh:
            shutil.copyfileobj(fh, self.wfile)


def make_server(port: int = 8000) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server


PORT_DEFAULT = 8000
PORT_TRIES = 11  # 8000..8010


def bind_server(port: int | None) -> ThreadingHTTPServer:
    """Com porta explícita, usa só ela; sem porta, tenta 8000..8010 até achar uma livre."""
    if port is not None:
        return make_server(port)
    for candidate in range(PORT_DEFAULT, PORT_DEFAULT + PORT_TRIES):
        try:
            return make_server(candidate)
        except OSError:
            continue
    raise OSError("nenhuma porta livre entre 8000 e 8010")


def main() -> None:
    parser = argparse.ArgumentParser(description="Gera um prompt para recriar um vídeo com IA.")
    parser.add_argument(
        "--port", type=int, default=None, help="porta (padrão: 8000, ou a próxima livre até 8010)"
    )
    parser.add_argument("--no-browser", action="store_true", help="não abre o navegador")
    args = parser.parse_args()
    sys.stdout.reconfigure(line_buffering=True)  # mensagens na hora
    load_env_file()

    try:
        server = bind_server(args.port)
    except OSError:
        motivo = (
            f"a porta {args.port} está ocupada ou indisponível; tente outra com --port"
            if args.port is not None
            else f"as portas {PORT_DEFAULT} a {PORT_DEFAULT + PORT_TRIES - 1} estão ocupadas"
        )
        raise SystemExit(f"Não foi possível iniciar o servidor: {motivo}.") from None
    url = f"http://127.0.0.1:{server.server_address[1]}"
    print()
    print("  reverte-video está rodando!")
    print(f"  Abra no navegador: {url}")
    print(f"  Resultados salvos em: {output_dir()}")
    print("  Para parar: feche esta janela (ou Ctrl+C).")
    print()
    if not get_api_key():
        print("Aviso: GEMINI_API_KEY não configurada — a página vai pedir a chave.")
    if not has_ffmpeg():
        print("Aviso: ffmpeg não encontrado — sem quadros de referência e vídeo em formato único.")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nAté logo!")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
