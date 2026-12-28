#!/usr/bin/env python3
"""Projeto SM: tela local de aprovacao. So usa Python, ffmpeg e a triagem.

Le os videos de ~/sm-entrada/<PROJETO>/ (nunca altera), mostra sugestoes e
guarda cada escolha em ~/sm-dados/sm.db. Nada e publicado.
So atende em 127.0.0.1; do PC, use o tunel (ABRIR_PROJETO_SM.cmd).
"""
from __future__ import annotations

import ctypes
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from collections import Counter
from contextlib import contextmanager
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse
from zoneinfo import ZoneInfo

import numpy as np
from PIL import Image

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parent / "triagem"))
import agenda  # noqa: E402
import aprendizado  # noqa: E402
import artes  # noqa: E402
import edicao  # noqa: E402
import efeitos  # noqa: E402
import estudio  # noqa: E402
import formatos  # noqa: E402
import fotos  # noqa: E402
import gosto as aprendiz  # noqa: E402
import instagram  # noqa: E402
import marca  # noqa: E402
import metricas  # noqa: E402
import montagem  # noqa: E402
import nuvem  # noqa: E402
import perfil  # noqa: E402
import piloto  # noqa: E402
import placa  # noqa: E402
import som  # noqa: E402
import tendencias  # noqa: E402
import tiktok  # noqa: E402
import trabalhos  # noqa: E402
import trilha  # noqa: E402
import visao  # noqa: E402
from triagem import TRECHO_MINIMO, analisar  # noqa: E402

PRODUTO = "Projeto SM"   # nome provisorio; a marca da pessoa vem da aba Identidade
PORTA = int(os.environ.get("SM_PORTA", "8200"))
ENTRADA = Path(os.environ.get("SM_ENTRADA", Path.home() / "sm-entrada")).resolve()
DADOS = Path(os.environ.get("SM_DADOS", Path.home() / "sm-dados")).resolve()
# Sem consentimento confirmado: nao analisar nem mostrar.
PAUSADOS = set(filter(None, os.environ.get("SM_PAUSADOS", "TATTOO_0002").split(",")))
VIDEOS = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
ACOES = {"gostei", "trocar", "descartar", "outro"}   # outro = me mostra mais um, sem dizer que e ruim
ESPERA_CLIQUES = int(os.environ.get("SM_ESPERA", "20"))  # segundos sem clicar antes de montar
OUSADIA = (.25, .25, .6)   # de cada tres Reels automaticos, dois ficam perto do gosto ja mostrado e um arrisca um pouco mais

# Ultima escolha de cada trecho; o corte refeito pela pessoa vale mais que o sugerido.
APROVADOS = """
SELECT s.midia, m.projeto, m.arquivo, m.modificado, m.usar, COALESCE(d.inicio, s.inicio) AS inicio, COALESCE(d.fim, s.fim) AS fim,
  (SELECT x.acao FROM decisoes x JOIN sugestoes v ON v.id=x.sugestao
   WHERE v.midia=m.id AND v.tipo='video' ORDER BY x.id DESC LIMIT 1) AS video
FROM sugestoes s JOIN midias m ON m.id=s.midia
JOIN decisoes d ON d.id=(SELECT MAX(id) FROM decisoes WHERE sugestao=s.id)
WHERE s.tipo='trecho' AND d.acao IN ('gostei','trocar')"""

ESQUEMA = """
CREATE TABLE IF NOT EXISTS midias(
  id INTEGER PRIMARY KEY, projeto TEXT, arquivo TEXT, tamanho INTEGER, modificado INTEGER,
  estado TEXT DEFAULT 'na_fila', duracao REAL, analise TEXT, erro TEXT,
  UNIQUE(projeto, arquivo, tamanho, modificado));
CREATE TABLE IF NOT EXISTS sugestoes(
  id INTEGER PRIMARY KEY, midia INTEGER REFERENCES midias(id), tipo TEXT,
  inicio REAL, fim REAL, nota REAL, detalhe TEXT);
CREATE TABLE IF NOT EXISTS decisoes(
  id INTEGER PRIMARY KEY, sugestao INTEGER REFERENCES sugestoes(id), acao TEXT,
  inicio REAL, fim REAL, quando TEXT DEFAULT CURRENT_TIMESTAMP, motivo TEXT);
CREATE TABLE IF NOT EXISTS referencias(
  id INTEGER PRIMARY KEY, nicho TEXT, tipo TEXT, link TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS inspiracoes(
  id INTEGER PRIMARY KEY, link TEXT UNIQUE, marcas TEXT, quando TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS duelos(
  id INTEGER PRIMARY KEY, a TEXT, b TEXT, venceu TEXT, quando TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS ajustes(chave TEXT PRIMARY KEY, valor TEXT);
"""
NICHO = json.loads((AQUI / "perfil_tatuagem.json").read_text(encoding="utf-8"))   # o da conta: perfil, Em alta e respostas
# Cada trabalho tem o seu: frases, temas, artes, o que a visao procura e o som.
NICHOS = {NICHO["nicho"]: NICHO, **{d["nicho"]: d for f in sorted(AQUI.glob("perfil_*.json")) if f.name != "perfil_tatuagem.json"
                                    for d in [json.loads(f.read_text(encoding="utf-8"))]}}


def nicho_de(projeto: str) -> dict:
    with banco() as con:
        x = con.execute("SELECT nicho FROM trabalhos WHERE pasta=?", (projeto,)).fetchone()
    return NICHOS[x["nicho"]] if x else NICHO


CAPAS_APROVADAS = """
SELECT s.id FROM sugestoes s JOIN midias m ON m.id=s.midia
JOIN decisoes d ON d.id=(SELECT MAX(id) FROM decisoes WHERE sugestao=s.id)
WHERE s.tipo='capa' AND d.acao='gostei' ORDER BY s.id"""


@contextmanager
def banco():
    """Abre, grava e SEMPRE fecha. Sem fechar, o programa trava ao chegar em 1024 arquivos abertos."""
    con = sqlite3.connect(DADOS / "sm.db", timeout=20)
    con.row_factory = sqlite3.Row
    try:
        with con:
            yield con
    finally:
        con.close()


def limpar_link(texto: str) -> tuple[str, str]:
    """Aceita link ou @perfil do Instagram; joga fora o codigo de compartilhamento."""
    texto = texto.strip()
    if re.fullmatch(r"@?[A-Za-z0-9._]{1,30}", texto):
        return "perfil", f"https://www.instagram.com/{texto.lstrip('@')}/"
    u = urlparse(texto)
    if u.scheme != "https" or u.hostname not in {"instagram.com", "www.instagram.com"}:
        raise ValueError("Use um link do Instagram ou um @perfil.")
    partes = [p for p in u.path.split("/") if p]
    if len(partes) == 2 and partes[0] in {"p", "reel"} and re.fullmatch(r"[\w-]{5,20}", partes[1]):
        return "publicacao", f"https://www.instagram.com/{partes[0]}/{partes[1]}/"
    if len(partes) == 1 and re.fullmatch(r"[A-Za-z0-9._]{1,30}", partes[0]):
        return "perfil", f"https://www.instagram.com/{partes[0]}/"
    raise ValueError("Nao reconheci esse link.")


REDES = {"instagram.com": "Instagram", "tiktok.com": "TikTok", "youtube.com": "YouTube", "youtu.be": "YouTube"}


def achar_link(texto: str) -> tuple[str, str]:
    """Acha o link dentro do texto compartilhado pelo celular e tira o rastreio."""
    achado = re.search(r"https://\S+", str(texto))
    u = urlparse(achado[0]) if achado else None
    host = (u.hostname or "") if u else ""
    rede = next((n for d, n in REDES.items() if host == d or host.endswith("." + d)), None)
    if not rede or not re.fullmatch(r"/[\w@./-]{1,150}", u.path):
        raise ValueError("Use um link do Instagram, TikTok ou YouTube.")
    video = parse_qs(u.query).get("v", [""])[0] if rede == "YouTube" else ""
    return rede, f"https://{host}{u.path}" + (f"?v={video}" if re.fullmatch(r"[\w-]{6,20}", video) else "")


def enderecos() -> set[str]:
    """Endereco do celular, guardado em ~/sm-dados/endereco.txt (ex.: sm3.nome.ts.net)."""
    try:
        extra = (DADOS / "endereco.txt").read_text(encoding="utf-8").strip().lower()
    except FileNotFoundError:
        return set()
    return {extra} if re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", extra) else set()


def preparar() -> None:
    DADOS.mkdir(mode=0o700, parents=True, exist_ok=True)
    (DADOS / "cache").mkdir(exist_ok=True)
    (DADOS / "sons").mkdir(exist_ok=True)
    (DADOS / "artes").mkdir(exist_ok=True)
    ITENS_MARCA.mkdir(parents=True, exist_ok=True)
    (DADOS / "fotos").mkdir(exist_ok=True)
    placa.ENDERECO = placa.ler_endereco(DADOS / "placa.txt")
    with banco() as con:
        con.executescript(ESQUEMA + agenda.ESQUEMA + som.ESQUEMA + artes.ESQUEMA + marca.ESQUEMA + tendencias.ESQUEMA + trabalhos.ESQUEMA + instagram.ESQUEMA + visao.ESQUEMA + fotos.ESQUEMA + aprendizado.ESQUEMA + trilha.ESQUEMA)
        if "motivo" not in {x["name"] for x in con.execute("PRAGMA table_info(decisoes)")}:
            con.execute("ALTER TABLE decisoes ADD COLUMN motivo TEXT")
        fotos.preparar(con)
        instagram.preparar(con)
        trabalhos.preparar(con, ENTRADA)
        visao.preparar(con, NICHOS)
        agenda.preparar(con)
        tendencias.preparar(con)
        con.execute("UPDATE midias SET estado='na_fila' WHERE estado='analisando'")
        for arq in sorted(AQUI.glob("referencias_*.json")):
            d = json.loads(arq.read_text(encoding="utf-8"))
            for item in d["perfis"] + d["publicacoes"]:
                tipo, link = limpar_link(item)
                con.execute("INSERT OR IGNORE INTO referencias(nicho,tipo,link) VALUES(?,?,?)",
                            (d["nicho"], tipo, link))


def procurar_novos() -> None:
    if not ENTRADA.is_dir():
        return
    with banco() as con:
        for f in sorted(ENTRADA.glob("*/**/*")):
            if f.is_symlink() or not f.is_file() or f.suffix.lower() not in VIDEOS:
                continue
            rel = f.relative_to(ENTRADA)
            s = f.stat()
            # ctime recente = arquivo ainda sendo copiado
            if rel.parts[0] in PAUSADOS or time.time() - s.st_ctime < 5:
                continue
            con.execute("INSERT OR IGNORE INTO midias(projeto,arquivo,tamanho,modificado) VALUES(?,?,?,?)",
                        (rel.parts[0], str(rel), s.st_size, int(s.st_mtime)))
            con.execute("INSERT OR IGNORE INTO trabalhos(pasta,nome) VALUES(?,?)", (rel.parts[0], rel.parts[0]))
        trabalhos.liberar(con, PAUSADOS)


def ffmpeg(*args: str) -> None:
    subprocess.run(["nice", "-n", "10", "ffmpeg", "-v", "error", "-nostdin", "-y", *args],
                   check=True, capture_output=True, text=True)


# ---------- o que o servidor esta fazendo agora, para a tela mostrar ----------
ANDAMENTO: dict[str, dict] = {}      # uma tarefa por nome; so na memoria


@contextmanager
def fazendo(nome: str, texto: str, projeto: str = "", passo: str = ""):
    ANDAMENTO[nome] = {"nome": nome, "texto": texto, "projeto": projeto, "passo": passo, "parte": None, "desde": time.time()}
    try:
        yield
    finally:
        ANDAMENTO.pop(nome, None)


def passo(nome: str, texto: str, parte: float | None = None) -> None:
    """parte: quanto ja foi, de 0 a 1."""
    tarefa = ANDAMENTO.get(nome)
    if tarefa:
        ANDAMENTO[nome] = {**tarefa, "passo": texto, "parte": parte}


def ver_andamento() -> dict:
    agora = time.time()
    tarefas = [{**{k: v for k, v in t.items() if k != "desde"}, "ha": round(agora - t["desde"])} for t in list(ANDAMENTO.values()) if t["projeto"] not in PAUSADOS]
    n = nuvem.trazendo
    chegaram = n["feitos"] + len(n["falhas"])
    if chegaram < n["total"]:
        tarefas.append({"nome": "nuvem", "texto": "Trazendo da nuvem", "projeto": n["trabalho"], "passo": f"{chegaram} de {n['total']} arquivos", "parte": chegaram / n["total"], "ha": 0})
    return {"tarefas": tarefas, "espera": max(0, round(ESPERA_CLIQUES * 3 - (agora - ULTIMA_MUDANCA[0])))}      # espera: a pessoa ainda pode estar enviando


def processar(m: sqlite3.Row) -> None:
    origem = ENTRADA / m["arquivo"]
    leve = DADOS / "cache" / f"{m['id']}.mp4"
    with fazendo("video", "Assistindo o vídeo", m["projeto"], Path(m["arquivo"]).name):
        r = analisar(origem, leve)
    linhas = [("video", 0, r["duracao"], None, "")]
    linhas += [("trecho", t["inicio"], t["fim"], t["nota"],
                "cena parada" if t["cena_parada"] else "") for t in r["trechos_bons"]]
    linhas += [("capa", c["segundo"], None, c["nota"], "") for c in r["capas"]]
    with banco() as con:
        con.execute("DELETE FROM sugestoes WHERE midia=?", (m["id"],))
        for t in linhas:
            i = con.execute("INSERT INTO sugestoes(midia,tipo,inicio,fim,nota,detalhe) VALUES(?,?,?,?,?,?)",
                            (m["id"], *t)).lastrowid
            if t[0] == "capa":
                ffmpeg("-ss", str(t[1]), "-i", str(leve), "-frames:v", "1", "-q:v", "4",
                       str(DADOS / "cache" / f"capa_{i}.jpg"))
        con.execute("UPDATE midias SET estado='pronto',duracao=?,analise=?,erro=NULL WHERE id=?",
                    (r["duracao"], json.dumps(r, ensure_ascii=False), m["id"]))


