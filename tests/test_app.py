"""Testes sem rede: yt-dlp e Gemini são substituídos por falsos."""

import json
import os
import stat
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest
import yt_dlp

import analysis
import app

REAL_CHECK = analysis.check_api_key  # a fixture autouse troca por um falso; aqui é o real

# --------------------------------------------------------------------------- validate_url


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://youtube.com/shorts/abc",
        "https://www.instagram.com/reel/abc/",
        "https://www.tiktok.com/@user/video/123",
        "https://x.com/user/status/123",
        "https://twitter.com/user/status/123",
        "https://www.facebook.com/watch/?v=1",
        "https://www.reddit.com/r/x/comments/abc/titulo/",
        "https://vimeo.com/12345",
        "https://www.kwai.com/@user/video/1",
        "https://br.pinterest.com/pin/123/",
        "https://exemplo.com.br/video.mp4",
        "http://1.1.1.1/video.mp4",
        "https://[2606:4700:4700::1111]/v",
        "  https://youtu.be/abc  \n",
        "HTTPS://YouTube.com:443/watch?v=abc",
    ],
)
def test_validate_url_accepts_public_sites(url):
    assert app.validate_url(url) == url.strip()


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        None,
        123,
        "youtube.com/watch?v=abc",  # sem esquema
        "ftp://youtube.com/abc",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "https://user:pass@youtube.com/watch",
        "https://youtube.com:8080/watch",
        "https://youtube.com/a b",
        "https://evil.com\\@youtube.com/",
        "https://youtube.com/" + "a" * 3000,
    ],
)
def test_validate_url_rejects_malformed(url):
    with pytest.raises(app.InvalidURL):
        app.validate_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/x",
        "http://localhost:80/x",
        "http://LOCALHOST./x",
        "http://app.localhost/x",
        "http://127.0.0.1/x",
        "http://127.1.2.3/x",
        "http://127.1/x",  # forma curta
        "http://2130706433/x",  # 127.0.0.1 em decimal
        "http://0x7f000001/x",  # em hexadecimal
        "http://0.0.0.0/x",
        "http://10.0.0.5/x",
        "http://172.16.0.1/x",
        "http://172.31.255.255/x",
        "http://192.168.0.10/x",
        "http://169.254.169.254/latest/meta-data",
        "http://100.64.0.1/x",  # CGNAT
        "http://224.0.0.1/x",
        "http://[::1]/x",
        "http://[::]/x",
        "http://[fe80::1]/x",
        "http://[fc00::1]/x",
        "http://[::ffff:127.0.0.1]/x",
        "http://[::ffff:10.0.0.1]/x",
        "http://intranet/x",  # sem ponto: nome interno
        "http://servidor.local/x",
        "http://nas.internal/x",
    ],
)
def test_validate_url_rejects_local_and_private(url):
    with pytest.raises(app.InvalidURL, match="locais ou de rede privada"):
        app.validate_url(url)


def test_resolves_private(monkeypatch):
    def fake(host, *a, **k):
        return [(2, 1, 6, "", ("127.0.0.1" if host == "rebind.example" else "93.184.216.34", 0))]

    monkeypatch.undo()  # usa o resolves_private real, não o da fixture autouse
    monkeypatch.setattr(app.socket, "getaddrinfo", fake)
    assert app.resolves_private("rebind.example") is True
    assert app.resolves_private("ok.example") is False


def test_resolves_private_ignores_dns_failure(monkeypatch):
    def boom(*a, **k):
        raise OSError("sem dns")

    monkeypatch.undo()
    monkeypatch.setattr(app.socket, "getaddrinfo", boom)
    assert app.resolves_private("nao-existe.example") is False


# --------------------------------------------------------------------------- saída / traversal


def make_result(job_id="a" * 32, files=("frame-1.jpg", "prompt.md")):
    folder = app.output_dir() / job_id
    folder.mkdir(parents=True, exist_ok=True)
    for name in files:
        (folder / name).write_bytes(b"x")
    return folder


