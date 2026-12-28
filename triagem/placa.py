"""A placa de video le os videos grandes no lugar do processador (VAAPI, pelo proprio ffmpeg).

So usa a placa anotada em ~/sm-dados/placa.txt, pelo endereco PCI (o numero em /dev/dri muda a cada inicio). Nada de
experimentar todas: placa com defeito pode travar o servidor. Sem anotacao, sem permissao ou com falha, o processador
faz o mesmo trabalho, so mais devagar.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

ENDERECO = ""          # ex.: 0000:02:00.0; quem usa este modulo e que preenche
MINIMO = 1280 * 720    # menor que isso o processador resolve na hora
DESISTIR = 3           # falhas seguidas ate parar de tentar; volta a tentar quando o app reabre
GIRO = {0: "", 90: ",transpose=clock", 180: ",hflip,vflip", 270: ",transpose=cclock"}
falhas = 0


def ler_endereco(arquivo: Path) -> str:
    try:
        texto = arquivo.read_text(encoding="utf-8").strip().lower()
    except OSError:
        return ""
    return texto if re.fullmatch(r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]", texto) else ""


def caminho() -> str:
    """A placa anotada, se der para usar agora."""
    if not ENDERECO or falhas >= DESISTIR:
        return ""
    no = os.path.realpath(f"/dev/dri/by-path/pci-{ENDERECO}-render")
    return no if os.access(no, os.R_OK | os.W_OK) else ""


def contar(deu_certo: bool, motivo: str = "") -> None:
    global falhas
    falhas = 0 if deu_certo else falhas + 1
    if not deu_certo:
        print("placa: falhou, segue no processador:", motivo[-300:], file=sys.stderr)


def reduzir(w: int, h: int, giro: int, altura: int) -> tuple[list[str], str] | None:
    """(comeco do comando, filtro) para o video sair em pe e ja pequeno. w e h: como a pessoa ve. None: use o processador."""
    no = caminho()
    if not no or w * h < MINIMO or giro not in GIRO:
        return None
    alto = min(altura, h) // 2 * 2
    alvo, cheio = (round(w * alto / h / 2) * 2, alto), (w, h)
    if giro % 180:                      # o celular grava deitado e anota o giro: a placa ve deitado
        alvo, cheio = alvo[::-1], cheio[::-1]
    passos, vezes = [], 1
    while not passos or alvo[1] * vezes < cheio[1]:   # cada passo reduz no maximo pela metade: de uma vez, serrilha
        passos.insert(0, f"scale_vaapi=w={alvo[0] * vezes}:h={alvo[1] * vezes}:format=nv12")
        vezes *= 2
    return (["-hwaccel", "vaapi", "-hwaccel_device", no, "-hwaccel_output_format", "vaapi", "-display_rotation", "0"],
            ",".join(passos) + ",hwdownload,format=nv12" + GIRO[giro])
