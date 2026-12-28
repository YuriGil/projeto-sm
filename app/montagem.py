"""Transforma trechos aprovados em receitas de Reel. Regras simples, sem IA.

Receita = {"projeto", "modelo", "clipes": [[midia, inicio, fim], ...]}   midia "f12" = foto (ver fotos.py)
"""
from __future__ import annotations

import subprocess
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from math import ceil
from pathlib import Path

import numpy as np

import estudio
import fotos
import placa
import visao
from triagem import FPS, MOVIMENTO_CHEIO, ficha, guardar_medidas, ler_quadros, medir

CLIPE_MINIMO = 2.0
MAXIMO = 45.0  # segundos por Reel


@lru_cache(maxsize=64)
def interesse(leve: Path) -> np.ndarray:
    """Nota por quadro: metade nitidez, metade movimento. A analise ja deixou as medidas prontas ao lado da copia leve."""
    medidas = leve.with_suffix(".npy")
    if not medidas.is_file():
        guardar_medidas(leve, medir(ler_quadros(leve)[0]))
    nitidez, movimento = np.load(medidas)
    nitidez = np.clip(nitidez / max(float(np.percentile(nitidez, 75)), 1e-6), 0, 1)
    return nitidez + np.clip(movimento / MOVIMENTO_CHEIO, 0, 1)


def melhor_janela(t: dict, segundos: float, cache: Path) -> list:
    """O pedaco mais interessante dentro do trecho aprovado, sem sair dele."""
    a, b = t["inicio"], t["fim"]
    if b - a <= segundos:
        return [t["midia"], round(a, 2), round(b, 2)]
    nota = interesse(cache / f"{t['midia']}.mp4")
    if t.get("visto"):   # o que aparece na imagem pesa junto com nitidez e movimento
        v, quando = t["visto"], np.arange(len(nota)) / FPS
        nota = nota + 0.5 * np.interp(quando, v["t"], v["resultado"]) - 2 * np.interp(quando, v["t"], v["nada"])
    if t.get("usados"):   # cada Reel novo procura momentos que os outros ainda nao mostraram
        nota = np.array(nota, float)
        for x, y in t["usados"]:
            nota[max(0, round(x * FPS)):round(y * FPS)] -= 0.6
    n = round(segundos * FPS)
    inicios = np.arange(round(a * FPS), max(round(b * FPS) - n, round(a * FPS)) + 1)
    soma, de, ate = np.concatenate([[0], np.cumsum(nota)]), np.minimum(inicios, len(nota)), np.minimum(inicios + n, len(nota))   # a media de todos os pedacos de uma vez
    k = int(inicios[np.argmax(np.where(ate > de, np.round((soma[ate] - soma[de]) / np.maximum(ate - de, 1), 9), -1))])
    ini = min(max(k / FPS, a), b - segundos)
    return [t["midia"], round(ini, 2), round(ini + segundos, 2)]


RITMOS = {"calmo": (4.0, 1), "medio": (2.5, 1), "rapido": (1.5, 3)}  # segundos por corte, cortes por trecho
TOMADA = {"calmo": 40.0, "medio": 25.0, "rapido": 15.0}  # nicho em que o som manda: uma tomada so, sem picotar
CONTEXTO = 1.5   # segundos: o bastante para entender o preparo
SALTO = 0.6  # pula um pouco entre cortes do mesmo trecho; colados, pareceriam uma cena so


def melhores_janelas(t: dict, segundos: float, quantas: int, cache: Path) -> list[list]:
    """Ate N pedacos do mesmo trecho, sem repetir imagem, na ordem do tempo."""
    livres, saida = [(t["inicio"], t["fim"])], []
    while livres and len(saida) < quantas:
        a, b = livres.pop(0)
        if b - a < min(segundos, CLIPE_MINIMO) - 0.01:
            continue
        j = melhor_janela({**t, "inicio": a, "fim": b}, segundos, cache)
        saida.append(j)
        livres += [(a, j[1] - SALTO), (j[2] + SALTO, b)]
        livres.sort(key=lambda x: x[0] - x[1])   # o pedaco mais comprido primeiro
    return sorted(saida, key=lambda j: j[1])