def test_resolve_output_inside_dir():
    folder = make_result()
    assert app.resolve_output(f"{'a' * 32}/frame-1.jpg") == folder / "frame-1.jpg"
    assert app.resolve_output(f"{'a' * 32}/prompt.md") == folder / "prompt.md"
    assert app.resolve_output(f"{'a' * 32}/frame-2.jpg") is None  # não existe


def test_resolve_output_blocks_traversal():
    make_result()
    secret = app.output_dir().parent / "segredo.txt"
    secret.write_text("x")
    (app.output_dir() / "outro").mkdir()
    ident = "a" * 32
    for rel in [
        "../segredo.txt", f"{ident}/../../segredo.txt", f"../{ident}/prompt.md",
        f"{ident}/../{ident}/prompt.md", "/etc/passwd", f"{ident}//prompt.md", ident,
        f"{ident}/", "", "outro/prompt.md", f"{ident}/..\\segredo.txt", f"{ident}/a\0b",
        f"{ident}/.env", f"{ident}/frame-1.jpg/x", f"{'g' * 32}/prompt.md",
        f"{ident}/frame-1.png", f"{ident}/..",
    ]:
        assert app.resolve_output(rel) is None, rel


def test_resolve_output_blocks_symlink_escape():
    folder = make_result()
    secret = app.output_dir().parent / "segredo.txt"
    secret.write_text("x")
    (folder / "frame-9.jpg").symlink_to(secret)
    assert app.resolve_output(f"{'a' * 32}/frame-9.jpg") is None


# --------------------------------------------------------------------------- chave


def test_save_api_key_writes_env_with_600_and_uses_it():
    key = "AIza" + "x" * 35
    app.env_file().write_text("OUTRA=1\nGEMINI_API_KEY=antiga\n")
    app.save_api_key(f"  {key}  ")
    text = app.env_file().read_text()
    assert f"GEMINI_API_KEY={key}\n" in text
    assert "antiga" not in text and "OUTRA=1" in text
    if os.name == "posix":
        assert stat.S_IMODE(app.env_file().stat().st_mode) == 0o600
    assert app.get_api_key() == key
    assert not list(app.env_file().parent.glob(".env.*.tmp"))


@pytest.mark.parametrize("bad", [None, 5, "", "curta", "a b" * 10, "chave\nINJECAO=1" + "x" * 20,
                                 "x" * 500, "a" * 19 + "é", 'AIza"inner"quote' + "x" * 20])
def test_save_api_key_rejects_invalid(bad):
    with pytest.raises(ValueError):
        app.save_api_key(bad)
    assert not app.env_file().exists()
    assert app.get_api_key() == ""


def test_load_env_file_does_not_override_environment(monkeypatch):
    app.env_file().write_text("# c\nGEMINI_API_KEY='do-arquivo'\nexport GEMINI_MODEL=m1\n")
    monkeypatch.setenv("GEMINI_MODEL", "do-ambiente")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    app.load_env_file()
    assert os.environ["GEMINI_MODEL"] == "do-ambiente"
    assert "GEMINI_API_KEY" not in os.environ  # a chave é lida do arquivo por get_api_key
    assert app.get_api_key() == "do-arquivo"


# --------------------------------------------------------------------------- servidor + falsos


class FakeYDL:
    """Imita yt_dlp.YoutubeDL: extract_info(download=False) + process_ie_result(download=True)."""

    last_opts: dict = {}
    info: dict = {}
    error: Exception | None = None
    downloaded: list = []

    def __init__(self, opts):
        type(self).last_opts = opts
        self.opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download=True):
        assert download is False
        if type(self).error:
            raise type(self).error
        return dict(type(self).info)

    def process_ie_result(self, info, download=True):
        type(self).downloaded.append(info)
        for hook in self.opts["progress_hooks"]:
            hook({"status": "downloading", "downloaded_bytes": 50, "total_bytes": 100})
        Path(self.opts["outtmpl"].replace("%(ext)s", "mp4")).write_bytes(b"video-bytes")
        return info


