# AGENTS.md

App local (stdlib `http.server` + yt-dlp + Gemini via `google-genai`). Arquivos: `app.py`
(servidor, validação, download, jobs, quadros), `analysis.py` (instruções, schema, Gemini,
Markdown), `index.html` (frontend único, sem build), `tests/`, lançadores `iniciar.bat` /
`iniciar.sh` / `iniciar.command` (criam `.venv`, instalam `requirements.txt` e rodam o app).

## Testes e lint

```bash
pip install -r requirements-dev.txt
pytest -q        # sem rede: yt-dlp e Gemini são falsos
ruff check .
```

Ambos devem passar antes de qualquer commit. Rodar: `python app.py --no-browser`.

## Convenções

- Python 3.10+; mensagens ao usuário em pt-BR; sem build no frontend.
- Segurança: só Host localhost, POST só JSON; URLs só http(s) públicas (`validate_url`);
  arquivos servidos só via `resolve_output` (saida/<id>/frame-N.jpg|prompt.md).
- Modelo: padrão `gemini-3.8-flash` (`analysis.DEFAULT_MODEL`); não usar aliases `*-latest`
  (o SDK usa a API v1, onde dão 404). Sem `GEMINI_MODEL`, um 404 aciona `pick_newest_flash`
  (uma nova tentativa, escolha guardada em memória); com `GEMINI_MODEL`, nunca há fallback.
- Gemini instável (500/503/504, conexão): `_generate_with_retry` (até 3 novas tentativas, sem
  reenviar o vídeo); depois, sem `GEMINI_MODEL`, uma tentativa com outro Flash. 429 nunca repete.
- Login: `browser` no POST validado em `BROWSERS` (lista fixa) e `REVERTE_COOKIES_BROWSER`
  viram `cookiesfrombrowser` do yt-dlp. `requirements.txt` usa `yt-dlp[default,curl-cffi,deno]`
  (deno + yt-dlp-ejs para o YouTube).
- Chave: aceita `[A-Za-z0-9_.-]` (chaves novas têm ponto), tira aspas/espaços das pontas e é
  conferida com `analysis.check_api_key` (models.list, timeout curto) antes de gravar; recusada
  pelo Google = não grava; erro de rede = grava com aviso. A chave do `.env` (página) vale sobre
  a variável de ambiente (`get_api_key`). CSS: select/option usam `var(--card)`/`var(--fg)`.
- A chave do Gemini nunca é logada nem devolvida (`/api/config` só diz se está configurada);
  fica em `.env` (gitignored, 600). O arquivo remoto do Gemini é sempre apagado (`finally`).
- O Markdown é montado em código (`analysis.build_markdown`) a partir do JSON do modelo.
- Lançadores: `.bat` em CRLF, `.sh`/`.command` em LF e executáveis (ver `.gitattributes`).
- Não importar código de outros projetos em tempo de execução.