def com_contexto(com_dono: list[tuple], modelo: str) -> list[tuple]:
    """Preparo solto parece erro: uma mao colando fita nao diz nada. So entra na historia, uma vez, curto e
    quando logo depois aparece aquilo que ele prepara."""
    etapas = [visao.etapa(t.get("visto"), a, b) for t, (_, a, b) in com_dono]
    saida, ja = [], set()
    for i, ((t, c), g) in enumerate(zip(com_dono, etapas)):
        dica = t["visto"]["dicas"][g] if g else {}
        if dica.get("papel") == "contexto":
            depois = next((e for e in etapas[i + 1:] if e != g), None)
            if modelo != "historia" or g in ja or not depois or depois not in dica.get("pede", [depois]):
                continue
            ja.add(g)
            c = [c[0], c[1], round(min(c[2], c[1] + CONTEXTO), 2)]
        saida.append((t, c))
    return saida


def etapas_dos_clipes(clipes: list, vistos: dict) -> list[str | None]:
    return [visao.etapa(vistos.get(m), a, b) for m, a, b in clipes]


def nomes_das_etapas(clipes: list, vistos: dict, velocidade: str) -> list[list]:
    """Letreiros que contam a historia. So quando ha caminho para contar e a pessoa confirmou cada etapa."""
    etapas = ["" if fotos.e_foto(c[0]) else e for c, e in zip(clipes, etapas_dos_clipes(clipes, vistos))]
    if None in etapas or len(set(etapas) - {""}) < 2:
        return []
    saida, agora = [], 0.0
    for (m, a, b), g in zip(clipes, etapas):
        fim = agora + (b - a) / VELOCIDADE[velocidade]
        texto = vistos[m]["dicas"][g].get("legenda", "") if g else ""
        if saida and saida[-1][2] == texto:
            saida[-1][1] = round(fim, 2)
        elif texto:
            saida.append([round(agora, 2), round(fim, 2), texto])
        agora = fim
    return saida


def roteiro(trechos: list[dict], modelo: str, ritmo: str, cache: Path, mais: int = 0) -> list[list]:
    """Clipes para o estudio. 'mais' = cortes alem do normal em cada trecho."""
    segundos, quantas = RITMOS[ritmo]
    quantas += mais
    trechos = [t for t in trechos if t["fim"] - t["inicio"] >= CLIPE_MINIMO]
    if trechos and trechos[0].get("continuo"):
        nota = lambda t: (visao.media(t.get("visto"), "resultado", t["inicio"], t["fim"]) or 0) + min(t["fim"] - t["inicio"], 40) / 40
        melhores = sorted(trechos, key=lambda t: -nota(t))   # cada modelo mostra uma tomada diferente, se houver
        return [melhor_janela(melhores[list(estudio.OPCOES["modelo"]).index(modelo) % len(melhores)], TOMADA[ritmo], cache)]
    if modelo == "resultado_primeiro":
        trechos = [t for t in trechos if t["video"] != "descartar"] or trechos
    def ordem(t: dict, a: float, b: float) -> int:
        """Quanto a obra ja andou naquele pedaco (0: ninguem confirmou, ou nao serve)."""
        g = visao.etapa(t.get("visto"), a, b)
        return t["visto"]["dicas"][g]["ordem"] if g else 0

    def papel(t: dict, a: float, b: float) -> str:
        g = visao.etapa(t.get("visto"), a, b)
        return t["visto"]["dicas"][g]["papel"] if g else ""
    if modelo == "so_resultado" and trechos:  # a etapa mais avancada que a pessoa confirmou; sem saber, o ultimo dia gravado
        ordens = [ordem(t, t["inicio"], t["fim"]) for t in trechos]
        trechos = [t for t, o in zip(trechos, ordens) if o == max(ordens)] if max(ordens) else \
                  [t for t in trechos if t.get("data", "")[:8] == trechos[-1].get("data", "")[:8]]
    com_dono = [(t, c) for t in trechos for c in melhores_janelas(t, segundos, quantas, cache)]
    com_dono = [(t, c) for t, c in com_dono if papel(t, c[1], c[2]) != "nada"] or com_dono
    com_dono = com_contexto(com_dono, modelo) or com_dono
    clipes = [c for _, c in com_dono]
    if modelo == "resultado_primeiro" and clipes:
        # abre com o ponto mais avancado da obra; empate ou sem saber, o ultimo gravado
        k = max(range(len(clipes)), key=lambda i: (ordem(com_dono[i][0], clipes[i][1], clipes[i][2]), i))
        clipes = [clipes[k], *clipes[:k], *clipes[k + 1:]]
    while len(clipes) > 1 and sum(b - a for _, a, b in clipes) > MAXIMO:
        clipes.pop(-2)
    return clipes


