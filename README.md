# reverte-video

App local que transforma o link de um vídeo de **qualquer rede social** num **prompt em
Markdown, pronto para copiar**, que descreve como recriar um vídeo **original** inspirado nele
em ferramentas de vídeo com IA. A análise é feita pelo Gemini (Google).

**Funciona com Instagram, TikTok e YouTube** (vídeos normais e Shorts): esse é o foco do projeto.
Outros sites que o [yt-dlp](https://github.com/yt-dlp/yt-dlp) suporta (X/Twitter, Facebook,
Reddit, Vimeo, Kwai, Pinterest…) **provavelmente** funcionam também, mas não são testados.
Vídeos de Instagram e YouTube podem exigir login (veja "Login do navegador e cookies").

## Como usar

1. **Baixe o projeto**: no GitHub, botão **Code > Download ZIP** (e extraia a pasta), ou
   `git clone` do repositório.
2. **Tenha o Python 3.10 ou mais novo** ([python.org/downloads](https://www.python.org/downloads/);
   no Windows, marque "Add python.exe to PATH" ao instalar). Nada mais para instalar:
   o ffmpeg já vem embutido.
3. **Dê duplo clique** em `iniciar.bat` (Windows) ou `iniciar.command` (macOS), ou rode
   `./iniciar.sh` (Linux/macOS).

Na primeira vez ele prepara tudo sozinho (cria a pasta `.venv` e instala as dependências;
precisa de internet). Nas próximas só abre. O navegador abre em <http://127.0.0.1:8000>
(ou na próxima porta livre até 8010). **Feche a janela para parar.**
Na página, cole a chave do Gemini (só na primeira vez), cole o link do vídeo, escolha o idioma
do prompt e clique em **Gerar prompt**.

> macOS: se o duplo clique no `.command` for bloqueado, clique com o botão direito > Abrir.
> Linux: se `python3 -m venv` falhar, instale `python3-venv` (`sudo apt install python3-venv`).

## Como pegar a chave grátis do Gemini

1. Entre em <https://aistudio.google.com/apikey> com uma conta Google.
2. Clique em **Create API key** e copie a chave.
3. Cole na página do app (campo "Chave do Gemini") e clique em **Salvar chave**. Ela é gravada
   no arquivo `.env` desta pasta (ignorado pelo git, permissão 600) e nunca volta para a página.

Ao salvar, o app confere a chave com o Google (uma chamada barata); se ele a recusar, nada é
gravado. Se não for possível conferir (sem rede, instabilidade), a chave é salva com um aviso.
As chaves novas do AI Studio (ex.: `AQ.…`, com ponto) são aceitas.

Também dá para definir a variável de ambiente `GEMINI_API_KEY` antes de abrir o app; a chave
salva pela página tem prioridade sobre a do ambiente. A cota grátis
tem limites de uso; se estourar, o app avisa e basta tentar mais tarde.

## O que você recebe

Um prompt em Markdown com as seções **Overview**, **Continuous visual timeline** (trechos
consecutivos de 0:00 até o fim), **Audio and delivery**, **Spoken script** (fala transcrita
palavra por palavra, no idioma original, com tempos `m:ss.s`) e **Visual reference frames**
(orientação para vídeo feito em código ou generativo). O seletor da página escolhe se a parte
descritiva sai em **English** (padrão) ou **Português**; o roteiro falado fica sempre na língua
do vídeo.

Até 5 quadros de referência (JPEG, até 576 px) são extraídos com o ffmpeg e aparecem como
miniaturas. Tudo fica em `saida/<id>/` (`prompt.md` e `frame-N.jpg`); o prompt cita os arquivos
dos quadros para você anexá-los na ferramenta de vídeo que preferir.

## Opções

Os lançadores repassam argumentos ao `app.py`, por exemplo `./iniciar.sh --no-browser --port 9000`.

| Opção          | Efeito                                                          |
| -------------- | --------------------------------------------------------------- |
| `--no-browser` | não abre o navegador                                            |
| `--port 9000`  | usa só essa porta (padrão: `8000`, ou a próxima livre até `8010`) |

## Variáveis de ambiente

| Variável         | Padrão               | Descrição                                              |
| ---------------- | -------------------- | ------------------------------------------------------ |
| `GEMINI_API_KEY` | _(vazio)_            | chave do Gemini (ou cole na página; vai para `.env`)   |
| `GEMINI_MODEL`   | `gemini-3.8-flash`   | modelo do Gemini usado na análise (veja abaixo)        |
| `MAX_MB`         | `200`                | tamanho máximo do vídeo baixado                        |
| `MAX_MINUTES`    | `10`                 | duração máxima do vídeo, em minutos                    |
| `REVERTE_COOKIES_BROWSER` | _(vazio)_   | navegador de onde ler o login: `firefox`, `chrome`, `edge`, `brave`, `safari`… |
| `REVERTE_COOKIES`| _(vazio)_            | caminho de um `cookies.txt` (veja abaixo)              |
| `REVERTE_DIR`    | `./saida`            | pasta onde ficam os resultados                         |

Se você **não** definir `GEMINI_MODEL` e o modelo padrão der 404 (modelos Gemini são
descontinuados com o tempo), o app lista os modelos disponíveis, escolhe o Flash estável mais
novo (`gemini-<versão>-flash`) e tenta de novo uma vez, lembrando dessa escolha até fechar o app.
Se você definiu `GEMINI_MODEL`, ele é respeitado e o erro 404 é mostrado como está.

Você pode colocá-las no arquivo `.env` (linhas `NOME=valor`) ou no ambiente. Exemplo:
`MAX_MINUTES=20 GEMINI_MODEL=gemini-2.5-flash ./iniciar.sh`

## Login do navegador e cookies

Instagram, YouTube (principalmente a partir de servidores/VPNs: "confirme que você não é um
robô") e vídeos com restrição de idade podem exigir login. Há duas formas de resolver:

1. **Login do navegador (mais fácil).** Entre na conta no seu navegador e, na página, escolha
   **"Usar login do navegador"** (Firefox, Chrome, Edge, Safari ou Brave). O yt-dlp lê os
   cookies direto do navegador (`cookiesfrombrowser`); os cookies só são usados para falar com o
   site do vídeo e não vão para o Gemini. Para deixar fixo, defina `REVERTE_COOKIES_BROWSER=firefox` (a escolha
   da página tem prioridade). Dicas:
   - **O Firefox é o mais confiável.** No **Chrome e no Edge do Windows** costuma **falhar**: os
     cookies são criptografados e o navegador os mantém bloqueados enquanto está aberto (feche-o
     por completo antes, e mesmo assim pode não funcionar). Brave e Safari têm limitações
     parecidas (no macOS o sistema pode pedir permissão ao Keychain/pasta do Safari).
   - Use uma conta secundária se não quiser expor a principal a automações.
2. **Arquivo `cookies.txt` (alternativa).** Exporte os cookies no formato Netscape (por exemplo
   com a extensão "Get cookies.txt LOCALLY"), salve como `cookies.txt` e aponte para o arquivo:
   `REVERTE_COOKIES=~/cookies.txt ./iniciar.sh`. O `cookies.txt` na pasta do projeto é ignorado
   pelo git. **Trate-o como senha**: não o compartilhe. Pode ser combinado com a opção 1.

## Limites

- Só o **primeiro** item de playlists/carrosséis.
- Vídeos até `MAX_MB` (200 MB) e `MAX_MINUTES` (10 min); acima disso o app recusa com uma mensagem.
  O download prefere até 720p em MP4 com áudio, para ficar leve.
- Transmissões ao vivo não são suportadas.
- Se o Gemini estiver ocupado (erros 500/503/504 ou queda de conexão), o app tenta de novo até
  3 vezes (esperas de 3 s, 8 s e 15 s), reaproveitando o vídeo já enviado; se ainda falhar e você
  não definiu `GEMINI_MODEL`, tenta uma vez com outro modelo Flash estável. Limite de cota (429)
  não é repetido.
- Só links `http(s)` públicos: endereços locais e de rede privada (`localhost`, `127.x`, `10.x`,
  `192.168.x`, `169.254.x`, `::1` etc.) são recusados.
- Se o yt-dlp não suportar o site, o app avisa. Para sites que mudam seguido, atualize o yt-dlp
  (apague a pasta `.venv` e abra o lançador de novo, ou `pip install -U yt-dlp`).

## Privacidade

O servidor escuta só em `127.0.0.1`. **O vídeo baixado é enviado ao Google** (API do Gemini) para
ser analisado; o app apaga o arquivo no Gemini e a cópia temporária local ao final, mesmo em caso
de erro. Os termos da API do Gemini valem para esse envio; confira se ele é adequado antes de usar
vídeos privados ou sensíveis. A chave nunca é registrada em log nem devolvida à página.

## Instalação manual e testes

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
python app.py                    # abre o app
pytest -q                        # testes (sem rede)
ruff check .
```

## Créditos

Baseado na ideia e nas instruções do [vidreverse](https://github.com/filiksyos/vidreverse) de
filiksyos (licença MIT), que gera prompts a partir de Reels do Instagram. Esta versão local em
Python troca o serviço hospedado pelo Gemini e aceita vídeos de qualquer rede social. Também usa
[yt-dlp](https://github.com/yt-dlp/yt-dlp), [google-genai](https://github.com/googleapis/python-genai)
e [imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg).

## Uso responsável e direitos autorais

Esta ferramenta serve para estudar a linguagem visual de um vídeo e criar algo **novo**. O prompt
pede assets originais; **não copie** vídeos, imagens, vozes, músicas, personagens ou marcas de
terceiros. Baixe e analise apenas conteúdo que você tem direito de usar, respeite os termos das
plataformas e as leis de direitos autorais do seu país. Você é o responsável pelo uso.

## Licença

[MIT](LICENSE) — Copyright (c) 2026 Caio Yuji Kina Fujimoto. Partes adaptadas do vidreverse (MIT).
