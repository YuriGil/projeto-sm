"""Musica do Reel: acha as liberadas pelo Instagram, descobre as batidas e deixa ouvir junto na previa.

- So a API oficial (ig_audio). O endereco de previa dura cerca de um dia e meio: o arquivo daqui vence antes disso.
- A musica NUNCA entra no arquivo do Reel. Quem junta e o Instagram, na publicacao; aqui ela so toca na previa.
"""
from __future__ import annotations

import json
import re
import subprocess
import time
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import numpy as np

import instagram

ESQUEMA = """CREATE TABLE IF NOT EXISTS trilhas(
  id TEXT PRIMARY KEY, tipo TEXT, titulo TEXT, autor TEXT, duracao REAL, climas TEXT, bpm REAL, forca REAL,
  batidas TEXT, virada REAL, impacto REAL, quando INTEGER);"""
TAXA, PASSO, JANELA = 22050, 256, 1024
OUVIR = 45           # segundos analisados: o Reel usa o comeco da musica
VALIDADE = 30 * 3600  # o endereco oficial vence em 36 horas
FORCA_MINIMA = 2.7   # abaixo disto a batida nao e clara, e cortar nela pareceria erro
INTERVALO = 20 * 3600
ESPERA = 900         # na primeira vez, os Reels aguardam a lista chegar, mas nao para sempre
POR_BUSCA, POR_VEZ = 8, 160
# formatos que dependem de a musica crescer na hora certa, e entre quais segundos
NA_VIRADA = {"dois_tempos": (2.8, 7.5), "detalhes": (2.8, 7.5), "cortina": (2.8, 7.5), "acelerado": (5.5, 9.0)}
# Musica de data marcada morre no dia seguinte. (palavras, primeiro dia, ultimo dia) no formato mes-dia
DATAS = ((r"natal|noel|jingle bell|christmas|x-?mas|navidad|santa claus|deck the halls", "11-20", "12-25"),
         (r"ano novo|new year|boas festas|reveillon", "12-20", "01-01"),
         (r"halloween", "10-10", "10-31"), (r"sao joao|festa junina", "05-25", "06-30"), (r"carnaval", "01-15", "03-10"))


def simples(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texto.lower()) if not unicodedata.combining(c))


def fora_de_epoca(titulo: str, dia: date) -> bool:
    hoje = dia.strftime("%m-%d")
    for palavras, de, ate in DATAS:
        if re.search(palavras, simples(titulo)):
            return not (de <= hoje <= ate if de <= ate else hoje >= de or hoje <= ate)
    return False


# ---------- batidas ----------
def abrir(arquivo: str) -> np.ndarray:
    """Som em mono, so o comeco. Aceita arquivo ou endereco oficial."""
    bruto = subprocess.run(["nice", "-n", "15", "ffmpeg", "-v", "error", "-nostdin", "-t", str(OUVIR), "-i", arquivo, "-vn", "-ac", "1",
                            "-ar", str(TAXA), "-f", "f32le", "-"], capture_output=True, timeout=60, check=True).stdout
    return np.frombuffer(bruto, np.float32)