def velocidades(receita: dict) -> list[float]:
    """Uma por cena: nos formatos, o processo passa acelerado e a obra pronta nao."""
    return receita.get("vels") or [VELOCIDADE[receita.get("velocidade", "normal")]] * len(receita["clipes"])


def duracao(receita: dict) -> float:
    return round(sum((b - a) / v for (_, a, b), v in zip(receita["clipes"], velocidades(receita))), 2)


VELOCIDADE = {"normal": 1.0, "lenta": 0.7, "rapida": 1.5}
ACELERADO, FLUIDO = 8.0, 15   # a partir desta velocidade a cena e preparada antes; imagens por segundo para o olho ver movimento, e nao slides
TRANSICAO = {"seco": "", "flash": ",fade=t=in:st=0:d=0.2:color=white", "escuro": ",fade=t=in:st=0:d=0.3:color=black"}


def completas(arquivo: Path) -> float:
    """Imagens completas por segundo no comeco do video. O celular grava uma; video que passou por outro aplicativo pode ter uma a cada dez segundos."""
    linhas = [x.split(",") for x in subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-read_intervals", "%+20", "-show_entries", "packet=pts_time,flags", "-of", "csv=p=0", str(arquivo)],
        capture_output=True, text=True, check=True).stdout.split()]
    tempos = [float(x[0]) for x in linhas if x[0] != "N/A"]
    return sum("K" in x[1] for x in linhas) / max(1.0, max(tempos, default=0) - min(tempos, default=0))