class FakeFiles:
    def __init__(self):
        self.deleted: list[str] = []

    def upload(self, file, config=None):
        return type("F", (), {"name": "files/x", "state": type("S", (), {"name": "ACTIVE"})})()

    def delete(self, name):
        self.deleted.append(name)


class FakeModels:
    def __init__(self, result=None, error=None):
        self.result, self.error = result, error

    def generate_content(self, model, contents, config):
        if self.error:
            raise self.error
        return type("R", (), {"text": json.dumps(self.result)})()


class FakeClient:
    def __init__(self, files, models):
        self.files, self.models = files, models


GEMINI_RESULT = {
    "overview": "Pessoa mostra um produto.",
    "timeline": [
        {"start": 0, "end": 4, "description": "Abertura com o produto."},
        {"start": 4, "end": 9, "description": "Close nas mãos."},
    ],
    "audio_and_delivery": "Voz animada.",
    "script": [{"start": 0, "end": 3, "text": "Olha só que legal"}],
    "reference_timestamps": [1.0, 5.0],
}
KEY = "AIza" + "k" * 35


@pytest.fixture
def fakes(monkeypatch):
    FakeYDL.error = None
    FakeYDL.downloaded = []
    FakeYDL.info = {"title": "t", "duration": 9, "requested_formats": [{"filesize": 1000}]}
    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    files, models = FakeFiles(), FakeModels(result=GEMINI_RESULT)
    monkeypatch.setattr(analysis, "make_client", lambda key, **kw: FakeClient(files, models))
    monkeypatch.setattr(analysis, "POLL_SECONDS", 0)

    def fake_frames(video, timestamps, dest):
        names = []
        for i, sec in enumerate(timestamps, 1):
            (dest / f"frame-{i}.jpg").write_bytes(b"jpg")
            names.append((sec, f"frame-{i}.jpg"))
        return names

    monkeypatch.setattr(app, "extract_frames", fake_frames)
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    return type("Fakes", (), {"files": files, "models": models})


@pytest.fixture
def base_url():
    server = app.make_server(0)
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def request(base, path, body=None, headers=None, method=None):
    data = json.dumps(body).encode() if body is not None else None
    hdrs = {"Content-Type": "application/json"} if data is not None else {}
    hdrs.update(headers or {})
    req = urllib.request.Request(base + path, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read(), resp.headers
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), exc.headers


def post_generate(base, url="https://www.tiktok.com/@a/video/1", lang="en", **extra):
    status, body, _ = request(base, "/api/generate", {"url": url, "lang": lang, **extra})
    return status, json.loads(body)