def ouvir_pendentes() -> None:
    """Mede o volume e procura fala, um arquivo por vez."""
    with banco() as con:
        videos = [x for x in con.execute("""SELECT m.id,m.arquivo,m.projeto,a.midia,a.ganho FROM midias m LEFT JOIN audios a ON a.midia=m.id
                                            WHERE m.estado='pronto' AND a.falas IS NULL""") if x["projeto"] not in PAUSADOS]
        vozes = con.execute("SELECT id FROM sons WHERE tipo='voz' AND apagado=0 AND falas IS NULL").fetchall()
    for x in videos:
        if x["midia"] and not som.le_fala():
            continue
        ganho, falas = None, None
        try:
            with fazendo("ouvir", "Ouvindo o som do vídeo", x["projeto"], Path(x["arquivo"]).name):
                ganho = som.medir_ganho(ENTRADA / x["arquivo"])
                falas = [] if ganho is None else som.transcrever(ENTRADA / x["arquivo"]) if som.le_fala() else None
        except Exception as e:  # audio com defeito: segue sem legenda, nao trava a fila
            print("som:", str(getattr(e, "stderr", None) or e)[-300:], file=sys.stderr)
            falas = []
        with banco() as con:
            con.execute("INSERT OR REPLACE INTO audios VALUES(?,?,?)", (x["id"], ganho, None if falas is None else json.dumps(falas)))
        return
    for x in vozes if som.le_fala() else []:
        try:
            with fazendo("ouvir", "Ouvindo a sua narração"):
                falas = som.transcrever(DADOS / "sons" / f"{x['id']}.m4a")
        except Exception as e:
            print("som:", str(getattr(e, "stderr", None) or e)[-300:], file=sys.stderr)
            falas = []
        with banco() as con:
            con.execute("UPDATE sons SET falas=? WHERE id=?", (json.dumps(falas), x["id"]))
        return


def ver_sons() -> list[dict]:
    with banco() as con:
        return [{**dict(x), "falas": None if x["falas"] is None else len(json.loads(x["falas"]))} for x in con.execute(
            "SELECT id,nome,tipo,duracao,falas FROM sons WHERE apagado=0 ORDER BY id DESC")]


def receber_som(nome: str, tipo: str, corpo: bytes) -> None:
    nome = " ".join("".join(c for c in nome if c.isprintable()).split())[:60] or "Sem nome"
    if tipo not in som.TIPOS:
        raise ValueError("Tipo de som desconhecido.")
    bruto = DADOS / "sons" / f"bruto_{threading.get_ident()}"
    try:
        bruto.write_bytes(corpo)
        pronto = bruto.with_suffix(".m4a")
        duracao = som.guardar(bruto, pronto)
        with banco() as con:
            i = con.execute("INSERT INTO sons(nome,tipo,duracao) VALUES(?,?,?)", (nome, tipo, duracao)).lastrowid
            pronto.replace(DADOS / "sons" / f"{i}.m4a")
    finally:
        bruto.unlink(missing_ok=True)


def apagar_som(d: dict) -> None:
    i = int(d["id"])
    with banco() as con:
        usado = any(json.loads(x["detalhe"]).get("trilha") == i for x in con.execute("SELECT detalhe FROM sugestoes WHERE tipo='pedido'"))
        if usado:
            raise ValueError("esse som está num Reel que ainda está sendo montado.")
        con.execute("UPDATE sons SET apagado=1 WHERE id=?", (i,))
    (DADOS / "sons" / f"{i}.m4a").unlink(missing_ok=True)


def sugerir_legendas(d: dict) -> list[list]:
    """Legendas para as escolhas atuais: da narracao, se houver; senao, da fala do proprio video."""
    e = estudio.validar({k: d[k] for k in ("modelo", "ritmo", "velocidade") if k in d})
    trechos = trechos_aprovados().get(str(d.get("projeto")))
    if not trechos:
        raise ValueError("Aprove pelo menos um trecho deste projeto.")
    clipes = montagem.roteiro(trechos, e["modelo"], e["ritmo"], DADOS / "cache")
    total = montagem.duracao({"clipes": clipes, "velocidade": e["velocidade"]})
    with banco() as con:
        voz = con.execute("SELECT falas FROM sons WHERE id=? AND tipo='voz' AND apagado=0", (int(d.get("trilha") or 0),)).fetchone()
        if voz:
            inicio = int(d.get("trilha_inicio") or 0)
            falas = [[a - inicio, b - inicio, p] for a, b, p in json.loads(voz["falas"] or "[]") if a >= inicio]
        else:
            falas = som.no_tempo_do_reel(clipes, montagem.VELOCIDADE[e["velocidade"]], {
                x["midia"]: json.loads(x["falas"]) for x in con.execute("SELECT midia,falas FROM audios WHERE falas IS NOT NULL")})
    return som.legendas(falas, total)


TRAVA_FOTO = threading.Lock()
ITENS_MARCA = DADOS / "identidade" / "itens"
DRIVE_MARCA = os.environ.get("SM_DRIVE_MARCA", "gdrive:02_IDENTIDADE")
IMPORTACAO = {"trabalhando": False, "erro": ""}


def marca_pronta() -> dict:
    with banco() as con:
        return marca.pronta(marca.ler(con), ITENS_MARCA)


def ver_marca() -> dict:
    with banco() as con:
        itens, atual = marca.listar(con), marca.ler(con)
    nomes = lambda chaves: {k: estudio.LETRAS[k][1] for k in chaves}
    return {"marca": atual, "itens": itens, "tipos": marca.TIPOS, "cores": {k: v[0] for k, v in marca.CORES.items()},
            "lugares": {k: {"nome": n, "tipo": t} for k, (n, t) in marca.LUGARES.items()},
            "titulos": nomes(marca.LETRAS_TITULO), "impactos": nomes(marca.LETRAS_IMPACTO), "importacao": IMPORTACAO}


def salvar_marca(d: dict) -> None:
    with banco() as con:
        limpa = marca.validar(d, marca.listar(con))
        con.execute("INSERT OR REPLACE INTO ajustes VALUES('marca',?)", (json.dumps(limpa, ensure_ascii=False),))


def mudar_item_da_marca(d: dict) -> None:
    with banco() as con:
        marca.mudar_item(con, d, ITENS_MARCA)


def buscar_marca_no_drive(_: dict) -> None:
    """Copia em segundo plano o que ha de novo na pasta do Drive. So leitura."""
    with TRAVA_FOTO:
        if IMPORTACAO["trabalhando"]:
            raise ValueError("já estou buscando no Drive.")
        IMPORTACAO.update(trabalhando=True, erro="")

    def trabalho():
        try:
            marca.importar_do_drive(banco, DADOS / "identidade", DRIVE_MARCA)
        except Exception as e:
            print("marca:", str(getattr(e, "stderr", None) or e)[-300:], file=sys.stderr)
            IMPORTACAO["erro"] = "Não consegui ler a pasta do Drive agora. O que já estava aqui continua."
        finally:
            IMPORTACAO["trabalhando"] = False
    threading.Thread(target=trabalho, daemon=True).start()


def receber_item_da_marca(nome: str, tipo: str, corpo: bytes) -> None:
    if tipo not in marca.TIPOS:
        raise ValueError("Tipo desconhecido.")
    nome = " ".join("".join(c for c in nome if c.isprintable()).split())[:60] or marca.TIPOS[tipo]
    temporario = ITENS_MARCA / f"enviado_{threading.get_ident()}.webp"
    try:
        marca.preparar_imagem(io.BytesIO(corpo), temporario, tipo)
        with banco() as con:
            i = con.execute("INSERT INTO marca_itens(tipo,nome) VALUES(?,?)", (tipo, nome)).lastrowid
            temporario.replace(ITENS_MARCA / f"{i}.webp")
    finally:
        temporario.unlink(missing_ok=True)