def adiantar(receita: dict, arquivos: dict, pasta: Path, tela: tuple[int, int]) -> tuple[dict, dict]:
    """Cada trecho muito acelerado vira um videozinho antes da montagem: a placa de video abre minutos de 4K em segundos.

    Bastam as imagens completas quando elas sao muitas. Devolve a receita com os videozinhos no lugar e os arquivos criados.
    """
    clipes, vels, extras = list(receita["clipes"]), list(velocidades(receita)), {}
    rapidos = [k for k, v in enumerate(vels) if v >= ACELERADO]

    def cena(k: int) -> None:
        (midia, a, b), vel, destino = clipes[k], vels[k], pasta / f"rapida{k}.mp4"
        w, h, _, giro = ficha(arquivos[midia])
        n, chegam = round((b - a) / vel * 30), vel * completas(arquivos[midia])
        pula = ["-skip_frame", "nokey"] if chegam >= FLUIDO else []
        # as imagens que sobram entram misturadas: a mao vira um borrao suave em vez de piscar, e o traco, que esta parado, continua nitido
        juntas = min(5, round((chegam if pula else vel * 30) / 30))
        final = (f"scale={tela[0]}:{tela[1]}:force_original_aspect_ratio=increase,crop={tela[0]}:{tela[1]},setsar=1," + f"tmix=frames={juntas}," * (juntas > 1)
                 + f"setpts=(PTS-STARTPTS)/{vel},fps=30,tpad=stop=-1:stop_mode=clone,trim=end_frame={n}")
        na_placa = placa.reduzir(w, h, giro, max(tela[1], ceil(tela[0] * h / w)))
        for antes, filtro in [*([na_placa] if na_placa else []), ([], "")]:
            try:
                r = subprocess.run(["nice", "-n", "10", "ffmpeg", "-v", "error", "-nostdin", "-y", *antes, *pula, "-ss", str(a), "-t", str(round(b - a, 4)), "-i", str(arquivos[midia]),
                                    "-an", "-vf", filtro + "," * bool(filtro) + final, "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
                                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "12", "-pix_fmt", "yuv420p", str(destino)],
                                   capture_output=True, check=True, timeout=60 + (b - a) if antes else None)
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as erro:
                if not antes:
                    raise
                placa.contar(False, (erro.stderr or b"demorou demais").decode(errors="replace"))
                continue
            if not (antes and r.stderr):      # a placa leu, mas reclamou: o processador refaz
                break
        if antes:
            placa.contar(True)
        clipes[k], vels[k], extras[destino.stem] = [destino.stem, 0, round(n / 30, 4)], 1.0, destino

    if rapidos:
        pasta.mkdir(exist_ok=True)
        with ThreadPoolExecutor(3) as nucleos:
            list(nucleos.map(cena, rapidos))
        receita = {**receita, "clipes": clipes, "vels": vels}
    return receita, extras


