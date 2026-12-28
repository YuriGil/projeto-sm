#!/usr/bin/env python3
"""Triagem de video SEM IA: aponta trechos bons, trechos ruins e candidatos a capa.

Uso:  python3 triagem.py VIDEO [VIDEO ...]        (imprime JSON)
So le o video; nunca altera nem apaga a origem. Precisa de ffmpeg e numpy.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

import placa

FPS = 6               # quadros analisados por segundo
LARGURA = 240         # tamanho reduzido da analise
BLOCO = 12            # lado do bloco, em pixels
TRECHO_MINIMO = 2.0   # segundos; menos que isso nao da para apreciar: melhor foto
MOVIMENTO_CHEIO = 0.6 # movimento que ja vale nota maxima
ALTURA_LEVE = 960     # copia leve: a que a tela mostra e a montagem consulta

# Limites. Sao regras gerais, nao de um nicho.
ESCURO, ESTOURADO = 30, 235
NITIDEZ_RELATIVA = 0.45   # abaixo disso, comparado ao proprio video = borrado
TREMOR = 0.05             # solavanco entre quadros, em fracao da largura da tela
CENA_PARADA = 0.01        # quase nada muda no trecho = provavelmente sem acao

# O que este modulo ainda NAO sabe ver. Vai no resultado para ninguem supor.
NAO_AVALIADO = ["dedo_na_lente", "rosto", "assunto_do_video", "preparacao"]


def ficha(video: Path) -> tuple[int, int, float, int]:
    """Largura e altura ja com a rotacao do celular aplicada, duracao e quanto girar (0 a 270, sentido horario)."""
    dados = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams",
         "-show_format", "-of", "json", str(video)],
        capture_output=True, text=True, check=True).stdout)
    fluxo = dados["streams"][0]
    w, h = int(fluxo["width"]), int(fluxo["height"])
    giro = next((-int(s["rotation"]) % 360 for s in fluxo.get("side_data_list", [])
                 if "rotation" in s), 0)
    if giro % 180 == 90:
        w, h = h, w
    return w, h, float(dados["format"]["duration"]), giro


def dimensoes(video: Path) -> tuple[int, int, float]:
    return ficha(video)[:3]


def ler_quadros(video: Path, leve: Path | None = None) -> tuple[np.ndarray, float]:
    """Quadros pequenos e cinza. Com 'leve', a mesma leitura ja grava a copia leve: abrir um 4K e a parte cara."""
    w, h, duracao, giro = ficha(video)
    altura = max(BLOCO * 2, round(LARGURA * h / w / 2) * 2)
    cinza = f"fps={FPS},scale={LARGURA}:{altura}"
    jeitos = [([], ["-map", "0:v:0", "-vf", cinza], ["-map", "0:v:0", "-vf", f"scale=-2:'min({ALTURA_LEVE},ih)'"])]
    na_placa = placa.reduzir(w, h, giro, ALTURA_LEVE)
    if na_placa:
        filtro = f"[0:v:0]{na_placa[1]}," + ("split=2[leve][x];[x]" if leve else "") + f"{cinza},format=gray[cinza]"
        jeitos.insert(0, (na_placa[0], ["-filter_complex", filtro, "-map", "[cinza]"], ["-map", "[leve]"]))
    for antes, pequeno, copia in jeitos:
        comando = ["nice", "-n", "10", "ffmpeg", "-v", "error", "-nostdin", "-y", *antes, "-i", str(video),
                   *pequeno, "-pix_fmt", "gray", "-f", "rawvideo", "-"]
        if leve:
            comando += [*copia, "-map", "0:a:0?", "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(leve)]
        try:
            r = subprocess.run(comando, capture_output=True, check=True, timeout=60 + 3 * duracao if antes else None)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as erro:
            if not antes:
                raise
            placa.contar(False, (erro.stderr or b"demorou demais").decode(errors="replace"))
            continue
        quadros = np.frombuffer(r.stdout, np.uint8).reshape(-1, altura, LARGURA)
        if antes and (r.stderr or not len(quadros)):   # leu, mas reclamou: o processador confere
            continue
        if antes:
            placa.contar(True)
        break
    if not len(quadros):
        raise ValueError("video sem quadros legiveis")
    return quadros, duracao


def deslocamento(a: np.ndarray, b: np.ndarray, forma: tuple[int, int]) -> tuple[float, float]:
    """Quanto a imagem inteira andou de um quadro ao outro (correlacao de fase). a e b: as frequencias de cada um."""
    f = a * np.conj(b)
    mapa = np.fft.irfft2(f / (np.abs(f) + 1e-3), s=forma)
    y, x = np.unravel_index(int(mapa.argmax()), mapa.shape)
    if mapa[y, x] < 0.03:      # sem resposta clara: nao inventa movimento
        return 0.0, 0.0
    return (float(y - forma[0] if y > forma[0] // 2 else y),
            float(x - forma[1] if x > forma[1] // 2 else x))


def medir_parte(quadros: np.ndarray) -> list[tuple]:
    """(nitidez, brilho, movimento, passo) de cada quadro; o que se compara com o anterior e None no primeiro."""
    saida, anterior = [], None
    janela = np.outer(np.hanning(quadros.shape[1]), np.hanning(quadros.shape[2]))
    a, b = (quadros.shape[1] // BLOCO) * BLOCO, (quadros.shape[2] // BLOCO) * BLOCO
    def em_blocos(x):
        return x[:a, :b].reshape(a // BLOCO, BLOCO, b // BLOCO, BLOCO)
    for q in quadros:
        g = q.astype(np.float32)
        lap = (g[:-2, 1:-1] + g[2:, 1:-1] + g[1:-1, :-2] + g[1:-1, 2:]
               - 4 * g[1:-1, 1:-1])
        agora = g, em_blocos(g).std((1, 3)), np.fft.rfft2((g - g.mean()) * janela)
        movimento = passo = None
        if anterior:
            passo = deslocamento(agora[2], anterior[2], g.shape)
            mudou = em_blocos(np.abs(g - anterior[0])).mean((1, 3)) > 8
            # Area lisa (parede, papel) nao mostra movimento: so conta onde ha detalhe.
            detalhe = np.maximum(agora[1], anterior[1]) > 4
            total = max(int(detalhe.sum()), mudou.size // 20, 1)
            movimento = float((mudou & detalhe).sum() / total)
        saida.append((lap.var(), g.mean(), movimento, passo))
        anterior = agora
    return saida


def medir(quadros: np.ndarray) -> dict[str, np.ndarray]:
    """Dividido entre os nucleos. Cada parte comeca no ultimo quadro da anterior, para nao perder a comparacao."""
    n = max(1, min(os.cpu_count() or 1, len(quadros) // 30))
    cortes = [len(quadros) * i // n for i in range(n + 1)]
    with ThreadPoolExecutor(n) as nucleos:
        partes = nucleos.map(lambda i: medir_parte(quadros[max(cortes[i] - 1, 0):cortes[i + 1]])[bool(i):], range(n))
        nitidez, brilho, movimento, passos = map(list, zip(*(x for parte in partes for x in parte)))
    movimento[0], passos[0] = movimento[1] if len(movimento) > 1 else 0.0, (0.0, 0.0)
    # Tremor = mudanca brusca de direcao. Passar a camera devagar nao conta.
    v = np.array(passos)
    solavanco = np.hypot(*np.diff(v, axis=0, prepend=v[:1]).T) / LARGURA
    # Mediana de 5 quadros: um corte seco sozinho nao e tremor.
    s = np.pad(solavanco, 2, mode="edge")
    solavanco = np.median(np.stack([s[i:len(s) - 4 + i] for i in range(5)]), axis=0)
    return {"nitidez": np.array(nitidez), "brilho": np.array(brilho),
            "movimento": np.array(movimento), "tremor": solavanco}


def impressao(q: np.ndarray) -> np.ndarray:
    """Miniatura 16x9, para nao sugerir duas capas quase iguais."""
    a, b = q.shape[0] // 16 * 16, q.shape[1] // 9 * 9
    return q[:a, :b].reshape(16, a // 16, 9, b // 9).mean((1, 3))


def guardar_medidas(leve: Path, m: dict[str, np.ndarray]) -> None:
    """Ao lado da copia leve: a montagem escolhe os momentos sem ter de abrir e medir o video outra vez."""
    novo = leve.with_suffix(".novo.npy")
    np.save(novo, np.stack([m["nitidez"], m["movimento"]]))
    novo.replace(leve.with_suffix(".npy"))


def analisar(video: Path, leve: Path | None = None) -> dict:
    """Com 'leve', grava tambem a copia leve e as medidas dela."""
    inicio = time.perf_counter()
    quadros, duracao = ler_quadros(video, leve)
    m = medir(quadros)
    if leve:
        guardar_medidas(leve, m)
    referencia = float(np.percentile(m["nitidez"], 75))

    motivos = []
    for n, b, tre in zip(m["nitidez"], m["brilho"], m["tremor"]):
        if b < ESCURO:
            motivos.append("escuro")
        elif b > ESTOURADO:
            motivos.append("claro_demais")
        elif n < referencia * NITIDEZ_RELATIVA:
            motivos.append("borrado")
        elif tre > TREMOR:
            motivos.append("tremido")
        else:
            motivos.append("")

    nota = np.clip(m["nitidez"] / max(referencia, 1e-6), 0, 1) * 70 \
        + (1 - np.clip(m["tremor"] / TREMOR, 0, 1)) * 30

    bons, ruins = [], []
    i = 0
    while i < len(motivos):
        j = i
        while j < len(motivos) and motivos[j] == motivos[i]:
            j += 1
        trecho = {"inicio": round(i / FPS, 2), "fim": round(min(j / FPS, duracao), 2)}
        if motivos[i]:
            ruins.append({**trecho, "motivo": motivos[i]})
        elif (j - i) / FPS >= TRECHO_MINIMO:
            parado = float(np.median(m["movimento"][i:j])) < CENA_PARADA
            # So nitidez premiava papel parado na mesa: metade da nota e movimento.
            acao = min(float(np.median(m["movimento"][i:j])) / MOVIMENTO_CHEIO, 1) * 100
            media = (float(nota[i:j].mean()) + acao) / 2 * (0.5 if parado else 1.0)
            bons.append({**trecho, "nota": round(media, 1), "cena_parada": parado})
        else:
            ruins.append({**trecho, "motivo": "curto_demais"})
        i = j

    capas, marcas = [], []
    for k in np.argsort(-nota):
        if motivos[k] or len(capas) == 3:
            continue
        marca = impressao(quadros[k])
        longe = all(abs(k / FPS - c["segundo"]) >= 1.0 for c in capas)
        if longe and all(np.abs(marca - outra).mean() > 8 for outra in marcas):
            marcas.append(marca)
            capas.append({"segundo": round(int(k) / FPS, 2), "nota": round(float(nota[k]), 1)})

    return {
        "video": video.name,
        "duracao": round(duracao, 2),
        "trechos_bons": sorted(bons, key=lambda t: -t["nota"]),
        "trechos_ruins": ruins,
        "capas": capas,
        "medidas": {k: round(float(np.median(v)), 3) for k, v in m.items()},
        "nao_avaliado": NAO_AVALIADO,
        "tempo_de_analise": round(time.perf_counter() - inicio, 2),
    }


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    falhou = False
    for nome in sys.argv[1:]:
        try:
            print(json.dumps(analisar(Path(nome)), ensure_ascii=False))
        except (subprocess.CalledProcessError, ValueError, KeyError, IndexError) as erro:
            falhou = True
            print(json.dumps({"video": Path(nome).name, "erro": str(erro)[:300]}, ensure_ascii=False))
    return int(falhou)


if __name__ == "__main__":
    raise SystemExit(main())