def amostra_da_marca(n: int) -> bytes:
    """Seis posts de exemplo, para ver a identidade funcionando como no perfil."""
    m, fotos = marca_pronta(), fotos_disponiveis()
    foto = lambda k: fotos[k]["id"] if fotos else None
    contato = NICHO["arte_contatos"][ver_perfil()["dados"]["contato"]]
    capa = NICHO["artes"][0]["paginas"][0]["titulo"]
    frase, nome = m["frase"] or "sua frase aqui", m["nome"] or "seu nome"
    paginas = [("casa_papel", "texto", None, nome, m["frase"]), ("casa_noite", "capa", foto(-1), capa, ""),
               ("casa_brasa", "texto", None, frase, ""), ("casa_brasa", "capa", foto(len(fotos) // 2), "olha isso", ""),
               ("casa_papel", "contato", None, "bora?", contato), ("casa_noite", "texto", None, frase, "")]
    tema, tipo, qual, titulo, texto = paginas[n]
    arte = artes.validar({"tema": tema, "formato": "feed", "paginas": [
        {"tipo": tipo, "foto": qual, "titulo": titulo, "texto": texto}]}, {f["id"] for f in fotos})
    with Image.open(io.BytesIO(desenhar_pagina(arte, 0, fotos))) as im:
        return marca.jpeg(im.convert("RGB"), 480)


def fotos_disponiveis() -> list[dict]:
    """Capas aprovadas (ou o momento que a pessoa escolheu) e fotos enviadas, da mais antiga para a mais nova."""
    def data(nome: str) -> str:
        return gravado_em(nome, 0) if re.search(DATA_NO_NOME, nome) else ""
    with banco() as con:
        capas = [dict(x) for x in con.execute("""SELECT s.id, m.projeto, m.arquivo, m.usar, COALESCE(d.inicio, s.inicio) AS segundo
            FROM sugestoes s JOIN midias m ON m.id=s.midia JOIN decisoes d ON d.id=(SELECT MAX(id) FROM decisoes WHERE sugestao=s.id)
            WHERE s.tipo='capa' AND d.acao IN ('gostei','trocar')""") if x["usar"] != 0]
        capas += [{**x, "segundo": x["inicio"]} for x in trabalhos.automaticos(con, "capa")]
        capas = [x for x in capas if x["projeto"] not in PAUSADOS]
        enviadas = con.execute("SELECT id,nome,projeto FROM fotos WHERE usar IS NOT 0").fetchall()
    lista = [{"id": f"c{x['id']}", "projeto": x["projeto"], "arquivo": x["arquivo"], "segundo": x["segundo"],
              "data": data(Path(x["arquivo"]).name)} for x in capas]
    lista += [{"id": f"f{x['id']}", "projeto": x["projeto"], "data": data(x["nome"])} for x in enviadas]
    return sorted(lista, key=lambda f: (f["data"], f.get("segundo", 0), f["id"]))


def arquivo_da_foto(foto: str, fotos: list[dict] | None = None) -> Path:
    """Foto em boa qualidade, tirada do video original na primeira vez que e usada."""
    f = next((x for x in (fotos_disponiveis() if fotos is None else fotos) if x["id"] == foto), None)
    if not f:
        raise ValueError("Essa foto não está mais disponível.")
    if foto[0] == "f":
        return DADOS / "fotos" / f"{foto[1:]}.jpg"
    destino = DADOS / "cache" / f"foto_{foto}_{round(f['segundo'] * 100)}.jpg"
    with TRAVA_FOTO:
        if not destino.is_file():
            novo = destino.with_name("nova_" + destino.name)
            try:
                ffmpeg("-ss", str(f["segundo"]), "-i", str(ENTRADA / f["arquivo"]), "-frames:v", "1",
                       "-vf", "scale='min(1728,iw)':-2", "-q:v", "2", str(novo))
                novo.replace(destino)
            except (subprocess.CalledProcessError, OSError):
                raise ValueError("não consegui tirar essa foto do vídeo.") from None
    return destino


def desenhar_pagina(arte: dict, n: int, fotos: list[dict]) -> bytes:
    if not 0 <= n < len(arte["paginas"]):
        raise ValueError("Página desconhecida.")
    foto = arte["paginas"][n]["foto"]
    return artes.desenhar(arte, n, arquivo_da_foto(foto, fotos) if foto else None, ver_perfil()["dados"]["nome"],
                          marca_pronta() if arte["tema"] in artes.DA_CASA else None)


def ver_artes() -> dict:
    fotos = fotos_disponiveis()
    contato = NICHO["arte_contatos"][ver_perfil()["dados"]["contato"]]
    with banco() as con:
        salvas = [{"id": x["id"], **json.loads(x["detalhe"])} for x in con.execute("SELECT id,detalhe FROM artes ORDER BY id DESC")]
    pontos = gosto()["pontos"]["estilo"]
    usos = [a["tema"] for a in salvas]
    # letra parecida com a de cada tema: aproveita o gosto que os duelos ja mostraram
    letra = {**{t: v["letra"] for t, v in artes.TEMAS.items()}, "casa_noite": "gotico", "casa_papel": "oriental", "casa_brasa": "cartaz"}
    nomes = {**{t: v["nome"] for t, v in artes.TEMAS.items()}, **artes.DA_CASA}
    temas = sorted(nomes, key=lambda t: (t not in artes.DA_CASA, -(pontos.get(letra[t], 0) + 2 * usos.count(t))))
    projetos = {p: [f for f in fotos if f["projeto"] == p] for p in dict.fromkeys(f["projeto"] for f in reversed(fotos)) if p}
    if not projetos:
        projetos = {"Suas fotos": fotos}
    return {"fotos": [{"id": f["id"], "projeto": f["projeto"], "data": artes.dia_e_hora(f["data"])} for f in fotos],
            "temas": [{"id": t, "nome": nomes[t], "casa": t in artes.DA_CASA} for t in temas],
            "formatos": {k: v[0] for k, v in artes.FORMATOS.items()}, "tipos": artes.TIPOS, "limites": artes.LIMITES,
            "maximo": artes.MAX_PAGINAS, "ajustes": estudio.AJUSTES, "visuais": {k: {"nome": n, "ajustes": v} for k, (n, v) in estudio.VISUAIS.items()}, "modelos": [{k: m[k] for k in ("nome", "dica", "legenda")} for n in NICHOS.values() for m in n["artes"]],
            "projetos": {p: {m["nome"]: artes.sugerir(m, fs, contato) for m in nicho_de(p)["artes"]} for p, fs in projetos.items()},
            "salvas": [{"id": a["id"], "modelo": a["modelo"], "tema": a["tema"], "paginas": len(a["paginas"])} for a in salvas]}


def salvar_arte(d: dict) -> dict:
    """Gera as imagens finais e poe o post na agenda, pronto para postar."""
    fotos = fotos_disponiveis()
    arte = artes.validar(d, {f["id"] for f in fotos})
    if any(p["tipo"] in ("capa", "foto") and not p["foto"] for p in arte["paginas"]):
        raise ValueError("escolha a foto das páginas que estão sem foto.")
    paginas = [desenhar_pagina(arte, n, fotos) for n in range(len(arte["paginas"]))]
    titulo = " ".join((arte["paginas"][0]["titulo"] or arte["modelo"] or "Arte").split())[:80]
    with banco() as con:
        i = con.execute("INSERT INTO artes(detalhe) VALUES(?)", (json.dumps(arte, ensure_ascii=False),)).lastrowid
        for n, corpo in enumerate(paginas):
            (DADOS / "artes" / f"{i}_{n:02d}.jpg").write_bytes(corpo)
        agenda.salvar(con, {"titulo": titulo, "etapa": "pronto", "legenda": d.get("legenda"), "redes": ["instagram"], "arte": i})
    return {"id": i}


def apagar_arte(d: dict) -> None:
    i = int(d["id"])
    with banco() as con:
        con.execute("UPDATE cartoes SET arte=NULL WHERE arte=?", (i,))
        con.execute("DELETE FROM artes WHERE id=?", (i,))
    for f in (DADOS / "artes").glob(f"{i}_*.jpg"):
        f.unlink()


def receber_foto(nome: str, corpo: bytes, pasta: str = "") -> None:
    if pasta:
        with banco() as con:
            trabalhos.existe(con, pasta, PAUSADOS)
    nome = "".join(c for c in nome if c.isprintable())[:80]
    temporario = DADOS / "fotos" / f"nova_{threading.get_ident()}.jpg"
    try:
        artes.receber(corpo, temporario)
        with banco() as con:
            i = con.execute("INSERT INTO fotos(nome,projeto) VALUES(?,?)", (nome, pasta)).lastrowid
            temporario.replace(DADOS / "fotos" / f"{i}.jpg")
    finally:
        temporario.unlink(missing_ok=True)


DATA_NO_NOME = r"20\d{6}[_-]?\d{6}"   # so o nome que o celular deu prova a data: a do arquivo muda ao copiar


def gravado_em(nome: str, modificado: int) -> str:
    """Data do nome do arquivo (VID_20260612_170000...). A do arquivo muda quando ele e copiado."""
    achado = re.search(r"(20\d{6})[_-]?(\d{6})?", Path(nome).name)
    return (achado[1] + (achado[2] or "") if achado else time.strftime("%Y%m%d%H%M%S", time.localtime(modificado)))


def trechos_aprovados() -> dict[str, list[dict]]:
    """Trechos aprovados por projeto, na ordem em que foram gravados."""
    with banco() as con:
        todos = [dict(x) for x in con.execute(APROVADOS) if x["usar"] != 0]
        vistos = visao.ler(con, NICHOS)
        tremor = {x["id"]: x["t"] for x in con.execute("SELECT id, json_extract(analise,'$.medidas.tremor') AS t FROM midias WHERE analise IS NOT NULL")}
        areas = {t["pasta"]: NICHOS[t["nicho"]] for t in con.execute("SELECT pasta,nicho FROM trabalhos")}
        sozinhos = trabalhos.automaticos(con, "trecho")   # o que a pessoa aprovou vale mais que o modelo
        servem = [x for x in sozinhos if (visao.media(vistos.get(x["midia"]), "nada", x["inicio"], x["fim"]) or 0) < visao.E_INUTIL]
        # o modelo erra: se ele recusar tudo de um trabalho, a pessoa nao pode ficar sem nada
        com_algo = {x["projeto"] for x in todos + servem}
        servem += [x for x in sozinhos if x["projeto"] not in com_algo]
        todos = [x for x in todos + servem if x["projeto"] not in PAUSADOS]
    for x in todos:
        x["data"], x["data_certa"] = gravado_em(x["arquivo"], x["modificado"]), bool(re.search(DATA_NO_NOME, Path(x["arquivo"]).name))
        x["visto"] = vistos.get(x["midia"])
        x["tremor"] = 1 if tremor.get(x["midia"]) is None else tremor[x["midia"]]
        x["continuo"] = areas.get(x["projeto"], NICHO)["continuo"]
    todos.sort(key=lambda x: (x["projeto"], x["data"], x["arquivo"], x["inicio"]))
    saida: dict[str, list[dict]] = {}
    for x in todos:
        saida.setdefault(x["projeto"], []).append(x)
    return saida


def fotos_do_reel() -> dict[str, list[dict]]:
    """Fotos enviadas em cada trabalho (capas tiradas de video nao: a imagem ja esta no proprio video)."""
    saida: dict[str, list[dict]] = {}
    for f in fotos_disponiveis():
        if f["id"][0] == "f" and f["projeto"] and f["projeto"] not in PAUSADOS:
            saida.setdefault(f["projeto"], []).append(f)
    return saida


def material_atual() -> dict[str, dict]:
    """Por trabalho: trechos e fotos em uso, a marca que muda quando o material muda e o que cada parte e."""
    trechos, das_fotos, saida = trechos_aprovados(), fotos_do_reel(), {}
    for p in {*trechos, *das_fotos}:
        ts, fs = trechos.get(p, []), das_fotos.get(p, [])
        ids = [f["id"] for f in fs]
        saida[p] = {"trechos": ts, "fotos": fs, "base": piloto.base(ts, ids), "partes": piloto.partes(ts, ids)}
    return saida


def obra_de(projeto: str, das_fotos: list[dict]) -> dict[str, str]:
    """Parte do corpo, tamanho e cor, pelo que o modelo viu nas fotos do ultimo dia (quando a obra esta mais pronta)."""
    if not das_fotos:
        return {}
    dia = max(f["data"][:8] for f in das_fotos)
    with banco() as con:
        notas = fotos.ler(con)
    return fotos.atributos([notas[f["id"]] for f in das_fotos if f["id"] in notas and f["data"][:8] == dia])


def fichar_fotos() -> bool:
    """Mede nitidez, semelhanca e onde esta a obra, uma foto por vez. Foto ilegivel recebe nota zero e nao trava a fila."""
    with banco() as con:
        x = fotos.pendente(con, PAUSADOS)
    if not x:
        return False
    arquivo = DADOS / "fotos" / f"{x['id']}.jpg"
    try:
        nota, marca_da_foto = fotos.ficha(arquivo)
        f = {"nitidez": nota, "marca": marca_da_foto, **fotos.onde(arquivo)}
    except (OSError, ValueError):
        f = {"nitidez": -1.0, "marca": "0" * 16, "foco": [.5, .5], "pontos": [], "deitada": False}
    with banco() as con:
        fotos.fichar(con, x["id"], f)
    return True


def olhar_fotos(todas: bool = False) -> bool:
    """O modelo de visao olha 4 fotos por volta: onde esta a obra, se aparece inteira, parte do corpo, tamanho e cor.

    Primeiro as do ultimo dia, que mostram a obra pronta. As outras ficam para quando nao houver mais nada a fazer:
    ate la, vale o que a conta de tracos achou.
    """
    if not visao.ligada():
        return False
    with banco() as con:
        notas, atual = fotos.ler(con), trabalhos.atual(con, PAUSADOS)
    for projeto, lista in sorted(fotos_do_reel().items(), key=lambda x: x[0] != atual):
        faltam = fotos.para_ver([{**f, **notas[f["id"]]} for f in lista if f["id"] in notas], todas)[:4]
        if faltam:
            try:
                with fazendo("ver", "Olhando as fotos", projeto, f"{len(faltam)} nesta rodada"):
                    vistas = fotos.ver([DADOS / "fotos" / f"{int(f['id'][1:])}.jpg" for f in faltam], nicho_de(projeto)["na_foto"])
            except Exception as e:      # fica com a conta de tracos, que ja serve
                print("visao:", str(getattr(e, "stderr", None) or e)[-300:], file=sys.stderr)
                vistas = [{"inteira": 0.0}] * len(faltam)
            with banco() as con:
                for f, v in zip(faltam, vistas):
                    fotos.fichar(con, int(f["id"][1:]), {**f, **v})
            return True
    return False


def renderizar(receita: dict, amostra: Path | None = None) -> Path:
    """O Reel pronto. amostra: versao pequena e rapida para o editor, feita numa pasta so dela."""
    casa, reduz = amostra or DADOS / "cache", 3 if amostra else 1
    pronto = casa / "montando.mp4"
    cenas: dict = {}
    pasta, tela = casa / "cenas", tuple(x // reduz for x in (estudio.MOLDURA[:2] if receita.get("moldura") else (fotos.LARGURA, fotos.ALTURA)))
    if receita.get("jeitos"):
        pasta.mkdir(exist_ok=True)
        usadas = {i for c, j in zip(receita["clipes"], receita["jeitos"]) for i in (c[0], j.get("de")) if i and fotos.e_foto(i)}
        clipes, cenas = fotos.filmar(receita["clipes"], receita["jeitos"], {i: DADOS / "fotos" / f"{int(i[1:])}.jpg" for i in usadas}, pasta, tela, bool(amostra),
                                      (lambda k, n: None) if amostra else lambda k, n: passo("reel", f"Cena {k + 1} de {n}", .7 * k / n))
        receita = {**receita, "clipes": clipes}
    with banco() as con:
        arquivos = {x["id"]: ENTRADA / x["arquivo"] for x in con.execute("SELECT id,arquivo,projeto FROM midias")
                    if x["projeto"] not in PAUSADOS} | cenas
    if amostra:      # os videos ja tem uma copia leve
        arquivos |= {i: f for i in {c[0] for c in receita["clipes"]} - set(cenas) if (f := DADOS / "cache" / f"{i}.mp4").is_file()}
    receita, aceleradas = montagem.adiantar(receita, arquivos, pasta, tela)
    cenas, arquivos = cenas | aceleradas, arquivos | aceleradas
    texto = vinheta = trilha = legendas = None
    with banco() as con:
        ganhos = {x["midia"]: x["ganho"] for x in con.execute("SELECT midia,ganho FROM audios")}
        if receita.get("trilha"):
            x = con.execute("SELECT tipo FROM sons WHERE id=? AND apagado=0", (receita["trilha"],)).fetchone()
            if not x:
                raise ValueError("o som escolhido foi apagado")
            trilha = (DADOS / "sons" / f"{receita['trilha']}.m4a", x["tipo"])
    if receita.get("letreiros"):
        legendas = som.filme(estudio.camadas(receita["letreiros"], receita["estilo"], montagem.duracao(receita)), casa / "legendas")
    elif receita.get("legendas"):
        legendas = som.filme_das_legendas(receita, casa / "legendas")
    if receita.get("texto") and "letreiros" not in receita:
        texto = casa / "texto.png"
        texto.write_bytes(estudio.imagem_do_texto(receita["texto"], receita["estilo"], receita["lugar"],
                                                  receita.get("cor_texto", "auto"), receita.get("tamanho", 100)))
    if receita.get("ajustes", {}).get("vinheta"):
        vinheta = casa / "vinheta.png"
        vinheta.write_bytes(estudio.imagem_da_vinheta(receita["ajustes"]["vinheta"]))
    if not amostra:
        passo("reel", "Juntando as cenas", .7)
    ffmpeg(*montagem.comando(receita, arquivos, texto, vinheta, ganhos, trilha, legendas, reduz), str(pronto))
    for f in (aceleradas if amostra else cenas).values():      # as cenas da amostra ficam para a proxima
        f.unlink(missing_ok=True)
    return pronto


def atender_pedidos() -> None:
    """Monta o que a pessoa pediu no estudio."""
    with banco() as con:
        pedidos = con.execute("SELECT id,detalhe FROM sugestoes WHERE tipo='pedido' ORDER BY id").fetchall()
    for x in pedidos:
        try:
            receita = json.loads(x["detalhe"])
            with fazendo("reel", "Montando o Reel que você editou", receita["projeto"], "Começando"):
                renderizar(receita).replace(DADOS / "cache" / f"montagem_{x['id']}.mp4")
            tipo = "montagem"
        except Exception as e:  # um pedido ruim nao trava os outros
            print("pedido:", str(getattr(e, "stderr", None) or e)[-300:], file=sys.stderr)
            tipo = "falhou"
        with banco() as con:
            con.execute("UPDATE sugestoes SET tipo=? WHERE id=?", (tipo, x["id"]))


def olhar_pendentes() -> bool:
    """Ve um video por vez. Falha vira 'nao sei', para nao travar a fila."""
    if not visao.ligada():
        return False
    with banco() as con:
        m = visao.pendente(con, PAUSADOS)
    if not m:
        return False
    try:
        with fazendo("ver", "Vendo o que aparece no vídeo", m["projeto"]):
            quadros = visao.olhar(DADOS / "cache" / f"{m['id']}.mp4", nicho_de(m["projeto"]))
    except Exception as e:
        print("visao:", str(getattr(e, "stderr", None) or e)[-300:], file=sys.stderr)
        quadros = []
    with banco() as con:
        visao.guardar(con, m["id"], quadros)
    return True


LADOS: dict[str, threading.Thread] = {}


def ao_lado(nome: str, tarefa) -> bool:
    """Olhar e ouvir um video comprido leva minutos. Ao lado, sem segurar a resposta da pessoa nem um video que chega.

    Uma tarefa por nome de cada vez. Devolve True enquanto ela trabalha.
    """
    if nome not in LADOS or not LADOS[nome].is_alive():
        LADOS[nome] = threading.Thread(target=tarefa, daemon=True)
        LADOS[nome].start()
    LADOS[nome].join(.3)      # sem nada a fazer ela volta na hora
    return LADOS[nome].is_alive()


def olhar_um() -> bool:
    return olhar_fotos() or olhar_pendentes()


def feitos_por_projeto(con) -> dict[str, list[dict]]:
    saida: dict[str, list[dict]] = {}
    for x in con.execute("""SELECT s.id, s.detalhe, d.acao, d.motivo FROM sugestoes s LEFT JOIN decisoes d ON d.id=
                            (SELECT MAX(id) FROM decisoes WHERE sugestao=s.id) WHERE s.tipo IN ('montagem','aprendido') ORDER BY s.id"""):   # aprendido: ver zerar.py
        r = json.loads(x["detalhe"])
        saida.setdefault(r["projeto"], []).append({**r, "id": x["id"], "acao": x["acao"], "motivo": x["motivo"]})
    return saida


def pilotar(falhas: set, com_fila: bool = False) -> bool | None:
    """Monta UM Reel que esteja faltando e volta: um pedido da pessoa nunca espera a fila inteira.

    com_fila: ainda ha video para assistir. Trabalho novo espera ver tudo; quem ja esta respondendo continua recebendo.
    """
    if time.time() - ULTIMA_MUDANCA[0] < ESPERA_CLIQUES * 3:   # ainda enviando ou escolhendo arquivos
        return
    with banco() as con:
        # espera a pessoa parar de mexer nos trechos; resposta a um Reel nao precisa esperar
        if con.execute("""SELECT 1 FROM decisoes d JOIN sugestoes s ON s.id=d.sugestao WHERE s.tipo<>'montagem'
                          AND d.quando > datetime('now', ?)""", (f"-{ESPERA_CLIQUES} seconds",)).fetchone():
            return
        if fotos.pendente(con, PAUSADOS) or trilha.preparando(con, DADOS):
            return
        feitos, atual = feitos_por_projeto(con), trabalhos.atual(con, PAUSADOS)
        ouvidos = {x["midia"] for x in con.execute("SELECT midia FROM audios")}
        notas = fotos.ler(con)
    material = material_atual()
    for projeto in sorted(material, key=lambda p: (p != atual, p)):
        m, nicho = material[projeto], nicho_de(projeto)
        s = piloto.situacao(feitos.get(projeto, []), m["base"], m["partes"])
        if not s["faltam"] or (projeto, m["base"]) in falhas or com_fila and not any(f.get("piloto") and f["acao"] for f in feitos.get(projeto, [])):
            continue
        if nicho["som"] and any(t["midia"] not in ouvidos for t in m["trechos"]):
            continue   # sem medir o som antes, o Reel de musica sairia mudo
        if any(t.get("continuo") for t in m["trechos"]):
            receita = receita_continua(projeto, m["trechos"], s)
        else:
            receita = receita_de_formato(projeto, nicho, m["trechos"], [{**f, **notas[f["id"]]} for f in m["fotos"] if f["id"] in notas], feitos, s)
        if not receita:
            falhas.add((projeto, m["base"]))   # nada de novo a montar com este material
            continue
        receita |= {"projeto": projeto, "base": m["base"], "versao": piloto.VERSAO,
                    "ensinos": {str(k): v["ensino"] for k, v in m["partes"].items() if v and v["ensino"]}}
        try:
            with fazendo("reel", "Montando um Reel novo", projeto, "Começando"):
                pronto = renderizar(receita)
        except (subprocess.CalledProcessError, OSError) as e:
            falhas.add((projeto, m["base"]))  # nao tentar de novo ate reabrir ou mudar o material
            print("piloto:", str(getattr(e, "stderr", None) or e)[-300:], file=sys.stderr)
            continue
        with fazendo("reel", "Montando um Reel novo", projeto):
            passo("reel", "Colocando a música", .92)
            previa = fazer_previa(pronto, receita)
        with banco() as con:
            i = con.execute("INSERT INTO sugestoes(tipo,inicio,fim,detalhe) VALUES('montagem',0,?,?)",
                            (montagem.duracao(receita), json.dumps(receita, ensure_ascii=False))).lastrowid
            pronto.replace(DADOS / "cache" / f"montagem_{i}.mp4")
            if previa:
                previa.replace(DADOS / "cache" / f"previa_{i}.mp4")
        return True


def receita_continua(projeto: str, trechos: list[dict], s: dict) -> dict | None:
    """Musica: uma tomada so, com o som original. As combinacoes prontas dao letra, cor e duracao."""
    do_projeto, usados = ver_estudio()["projetos"].get(projeto), piloto.ja_vistos(s)
    com_memoria = [{**t, "usados": usados.get(t["midia"], [])} for t in trechos]
    for c in piloto.ideias(do_projeto["propostas"] + do_projeto["surpresas"], s) if do_projeto else []:
        escolha = dict(c["escolha"])
        clipes = montagem.roteiro(com_memoria, escolha["modelo"], escolha["ritmo"], DADOS / "cache")
        if clipes and not piloto.repetido(clipes, s):
            break
    else:
        return None
    vistos = {t["midia"]: t.get("visto") for t in trechos}
    escolha["texto"] = piloto.frase(escolha["texto"], [c["clima"]] if "clima" in c else c["tons"], do_projeto["textos"], montagem.etapas_dos_clipes(clipes, vistos), s)
    nomes = montagem.nomes_das_etapas(clipes, vistos, escolha["velocidade"]) if escolha["modelo"] == "historia" else []
    return {**escolha, **som.validar({**escolha, "legendas": nomes}), "clipes": clipes, "piloto": c["nome"], "moda": piloto.de_moda(c), "porque": c["porque"]}


def receita_de_formato(projeto: str, nicho: dict, trechos: list[dict], imagens: list[dict], todos: dict, s: dict) -> dict | None:
    """O gosto da pessoa escolhe formato, frase, letra e cor; as redes empurram um pouco; a musica marca os cortes."""
    feitos, usados = piloto.lembrar(todos.get(projeto, []), s), piloto.ja_vistos(s)
    usos = Counter(m for f in feitos for m in {c[0] for c in f["clipes"]} if fotos.e_foto(m))
    com_memoria = [{**t, "usados": usados.get(t["midia"], [])} for t in trechos]
    material = lambda: formatos.Material(imagens, com_memoria, usos, DADOS / "cache", nicho)
    m = material()
    possiveis = [f for f in formatos.FORMATOS if m.da(f)]
    # trabalho so de fotos: quem diz a hora da frase e a foto
    g = gosto(textos_do_projeto(trechos or [{"projeto": projeto, "arquivo": f["data"].ljust(14, "x"), "data": f["data"]} for f in imagens]))
    with banco() as con:
        licoes, trilhas = aprendizado.licoes(con), trilha.ler(con, hoje()) if nicho.get("musicas") else []
        climas = aprendizado.climas(con, nicho, time.time()) if nicho is NICHO else {}
        tema = (con.execute("SELECT tema FROM trabalhos WHERE pasta=?", (projeto,)).fetchone() or [""])[0] or ""
    # tudo vai para o mesmo perfil: frase que ja saiu em outro trabalho fica para depois
    bonus = {"tom:" + k: v["peso"] for k, v in climas.items()} | aprendizado.puxa_pergunta(licoes) \
        | {"texto:" + f["texto"]: -2.0 for p, fs in todos.items() if p != projeto for f in fs if f.get("texto") and f["acao"] in (None, "gostei")}
    sorte = np.random.default_rng([len(feitos), len(s["meus"]), sum(map(ord, projeto))])
    w = g["modelo"].palpite(sorte, OUSADIA[len(s["meus"]) % len(OUSADIA)])
    tocaram = Counter(f["musica"]["id"] for fs in todos.values() for f in fs if f.get("musica"))
    recusadas = {f["musica"]["id"] for fs in todos.values() for f in fs if f.get("musica") and f.get("motivo") == "musica"}
    fora: set = set()
    for _ in range(40):
        c = piloto.proxima(possiveis, g["textos"], nicho["perguntas"], feitos, s, w, bonus, fora, tema)
        if not c:
            return None
        fora.add((c["formato"], c["texto"]))
        clima = c["tom"] if c["tom"] in nicho.get("musicas", {}) else formatos.FORMATOS[c["formato"]].get("musica", "arte")
        musica = trilha.escolher(trilhas, clima, c["formato"], tocaram, recusadas, licoes["alvo"], len(feitos))
        r = formatos.montar(c["formato"], material(), musica, c["texto"], c["ritmo"], licoes["alvo"], c["efeito"])
        if r and c["precisa"] <= set(r["etapas"]) and not (c["so_video"] and all(fotos.e_foto(x[0]) for x in r["clipes"])):
            break
    else:
        return None
    exemplos = climas.get(c["tom"], {}).get("exemplos", [])
    aparece = c["efeito"] if any(j and j["m"] == c["efeito"] for j in r["jeitos"]) else None      # so leva culpa ou merito se apareceu
    return {**estudio.validar({k: c[k] for k in ("visual", "estilo", "ritmo")}), **som.validar({"vol_original": nicho["som"]}), **r,
            "formato": c["formato"], "tom": c["tom"], "piloto": m.nome(c["formato"]), "moda": c["tom"] == "moda",
            "porque": formatos.FORMATOS[c["formato"]]["porque"].format(obra=nicho["obra"]) + (f" Efeito: {efeitos.NOMES[aparece]}." if aparece else ""), "efeito": aparece,
            "som": None if not musica else "em alta" if musica["tipo"] == "original_sound" else "do clima",
            "musica": musica and {**{k: musica[k] for k in ("id", "titulo", "autor", "tipo", "duracao")}, "link": f"https://www.instagram.com/reels/audio/{musica['id']}/"},
            "inspirado": exemplos[len(feitos) % len(exemplos)] if exemplos else None}


# ---------- ouvir o Reel com a musica ----------
SEM_PREVIA: dict[int, float] = {}   # quando falhou: tenta de novo depois de uma hora


def fazer_previa(video: Path, receita: dict) -> Path | None:
    """O Reel com a musica junto, so para ouvir aqui. O arquivo que vai para o Instagram continua sem ela: quem junta e o Instagram."""
    chave, musica = instagram.ler_chave(DADOS), receita.get("musica")
    with banco() as con:
        conta = instagram.situacao(con).get("conta")
    if not chave or not conta or not musica:
        return None
    audio, pronta = DADOS / "cache" / "musica.m4a", DADOS / "cache" / "previa.mp4"
    try:
        endereco = trilha.endereco(lambda rota, **q: instagram.pedir(chave, rota, **q), conta["id"], musica["id"])
        if not endereco:
            return None
        trilha.baixar(endereco, audio)
        trilha.juntar(video, audio, pronta, montagem.duracao(receita), bool(receita.get("vol_original")))
        return pronta
    except (instagram.Falha, subprocess.SubprocessError, OSError, ValueError) as e:   # a mensagem traz o endereco: so o tipo
        print("previa:", type(e).__name__, file=sys.stderr)
        return None
    finally:
        audio.unlink(missing_ok=True)


def cuidar_das_previas() -> None:
    """Uma por volta. O endereco oficial da musica vence em um dia e meio: a previa velha e refeita, e a de Reel recusado sai."""
    material = material_atual()
    with banco() as con:
        feitos = [f for fs in feitos_por_projeto(con).values() for f in fs if f.get("musica")]
        publicadas = {x["montagem"] for x in con.execute("SELECT montagem FROM publicacoes WHERE estado='publicado'")}
    esperando = [f for f in feitos if not f["acao"] and piloto.vale(f, material.get(f["projeto"], {}).get("partes", {}))]
    editados = [f for f in feitos if f.get("editado_de") is not None and f["acao"] != "descartar" and f["id"] not in publicadas][-10:]
    querem = {f["id"]: f for f in esperando + editados + [f for f in feitos if f["acao"] == "gostei" and f["id"] not in publicadas][-10:]}
    for f in (DADOS / "cache").glob("previa_*.mp4"):
        if int(f.stem[7:]) not in querem:
            f.unlink(missing_ok=True)
    for i, f in querem.items():
        video, pronta = (DADOS / "cache" / f"{nome}_{i}.mp4" for nome in ("montagem", "previa"))
        velha = not pronta.is_file() or time.time() - pronta.stat().st_mtime > trilha.VALIDADE
        if velha and video.is_file() and time.time() - SEM_PREVIA.get(i, 0) > 3600:
            with fazendo("musica", "Trazendo a música do Reel", f["projeto"]):
                nova = fazer_previa(video, f)
            if nova:
                nova.replace(pronta)
            else:
                SEM_PREVIA[i] = time.time()
                pronta.unlink(missing_ok=True)
            return


def ensinar(d: dict) -> None:
    """A pessoa diz o que aparece no video. Um toque vale mais que o palpite do modelo."""
    i = int(d["midia"])
    with banco() as con:
        x = con.execute("SELECT projeto FROM midias WHERE id=?", (i,)).fetchone()
        if not x or x["projeto"] in PAUSADOS:
            raise ValueError("esse vídeo não existe mais.")
        visao.ensinar(con, i, str(d.get("grupo")), nicho_de(x["projeto"]))
    ULTIMA_MUDANCA[0] = time.time()   # espera a pessoa terminar de responder os outros videos


def ver_piloto(montagens: list[dict], material: dict[str, dict], esgotados: set = frozenset()) -> dict:
    """Em que pe esta cada trabalho, para a tela dizer o que esta acontecendo."""
    with banco() as con:
        fila, sem_ver = set(), set()
        for x in con.execute("""SELECT m.projeto,m.estado,COALESCE(v.midia,(SELECT MAX(midia) FROM ensinos WHERE midia=m.id)) AS midia
                                FROM midias m LEFT JOIN visoes v ON v.midia=m.id
                                WHERE m.estado<>'erro' AND m.usar IS NOT 0"""):
            if x["estado"] != "pronto":
                fila.add(x["projeto"])
            elif x["midia"] is None:
                sem_ver.add(x["projeto"])
    saida = {}
    for p in {*material, *fila} - PAUSADOS:
        base = material.get(p, {}).get("base", "")
        s = piloto.situacao([m for m in montagens if m["projeto"] == p], base, material.get(p, {}).get("partes", {}))
        saida[p] = "assistindo" if p in fila else "olhando" if p in sem_ver and visao.ligada() else \
            "acabou" if (p, base) in esgotados and not s["esperando"] else \
            "montando" if s["faltam"] and (p, base) not in esgotados else "acabou" if s["acabou"] and not s["esperando"] else "pronto"
    return saida


FALHAS: set = set()   # (trabalho, material) sem mais nada a montar


ATIVO = 90.0         # depois de qualquer mudanca, segue atento: ha esperas de ate um minuto (a pessoa ainda escolhendo)
DESCANSO = 30.0      # sem novidade, refaz as contas so de tanto em tanto; qualquer mudanca no banco ou na pasta acorda na hora


def devolver_memoria() -> None:
    """Depois de montar, devolve ao sistema o que as imagens ocuparam."""
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass


def trabalhador(parar: threading.Event) -> None:
    falhas, olheiro = FALHAS, sqlite3.connect(DADOS / "sm.db", timeout=30, isolation_level=None)
    novidade = lambda: olheiro.execute("PRAGMA data_version").fetchone()[0]
    mexeu, volta, visto, limpo = time.time(), 0.0, novidade(), False
    while not parar.is_set():
        try:
            procurar_novos()
            with banco() as con:
                m = con.execute("SELECT * FROM midias WHERE estado='na_fila' ORDER BY tamanho LIMIT 1").fetchone()
                if m:
                    con.execute("UPDATE midias SET estado='analisando' WHERE id=?", (m["id"],))
        except (OSError, sqlite3.Error) as e:
            print("fila:", e, file=sys.stderr)
            m = None
        agora = novidade()
        if m or agora != visto or any(t.is_alive() for t in LADOS.values()):
            mexeu, visto, limpo = time.time(), agora, False
        if time.time() - mexeu > ATIVO:
            if not limpo:
                devolver_memoria()
                limpo = True
            if time.time() - volta < DESCANSO:
                parar.wait(2)
                continue
        volta = time.time()
        if not m:
            try:
                atender_pedidos()
                fichou = any([fichar_fotos() for _ in range(10)])
                if not fichou and not ao_lado("ver", olhar_um):   # primeiro ver tudo, depois escolher
                    montou = pilotar(falhas)
                    ouvindo = ao_lado("ouvir", ouvir_pendentes)
                    cuidar_das_previas()
                    if not montou and not ouvindo:          # hora vaga
                        ao_lado("vaga", lambda: olhar_fotos(True))
            except Exception as e:  # montagem com defeito nao pode parar a fila
                print("montagem:", e, file=sys.stderr)
            parar.wait(2)
            continue
        try:
            if placa.caminho():      # a placa le o video e sobra processador para ja ir olhando os que ficaram prontos
                ao_lado("ver", olhar_um)
            processar(m)
        except Exception as e:  # um video ruim nao pode parar a fila
            texto = getattr(e, "stderr", None) or str(e)
            with banco() as con:
                con.execute("UPDATE midias SET estado='erro',erro=? WHERE id=?", (str(texto)[-300:], m["id"]))
        try:
            atender_pedidos()
            pilotar(falhas, True)
        except Exception as e:
            print("montagem:", e, file=sys.stderr)


ULTIMA_MUDANCA = [0.0]


def ver_trabalhos() -> dict:
    with banco() as con:
        return {"trabalhos": trabalhos.listar(con, PAUSADOS), "trabalho": trabalhos.atual(con, PAUSADOS), "nichos": {k: {"nome": n["nome"], "temas": n["estilos"], "perguntas": n["perguntas"], "etapas": {g: v["nome"] for g, v in n["visao"].items()}} for k, n in NICHOS.items()},
                "casa_nome": marca.ler(con)["nome"],
                "fotos": [dict(x) for x in con.execute("SELECT id,nome,projeto,usar FROM fotos ORDER BY id")]}


def mudar_trabalho(d: dict) -> None:
    ENTRADA.mkdir(parents=True, exist_ok=True)
    with banco() as con:
        trabalhos.mudar(con, d, ENTRADA, NICHOS, PAUSADOS)


def mudar_material(d: dict) -> None:
    with banco() as con:
        sobras = trabalhos.mudar_material(con, d, ENTRADA, DADOS, PAUSADOS)
        for f in sobras:   # dentro da gravacao: se falhar, o banco volta atras
            f.unlink(missing_ok=True)
    ULTIMA_MUDANCA[0] = time.time()


def receber_material(fonte, tamanho: int, nome: str, pasta: str) -> None:
    """Video ou foto enviado pela tela. O video entra na fila de analise sozinho."""
    nome = trabalhos.nome_de_arquivo(nome)
    final = "." + nome.rsplit(".", 1)[1]
    with banco() as con:
        trabalhos.existe(con, pasta, PAUSADOS)
    if final in trabalhos.FOTOS:
        if tamanho > trabalhos.LIMITE_FOTO:
            raise ValueError("cada foto precisa ter até 40 MB.")
        receber_foto(nome, fonte.read(tamanho), pasta)
    elif final in trabalhos.VIDEOS:
        ULTIMA_MUDANCA[0] = time.time()
        (ENTRADA / pasta).mkdir(exist_ok=True)
        f = trabalhos.receber_video(fonte, tamanho, nome, ENTRADA / pasta)
        s = f.stat()
        with banco() as con:
            con.execute("INSERT INTO midias(projeto,arquivo,tamanho,modificado,usar) VALUES(?,?,?,?,1) "
                        "ON CONFLICT(projeto,arquivo,tamanho,modificado) DO UPDATE SET usar=1",
                        (pasta, str(f.relative_to(ENTRADA)), s.st_size, int(s.st_mtime)))
    elif final in (".heic", ".heif"):
        raise ValueError("foto HEIC de iPhone ainda não funciona. Em Ajustes, Câmera, Formatos, escolha Mais Compatível.")
    else:
        raise ValueError("esse tipo de arquivo não funciona aqui. Use MP4, MOV, JPG, PNG ou WebP.")
    ULTIMA_MUDANCA[0] = time.time()


def renovar_tendencias(forcar: bool = False) -> bool:
    return tendencias.atualizar(banco, DADOS, NICHO, ver_perfil()["dados"]["estilos"], modas_vivas(), forcar)


ACORDAR = threading.Event()   # trocou os estilos: busca ja, sem esperar a proxima ronda


def vigia_de_tendencias(parar: threading.Event) -> None:
    """Fica em separado: internet lenta nao pode atrasar a montagem dos videos."""
    while not parar.is_set():
        try:
            tendencias.renovar_do_dia(banco)
            renovar_tendencias()
        except Exception as e:
            print("tendencias:", type(e).__name__, file=sys.stderr)
        if ACORDAR.wait(600):
            parar.wait(6)   # espera a pessoa terminar de escolher
            ACORDAR.clear()


def vigia_do_instagram(parar: threading.Event) -> None:
    while not parar.is_set():
        for tarefa in (instagram.atualizar, instagram.atualizar_musicas, instagram.atualizar_admirados, tiktok.atualizar):
            try:
                tarefa(banco, DADOS)
            except Exception as e:
                print("redes:", type(e).__name__, file=sys.stderr)
        try:
            trilha.atualizar(banco, DADOS, list(NICHOS.values()), hoje())
        except Exception as e:
            print("trilhas:", type(e).__name__, file=sys.stderr)
        parar.wait(600)


def publicar_no_instagram(d: dict) -> None:
    """So chega aqui depois de a pessoa revisar a legenda e confirmar."""
    with banco() as con:
        p = instagram.pedir_publicacao(con, d, DADOS, PAUSADOS)

    def saiu(con, p):
        detalhe = con.execute("SELECT detalhe FROM sugestoes WHERE id=?", (p["montagem"],)).fetchone()["detalhe"]
        agenda.marcar_publicado(con, p["montagem"], detalhe, p["legenda"], hoje())
    threading.Thread(target=instagram.publicar, args=(banco, DADOS, p, saiu), daemon=True).start()


def renovar_instagram(_: dict) -> None:
    with banco() as con:
        s = instagram.situacao(con)
    if time.time() - s["tentou"] < 60:
        raise ValueError("acabei de buscar. Espere um minuto.")
    if not instagram.atualizar(banco, DADOS, True):
        raise ValueError("o Instagram não respondeu. Veja o recado na tela.")


def ver_instagram() -> dict:
    with banco() as con:
        contato = NICHO["arte_contatos"][perfil.validar(instagram.ajuste(con, "perfil", {}), NICHO, set())["contato"]]
        return {**instagram.ver(con, DADOS, NICHO, contato), "licoes": aprendizado.licoes(con)}


def responder_comentario(d: dict) -> None:
    instagram.responder(banco, DADOS, d)


def endereco_do_celular() -> str:
    return next(iter(enderecos()), "")


def ver_tiktok() -> dict:
    with banco() as con:
        return {**tiktok.ver(con, DADOS, endereco_do_celular()), "posts": instagram.posts(con, "tiktok")}


def mudar_tiktok(d: dict) -> None:
    if d.get("desligar") is True:
        tiktok.desligar(DADOS)
        with banco() as con:
            con.execute("DELETE FROM ajustes WHERE chave='tiktok'")
            con.execute("DELETE FROM resultados WHERE rede='tiktok'")
    elif d.get("buscar") is True:
        with banco() as con:
            if time.time() - tiktok.situacao(con)["tentou"] < 60:
                raise ValueError("acabei de buscar. Espere um minuto.")
        if not tiktok.atualizar(banco, DADOS, True):
            raise ValueError("o TikTok não respondeu. Veja o recado na tela.")
    else:
        tiktok.guardar_chaves(DADOS, d)


def rascunho_no_tiktok(d: dict) -> None:
    """Manda o video para os avisos do TikTok. Quem publica e a pessoa, dentro do TikTok."""
    i = int(d["montagem"])
    if d.get("autorizado") is not True:
        raise ValueError("Confirme que quem aparece autorizou este post.")
    if not tiktok.ler(DADOS).get("acesso"):
        raise ValueError("O TikTok ainda não está ligado.")
    arquivo = DADOS / "cache" / f"montagem_{i}.mp4"
    with banco() as con:
        x = con.execute("SELECT detalhe FROM sugestoes WHERE id=? AND tipo='montagem'", (i,)).fetchone()
        if not x or json.loads(x["detalhe"])["projeto"] in PAUSADOS or not arquivo.is_file():
            raise ValueError("Reel não encontrado.")
        if con.execute("SELECT 1 FROM publicacoes WHERE rede='tiktok' AND estado='enviando'").fetchone():
            raise ValueError("Já estou mandando outro. Espere terminar.")
        n = con.execute("INSERT INTO publicacoes(rede,montagem,legenda,estado,quando) VALUES('tiktok',?,'','enviando',?)", (i, int(time.time()))).lastrowid
    threading.Thread(target=tiktok.mandar_rascunho, args=(banco, DADOS, n, arquivo), daemon=True).start()


def pedir_tendencias(_: dict) -> None:
    with banco() as con:
        s = tendencias.situacao(con)
    if time.time() - s["tentou"] < 3600:
        raise ValueError("a lista já foi renovada há menos de 1 hora.")
    if not renovar_tendencias(True):
        raise ValueError("o YouTube não respondeu. Veja o recado na tela.")


def ver_tendencias() -> dict:
    estilos, modas = ver_perfil()["dados"]["estilos"], modas_vivas()
    with banco() as con:
        return tendencias.ver(con, DADOS, NICHO, estilos, modas)


def ler_modas() -> dict:
    with banco() as con:
        x = con.execute("SELECT valor FROM ajustes WHERE chave='modas'").fetchone()
    return json.loads(x["valor"]) if x else {"minhas": [], "fora": []}


MODA_MINIMA = 3   # videos do nicho nos ultimos 14 dias


def modas_vivas() -> list[dict]:
    """Moda tem prazo: as do nicho tem data para sair e as da pessoa duram 30 dias. Meme classico nao vence."""
    m, dia = ler_modas(), hoje()
    minhas = [{"nome": x["nome"], "q": NICHO["busca_por_moda"].format(moda=x["nome"]),
               "citar": [tendencias.simples(x["nome"])],
               "textos": [t.format(moda=x["nome"]) for t in NICHO["textos_de_moda"]], "sempre": x.get("sempre", False)}
              for x in m["minhas"] if x.get("sempre") or (dia - date.fromisoformat(x["desde"])).days < 30]
    return minhas + [x for x in NICHO["modas"] if x.get("ate", "9999") >= dia.isoformat() and x["nome"] not in m["fora"]]


def modas_em_uso() -> list[dict]:
    """As que viram frase agora. A do nicho adormece sozinha quando a rede para de falar dela, mesmo antes do prazo."""
    limite = datetime.fromtimestamp(time.time() - 14 * 86400, ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ")
    with banco() as con:
        olhou = con.execute("SELECT 1 FROM em_alta LIMIT 1").fetchone()   # YouTube desligado: vale so o prazo
        novos = {x[0]: x[1] for x in con.execute("SELECT assunto,COUNT(DISTINCT video) FROM em_alta WHERE publicado>=? GROUP BY assunto", (limite,))}
    return [m for m in modas_vivas() if "ate" not in m or not olhou or novos.get("Moda: " + m["nome"], 0) >= MODA_MINIMA]


def mudar_moda(d: dict) -> None:
    """A pessoa avisa que viu uma moda nova, ou que uma ja passou."""
    nome, m = " ".join(str(d.get("nome") or "").split()), ler_modas()
    if not tendencias.NOME_DE_MODA.fullmatch(nome):
        raise ValueError("Escreva o nome da moda com até 30 letras, sem símbolos.")
    estudio.limpar_texto(nome)
    m["minhas"] = [x for x in m["minhas"] if x["nome"].lower() != nome.lower()]
    m["fora"] = [x for x in m["fora"] if x.lower() != nome.lower()]
    do_nicho = next((x["nome"] for x in NICHO["modas"] if x["nome"].lower() == nome.lower()), None)
    if d.get("tirar") is True:
        m["fora"] += [do_nicho] if do_nicho else []
    elif not do_nicho:
        if len(modas_vivas()) >= tendencias.MAX_MODAS:
            raise ValueError(f"Já são {tendencias.MAX_MODAS} modas. Tire uma que já passou.")
        m["minhas"].insert(0, {"nome": nome, "desde": hoje().isoformat(), "sempre": d.get("sempre") is True})
    with banco() as con:
        con.execute("INSERT OR REPLACE INTO ajustes VALUES('modas',?)", (json.dumps(m, ensure_ascii=False),))
    ACORDAR.set()


def estado() -> dict:
    with banco() as con:
        midias = [dict(x) for x in con.execute(
            "SELECT id,projeto,arquivo,tamanho,usar,estado,duracao,erro,analise FROM midias ORDER BY projeto,arquivo")
            if x["projeto"] not in PAUSADOS]
        sug: dict[int, list] = {}
        for x in con.execute("""SELECT s.*, d.acao, d.inicio AS novo_inicio, d.fim AS novo_fim
                                FROM sugestoes s LEFT JOIN decisoes d ON d.id=
                                (SELECT MAX(id) FROM decisoes WHERE sugestao=s.id) WHERE s.tipo<>'aprendido' ORDER BY s.id"""):
            sug.setdefault(x["midia"], []).append(dict(x))
        refs = [dict(x) for x in con.execute("SELECT nicho,tipo,link FROM referencias ORDER BY id")]
        feitos = [f for fs in feitos_por_projeto(con).values() for f in fs]
        vistos = visao.ler(con, NICHOS)
    for m in midias:
        analise = json.loads(m.pop("analise") or "{}")
        m["ruins"] = analise.get("trechos_ruins", [])
        m["nome"] = Path(m.pop("arquivo")).name
        m["foto"] = m["duracao"] is not None and m["duracao"] < TRECHO_MINIMO
        m["sugestoes"] = sug.get(m["id"], [])
        m["etapa"] = visao.resumo(vistos.get(m["id"]))
    # Automaticas: so a mais nova de cada modelo. Do estudio: todas.
    montagens, material = {}, material_atual()
    originais = {json.loads(x["detalhe"]).get("editado_de") for x in sug.get(None, []) if x["tipo"] in ("montagem", "pedido")}      # de onde sairam os editados: continuam na tela
    for x in sug.get(None, []):
        x.update(json.loads(x.pop("detalhe")))
        # do piloto: some o que a pessoa trocou e o que, sem resposta, deixou de valer
        velho = x.get("piloto") and x["id"] not in originais and (x["acao"] == "outro" or (not x["acao"] and not piloto.vale(x, material.get(x["projeto"], {}).get("partes", {}))))
        if x["projeto"] not in PAUSADOS and not velho:
            for k in ("jeitos", "letreiros", "vels", "ensinos", "transicoes"):   # a tela nao usa
                x.pop(k, None)
            x["previa"] = bool(x.get("musica")) and (DADOS / "cache" / f"previa_{x['id']}.mp4").is_file()
            montagens[x["id"] if "ritmo" in x else (x["projeto"], x["modelo"])] = x
    return {**ver_trabalhos(), "midias": midias, "perfil": ver_perfil(), "referencias": refs, "pausados": sorted(PAUSADOS),
            "montagens": sorted(montagens.values(), key=lambda x: -x["id"]), "piloto": ver_piloto(feitos, material, FALHAS), "inspiracoes": ver_inspiracoes(),
            "marcas": estudio.MARCAS, "pontos": gosto()["pontos"], "duelos": contar_duelos(), "alta": ver_tendencias(),
            "nomes": {**estudio.OPCOES, "formato": {k: v["nome"] for k, v in formatos.FORMATOS.items()}}, "agenda": ver_agenda(), "sons": ver_sons(), "nuvem": dict(nuvem.trazendo), "instagram": ver_instagram(), "tiktok": ver_tiktok()}


def hoje() -> date:
    """O servidor usa UTC; sem isto, depois das 21h o dia viraria antes da hora."""
    return datetime.now(ZoneInfo("America/Sao_Paulo")).date()


def ver_agenda() -> dict:
    with banco() as con:
        return {"cartoes": agenda.listar(con), "etapas": agenda.ETAPAS, "redes": agenda.REDES,
                "datas": agenda.datas(hoje()), "motivos": {g["titulo"]: g["motivo"] for g in NICHO["grade"]}}


def salvar_cartao(d: dict) -> None:
    with banco() as con:
        agenda.salvar(con, d)


def montar_semana(_: dict) -> None:
    with banco() as con:
        agenda.montar_semana(con, NICHO["grade"], hoje())


def contar_duelos() -> int:
    with banco() as con:
        return con.execute("SELECT COUNT(*) FROM duelos").fetchone()[0]


def duelar(d: dict) -> None:
    """Duas versoes lado a lado; a pessoa so toca na preferida."""
    if d.get("venceu") not in ("a", "b", "nenhuma"):
        raise ValueError("Escolha uma das duas.")
    a, b = (json.dumps(estudio.validar(d.get(x) or {}), ensure_ascii=False) for x in "ab")
    with banco() as con:
        con.execute("INSERT INTO duelos(a,b,venceu) VALUES(?,?,?)", (a, b, d["venceu"]))


def gaveta(nicho: dict) -> str:
    """Onde ficam as frases que a pessoa escreveu: a de tatuagem nao aparece num prato de comida."""
    return "minhas" if nicho is NICHO else "minhas_" + nicho["nicho"]


def ver_frases() -> dict:
    with banco() as con:
        x = con.execute("SELECT valor FROM ajustes WHERE chave='frases'").fetchone()
    return json.loads(x["valor"]) if x else {"minhas": [], "fora": []}


def guardar_frase(d: dict) -> None:
    """'minha' guarda uma frase da pessoa; 'fora' nunca mais sugere aquela."""
    texto, acao = estudio.limpar_texto(d.get("texto", "")), d.get("acao")
    if not texto or acao not in ("minha", "fora"):
        raise ValueError("Escreva ou escolha uma frase primeiro.")
    f = ver_frases()
    f = {k: [t for t in v if t != texto] for k, v in f.items()}
    projeto = d.get("projeto") or ver_trabalhos()["trabalho"]
    destino = f.setdefault(gaveta(nicho_de(projeto)) if acao == "minha" else "fora", [])
    destino.insert(0, texto)
    del destino[300:]
    with banco() as con:
        con.execute("INSERT OR REPLACE INTO ajustes VALUES('frases',?)", (json.dumps(f, ensure_ascii=False),))


def textos_do_projeto(trechos: list[dict]) -> list[dict]:
    """Primeiro o que e unico: fatos do proprio video e frases da pessoa. Depois as ideias do nicho."""
    f, projeto = ver_frases(), trechos[0]["projeto"] if trechos else ""
    nicho = nicho_de(projeto)
    datas = [t["data"] for t in trechos if re.search(DATA_NO_NOME, t["arquivo"])]
    with banco() as con:
        x = con.execute("SELECT tema FROM trabalhos WHERE pasta=?", (projeto,)).fetchone()
    tema = x["tema"] if x else ""
    # Frase de flor so em trabalho de flor: contexto e tudo.
    do_tema = [t for t in nicho["textos"] if tema in t.get("temas", ())]
    gerais = [t for t in nicho["textos"] if "temas" not in t]
    das_fotos = fotos_do_reel().get(projeto, [])
    todos = estudio.fatos(datas, nicho["olhando"], [x["data"] for x in das_fotos]) + [{"tom": "minha", "texto": t} for t in f.get(gaveta(nicho), [])] + do_tema + gerais \
        + [{"tom": "aleatorio" if m.get("sempre") else "moda", "texto": t, "moda": m["nome"], **({"letra": m["letra"]} if "letra" in m else {})} for m in (modas_em_uso() if nicho is NICHO else []) for t in m["textos"]]
    obra = obra_de(projeto, das_fotos)      # frase de braco so entra se a tatuagem for no braco
    return [t for t in todos if t["texto"] not in f["fora"] and fotos.combina(t, obra)]


def ver_inspiracoes() -> list[dict]:
    with banco() as con:
        return [{"link": x["link"], "marcas": json.loads(x["marcas"]), "rede": achar_link(x["link"])[0]}
                for x in con.execute("SELECT link,marcas FROM inspiracoes ORDER BY id DESC")]


def inspirar(d: dict) -> None:
    link = achar_link(d.get("link", ""))[1]
    marcas = d.get("marcas") or []
    if not isinstance(marcas, list) or any(m not in estudio.MARCAS for m in marcas):
        raise ValueError("Marca desconhecida.")
    with banco() as con:
        if d.get("tirar") is True:
            con.execute("DELETE FROM inspiracoes WHERE link=?", (link,))
        else:
            con.execute("INSERT INTO inspiracoes(link,marcas) VALUES(?,?) "
                        "ON CONFLICT(link) DO UPDATE SET marcas=excluded.marcas", (link, json.dumps(sorted(set(marcas)))))


def gosto(textos: list[dict] | None = None) -> dict:
    if textos is None:
        textos = [t for ts in trechos_aprovados().values() for t in textos_do_projeto(ts)] or NICHO["textos"]
    with banco() as con:
        duelos = [(json.loads(x["a"]), json.loads(x["b"]), x["venceu"]) for x in con.execute("SELECT a,b,venceu FROM duelos")]
        resultados = instagram.votos(con)   # o que funcionou de verdade na conta da pessoa
        feitas = [{**json.loads(x["detalhe"]), "acao": x["acao"], "motivo": x["motivo"]} for x in con.execute(
            """SELECT s.detalhe, d.acao, d.motivo FROM sugestoes s LEFT JOIN decisoes d ON d.id=
               (SELECT MAX(id) FROM decisoes WHERE sugestao=s.id) WHERE s.tipo IN ('montagem','pedido','aprendido')""")]
        vistas = [json.loads(x["marcas"]) for x in con.execute("SELECT marcas FROM inspiracoes")]
        # o que a pessoa trocou no editor e a prova mais clara do gosto: a versao dela venceu a que eu tinha feito
        duelos += [(json.loads(x["novo"]), json.loads(x["velho"]), "a") for x in con.execute("""SELECT n.detalhe AS novo, v.detalhe AS velho FROM sugestoes n
                   JOIN sugestoes v ON v.id=json_extract(n.detalhe,'$.editado_de') WHERE n.tipo IN ('montagem','pedido','aprendido')""")]
    return aprendiz.aprender(feitas, duelos, resultados, vistas, textos)


def ver_estudio() -> dict:
    """Tudo que a amostra ao vivo precisa, para trocar opcoes sem esperar o servidor."""
    projetos = {}
    em_alta = sorted(({**v, "rede": "YouTube", "link": "https://www.youtube.com/watch?v=" + v["video"]} for v in ver_tendencias()["itens"]),
                     key=lambda v: -(v["vistas"] or 0))
    with banco() as con:   # primeiro o Instagram de quem a pessoa admira; o YouTube completa os climas que faltarem
        legendas = {x["link"]: x["legenda"] for x in con.execute("SELECT link,legenda FROM admirados")}
        em_alta = [{**v, "rede": "Instagram", "video": v["link"], "assunto": "", "texto": legendas[v["link"]]}
                   for v in instagram.ver_admirados(con)["itens"]] + em_alta
    with banco() as con:
        vistas = [json.loads(x[lado]) for x in con.execute("SELECT a,b FROM duelos") for lado in "ab"]
    with banco() as con:
        atual = trabalhos.atual(con, PAUSADOS)
    for p, ts in sorted(trechos_aprovados().items(), key=lambda x: x[0] != atual):
        if not any(t["fim"] - t["inicio"] >= montagem.CLIPE_MINIMO for t in ts):
            continue
        todos = textos_do_projeto(ts)
        g = gosto(todos)
        proprios = sorted((t for t in todos if t["tom"] in ("real", "minha")), key=lambda t: -g["pontos"]["tom"].get(t["tom"], 0))   # a que a pessoa acabou de escrever vem antes
        roteiros = {m: {r: montagem.roteiro(ts, m, r, DADOS / "cache") for r in estudio.OPCOES["ritmo"]}
                    for m in estudio.OPCOES["modelo"]}
        duracoes = {m: {r: {v: montagem.duracao({"clipes": c, "velocidade": v}) for v in montagem.VELOCIDADE}
                        for r, c in rs.items()} for m, rs in roteiros.items()}
        nicho = nicho_de(p)
        livres = [t for t in g["textos"] if "formatos" not in t]      # as outras dependem de um formato que so o piloto monta
        prontas = estudio.surpresas(livres, g["pontos"], vistas, nicho["obra"])
        for x in prontas:
            x["escolha"]["vol_original"] = nicho["som"]
            if nicho["continuo"]:   # musica nao pode mudar de velocidade
                x["escolha"]["velocidade"] = "normal"
        projetos[p] = {
            "roteiros": roteiros,
            "propostas": metricas.propostas(em_alta, prontas, livres, duracoes, NICHO, vistas) if nicho is NICHO else [],   # Em alta ainda so olha o nicho da conta
            "som": nicho["som"],
            "textos": proprios + [t for t in g["textos"] if t not in proprios],
            "surpresas": prontas}
    with banco() as con:
        audios = {x["midia"]: {"ganho": x["ganho"], "fala": bool(json.loads(x["falas"] or "[]"))}
                  for x in con.execute("SELECT * FROM audios")}
    return {"projetos": projetos, "audios": audios, "opcoes": estudio.OPCOES, "ajustes": estudio.AJUSTES,
            "visuais": {k: {a: v[1].get(a, 0) for a in estudio.AJUSTES} for k, v in estudio.VISUAIS.items()},
            "velocidade": montagem.VELOCIDADE}


def pedir_montagem(d: dict) -> None:
    escolhas = {**estudio.validar(d), **som.validar(d)}
    if escolhas["trilha"] and escolhas["trilha"] not in {x["id"] for x in ver_sons()}:
        raise ValueError("esse som não existe mais.")
    trechos = trechos_aprovados().get(str(d.get("projeto")))
    clipes = trechos and montagem.roteiro(trechos, escolhas["modelo"], escolhas["ritmo"], DADOS / "cache")
    if not clipes:
        raise ValueError("Aprove pelo menos um trecho deste projeto.")
    receita = {"projeto": d["projeto"], **escolhas, "clipes": clipes}
    chave = json.dumps(receita, ensure_ascii=False)
    with banco() as con:
        if con.execute("SELECT 1 FROM sugestoes WHERE tipo IN ('pedido','montagem') AND detalhe=?", (chave,)).fetchone():
            raise ValueError("este Reel já foi pedido. Veja na aba Reels.")
        con.execute("INSERT INTO sugestoes(tipo,inicio,fim,detalhe) VALUES('pedido',0,?,?)",
                    (montagem.duracao(receita), chave))
    texto = escolhas["texto"]
    if texto and texto not in {t["texto"] for t in textos_do_projeto(trechos)}:
        guardar_frase({"texto": texto, "acao": "minha", "projeto": d["projeto"]})  # a pessoa escreveu: vira ideia dela


# ---------- editor ----------
TRAVA_AMOSTRA, PEDIDO_DE_AMOSTRA = threading.Lock(), [0]


def material_do_editor(projeto: str) -> dict[str, dict]:
    """Tudo o que este trabalho tem, por id: foto com enquadramento, video com duracao e o melhor comeco."""
    if projeto in PAUSADOS:
        raise ValueError("este trabalho está pausado.")
    with banco() as con:
        fichas = fotos.ler(con)
        saida = {f"f{x['id']}": {"nome": x["nome"], "foco": fichas.get(f"f{x['id']}", {}).get("foco", [.5, .5]), "pontos": fichas.get(f"f{x['id']}", {}).get("pontos", [])}
                 for x in con.execute("SELECT id,nome FROM fotos WHERE projeto=? ORDER BY id", (projeto,))}
        for x in con.execute("""SELECT m.id,m.arquivo,m.duracao,(SELECT id FROM sugestoes WHERE midia=m.id AND tipo='capa' ORDER BY nota DESC LIMIT 1) AS capa,
                                (SELECT inicio FROM sugestoes WHERE midia=m.id AND tipo='trecho' ORDER BY nota DESC LIMIT 1) AS comeco
                                FROM midias m WHERE projeto=? AND estado='pronto' AND duracao>=.5 ORDER BY id""", (projeto,)):
            saida[str(x["id"])] = {"nome": Path(x["arquivo"]).name, "dura": x["duracao"], "capa": x["capa"], "comeco": x["comeco"] or 0}
    return saida


def receita_guardada(i: int) -> dict:
    with banco() as con:
        x = con.execute("SELECT detalhe FROM sugestoes WHERE id=? AND tipo IN ('montagem','pedido')", (i,)).fetchone()
    if not x:
        raise ValueError("esse Reel não existe mais.")
    return json.loads(x["detalhe"])


def abrir_editor(q: dict) -> dict:
    """Um Reel pronto (id) ou um novo com o que a pessoa escolheu na aba Midia (projeto e midias)."""
    if q.get("id"):
        ed = edicao.abrir(receita_guardada(int(q["id"])))
        material = material_do_editor(ed["projeto"])
    else:
        material = material_do_editor(q.get("projeto", ""))
        ed = edicao.do_zero(q["projeto"], [m if m[:1] == "f" else int(m) for m in q.get("midias", "").split(",") if re.fullmatch(r"f?\d+", m)], material)
    return {"edicao": ed, "material": material, "opcoes": {
        "efeito": {k: efeitos.NOMES[k] for k in ("parada", "detalhe", *(e for e in efeitos.EFEITOS if e not in ("parada", "detalhe")))}, "minimo": efeitos.MINIMO, "constroi": formatos.CONSTROI,
        "verso": edicao.VERSO, "entrada": estudio.OPCOES["transicao"], "estilo": estudio.OPCOES["estilo"], "cor": estudio.OPCOES["cor_texto"], "tipo": edicao.TIPOS,
        "moldura": edicao.MOLDURAS, "visual": estudio.OPCOES["visual"], "ajustes": estudio.AJUSTES, "visuais": {k: {a: v[1].get(a, 0) for a in estudio.AJUSTES} for k, v in estudio.VISUAIS.items()}}}


def receita_editada(d: dict) -> dict:
    ed = d.get("edicao")
    if not isinstance(ed, dict):
        raise ValueError("a edição chegou vazia.")
    antiga = receita_guardada(int(d["id"])) if d.get("id") else {"projeto": str(ed.get("projeto")), "ritmo": "medio"}
    with banco() as con:
        sons = {x["id"] for x in con.execute("SELECT id FROM sons WHERE apagado=0")}
    return edicao.fechar(ed, antiga, material_do_editor(antiga["projeto"]), sons)


def ver_edicao(d: dict) -> dict:
    """Amostra pequena, em poucos segundos. Se a pessoa mexer de novo antes, esta e abandonada."""
    receita = receita_editada(d)
    PEDIDO_DE_AMOSTRA[0] += 1
    minha = PEDIDO_DE_AMOSTRA[0]
    imagem = {k: v for k, v in receita.items() if k != "musica"}      # a musica toca ao lado: trocar nao refaz a imagem
    nome = hashlib.sha256(json.dumps([imagem, piloto.VERSAO], sort_keys=True).encode()).hexdigest()[:20]
    casa = DADOS / "cache" / "amostras"
    casa.mkdir(exist_ok=True)
    pronta = casa / f"{nome}.mp4"
    with TRAVA_AMOSTRA:
        if minha != PEDIDO_DE_AMOSTRA[0]:
            raise ValueError("mudou de novo")
        if not pronta.is_file():
            for f in [*casa.glob("*.mp4"), *(casa / "cenas").glob("*.mp4")]:
                if time.time() - f.stat().st_mtime > 7200:
                    f.unlink(missing_ok=True)
            try:
                renderizar(receita, casa).replace(pronta)
            except (subprocess.CalledProcessError, OSError) as e:
                print("amostra:", str(getattr(e, "stderr", None) or e)[-300:], file=sys.stderr)
                raise ValueError("não consegui montar esta amostra.") from None
    return {"nome": nome, "dura": montagem.duracao(receita)}


def legendar_edicao(d: dict) -> dict:
    """A fala (narracao da pessoa ou som dos videos) em legendas, no tempo que cada cena tem agora."""
    r, saida, passou = receita_editada(d), [], 0.0
    with banco() as con:
        voz = con.execute("SELECT falas FROM sons WHERE id=? AND tipo='voz' AND apagado=0", (r["trilha"] or 0,)).fetchone()
        ouvidas = {x["midia"]: x["falas"] for x in con.execute("SELECT midia,falas FROM audios")}
    if voz:
        ouvindo = voz["falas"] is None
        saida = [[a - r["trilha_inicio"], b - r["trilha_inicio"], p] for a, b, p in json.loads(voz["falas"] or "[]") if a >= r["trilha_inicio"]]
    else:
        videos = {c[0] for c in r["clipes"] if not fotos.e_foto(c[0])}
        ouvindo, falas = any(ouvidas.get(m) is None for m in videos), {m: json.loads(ouvidas[m]) for m in videos if ouvidas.get(m)}
        for c, v in zip(r["clipes"], r["vels"]):
            saida += [[a + passou, b + passou, *resto] for a, b, *resto in som.no_tempo_do_reel([c], v, falas)]
            passou += (c[2] - c[1]) / v
    return {"legendas": som.legendas(saida, montagem.duracao(r)), "ouvindo": ouvindo}


def salvar_edicao(d: dict) -> dict:
    """Vira um Reel novo; o de onde ele saiu continua guardado."""
    receita = receita_editada(d) | {"editado_de": int(d["id"]) if d.get("id") else 0}
    with banco() as con:
        i = con.execute("INSERT INTO sugestoes(tipo,inicio,fim,detalhe) VALUES('pedido',0,?,?)", (montagem.duracao(receita), json.dumps(receita, ensure_ascii=False))).lastrowid
        if d.get("id") and not con.execute("SELECT 1 FROM decisoes WHERE sugestao=?", (int(d["id"]),)).fetchone():
            con.execute("INSERT INTO decisoes(sugestao,acao) VALUES(?,'outro')", (int(d["id"]),))      # ja foi atendido: abre lugar na fila, sem virar critica
    return {"id": i}


def ver_trilhas() -> dict:
    with banco() as con:
        return {"musicas": [{**{k: x[k] for k in ("id", "titulo", "autor", "tipo", "duracao", "climas", "bpm", "batidas", "virada")}, "link": f"https://www.instagram.com/reels/audio/{x['id']}/"}
                            for x in trilha.ler(con, hoje())]}


def ouvir_musica(numero: str) -> Path:
    """O comeco da musica, so para ouvir aqui. Vence junto com o endereco oficial e nunca entra no arquivo do Reel."""
    destino, chave = DADOS / "cache" / f"musica_{numero}.m4a", instagram.ler_chave(DADOS)
    for f in (DADOS / "cache").glob("musica_*.m4a"):
        if time.time() - f.stat().st_mtime > trilha.VALIDADE:
            f.unlink(missing_ok=True)
    if not destino.is_file():
        with banco() as con:
            conta = instagram.situacao(con).get("conta")
        try:
            endereco = chave and conta and trilha.endereco(lambda rota, **q: instagram.pedir(chave, rota, **q), conta["id"], numero)
            if not endereco:
                raise ValueError("o Instagram não deixou ouvir esta agora.")
            trilha.baixar(endereco, destino)
        except (instagram.Falha, subprocess.SubprocessError, OSError) as e:      # a mensagem traz o endereco: so o tipo
            print("musica:", type(e).__name__, file=sys.stderr)
            raise ValueError("não consegui trazer esta música agora.") from None
    return destino


def trazer_da_nuvem(d: dict) -> None:
    with banco() as con:
        trabalho = trabalhos.existe(con, str(d.get("trabalho")), PAUSADOS)
    nuvem.trazer(d.get("ids"), trabalho, DADOS / "cache", receber_material)


def ver_perfil() -> dict:
    with banco() as con:
        capas = [x["id"] for x in con.execute(CAPAS_APROVADAS)]
        linha = con.execute("SELECT valor FROM ajustes WHERE chave='perfil'").fetchone()
        destaques = [x["nome"] for x in marca.ler(con)["destaques"]]
    p = perfil.validar(json.loads(linha["valor"]) if linha else {}, NICHO, set(capas))
    return {"dados": p, "capas": capas, "nome": perfil.nome_do_perfil(p, NICHO) if p["nome"] and p["cidade"] else "",
            "bios": perfil.bios(p, NICHO), "estilos": NICHO["estilos"], "contatos": NICHO["contatos"],
            "grade": NICHO["grade"], "destaques": destaques or NICHO["destaques"]}


def salvar_perfil(d: dict) -> None:
    with banco() as con:
        capas = {x["id"] for x in con.execute(CAPAS_APROVADAS)}
        limpo = perfil.validar(d, NICHO, capas)
        con.execute("INSERT OR REPLACE INTO ajustes VALUES('perfil',?)", (json.dumps(limpo, ensure_ascii=False),))
    ACORDAR.set()


def decidir(d: dict) -> None:
    acao = d.get("acao")
    if acao not in ACOES:
        raise ValueError("Acao desconhecida.")
    with banco() as con:
        s = con.execute("SELECT s.*, m.duracao FROM sugestoes s LEFT JOIN midias m ON m.id=s.midia WHERE s.id=?",
                        (int(d["sugestao"]),)).fetchone()
        if not s:
            raise ValueError("Sugestao nao encontrada.")
        if acao == "outro" and (s["tipo"] != "montagem" or not json.loads(s["detalhe"]).get("piloto")):
            raise ValueError("Isso vale so para os Reels automaticos.")
        ini = fim = None
        if acao == "trocar":
            if s["tipo"] in ("video", "montagem"):
                raise ValueError("Troque um trecho ou uma capa.")
            ini = float(d["inicio"])
            if not 0 <= ini <= s["duracao"]:
                raise ValueError("Esse tempo esta fora do video.")
            if s["tipo"] == "trecho":
                fim = float(d["fim"])
                if not ini < fim <= s["duracao"] + 0.05:
                    raise ValueError("O fim precisa vir depois do inicio e dentro do video.")
        motivo = d.get("motivo")
        if motivo is not None and (motivo not in aprendiz.MOTIVOS or acao != "descartar" or s["tipo"] != "montagem"):
            raise ValueError("Motivo desconhecido.")
        con.execute("INSERT INTO decisoes(sugestao,acao,inicio,fim,motivo) VALUES(?,?,?,?,?)", (s["id"], acao, ini, fim, motivo))
        if s["tipo"] == "montagem" and acao == "gostei":
            agenda.guardar_reel(con, s["id"], s["detalhe"])


def referenciar(d: dict) -> None:
    tipo, link = limpar_link(str(d.get("link", "")))
    with banco() as con:
        con.execute("INSERT OR IGNORE INTO referencias(nicho,tipo,link) VALUES('tatuagem',?,?)", (tipo, link))


MANIFESTO = json.dumps({
    "name": PRODUTO, "short_name": PRODUTO, "start_url": "/", "display": "standalone",
    "background_color": "#f8f7f3", "theme_color": "#f8f7f3",
    "icons": [{"src": f"/icone-{n}.png", "sizes": f"{n}x{n}", "type": "image/png"} for n in (192, 512)],
    "share_target": {"action": "/compartilhar", "method": "GET", "enctype": "application/x-www-form-urlencoded",
                     "params": {"title": "titulo", "text": "texto", "url": "link"}}}).encode()


class Pagina(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def local(self) -> bool:
        """Recusa pedidos vindos de outros sites abertos no navegador."""
        aceitos = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        origem, extras = self.headers.get("Origin"), enderecos()
        return self.headers.get("Host") in aceitos | extras and (
            origem is None or origem in {f"http://{a}" for a in aceitos} | {f"https://{a}" for a in extras})

    def responder(self, codigo: int, corpo: bytes, tipo: str, extras: dict | None = None) -> None:
        self.cabecalho(codigo, len(corpo), tipo, extras)
        self.wfile.write(corpo)

    def baixar(self, f: Path, tipo: str, nome: str) -> None:
        """Entrega o arquivo aos poucos, para video grande nao encher a memoria."""
        with f.open("rb") as h:
            self.cabecalho(200, f.stat().st_size, tipo, {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(nome)}"})
            shutil.copyfileobj(h, self.wfile, 1_000_000)

    def cabecalho(self, codigo: int, tamanho: int, tipo: str, extras: dict | None = None) -> None:
        self.send_response(codigo)
        for k, v in {"Content-Type": tipo, "Content-Length": str(tamanho), "Cache-Control": "no-store",
                     "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                     "Content-Security-Policy": "default-src 'self'; img-src 'self' https://i.ytimg.com; script-src 'self' 'unsafe-inline'; "
                     "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'", **(extras or {})}.items():
            self.send_header(k, v)
        self.end_headers()

    def enviar_json(self, codigo: int, d: dict) -> None:
        self.responder(codigo, json.dumps(d, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def enviar_video(self, f: Path, tipo: str = "video/mp4") -> None:
        total = f.stat().st_size
        a, b, codigo = 0, total - 1, 200
        faixa = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
        if faixa:
            a = int(faixa[1])
            b = min(int(faixa[2] or total - 1), a + 2_000_000, total - 1)
            codigo = 206
            if a > b:
                self.responder(416, b"", "text/plain", {"Content-Range": f"bytes */{total}"})
                return
        with f.open("rb") as h:
            h.seek(a)
            dados = h.read(b - a + 1)
        extras = {"Accept-Ranges": "bytes"}
        if codigo == 206:
            extras["Content-Range"] = f"bytes {a}-{b}/{total}"
        self.responder(codigo, dados, tipo, extras)

    def do_GET(self):
        if not self.local():
            return self.enviar_json(403, {"erro": "Acesso so local."})
        try:
            u = urlparse(self.path)
            if u.path == "/texto":
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                e = estudio.validar({**{k: q[k] for k in ("texto", "estilo", "lugar", "cor_texto") if k in q},
                                     "tamanho": int(q.get("tamanho", 100))})
                return self.responder(200, estudio.imagem_do_texto(
                    e["texto"], e["estilo"], e["lugar"], e["cor_texto"], e["tamanho"]), "image/png")
            if u.path == "/legenda.png":
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                return self.responder(200, estudio.imagem_da_legenda(estudio.limpar_texto(q.get("texto", "")), q.get("alto") == "1"), "image/png")
            if u.path == "/api/editor":
                return self.enviar_json(200, abrir_editor({k: v[0] for k, v in parse_qs(u.query).items()}))
            if u.path == "/api/trilhas":
                return self.enviar_json(200, ver_trilhas())
            if re.fullmatch(r"/musica/\d{5,30}", u.path):
                return self.enviar_video(ouvir_musica(u.path[8:]), "audio/mp4")
            if re.fullmatch(r"/amostra/[0-9a-f]{20}", u.path) and (DADOS / "cache" / "amostras" / f"{u.path[9:]}.mp4").is_file():
                return self.enviar_video(DADOS / "cache" / "amostras" / f"{u.path[9:]}.mp4")
            if u.path == "/api/nuvem":
                return self.enviar_json(200, nuvem.listar(PAUSADOS, "de_novo" in u.query))
            if u.path == "/nuvem_mini":
                return self.responder(200, nuvem.miniatura(parse_qs(u.query).get("id", [""])[0], DADOS / "cache"), "image/jpeg", {"Cache-Control": "private, max-age=86400"})
            if u.path.startswith("/visual/") and u.path[8:] in {f.name for f in (AQUI / "visual").iterdir()}:
                f = AQUI / "visual" / u.path[8:]
                return self.responder(200, f.read_bytes(), {".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".woff2": "font/woff2"}.get(f.suffix, "application/octet-stream"),
                                      {} if f.suffix == ".css" else {"Cache-Control": "private, max-age=604800"})
            if u.path == "/api/andamento":
                return self.enviar_json(200, ver_andamento())
            if u.path in ("/editor.js", "/midia.js", "/carregando.js"):
                return self.responder(200, (AQUI / u.path[1:]).read_bytes(), "text/javascript; charset=utf-8")
            if u.path == "/api/artes":
                return self.enviar_json(200, ver_artes())
            if u.path == "/arte_previa.jpg":
                q, fotos = parse_qs(u.query), fotos_disponiveis()
                arte = artes.validar(json.loads(q.get("d", [""])[0]), {f["id"] for f in fotos})
                return self.responder(200, desenhar_pagina(arte, int(q.get("n", ["0"])[0]), fotos), "image/jpeg")
            if re.fullmatch(r"/miniatura/[cf]\d+", u.path):
                return self.responder(200, artes.miniatura(arquivo_da_foto(u.path[11:])), "image/jpeg")
            salva = re.fullmatch(r"/arte/(\d+)(?:/(\d{1,2})\.jpg|\.zip)", u.path)
            if salva:
                paginas = sorted((DADOS / "artes").glob(f"{int(salva[1])}_*.jpg"))
                if salva[2] is None and paginas:
                    return self.responder(200, artes.pacote(paginas), "application/zip",
                                          {"Content-Disposition": f'attachment; filename="arte_{int(salva[1])}.zip"'})
                if salva[2] and int(salva[2]) < len(paginas):
                    return self.responder(200, paginas[int(salva[2])].read_bytes(), "image/jpeg")
                return self.enviar_json(404, {"erro": "Nao encontrado."})
            if u.path == "/api/legendas":
                return self.enviar_json(200, {"legendas": sugerir_legendas({k: v[0] for k, v in parse_qs(u.query).items()})})
            if re.fullmatch(r"/som/\d+", u.path) and (DADOS / "sons" / f"{u.path[5:]}.m4a").is_file():
                return self.enviar_video(DADOS / "sons" / f"{u.path[5:]}.m4a", "audio/mp4")
            if u.path == "/matriz":
                q = {k: int(v[0]) for k, v in parse_qs(u.query).items()}
                return self.enviar_json(200, {"matrizes": estudio.matrizes(estudio.validar({"ajustes": q})["ajustes"])})
            if self.path == "/vinheta.png":
                return self.responder(200, estudio.imagem_da_vinheta(100), "image/png")
            if u.path.startswith("/fonte/") and u.path[7:] in estudio.LETRAS:
                return self.responder(200, (estudio.FONTES / estudio.LETRAS[u.path[7:]][0]).read_bytes(), "font/ttf")
            if self.path == "/api/estudio":
                return self.enviar_json(200, ver_estudio())
            if self.path == "/app.webmanifest":
                return self.responder(200, MANIFESTO, "application/manifest+json")
            if self.path in ("/icone-192.png", "/icone-512.png"):
                lado = int(self.path[7:10])
                return self.responder(200, estudio.icone(lado), "image/png")
            if u.path == "/marca.css":
                return self.responder(200, marca.css(marca_pronta()), "text/css; charset=utf-8")
            if u.path == "/redes.js":
                return self.responder(200, (AQUI / "redes.js").read_bytes(), "text/javascript; charset=utf-8")
            if u.path == "/api/musicas":
                return self.enviar_json(200, {"musicas": instagram.buscar_musica(banco, DADOS, parse_qs(u.query).get("q", [""])[0])})
            if u.path == "/tiktok/entrar":
                return self.responder(302, b"", "text/plain", {"Location": tiktok.comecar(DADOS, endereco_do_celular())})
            if u.path == "/tiktok/volta":
                tiktok.voltar(DADOS, endereco_do_celular(), {k: v[0] for k, v in parse_qs(u.query).items()})
                threading.Thread(target=tiktok.atualizar, args=(banco, DADOS, True), daemon=True).start()
                return self.responder(302, b"", "text/plain", {"Location": "/?aba=resultados"})
            if u.path == "/api/marca":
                return self.enviar_json(200, ver_marca())
            if u.path == "/marca_kit.zip":
                return self.responder(200, marca.kit(marca_pronta()), "application/zip",
                                      {"Content-Disposition": 'attachment; filename="kit_do_perfil.zip"'})
            if u.path == "/marca_perfil.jpg":
                return self.responder(200, marca.jpeg(marca.foto_do_perfil(marca_pronta()), 320), "image/jpeg")
            if re.fullmatch(r"/marca_previa/[0-5]\.jpg", u.path):
                return self.responder(200, amostra_da_marca(int(u.path[14])), "image/jpeg")
            if re.fullmatch(r"/marca_item/\d+", u.path) and (ITENS_MARCA / f"{u.path[12:]}.webp").is_file():
                return self.responder(200, (ITENS_MARCA / f"{u.path[12:]}.webp").read_bytes(), "image/webp")
            if u.path in ("/", "/compartilhar"):  # o botao Compartilhar do celular chega no segundo
                return self.responder(200, (AQUI / "tela.html").read_bytes().replace(b"{{PRODUTO}}", PRODUTO.encode()), "text/html; charset=utf-8")
            if self.path == "/agenda.ics":
                return self.responder(200, agenda.calendario(ver_agenda()["cartoes"]), "text/calendar; charset=utf-8",
                                      {"Content-Disposition": 'attachment; filename="agenda.ics"'})
            if self.path == "/api/estado":
                return self.enviar_json(200, estado())
            original = re.fullmatch(r"/original/(video|foto)/(\d+)", self.path)
            if original:
                with banco() as con:
                    x = con.execute("SELECT * FROM " + {"video": "midias", "foto": "fotos"}[original[1]] + " WHERE id=?", (int(original[2]),)).fetchone()
                if x and x["projeto"] not in PAUSADOS:
                    video = original[1] == "video"
                    f = ENTRADA / x["arquivo"] if video else DADOS / "fotos" / f"{x['id']}.jpg"
                    if f.is_file():
                        return self.baixar(f, "application/octet-stream" if video else "image/jpeg", f.name if video else Path(x["nome"] or "foto").stem + ".jpg")
            pedido = re.fullmatch(r"/(video|montagem|previa|capa)/(\d+)", self.path)
            if pedido:
                nome = {"video": "{}.mp4", "montagem": "montagem_{}.mp4", "previa": "previa_{}.mp4", "capa": "capa_{}.jpg"}[pedido[1]]
                f = DADOS / "cache" / nome.format(pedido[2])
                if f.is_file():
                    if pedido[1] != "capa":
                        return self.enviar_video(f)
                    return self.responder(200, f.read_bytes(), "image/jpeg")
            self.enviar_json(404, {"erro": "Nao encontrado."})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except ValueError as e:
            self.enviar_json(400, {"erro": str(e)})

    def receber(self, q: dict, rota: str) -> None:
        try:
            tamanho = int(self.headers.get("Content-Length", "0"))
            if rota == "/api/material":
                self.close_connection = True   # se parar no meio, o resto do arquivo nao vira outro pedido
                if not 0 < tamanho <= trabalhos.LIMITE_VIDEO:
                    raise ValueError("o vídeo precisa ter até 3 GB.")
                self.connection.settimeout(90)
                receber_material(self.rfile, tamanho, q.get("nome", [""])[0], q.get("trabalho", [""])[0])
                return self.enviar_json(200, {"ok": True})
            if not 0 < tamanho <= som.LIMITE_ARQUIVO:
                self.close_connection = True
                raise ValueError("o arquivo precisa ter até 40 MB.")
            nome, tipo, corpo = q.get("nome", [""])[0], q.get("tipo", [""])[0], self.rfile.read(tamanho)
            if rota == "/api/foto":
                receber_foto(nome, corpo, q.get("trabalho", [""])[0])
            elif rota == "/api/marca_item":
                receber_item_da_marca(nome, tipo, corpo)
            else:
                receber_som(nome, tipo, corpo)
            self.enviar_json(200, {"ok": True})
        except ValueError as e:
            self.enviar_json(400, {"erro": str(e)})
        except OSError as e:   # a conexao caiu; o pedaco recebido ja foi apagado
            print("envio:", type(e).__name__, file=sys.stderr)

    def do_POST(self):
        rotas = {"/api/decisao": decidir, "/api/ensinar": ensinar, "/api/trabalho": mudar_trabalho, "/api/material_mudar": mudar_material, "/api/referencia": referenciar, "/api/perfil": salvar_perfil,
                 "/api/inspiracao": inspirar, "/api/montar": pedir_montagem,
                 "/api/duelo": duelar, "/api/tendencias": pedir_tendencias, "/api/publicar": publicar_no_instagram, "/api/responder": responder_comentario, "/api/tiktok": mudar_tiktok, "/api/tiktok_rascunho": rascunho_no_tiktok, "/api/instagram": renovar_instagram, "/api/moda": mudar_moda, "/api/frase": guardar_frase, "/api/cartao": salvar_cartao, "/api/semana": montar_semana,
                 "/api/som_apagar": apagar_som, "/api/arte": salvar_arte, "/api/arte_apagar": apagar_arte,
                 "/api/marca": salvar_marca, "/api/marca_mudar": mudar_item_da_marca, "/api/marca_drive": buscar_marca_no_drive,
                 "/api/editor_ver": ver_edicao, "/api/editor_salvar": salvar_edicao, "/api/editor_legendas": legendar_edicao, "/api/nuvem_trazer": trazer_da_nuvem}
        u = urlparse(self.path)
        if u.path in ("/api/som", "/api/foto", "/api/marca_item", "/api/material") and self.local() and self.headers.get("Content-Type") == "application/octet-stream":
            return self.receber(parse_qs(u.query), u.path)
        if not self.local() or self.headers.get("Content-Type") != "application/json":
            return self.enviar_json(403, {"erro": "Acesso so local."})
        try:
            tamanho = int(self.headers.get("Content-Length", "0"))
            if self.path not in rotas or not 0 < tamanho < (90000 if self.path.startswith("/api/editor") else 15000):
                return self.enviar_json(404, {"erro": "Nao encontrado."})
            r = rotas[self.path](json.loads(self.rfile.read(tamanho)))
            self.enviar_json(200, {"ok": True, **(r if self.path.startswith("/api/editor") or self.path == "/api/arte" else {})})
        except (ValueError, KeyError, TypeError) as e:
            self.enviar_json(400, {"erro": str(e) if isinstance(e, ValueError) else "Pedido incompleto."})


def main() -> None:
    preparar()
    servidor = ThreadingHTTPServer(("127.0.0.1", PORTA), Pagina)
    servidor.daemon_threads = True
    parar = threading.Event()
    threading.Thread(target=trabalhador, args=(parar,), daemon=True).start()
    threading.Thread(target=vigia_de_tendencias, args=(parar,), daemon=True).start()
    threading.Thread(target=vigia_do_instagram, args=(parar,), daemon=True).start()
    print(f"{PRODUTO} aberto em http://127.0.0.1:{PORTA}  (feche esta janela para desligar)", flush=True)
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        parar.set()


if __name__ == "__main__":
    main()