def ataques(som: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Quanto o som 'bate' em cada instante, no geral e so nos graves."""
    n = 1 + max(0, len(som) - JANELA) // PASSO
    quadros = np.lib.stride_tricks.as_strided(som, (n, JANELA), (som.strides[0] * PASSO, som.strides[0])) * np.hanning(JANELA)
    forca = np.abs(np.fft.rfft(quadros, axis=1))
    bordas = np.unique(np.geomspace(2, JANELA // 2, 26).astype(int))
    faixas = np.log1p(20 * np.stack([forca[:, a:b].mean(1) for a, b in zip(bordas, bordas[1:])], 1))
    sobe = np.maximum(np.diff(faixas, axis=0, prepend=faixas[:1]), 0)
    def limpo(v):
        k = round(0.6 * TAXA / PASSO)
        v = np.maximum(v - np.convolve(np.pad(v, k // 2, mode="edge"), np.ones(k) / k, "same")[k // 2:k // 2 + len(v)], 0)
        return v / (v.std() + 1e-9)
    return limpo(sobe.mean(1)), limpo(sobe[:, :5].mean(1))


def batidas(som: np.ndarray) -> dict | None:
    """Tempo da musica e o instante de cada batida (programacao dinamica de Ellis, 2007)."""
    if len(som) < 5 * TAXA or np.abs(som).max() < 1e-3:
        return None
    o, grave = ataques(som)
    por_s = TAXA / PASSO
    eco = np.correlate(o, o, "full")[len(o) - 1:] / (o @ o)
    atrasos = np.arange(round(.30 * por_s), round(1.0 * por_s))    # 60 a 200 batidas por minuto
    preferencia = np.exp(-.5 * (np.log2(atrasos / (.5 * por_s)) / .9) ** 2)
    nota = (eco[atrasos] + .5 * eco[np.minimum(2 * atrasos, len(eco) - 1)]) * preferencia
    t = int(atrasos[nota.argmax()])
    # caminho que passa pelos ataques mais fortes sem fugir do tempo
    voltas = np.arange(round(t / 2), 2 * t + 1)
    custo = -90 * np.log(voltas / t) ** 2
    total, veio = o.copy(), np.full(len(o), -1)
    for i in range(voltas[0], len(o)):
        antes = i - voltas
        vale = antes >= 0
        c = total[antes[vale]] + custo[vale]
        k = int(c.argmax())
        if c[k] > 0:
            total[i] += c[k]
            veio[i] = antes[vale][k]
    i = int(len(o) - 2 * t + total[-2 * t:].argmax())
    marcas = []
    while i >= 0:
        marcas.append(i)
        i = int(veio[i])
    marcas = np.array(marcas[::-1])
    perto = lambda v: np.array([v[max(0, m - 2):m + 3].max() for m in marcas])
    if len(marcas) < 8:
        return None
    # compasso de 4: a fase em que os graves batem mais forte
    fase = max(range(4), key=lambda f: perto(grave)[f::4].mean())
    s = (marcas * PASSO + JANELA / 2) / TAXA
    volume = np.sqrt(np.convolve(som ** 2, np.ones(PASSO) / PASSO, "same")[::PASSO])
    def salto(b):       # quanto a musica cresce naquele ponto
        k, larg = round(b * por_s), round(1.8 * por_s)
        return float(np.log((volume[k:k + larg].mean() + 1e-4) / (volume[max(0, k - larg):k].mean() + 1e-4)) + .15 * grave[max(0, k - 2):k + 6].max())
    fortes = [b for b in s[fase::4] if 2.8 <= b <= 8.5] or [b for b in s if 2.5 <= b <= 9]
    virada = max(fortes, key=salto) if fortes else None
    return {"bpm": round(60 * por_s / t, 1), "forca": round(float(perto(o).mean() - o.mean()), 2), "batidas": [round(float(x), 3) for x in s],
            "fase": fase, "virada": None if virada is None else round(float(virada), 3), "impacto": 0.0 if virada is None else round(salto(virada), 2)}


# ---------- lista ----------
def preparando(con, dados: Path) -> bool:
    """Conta ligada e a primeira lista ainda nao terminou: esperar um pouco faz o Reel ja nascer com musica."""
    s = instagram.ajuste(con, "trilhas", {"quando": 0})
    return not s.get("pronta") and (not s["quando"] or time.time() - s["quando"] < ESPERA) and bool(instagram.ler_chave(dados) and instagram.situacao(con).get("conta"))


def atualizar(banco, dados: Path, nichos: list[dict], dia: date) -> bool:
    """Uma vez por dia: procura por clima, ouve o comeco das que ainda nao conhece e guarda so os numeros."""
    chave = instagram.ler_chave(dados)
    with banco() as con:
        s, antes = instagram.situacao(con), instagram.ajuste(con, "trilhas", {"quando": 0})
        ja = {x["id"] for x in con.execute("SELECT id FROM trilhas")}
    if not chave or not s.get("conta") or time.time() - antes["quando"] < INTERVALO:
        return False
    conta, pedir = s["conta"]["id"], lambda rota, **q: instagram.pedir(chave, rota, **q)
    buscas: dict[str, list[str]] = {}
    for n in nichos:
        for clima, termos in n.get("musicas", {}).items():
            buscas.setdefault(clima, []).extend(t for t in termos if t not in buscas.get(clima, ()))
    with banco() as con:      # marca antes: se algo falhar no meio, nao fica pedindo sem parar
        instagram.gravar(con, "trilhas", {**antes, "quando": int(time.time())})
    achadas = candidatas(pedir, conta, buscas, dia)
    with banco() as con:      # audio em alta e moda: saiu da lista, sai daqui. O clima das conhecidas se renova
        for x in con.execute("SELECT id FROM trilhas WHERE tipo='original_sound'").fetchall():
            if x["id"] not in achadas:
                con.execute("DELETE FROM trilhas WHERE id=?", (x["id"],))
        con.executemany("UPDATE trilhas SET climas=? WHERE id=?", [(json.dumps(x["climas"]), i) for i, x in achadas.items() if i in ja and x["climas"]])

    def ouvir(x: dict) -> None:
        try:
            u = x["previa"] or endereco(pedir, conta, x["id"])
            b = batidas(abrir(u)) if u else None
        except (subprocess.SubprocessError, OSError, ValueError, instagram.Falha):   # a mensagem traz o endereco: nao registrar
            b = None
        with banco() as con:
            guardar(con, x, b)
    with ThreadPoolExecutor(2) as nucleos:
        list(nucleos.map(ouvir, sorted((x for i, x in achadas.items() if i not in ja), key=lambda x: x["tipo"] == "music")[:POR_VEZ]))   # as em alta primeiro
    with banco() as con:
        instagram.gravar(con, "trilhas", {"quando": int(time.time()), "pronta": True})
    return True


def candidatas(pedir, conta: str, buscas: dict[str, list[str]], dia: date) -> dict[str, dict]:
    """As musicas liberadas para cada clima do nicho e os audios originais em alta. 'pedir' = instagram.pedir com a chave."""
    achadas: dict[str, dict] = {}
    def juntar(lista, tipo, clima=""):
        for m in lista:
            numero, titulo = str(m.get("audio_id", "")), str(m.get("title") or "")[:80]
            if not re.fullmatch(r"\d{5,30}", numero) or fora_de_epoca(titulo, dia) or (m.get("duration_in_ms") or 0) < 12_000:
                continue
            x = achadas.setdefault(numero, {"id": numero, "tipo": tipo, "titulo": titulo or "Sem nome", "climas": [], "previa": m.get("download_url"),
                                            "autor": str(m.get("display_artist") or ("@" + m["ig_username"] if m.get("ig_username") else ""))[:60],
                                            "duracao": round(m["duration_in_ms"] / 1000, 1)})
            if clima and clima not in x["climas"]:
                x["climas"].append(clima)
    for clima, termos in buscas.items():
        for termo in termos:
            juntar(pedir("ig_audio", user_id=conta, audio_type="music", search_query=termo).get("audio", [])[:POR_BUSCA], "music", clima)
    juntar(pedir("ig_audio", user_id=conta, audio_type="original_sound").get("audio", []), "original_sound")
    return achadas


def endereco(pedir, conta: str, numero: str) -> str | None:
    """Endereco temporario da previa. So o dominio da propria Meta serve."""
    u = pedir(numero, user_id=conta, fields="audio_id,download_url").get("download_url") or ""
    return u if re.match(r"https://[\w.-]+\.(fbcdn\.net|cdninstagram\.com)/", u) else None


def guardar(con, x: dict, b: dict | None) -> None:
    b = b or {"bpm": 0, "forca": 0, "batidas": [], "virada": None, "impacto": 0}
    con.execute("INSERT OR REPLACE INTO trilhas VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (x["id"], x["tipo"], x["titulo"], x["autor"], x["duracao"], json.dumps(x["climas"]), b["bpm"], b["forca"],
                 json.dumps(b["batidas"]), b["virada"], b["impacto"], int(time.time())))


def ler(con, dia: date) -> list[dict]:
    """As que tem batida clara e nao sao de uma data que ja passou."""
    return [{**dict(x), "climas": json.loads(x["climas"]), "batidas": json.loads(x["batidas"])}
            for x in con.execute("SELECT * FROM trilhas WHERE forca>=? ORDER BY id", (FORCA_MINIMA,)) if not fora_de_epoca(x["titulo"], dia)]


def escolher(trilhas: list[dict], clima: str, formato: str, usos: Counter, fora: set, alvo: float, vez: int) -> dict | None:
    """Uma musica do clima da frase que ainda nao tocou. De cada tres, uma e audio em alta agora."""
    servem = [t for t in trilhas if t["id"] not in fora and t["duracao"] >= min(alvo, 14)]
    if formato in NA_VIRADA:
        cedo, tarde = NA_VIRADA[formato]
        servem = [t for t in servem if t["virada"] and cedo <= t["virada"] <= tarde] or servem   # nenhuma vira na hora: melhor com musica do que sem
    do_clima = [t for t in servem if clima in t["climas"]]
    em_alta = [t for t in servem if t["tipo"] == "original_sound"]
    grupo = (em_alta if vez % 3 == 2 else do_clima) or do_clima or em_alta or servem
    return min(grupo, key=lambda t: (usos[t["id"]], -t["impacto"] if formato in NA_VIRADA else -t["forca"], t["id"]), default=None)


def juntar(video: Path, musica: Path, destino: Path, segundos: float, com_som: bool) -> None:
    """A previa: o mesmo video, sem recomprimir, com a musica desde o comeco."""
    filtro = "[1:a]apad[a]" if not com_som else "[1:a]apad[m];[0:a][m]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.89:level=0[a]"
    subprocess.run(["nice", "-n", "10", "ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(video), "-i", str(musica), "-filter_complex", filtro, "-map", "0:v:0", "-map", "[a]",
                    "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-t", f"{segundos:.3f}", "-movflags", "+faststart", str(destino)],
                   capture_output=True, timeout=120, check=True)


def baixar(u: str, destino: Path) -> None:
    novo = destino.with_name("nova_" + destino.name)
    try:
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-t", "60", "-i", u, "-vn", "-c:a", "aac", "-b:a", "128k", str(novo)],
                       capture_output=True, timeout=60, check=True)
        novo.replace(destino)
    finally:
        novo.unlink(missing_ok=True)