def comando(receita: dict, arquivos: dict[int, Path], texto: Path | None = None, vinheta: Path | None = None,
            ganhos: dict[int, float | None] | None = None, trilha: tuple[Path, str] | None = None,
            legendas: Path | None = None, reduz: int = 1) -> list[str]:
    """Argumentos do ffmpeg: 1080x1920, 30 quadros. ganhos = dB por video (None: sem som); trilha = (arquivo, tipo).

    reduz=3: amostra rapida do editor, um terco do tamanho.
    """
    total = duracao(receita)
    volume = receita.get("vol_original", 0) / 100
    original = bool(volume) and any((ganhos or {}).get(m) is not None for m, _, _ in receita["clipes"])
    entradas, filtros = [], []
    z = receita.get("zoom", 100) / 100
    largura, altura = round(540 * z / reduz) * 2, round(960 * z / reduz) * 2
    tela, moldura = (1080 // reduz, 1920 // reduz), ""
    if receita.get("moldura"):       # meme: a imagem fica numa janela, com o texto por cima
        largura, altura = tela = tuple(x // reduz for x in estudio.MOLDURA[:2])
        moldura = f",pad={1080 // reduz}:{1920 // reduz}:0:{estudio.MOLDURA[2] // reduz}:" + {"claro": "white", "escuro": "0x0d0d0d"}[receita["moldura"]]
    jeitos = receita.get("jeitos") or [{}] * len(receita["clipes"])
    entram = receita.get("transicoes") or [receita.get("transicao", "seco")] * len(receita["clipes"])
    for i, ((midia, a, b), vel) in enumerate(zip(receita["clipes"], velocidades(receita))):
        cam, n = jeitos[i].get("cam") if "m" not in jeitos[i] else None, max(2, round((b - a) / vel * 30))      # a da foto ja veio pronta
        anda = lambda k: f"({cam[k + '1']}+({cam[k + '2']}-{cam[k + '1']})*min(1,on/{n - 1}))"
        camera = "" if not cam else (f",scale={tela[0] * 2}:{tela[1] * 2},zoompan=z='{anda('z')}':x='(iw-iw/zoom)*{anda('x')}':y='(ih-ih/zoom)*{anda('y')}':"
                                     f"d=1:s={tela[0]}x{tela[1]}:fps=30,setsar=1")
        entradas += ["-ss", str(a), "-t", str(round(b - a, 4)), "-i", str(arquivos[midia])]
        # nos formatos, cada cena tem o numero exato de quadros: um a mais por cena e o corte sai da batida
        certo = f",tpad=stop=-1:stop_mode=clone,trim=end_frame={round((b - a) / vel * 30)},setpts=PTS-STARTPTS" if "vels" in receita else ""
        filtros.append(f"[{i}:v]scale={largura}:{altura}:force_original_aspect_ratio=increase,crop={tela[0]}:{tela[1]},"
                       f"setsar=1,setpts=(PTS-STARTPTS)/{vel},fps=30{certo}{camera}"
                       + (TRANSICAO[entram[i]] if i else "") + f"[v{i}]")
        if original:
            d, ganho = (b - a) / vel, (ganhos or {}).get(midia)
            fonte = "anullsrc=r=48000:cl=stereo" if ganho is None else (
                f"[{i}:a:0]asetpts=PTS-STARTPTS,atempo={vel},aresample=48000,aformat=channel_layouts=stereo,"
                f"volume={ganho}dB,volume={volume},apad")
            filtros.append(f"{fonte},atrim=0:{d:.3f},afade=t=in:d=0.03,afade=t=out:st={max(0, d - 0.03):.3f}:d=0.03[a{i}]")
    n = len(receita["clipes"])
    filtros.append("".join(f"[v{i}]" + (f"[a{i}]" if original else "") for i in range(n))
                   + f"concat=n={n}:v=1:a={int(original)}[vc]" + ("[ao]" if original else "") + ";[vc]null"
                   + estudio.filtro_de_cor(receita.get("ajustes", {})) + moldura + "[c0]")
    saida, k, cabe = "[c0]", 0, "null" if reduz == 1 else f"scale={1080 // reduz}:{1920 // reduz}"
    quando = {"inicio": ":enable='lt(t,3)'", "fim": f":enable='gte(t,{max(0, duracao(receita) - 3):.2f})'"}
    for camada, tempo in ((vinheta, ""), (texto, quando.get(receita.get("quando"), ""))):
        if camada:
            entradas += ["-i", str(camada)]
            filtros.append(f"[{n + k}:v]{cabe}[o{k}];{saida}[o{k}]overlay=0:0{tempo}[c{k + 1}]")
            k += 1
            saida = f"[c{k}]"
    if legendas:
        entradas += ["-f", "concat", "-safe", "0", "-i", str(legendas)]
        filtros.append(f"[{n + k}:v]{cabe}[o{k}];{saida}[o{k}]overlay=0:0[c{k + 1}]")
        k += 1
        saida = f"[c{k}]"
    vozes = ["[ao]"] if original else []
    if trilha:
        arquivo, tipo = trilha
        entradas += [*(["-stream_loop", "-1"] if tipo == "musica" else []), "-ss", str(receita.get("trilha_inicio", 0)), "-i", str(arquivo)]
        fim = f",afade=t=out:st={max(0, total - 1):.2f}:d=1" if tipo == "musica" else ""
        filtros.append(f"[{n + k}:a:0]asetpts=PTS-STARTPTS,volume={receita.get('vol_trilha', 80) / 100},apad,atrim=0:{total}{fim}[at]")
        vozes.append("[at]")
    som = []
    if vozes:
        filtros.append("".join(vozes) + f"amix=inputs={len(vozes)}:duration=longest:normalize=0,alimiter=limit=0.89:level=0[som]")
        som = ["-map", "[som]", "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
    return [*entradas, "-filter_complex", ";".join(filtros), "-map", saida, *som, "-t", str(total), "-colorspace", "bt709",
            "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv", "-c:v", "libx264",
            "-preset", *(("veryfast", "-crf", "21") if reduz == 1 else ("ultrafast", "-crf", "24")), "-pix_fmt", "yuv420p", "-movflags", "+faststart"]