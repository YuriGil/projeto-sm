"""O que esta em alta, pela API oficial do YouTube (YouTube Data API v3).

Regras do YouTube seguidas aqui: nao baixar videos, nao criar nota propria com os
numeros deles e nao guardar dados por mais de 30 dias. Por isso a tela mostra os numeros
como vieram, na ordem deles, e quem ensina o gosto e o toque da pessoa.

Limite da API: ela ordena por visualizacoes TOTAIS. "Hoje" quer dizer "publicado nas
ultimas 24 horas, do mais visto para o menos visto", e nao "mais visto hoje".
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = os.environ.get("SM_YOUTUBE", "https://www.googleapis.com/youtube/v3")
# Lista publica (RSS) do Google com as buscas que mais cresceram hoje no pais. Nao precisa de chave.
DO_DIA = os.environ.get("SM_DO_DIA", "https://trends.google.com/trending/rss?geo=BR")
NOME_DE_MODA = re.compile(r"[\w .&'-]{2,30}")
JANELAS = {"hoje": 24, "semana": 7 * 24, "moda": 30 * 24}   # horas desde a publicacao
INTERVALO = 6 * 3600       # renova quatro vezes por dia
VALIDADE = 7 * 86400       # o permitido e 30 dias; lista velha nao serve
MAX_ASSUNTOS = 6
MAX_MODAS = 4
REPETIDA = 3               # canais diferentes com o mesmo titulo: a ideia esta se espalhando
MAX_BUSCAS_DIA = 90        # o limite gratuito e 100
MOSTRAR = 8
TRAVA = threading.Lock()

ESQUEMA = """
DROP TABLE IF EXISTS tendencias;
DROP TABLE IF EXISTS alta;
CREATE TABLE IF NOT EXISTS em_alta(
  assunto TEXT, janela TEXT, ordem INTEGER, video TEXT, titulo TEXT, canal TEXT,
  publicado TEXT, vistas INTEGER, buscado INTEGER, copias INTEGER, duracao INTEGER, PRIMARY KEY(assunto, janela, video));
