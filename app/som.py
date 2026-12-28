"""Som e legendas: volume do video, musica ou narracao da pessoa e fala -> texto.

A fala e lida aqui mesmo no servidor (whisper.cpp em ~/sm-ferramentas). Nada sai para a internet.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

import estudio

FERRAMENTAS = Path(os.environ.get("SM_FERRAMENTAS", Path.home() / "sm-ferramentas"))
WHISPER = FERRAMENTAS / "whisper.cpp" / "build" / "bin" / "whisper-cli"
TIPOS = {"musica": "Música", "voz": "Narração"}
LIMITE_ARQUIVO = 40_000_000
LETRAS_POR_LEGENDA = 30

ESQUEMA = """
CREATE TABLE IF NOT EXISTS audios(midia INTEGER PRIMARY KEY REFERENCES midias(id), ganho REAL, falas TEXT);
CREATE TABLE IF NOT EXISTS sons(
  id INTEGER PRIMARY KEY, nome TEXT, tipo TEXT, duracao REAL, falas TEXT, apagado INTEGER DEFAULT 0);
"""


def rodar(*args: str, limite: int = 600, vez: int = 10) -> subprocess.CompletedProcess:
    """vez: 19 = so com o processador que sobrar."""
    return subprocess.run(["nice", "-n", str(vez), *args], check=True, capture_output=True, text=True, timeout=limite)


def le_fala() -> bool:
    return WHISPER.is_file()


def medir_ganho(arquivo: Path) -> float | None:
    """Quantos dB somar para um video baixo ficar audivel. None = video sem som."""
    tem = rodar("ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", str(arquivo))
    if not tem.stdout.strip():
        return None
    saida = rodar("ffmpeg", "-nostdin", "-hide_banner", "-i", str(arquivo), "-vn", "-af", "volumedetect", "-f", "null", "-").stderr
    media = re.search(r"mean_volume: (-?[\d.]+) dB", saida)
    return round(min(max(-20 - float(media[1]), -6), 20), 1) if media else None


def palavras(transcricao: list[dict]) -> list[list]:
    """[inicio, fim, palavra] em segundos. Descarta avisos como [MUSICA]."""
    saida, fora = [], False
    for x in transcricao:
        p = x["text"].strip()
        if p[:1] in ("[", "(", "*", "♪"):
            fora = True
        if p and not fora:
            saida.append([x["offsets"]["from"] / 1000, x["offsets"]["to"] / 1000, p])
        if p[-1:] in ("]", ")", "*", "♪"):
            fora = False
    return saida


def transcrever(arquivo: Path) -> list[list]:
    with tempfile.TemporaryDirectory() as pasta:
        onda = Path(pasta) / "fala.wav"
        rodar("ffmpeg", "-nostdin", "-v", "error", "-i", str(arquivo), "-vn", "-af", "highpass=f=90,loudnorm=I=-18",
              "-ar", "16000", "-ac", "1", str(onda))
        rodar(str(WHISPER), "-m", str(FERRAMENTAS / "small.bin"), "-l", "pt", "-t", "4", "--vad", "-vm",
              str(FERRAMENTAS / "vad.bin"), "-ojf", "-of", str(onda.with_suffix("")), "-ml", "1", "-sow", "-f", str(onda), limite=1800, vez=19)
        resultado = onda.with_suffix(".json")
        if not resultado.is_file():
            return []
        return palavras(json.loads(resultado.read_text(encoding="utf-8", errors="replace"))["transcription"])


def guardar(dados: Path, destino: Path) -> float:
    """Confere e converte o audio enviado. Devolve a duracao."""
    novo = destino.with_name("novo_" + destino.name)
    try:
        rodar("ffmpeg", "-nostdin", "-v", "error", "-y", "-protocol_whitelist", "file", "-i", str(dados), "-map", "0:a:0", "-vn",
              "-map_metadata", "-1", "-t", "600", "-af", "loudnorm=I=-16:TP=-1.5", "-ar", "48000", "-ac", "2", "-c:a", "aac",
              "-b:a", "192k", "-movflags", "+faststart", str(novo), limite=180)
        duracao = float(rodar("ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(novo)).stdout)
    except (subprocess.SubprocessError, ValueError):
        novo.unlink(missing_ok=True)
        raise ValueError("não consegui ler esse áudio.") from None
    novo.replace(destino)
    return round(duracao, 2)


def validar(d: dict) -> dict:
    """Parte de som das escolhas do estudio."""
    trilha = d.get("trilha") or None
    if trilha is not None and (isinstance(trilha, bool) or not isinstance(trilha, int)):
        raise ValueError("Som desconhecido.")
    legendas = d.get("legendas") or []
    if not isinstance(legendas, list) or len(legendas) > 80:
        raise ValueError("Legendas demais.")
    limpas = []
    for x in legendas:
        if not isinstance(x, list) or len(x) != 3 or not all(isinstance(t, (int, float)) and 0 <= t <= 120 for t in x[:2]):
            raise ValueError("Legenda inválida.")
        texto = estudio.limpar_texto(x[2])
        if texto and x[0] < x[1]:
            limpas.append([round(x[0], 2), round(x[1], 2), texto])
    limpas.sort()
    return {"trilha": trilha, "trilha_inicio": estudio.numero(d.get("trilha_inicio"), 0, 600, 0),
            "vol_original": estudio.numero(d.get("vol_original"), 0, 100, 0),
            "vol_trilha": estudio.numero(d.get("vol_trilha"), 0, 100, 80), "legendas": limpas}


def no_tempo_do_reel(clipes: list, velocidade: float, falas: dict[int, list]) -> list[list]:
    """Leva cada palavra do video original para o momento em que ela toca no Reel."""
    saida, passado = [], 0.0
    for midia, a, b in clipes:
        for ini, fim, p in falas.get(midia, []):
            if a <= (ini + fim) / 2 < b:
                saida.append([passado + (max(ini, a) - a) / velocidade, passado + (min(fim, b) - a) / velocidade, p])
        passado += (b - a) / velocidade
        if saida:
            saida[-1] = [*saida[-1][:3], True]  # nao juntar falas de cortes diferentes
    return saida


def legendas(falas: list[list], total: float) -> list[list]:
    """Junta palavras em legendas curtas: param na pontuacao, na pausa ou no limite de letras."""
    blocos, fechar = [], True
    for ini, fim, p, *corte in falas:
        p = "".join(c for c in p if c in estudio.SINAIS or (c.isalnum() and ord(c) < 0x180))
        if ini >= total:
            break
        if p:
            if fechar or ini - blocos[-1][1] > 0.6 or len(blocos[-1][2]) + 1 + len(p) > LETRAS_POR_LEGENDA:
                blocos.append([ini, fim, p[:estudio.LIMITE_TEXTO]])
            else:
                blocos[-1][1:] = [fim, blocos[-1][2] + " " + p]
            fechar = p[-1] in ".!?…" or (p[-1] in ",;:" and len(blocos[-1][2]) >= 12)
        fechar = fechar or bool(corte)
    for i, x in enumerate(blocos):  # tempo minimo de leitura, sem invadir a proxima
        depois = blocos[i + 1][0] if i + 1 < len(blocos) else total
        x[1] = min(max(x[1] + 0.15, x[0] + 0.7), depois, total)
    return [[round(a, 2), round(b, 2), t] for a, b, t in blocos if b - a > 0.05]


def filme_das_legendas(receita: dict, pasta: Path) -> Path:
    """Lista de imagens com duracao: o ffmpeg le como um unico video transparente."""
    alto = bool(receita.get("texto")) and receita.get("lugar") == "baixo"
    return filme([(a, b, estudio.imagem_da_legenda(texto, alto)) for a, b, texto in receita["legendas"]], pasta)


def filme(imagens: list[tuple[float, float, bytes]], pasta: Path) -> Path:
    """Lista do ffmpeg com cada imagem transparente no seu tempo."""
    pasta.mkdir(exist_ok=True)
    for velho in pasta.iterdir():
        velho.unlink()
    (pasta / "vazio.png").write_bytes(estudio.imagem_da_legenda(" "))
    linhas, agora = ["ffconcat version 1.0"], 0.0
    for i, (ini, fim, imagem) in enumerate(imagens):
        ini = max(ini, agora)
        if fim <= ini:
            continue
        if ini > agora:
            linhas += ["file vazio.png", f"duration {ini - agora:.4f}"]
        (pasta / f"{i}.png").write_bytes(imagem)
        linhas += [f"file {i}.png", f"duration {fim - ini:.4f}"]
        agora = fim
    lista = pasta / "lista.txt"
    lista.write_text("\n".join([*linhas, "file vazio.png", "duration 0.1", "file vazio.png"]) + "\n")
    return lista