def wait_job(base, job_id, timeout=5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        _, body, _ = request(base, f"/api/status/{job_id}")
        job = json.loads(body)
        if job["status"] in ("done", "error"):
            return job
        time.sleep(0.02)
    raise AssertionError("job não terminou")


# --------------------------------------------------------------------------- endpoints básicos


def test_index_and_config_do_not_leak_key(base_url, monkeypatch):
    status, body, headers = request(base_url, "/")
    assert status == 200 and b"reverte-video" in body
    assert headers["Content-Type"].startswith("text/html")

    status, body, _ = request(base_url, "/api/config")
    cfg = json.loads(body)
    assert status == 200 and cfg["gemini_configured"] is False
    assert cfg["model"] == "gemini-3.8-flash"
    assert (cfg["max_mb"], cfg["max_minutes"]) == (200, 10)

    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    _, body, _ = request(base_url, "/api/config")
    assert json.loads(body)["gemini_configured"] is True
    assert KEY.encode() not in body


def test_config_reads_limits_and_model_from_env(base_url, monkeypatch):
    monkeypatch.setenv("MAX_MB", "50")
    monkeypatch.setenv("MAX_MINUTES", "3")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-x")
    cfg = json.loads(request(base_url, "/api/config")[1])
    assert (cfg["max_mb"], cfg["max_minutes"], cfg["model"]) == (50, 3, "gemini-x")
    monkeypatch.setenv("MAX_MB", "abc")
    assert json.loads(request(base_url, "/api/config")[1])["max_mb"] == 200


def test_post_key_saves_env_and_never_echoes(base_url):
    status, body, _ = request(base_url, "/api/key", {"key": KEY})
    assert status == 200 and json.loads(body) == {"gemini_configured": True, "verified": True}
    assert KEY.encode() not in body
    assert f"GEMINI_API_KEY={KEY}" in app.env_file().read_text()
    _, body, _ = request(base_url, "/api/config")
    assert KEY.encode() not in body and json.loads(body)["gemini_configured"] is True


def test_post_key_rejects_invalid_without_echo(base_url):
    status, body, _ = request(base_url, "/api/key", {"key": "curta demais"})
    assert status == 400 and b"curta demais" not in body
    assert not app.env_file().exists()


def test_host_header_must_be_localhost(base_url):
    for path in ("/", "/api/config"):
        status, _, _ = request(base_url, path, headers={"Host": "evil.com"})
        assert status == 403
    status, _, _ = request(base_url, "/api/key", {"key": KEY}, headers={"Host": "evil.com"})
    assert status == 403
    assert request(base_url, "/api/config", headers={"Host": "localhost:8000"})[0] == 200


def test_post_requires_json_content_type_and_valid_body(base_url, fakes):
    for path in ("/api/generate", "/api/key"):
        req = urllib.request.Request(
            base_url + path, data=b"url=x", method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(req, timeout=5)
        assert err.value.code == 415
    req = urllib.request.Request(
        base_url + "/api/generate", data=b"{nao json", method="POST",
        headers={"Content-Type": "application/json"},
    )
    with pytest.raises(urllib.error.HTTPError) as err:
        urllib.request.urlopen(req, timeout=5)
    assert err.value.code == 400
    assert request(base_url, "/api/outra", {"a": 1})[0] == 404
    assert FakeYDL.downloaded == []


def test_generate_validates_input(base_url, fakes, monkeypatch):
    status, data = post_generate(base_url, "http://127.0.0.1/x")
    assert status == 400 and "locais" in data["error"]
    status, data = post_generate(base_url, "https://youtu.be/abc", lang="fr")
    assert status == 400 and "Idioma" in data["error"]
    monkeypatch.delenv("GEMINI_API_KEY")
    status, data = post_generate(base_url, "https://youtu.be/abc")
    assert status == 400 and "chave do Gemini" in data["error"]
    assert FakeYDL.downloaded == []


def test_status_unknown_job_404(base_url):
    assert request(base_url, "/api/status/nao-existe")[0] == 404


# --------------------------------------------------------------------------- fluxo completo


def test_full_flow_generates_prompt_frames_and_cleans_up(base_url, fakes):
    status, data = post_generate(base_url, "https://vimeo.com/123", lang="pt")
    assert status == 202
    job = wait_job(base_url, data["id"])
    assert job["status"] == "done", job
    assert job["progress"] == 100
    assert "## Visão geral" in job["prompt"] and "Olha só que legal" in job["prompt"]
    assert [f["time"] for f in job["frames"]] == ["0:01.0", "0:05.0"]
    assert KEY not in json.dumps(job)

    # prompt.md salvo e miniaturas servidas de saida/<id>/
    saved = app.output_dir() / data["id"] / "prompt.md"
    assert saved.read_text(encoding="utf-8") == job["prompt"]
    status, body, headers = request(base_url, job["frames"][0]["url"])
    assert status == 200 and body == b"jpg" and headers["Content-Type"] == "image/jpeg"
    status, body, headers = request(base_url, f"/saida/{data['id']}/prompt.md")
    assert status == 200 and headers["Content-Type"].startswith("text/markdown")

    # arquivo remoto apagado e pasta temporária removida
    assert fakes.files.deleted == ["files/x"]
    assert not list(Path(app.tempfile.gettempdir()).glob("reverte-*"))

    # yt-dlp configurado: 720p mp4, só o primeiro item, limite de tamanho
    opts = FakeYDL.last_opts
    assert "height<=720" in opts["format"] and opts["merge_output_format"] == "mp4"
    assert opts["noplaylist"] is True and opts["playlist_items"] == "1"
    assert opts["max_filesize"] == 200 * 1024 * 1024


def test_serving_blocks_traversal_over_http(base_url, fakes):
    secret = app.output_dir().parent / "segredo.txt"
    secret.write_text("x")
    make_result()
    for path in ("/saida/../segredo.txt", "/saida/%2e%2e/segredo.txt",
                 f"/saida/{'a' * 32}/..%2f..%2fsegredo.txt", "/saida/", f"/saida/{'a' * 32}",
                 f"/saida/{'a' * 32}/%2e%2e/%2e%2e/segredo.txt"):
        status, body, _ = request(base_url, path)
        assert status == 404 and b"x" != body, path
    assert request(base_url, f"/saida/{'a' * 32}/prompt.md")[0] == 200


def test_playlist_uses_first_entry_only(base_url, fakes):
    FakeYDL.info = {"entries": iter([{"title": "um", "duration": 5}, {"title": "dois"}])}
    _, data = post_generate(base_url)
    assert wait_job(base_url, data["id"])["status"] == "done"
    assert [i["title"] for i in FakeYDL.downloaded] == ["um"]


def test_duration_limit_blocks_before_download(base_url, fakes, monkeypatch):
    monkeypatch.setenv("MAX_MINUTES", "1")
    FakeYDL.info = {"title": "longo", "duration": 125}
    _, data = post_generate(base_url)
    job = wait_job(base_url, data["id"])
    assert job["status"] == "error"
    assert "2:05" in job["message"] and "1 min" in job["message"]
    assert FakeYDL.downloaded == [] and fakes.files.deleted == []
    assert not (app.output_dir() / data["id"]).exists()


def test_size_limit_blocks_before_download(base_url, fakes, monkeypatch):
    monkeypatch.setenv("MAX_MB", "1")
    FakeYDL.info = {"title": "grande", "duration": 5,
                    "requested_formats": [{"filesize": 700_000}, {"filesize_approx": 700_000}]}
    _, data = post_generate(base_url)
    job = wait_job(base_url, data["id"])
    assert job["status"] == "error" and "limite de 1 MB" in job["message"]
    assert FakeYDL.downloaded == []


def test_live_stream_is_rejected(base_url, fakes):
    FakeYDL.info = {"title": "ao vivo", "is_live": True}
    _, data = post_generate(base_url)
    assert "ao vivo" in wait_job(base_url, data["id"])["message"]


def test_unsupported_site_message(base_url, fakes):
    FakeYDL.error = yt_dlp.utils.DownloadError("ERROR: Unsupported URL: https://exemplo.com/x")
    _, data = post_generate(base_url, "https://exemplo.com/x")
    job = wait_job(base_url, data["id"])
    assert job["status"] == "error"
    assert "não é suportado pelo yt-dlp" in job["message"]


def test_login_required_mentions_cookies_env(base_url, fakes):
    FakeYDL.error = yt_dlp.utils.DownloadError("ERROR: Sign in to confirm you're not a bot")
    _, data = post_generate(base_url)
    assert "REVERTE_COOKIES" in wait_job(base_url, data["id"])["message"]


def test_cookies_env_is_used_and_validated(monkeypatch, tmp_path):
    cookies = tmp_path / "cookies.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n")
    monkeypatch.setenv("REVERTE_COOKIES", str(cookies))
    assert app.build_ydl_opts("x")["cookiefile"] == str(cookies)
    monkeypatch.setenv("REVERTE_COOKIES", str(tmp_path / "nao-existe.txt"))
    with pytest.raises(FileNotFoundError):
        app.build_ydl_opts("x")


def test_gemini_failure_deletes_remote_file_and_temp_dir(base_url, fakes):
    fakes.models.error = RuntimeError(f"falhou com {KEY}")
    _, data = post_generate(base_url)
    job = wait_job(base_url, data["id"])
    assert job["status"] == "error"
    assert KEY not in json.dumps(job)
    assert fakes.files.deleted == ["files/x"]
    assert not list(Path(app.tempfile.gettempdir()).glob("reverte-*"))
    assert not (app.output_dir() / data["id"]).exists()


def test_no_ffmpeg_uses_single_file_format(monkeypatch):
    monkeypatch.setattr(app, "has_ffmpeg", lambda: False)
    opts = app.build_ydl_opts("x")
    assert "merge_output_format" not in opts and opts["format"].startswith("b[")


def test_extract_frames_without_ffmpeg_returns_empty(monkeypatch, tmp_path):
    monkeypatch.setattr(app, "ffmpeg_exe", lambda: None)
    assert app.extract_frames(tmp_path / "v.mp4", [1.0], tmp_path) == []


def test_extract_frames_skips_failures(monkeypatch, tmp_path):
    monkeypatch.setattr(app, "ffmpeg_exe", lambda: "ffmpeg")
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        if len(calls) == 1:
            raise app.subprocess.CalledProcessError(1, cmd)
        Path(cmd[-1]).write_bytes(b"jpg")

    monkeypatch.setattr(app.subprocess, "run", fake_run)
    out = app.extract_frames(tmp_path / "v.mp4", [1.0, 2.0], tmp_path)
    assert out == [(2.0, "frame-1.jpg")]
    assert "576" in " ".join(calls[0])


# --------------------------------------------------------------------------- login do navegador


def test_browser_selector_rejects_invalid_value(base_url, fakes):
    for bad in ("netscape", "Firefox ", "../chrome", "firefox;rm", 5, ["firefox"], {"a": 1}):
        status, data = post_generate(base_url, browser=bad)
        assert status == 400 and "Navegador inválido" in data["error"], bad
    assert FakeYDL.downloaded == [] and app.JOBS == {}


@pytest.mark.parametrize("browser", ["firefox", "chrome", "edge", "safari", "brave"])
def test_browser_selector_passes_cookiesfrombrowser(base_url, fakes, browser):
    status, data = post_generate(base_url, browser=browser)
    assert status == 202
    assert wait_job(base_url, data["id"])["status"] == "done"
    assert FakeYDL.last_opts["cookiesfrombrowser"] == (browser,)


@pytest.mark.parametrize("value", ["", "none", None])
def test_browser_none_means_no_cookies(base_url, fakes, value):
    _, data = post_generate(base_url, browser=value)
    assert wait_job(base_url, data["id"])["status"] == "done"
    assert "cookiesfrombrowser" not in FakeYDL.last_opts


def test_browser_env_is_default_and_page_choice_wins(base_url, fakes, monkeypatch):
    monkeypatch.setenv("REVERTE_COOKIES_BROWSER", "Firefox")
    assert json.loads(request(base_url, "/api/config")[1])["cookies_browser"] == "firefox"
    _, data = post_generate(base_url)
    wait_job(base_url, data["id"])
    assert FakeYDL.last_opts["cookiesfrombrowser"] == ("firefox",)
    _, data = post_generate(base_url, browser="brave")
    wait_job(base_url, data["id"])
    assert FakeYDL.last_opts["cookiesfrombrowser"] == ("brave",)


def test_invalid_browser_env_is_ignored_in_config_and_fails_job(base_url, fakes, monkeypatch):
    monkeypatch.setenv("REVERTE_COOKIES_BROWSER", "netscape")
    assert json.loads(request(base_url, "/api/config")[1])["cookies_browser"] == ""
    _, data = post_generate(base_url)
    job = wait_job(base_url, data["id"])
    assert job["status"] == "error" and "REVERTE_COOKIES_BROWSER" in job["message"]


def test_login_errors_suggest_browser_login(base_url, fakes):
    FakeYDL.error = yt_dlp.utils.DownloadError("ERROR: Sign in to confirm you're not a bot")
    _, data = post_generate(base_url)
    message = wait_job(base_url, data["id"])["message"]
    assert "login do navegador" in message and "Firefox" in message


def test_unreadable_browser_cookies_message(base_url, fakes):
    FakeYDL.error = yt_dlp.utils.DownloadError("ERROR: could not find chrome cookies database")
    _, data = post_generate(base_url, browser="chrome")
    message = wait_job(base_url, data["id"])["message"]
    assert "cookies do navegador" in message and "Firefox" in message


# ----------------------------------------------------------------- chave: formato e Google

DOTTED = "AQ.Ab8RN6" + "x" * 40 + ".y-z_9"


class GoogleError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


class ListingClient:
    """Cliente falso só com models.list(); registra como foi chamado."""

    def __init__(self, error=None):
        self.error, self.list_kwargs, self.timeout = error, None, None
        self.models = self

    def list(self, **kwargs):
        self.list_kwargs = kwargs
        if self.error:
            raise self.error
        return iter([SimpleNamespace(name="models/gemini-3.8-flash")])


@pytest.fixture
def key_check(monkeypatch):
    """Usa a checagem real da chave, com um cliente falso (sem rede)."""
    monkeypatch.setattr(analysis, "check_api_key", REAL_CHECK)
    holder = SimpleNamespace(client=ListingClient(), keys=[])

    def make(key, timeout_ms=None):
        holder.keys.append(key)
        holder.client.timeout = timeout_ms
        return holder.client

    monkeypatch.setattr(analysis, "make_client", make)
    return holder


def test_key_with_dots_is_accepted_and_saved(base_url, key_check):
    status, body, _ = request(base_url, "/api/key", {"key": DOTTED})
    assert status == 200 and json.loads(body)["verified"] is True
    assert DOTTED.encode() not in body
    assert f"GEMINI_API_KEY={DOTTED}\n" in app.env_file().read_text()
    assert key_check.client.list_kwargs == {"config": {"page_size": 1}}  # uma chamada barata
    assert 0 < key_check.client.timeout <= 10_000  # timeout curto


@pytest.mark.parametrize("raw", [f"  {DOTTED}  ", f'"{DOTTED}"', f"'{DOTTED}'", f" “{DOTTED}” "])
def test_key_surrounding_spaces_and_quotes_are_removed(base_url, key_check, raw):
    status, _, _ = request(base_url, "/api/key", {"key": raw})
    assert status == 200
    assert app.env_file().read_text() == f"GEMINI_API_KEY={DOTTED}\n"
    assert key_check.keys == [DOTTED]


@pytest.mark.parametrize(
    "bad", ["AQ.abc def" + "x" * 20, DOTTED + "\nOUTRA=1", 'AQ."' + "x" * 25, "curta.demais"]
)
def test_key_with_inner_space_quote_or_newline_is_refused(base_url, key_check, bad):
    status, body, _ = request(base_url, "/api/key", {"key": bad})
    assert status == 400 and not app.env_file().exists()
    assert key_check.keys == []  # nem chega a perguntar ao Google


@pytest.mark.parametrize(
    "error",
    [
        GoogleError(400, "API key not valid. Please pass a valid API key."),
        GoogleError(401, "unauthenticated"),
        GoogleError(403, "permission denied"),
    ],
)
def test_key_refused_by_google_is_not_saved(base_url, key_check, error):
    key_check.client.error = error
    app.env_file().write_text("OUTRA=1\n")
    status, body, _ = request(base_url, "/api/key", {"key": DOTTED})
    msg = json.loads(body)["error"]
    assert status == 400
    assert msg == (
        "O Google recusou essa chave. Confira se copiou inteira em aistudio.google.com/apikey."
    )
    assert DOTTED.encode() not in body
    assert app.env_file().read_text() == "OUTRA=1\n"  # nada gravado
    assert app.get_api_key() == ""


@pytest.mark.parametrize(
    "error",
    [ConnectionError("sem rede"), TimeoutError(), GoogleError(503, "overloaded"),
     GoogleError(429, "quota"), GoogleError(400, "algo diferente")],
)
def test_key_saved_with_warning_when_google_cannot_be_reached(base_url, key_check, error):
    key_check.client.error = error
    status, body, _ = request(base_url, "/api/key", {"key": DOTTED})
    data = json.loads(body)
    assert status == 200 and data["gemini_configured"] is True and data["verified"] is False
    assert "não consegui conferi-la" in data["warning"]
    assert DOTTED.encode() not in body
    assert f"GEMINI_API_KEY={DOTTED}" in app.env_file().read_text()


def test_page_key_prevails_over_environment_key(base_url, fakes, key_check, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "ENV" + "e" * 30)
    cfg = json.loads(request(base_url, "/api/config")[1])
    assert cfg["key_source"] == "env"

    assert request(base_url, "/api/key", {"key": DOTTED})[0] == 200
    assert app.get_api_key() == DOTTED and app.key_source() == "file"
    assert os.environ["GEMINI_API_KEY"] == "ENV" + "e" * 30  # variável do sistema intacta
    assert json.loads(request(base_url, "/api/config")[1])["key_source"] == "file"

    app.load_env_file()  # "reiniciar": a do arquivo continua valendo
    assert app.get_api_key() == DOTTED

    seen = []
    monkeypatch.setattr(
        analysis, "make_client",
        lambda key, **kw: (seen.append(key), FakeClient(fakes.files, fakes.models))[1],
    )
    _, data = post_generate(base_url)
    assert wait_job(base_url, data["id"])["status"] == "done"
    assert seen == [DOTTED]


def test_rejected_env_key_message_names_the_environment_variable(base_url, fakes, monkeypatch):
    fakes.models.error = GoogleError(403, "API key not valid")
    _, data = post_generate(base_url)
    job = wait_job(base_url, data["id"])
    assert job["status"] == "error" and job["key_rejected"] is True
    assert "variável de ambiente GEMINI_API_KEY do sistema" in job["message"]
    assert "passa a valer sobre a do ambiente" in job["message"]
    assert KEY not in json.dumps(job)
    assert fakes.files.deleted == ["files/x"]


def test_rejected_saved_key_message_asks_for_a_new_one(base_url, fakes, key_check, monkeypatch):
    request(base_url, "/api/key", {"key": DOTTED})
    client = FakeClient(fakes.files, fakes.models)
    monkeypatch.setattr(analysis, "make_client", lambda key, **kw: client)
    fakes.models.error = GoogleError(400, "API key not valid. Please pass a valid API key.")
    _, data = post_generate(base_url)
    job = wait_job(base_url, data["id"])
    assert job["key_rejected"] is True and "salva neste app" in job["message"]
    assert "variável de ambiente" not in job["message"]
    assert DOTTED not in json.dumps(job)


def test_other_errors_do_not_flag_key_as_rejected(base_url, fakes):
    fakes.models.error = GoogleError(429, "quota")
    _, data = post_generate(base_url)
    assert wait_job(base_url, data["id"])["key_rejected"] is False


def test_index_select_uses_theme_colors():
    html = (app.BASE_DIR / "index.html").read_text(encoding="utf-8")
    assert "#1b1f24" not in html.split("</style>")[0].split("select option")[-1][:60]
    assert "select, select option { background-color:var(--card); color:var(--fg); }" in html