"""


def preparar(con) -> None:
    if "duracao" not in {x["name"] for x in con.execute("PRAGMA table_info(em_alta)")}:
        con.execute("ALTER TABLE em_alta ADD COLUMN duracao INTEGER")


def segundos(iso: str | None) -> int | None:
    """PT1M3S -> 63."""
    m = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    return sum(int(x or 0) * n for x, n in zip(m.groups(), (3600, 60, 1))) or None if m else None


class Falha(Exception):
    """Erro ja traduzido para a pessoa. Nunca contem a chave."""


def ler_chave(dados: Path) -> str:
    try:
        chave = (dados / "youtube.key").read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return ""
    return chave if re.fullmatch(r"[\w-]{30,80}", chave) else ""


def pedir(rota: str, chave: str, **q) -> dict:
    # A chave vai no cabecalho, para nao aparecer em endereco nem em registro.
    r = urllib.request.Request(f"{BASE}/{rota}?{urllib.parse.urlencode(q)}", headers={"X-Goog-Api-Key": chave})
    try:
        with urllib.request.urlopen(r, timeout=15) as resposta:
            return json.load(resposta)
    except urllib.error.HTTPError as e:
        try:
            with e:
                motivo = json.load(e)["error"]["errors"][0]["reason"]
        except Exception:
            motivo = ""
        if "uota" in motivo or e.code == 429:
            raise Falha("O limite gratuito de hoje acabou. Tento de novo mais tarde.") from None
        if e.code in (400, 401, 403):
            raise Falha("O YouTube recusou a chave. Confira se a YouTube Data API v3 está ativada.") from None
        raise Falha(f"O YouTube respondeu com erro {e.code}.") from None
    except (OSError, ValueError):
        raise Falha("Não consegui falar com o YouTube. Tento de novo mais tarde.") from None


def assuntos(nicho: dict, estilos: list[str], modas: list[dict]) -> list[dict]:
    """Modas vivas, depois os estilos marcados no Perfil, depois as buscas gerais do nicho."""
    por_estilo = nicho["busca_por_estilo"]
    lista = [{"nome": e, "q": por_estilo[e], "pt": False} for e in estilos if e in por_estilo]
    return [{"nome": "Moda: " + m["nome"], "q": m["q"], "pt": False, "moda": m["citar"]} for m in modas[:MAX_MODAS]] \
        + (lista + nicho["buscas"])[:MAX_ASSUNTOS]


def buscas(lista: list[dict]) -> list[tuple[dict, str]]:
    return [(a, j) for j in JANELAS for a in lista if ("moda" in a) == (j == "moda")]


def simples(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto.lower())
    return "".join(c for c in sem_acento if not unicodedata.combining(c))


def cita(texto: str, palavras: list[str]) -> bool:
    return any(re.search(rf"\b{re.escape(p)}", texto) for p in palavras)


def chave_do_titulo(titulo: str) -> str:
    """O mesmo titulo em canais diferentes, sem contar hashtag, emoji nem espaco."""
    texto = re.sub(r"[^a-z0-9]", "", re.sub(r"#\S+", "", simples(titulo)))
    return texto if len(texto) >= 15 else ""


def serve(v: dict, assunto: dict, nicho: dict, modas: list[dict], copias: int) -> bool:
    """Tira o que nao e do nicho. Nao muda a ordem do YouTube.

    Moda e bem-vinda quando alguem do nicho a aproveita ou quando a ideia se espalhou. O assunto
    puro (gente so jogando, por exemplo) fica de fora.
    """
    s = v["snippet"]
    if s.get("categoryId") == "20":   # categoria "jogos" do YouTube
        return False
    titulo = simples(s["title"])
    tudo = " ".join([titulo, simples(s.get("description", "")), simples(" ".join(s.get("tags", [])))])
    if not any(p in tudo for p in nicho["precisa_citar"]) or cita(tudo, nicho["evitar"]):
        return False
    na_moda = cita(tudo, assunto["moda"]) if "moda" in assunto else any(cita(titulo, m["citar"]) for m in modas)
    if "moda" in assunto and not (na_moda and any(p in titulo for p in nicho["precisa_citar"])):
        return False
    canal = simples(s["channelTitle"])
    sem_etiquetas = re.sub(r"#\S+", "", titulo + " " + simples(s.get("description", "")))   # etiqueta qualquer um poe
    if na_moda and copias < REPETIDA and not (cita(sem_etiquetas, nicho["quem_faz"]) or any(p in canal for p in nicho["precisa_citar"])):
        return False
    letras = [c for c in titulo if c.isalpha()]
    if letras and sum(ord(c) > 0x24F for c in letras) > len(letras) * 0.3:   # outro alfabeto
        return False
    lingua = s.get("defaultAudioLanguage") or s.get("defaultLanguage") or "pt"
    return not assunto["pt"] or lingua.lower().startswith("pt")


def buscar(chave: str, nicho: dict, assunto: dict, janela: str, modas: list[dict]) -> list[tuple]:
    agora = int(time.time())
    desde = (datetime.now(timezone.utc) - timedelta(hours=JANELAS[janela])).strftime("%Y-%m-%dT%H:%M:%SZ")
    ids = []
    for q in assunto["q"].split(" || "):   # moda usa duas buscas; os outros assuntos, uma
        # Em moda, o mais visto e sempre o assunto puro: por isso vai por relevancia.
        achados = pedir("search", chave, part="snippet", type="video", q=q, publishedAfter=desde, regionCode="BR",
                        order="relevance" if "moda" in assunto else "viewCount", maxResults=25 if "moda" in assunto else 40,
                        relevanceLanguage="pt", videoDuration="short", safeSearch="moderate")
        ids += [x["id"]["videoId"] for x in achados.get("items", []) if x["id"]["videoId"] not in ids]
    if not ids:
        return []
    videos = {v["id"]: v for v in pedir("videos", chave, part="snippet,statistics,contentDetails", id=",".join(ids)).get("items", [])}
    canais: dict[str, set] = {}
    for v in videos.values():
        canais.setdefault(chave_do_titulo(v["snippet"]["title"]), set()).add(v["snippet"]["channelTitle"])
    if "moda" in assunto:
        ids.sort(key=lambda i: -int(videos.get(i, {}).get("statistics", {}).get("viewCount", 0)))
    bons, ja = [], set()
    for v in (videos[i] for i in ids if i in videos):
        titulo = chave_do_titulo(v["snippet"]["title"])
        copias = len(canais[titulo]) if titulo else 1
        if titulo not in ja and serve(v, assunto, nicho, modas, copias):
            bons.append((v, copias))
            ja |= {titulo} - {""}   # da ideia repetida, mostra so o primeiro
    saida = []
    for n, (v, copias) in enumerate(bons[:MOSTRAR]):
        s, vistas = v["snippet"], v.get("statistics", {}).get("viewCount")
        saida.append((assunto["nome"], janela, n, v["id"], s["title"][:200], s["channelTitle"][:100], s["publishedAt"],
                      int(vistas) if vistas is not None else None, agora, copias,
                      segundos(v.get("contentDetails", {}).get("duration"))))
    return saida


def buscar_do_dia() -> list[dict]:
    pedido = urllib.request.Request(DO_DIA, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(pedido, timeout=15) as resposta:
        raiz = ET.fromstring(resposta.read(3_000_000))
    ht, saida = "{https://trends.google.com/trending/rss}", []
    for item in raiz.iter("item"):
        nome = " ".join((item.findtext("title") or "").split())
        if NOME_DE_MODA.fullmatch(nome):
            saida.append({"nome": nome, "noticia": (item.findtext(f"{ht}news_item/{ht}news_item_title") or "")[:120]})
    return saida[:12]


def renovar_do_dia(banco) -> None:
    """A cada 3 horas. Se falhar, a tela apenas fica sem esta lista."""
    with banco() as con:
        x = con.execute("SELECT valor FROM ajustes WHERE chave='do_dia'").fetchone()
    s = json.loads(x["valor"]) if x else {"tentou": 0, "quando": 0, "itens": []}
    if time.time() - s["tentou"] < 3 * 3600:
        return
    s["tentou"] = time.time()
    try:
        s.update(itens=buscar_do_dia(), quando=s["tentou"])
    except (OSError, ValueError, ET.ParseError) as e:
        print("do dia:", type(e).__name__, file=sys.stderr)
    with banco() as con:
        con.execute("INSERT OR REPLACE INTO ajustes VALUES('do_dia',?)", (json.dumps(s, ensure_ascii=False),))


def ver_do_dia(con) -> list[dict]:
    x = con.execute("SELECT valor FROM ajustes WHERE chave='do_dia'").fetchone()
    s = json.loads(x["valor"]) if x else {"quando": 0}
    return s["itens"] if time.time() - s["quando"] < 24 * 3600 else []


def situacao(con) -> dict:
    x = con.execute("SELECT valor FROM ajustes WHERE chave='em_alta'").fetchone()
    return json.loads(x["valor"]) if x else {"feito": {}, "tentou": 0, "erro": "", "dia": "", "gastas": 0}


def marca(assunto: dict, janela: str) -> str:
    return f"{assunto['nome']}|{assunto['q']}|{janela}|2"   # mudou a busca, busca de novo


def atualizar(banco, dados: Path, nicho: dict, estilos: list[str], modas: list[dict], forcar: bool = False) -> bool:
    """Busca so o que falta ou envelheceu. Sem chave, nao fala com ninguem."""
    with TRAVA:
        chave, agora = ler_chave(dados), time.time()
        with banco() as con:
            con.execute("DELETE FROM em_alta WHERE buscado < ?", (agora - VALIDADE,))
            s = situacao(con)
        if not chave or (s["erro"] and not forcar and agora - s["tentou"] < 1800):
            return False
        faltam = [(a, j) for a, j in buscas(assuntos(nicho, estilos, modas))
                  if forcar or agora - s["feito"].get(marca(a, j), 0) > INTERVALO]
        if not faltam:
            return False
        dia = datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()   # o limite zera neste fuso
        if s["dia"] != dia:
            s["dia"], s["gastas"] = dia, 0
        s["tentou"], s["erro"] = agora, ""
        for a, j in faltam:
            linhas = None
            try:
                if s["gastas"] >= MAX_BUSCAS_DIA:
                    raise Falha("O limite gratuito de hoje acabou. Tento de novo mais tarde.")
                s["gastas"] += a["q"].count(" || ") + 1
                linhas = buscar(chave, nicho, a, j, modas)
                s["feito"][marca(a, j)] = agora
            except Falha as e:
                s["erro"] = str(e)
            except (KeyError, TypeError, ValueError) as e:
                print("alta:", type(e).__name__, file=sys.stderr)
                s["erro"] = "O YouTube mandou uma resposta que não entendi."
            s["feito"] = {k: v for k, v in s["feito"].items() if agora - v < VALIDADE}
            with banco() as con:   # grava a cada busca: a tela vai enchendo
                if linhas is not None:
                    con.execute("DELETE FROM em_alta WHERE assunto=? AND janela=?", (a["nome"], j))
                    con.executemany("INSERT OR IGNORE INTO em_alta VALUES(?,?,?,?,?,?,?,?,?,?,?)", linhas)
                con.execute("INSERT OR REPLACE INTO ajustes VALUES('em_alta',?)", (json.dumps(s),))
            if s["erro"]:
                return False
        return True


def ver(con, dados: Path, nicho: dict, estilos: list[str], modas: list[dict]) -> dict:
    """So os assuntos de agora: trocou o estilo, trocou a lista."""
    s, lista, itens = situacao(con), assuntos(nicho, estilos, modas), []
    feitos = [s["feito"][marca(a, j)] for a, j in buscas(lista) if marca(a, j) in s["feito"]]
    faltam = list(dict.fromkeys(a["nome"] for a, j in buscas(lista) if marca(a, j) not in s["feito"]))
    vistos: dict[str, set] = {j: set() for j in JANELAS}   # o mesmo video nao aparece em dois assuntos
    for a, j in buscas(lista):
        for x in con.execute("SELECT * FROM em_alta WHERE assunto=? AND janela=? AND buscado>? ORDER BY ordem",
                             (a["nome"], j, time.time() - VALIDADE)):
            if x["video"] not in vistos[j]:
                vistos[j].add(x["video"])
                itens.append({k: x[k] for k in ("assunto", "janela", "video", "titulo", "canal", "publicado", "vistas", "copias", "duracao")})
    return {"ligado": bool(ler_chave(dados)), "quando": max(feitos, default=0), "erro": s["erro"],
            "assuntos": [a["nome"] for a in lista if "moda" not in a], "modas": [m["nome"] for m in modas], "sempre": [m["nome"] for m in modas if m.get("sempre")],
            "do_dia": ver_do_dia(con), "faltam": faltam, "itens": itens}
