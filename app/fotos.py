"""Transforma foto parada em cena de video e escolhe quais fotos usar. Regras simples, sem IA.

No roteiro, um clipe de foto e ["f12", 0, 3.5]: o nome da foto no lugar do numero do video. O "jeito" diz como ela aparece.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

import efeitos
import visao

# foco e pontos: onde esta a obra e seus detalhes. inteira: quanto a foto mostra a obra toda (NULL: o modelo de visao ainda nao viu)
ESQUEMA = "CREATE TABLE IF NOT EXISTS fichas(foto INTEGER PRIMARY KEY, nitidez REAL, marca TEXT, foco TEXT, pontos TEXT, deitada INTEGER, inteira REAL, atributos TEXT);"
LARGURA, ALTURA = 1080, 1920
CLARO = .6         # certeza minima para dizer parte do corpo, tamanho ou cor
IGUAIS = 10       # de 64 pontos: abaixo disto, as duas fotos sao quase a mesma


def e_foto(midia) -> bool:
    return isinstance(midia, str)


# ---------- escolher ----------
def ficha(arquivo: Path) -> tuple[float, str]:
    """Nitidez e uma marca de 64 pontos, parecida em fotos parecidas."""
    with Image.open(arquivo) as im:
        im.draft("L", (1024, 1024))
        cinza = im.convert("L")
    cinza.thumbnail((512, 512))
    a = np.asarray(cinza, float)
    borda = 4 * a[1:-1, 1:-1] - a[:-2, 1:-1] - a[2:, 1:-1] - a[1:-1, :-2] - a[1:-1, 2:]
    p = np.asarray(cinza.resize((9, 8), Image.Resampling.BOX), int)
    bits = (p[:, 1:] > p[:, :-1]).flatten()
    return round(float(borda.var()), 1), f"{int(''.join('01'[int(b)] for b in bits), 2):016x}"


def pendente(con, pausados: set[str]):
    return next((x for x in con.execute("SELECT id,projeto FROM fotos WHERE usar IS NOT 0 AND projeto<>'' AND id NOT IN (SELECT foto FROM fichas)")
                 if x["projeto"] not in pausados), None)


def preparar(con) -> None:
    """A ficha ganhou colunas: refaz as antigas (sao so medidas, saem das proprias fotos em segundos)."""
    if "atributos" not in {x[1] for x in con.execute("PRAGMA table_info(fichas)")}:
        con.execute("DROP TABLE fichas")
        con.executescript(ESQUEMA)


def fichar(con, foto: int, f: dict) -> None:
    con.execute("INSERT OR REPLACE INTO fichas VALUES(?,?,?,?,?,?,?,?)", (foto, f["nitidez"], f["marca"], json.dumps(f["foco"]), json.dumps(f["pontos"]),
                                                                      int(f["deitada"]), f.get("inteira"), json.dumps(f.get("atributos") or {})))


def ler(con) -> dict[str, dict]:
    return {f"f{x['foto']}": {**dict(x), "foco": json.loads(x["foco"]), "pontos": json.loads(x["pontos"]), "atributos": json.loads(x["atributos"])}
            for x in con.execute("SELECT * FROM fichas WHERE nitidez>=0")}


def distintas(lista: list[dict]) -> list[dict]:
    """De cada grupo de fotos quase iguais fica a mais nitida."""
    saida: list[dict] = []
    for f in sorted(lista, key=lambda x: -x["nitidez"]):
        if all((int(f["marca"], 16) ^ int(g["marca"], 16)).bit_count() > IGUAIS for g in saida):
            saida.append(f)
    return saida


def variadas(lista: list[dict], quantas: int) -> list[dict]:
    """As mais diferentes entre si: comeca pela primeira e sempre pega a mais distante das que ja estao."""
    saida, resto = lista[:1], lista[1:]
    longe = lambda f: min((int(f["marca"], 16) ^ int(g["marca"], 16)).bit_count() for g in saida)
    while resto and len(saida) < quantas:
        saida.append(max(resto, key=longe))
        resto = [f for f in resto if f is not saida[-1]]
    return saida


def para_ver(lista: list[dict], todas: bool) -> list[dict]:
    """O que o modelo de visao ainda precisa olhar. Das quase iguais, basta a melhor; dos dias de processo, as 8 mais diferentes."""
    dias: dict[str, list] = {}
    for f in lista:
        dias.setdefault(f["data"][:8], []).append(f)
    ultimo = max(dias, default="")
    return [f for dia, fs in dias.items() if todas or dia == ultimo
            for f in (distintas(fs) if dia == ultimo else variadas(distintas(fs), 8)) if f["inteira"] is None]


# ---------- onde esta a obra ----------
GRADE, PEDACO = (4, 3), .5      # linhas, colunas e largura de cada pedaco (a foto toda = 1)


def abrir(arquivo: Path, lado: int | None = None) -> Image.Image:
    with Image.open(arquivo) as im:
        if lado:
            im.draft("RGB", (lado, lado))
        im = ImageOps.exif_transpose(im).convert("RGB")
    if lado:
        im.thumbnail((lado, lado))
    return im


def pedacos(w: int, h: int) -> list[tuple[float, float, float, float]]:
    larg = w * PEDACO
    alt = min(larg * 4 / 3, h)
    return [(x, y, x + larg, y + alt) for y in np.linspace(0, h - alt, GRADE[0]) for x in np.linspace(0, w - larg, GRADE[1])]


def ver(arquivos: list[Path], dicas: dict) -> list[dict]:
    """O modelo de visao olha a foto toda e cada pedaco: onde esta a obra e se ela aparece inteira. Uns 8 segundos por foto."""
    imagens = []
    for arquivo in arquivos:
        im = abrir(arquivo, 1024)
        imagens += [np.asarray(q.resize((visao.LADO, visao.LADO), Image.Resampling.BILINEAR))
                    for q in [im, *(im.crop(tuple(map(round, c))) for c in pedacos(*im.size))]]
    fora = [f"fora{k}" for k in range(len(dicas["fora"]))]
    nomes = ["inteira", "perto", "obra", *fora]
    opcoes = [(a, o) for a, os in dicas.get("atributos", {}).items() for o in os]
    notas = visao.comparar(np.stack(imagens), {**dict(zip(nomes, [dicas["inteira"], dicas["perto"], dicas["obra"], *dicas["fora"]])),
                                              **{f"{a}:{o}": dicas["atributos"][a][o] for a, o in opcoes}})
    chance = lambda v: np.exp(v - v.max()) / np.exp(v - v.max()).sum()
    saida = []
    for k, arquivo in enumerate(arquivos):
        meu = notas[k * len(imagens) // len(arquivos):(k + 1) * len(imagens) // len(arquivos)]
        atributos = {}
        for a in dicas.get("atributos", {}):
            quais = [i for i, (b, _) in enumerate(opcoes) if a == b]
            atributos[a] = {opcoes[i][1]: round(float(v), 2) for i, v in zip(quais, chance(meu[0, len(nomes) + np.array(quais)]))}
        saida.append({**onde(arquivo, [float(chance(q)[0]) for q in meu[1:, 2:len(nomes)]]), "inteira": round(float(meu[0, 0] - meu[0, 1]), 2), "atributos": atributos})
    return saida


def atributos(prontas: list[dict]) -> dict[str, str]:
    """O que as fotos da obra pronta dizem dela (parte do corpo, tamanho, cor). So o que ficou claro."""
    saida = {}
    for a in {a for f in prontas for a in f.get("atributos") or {}}:
        votos = [f["atributos"][a] for f in prontas if a in (f.get("atributos") or {})]
        media = {o: sum(v[o] for v in votos) / len(votos) for o in votos[0]}
        melhor = max(media, key=media.get)
        if media[melhor] >= CLARO:
            saida[a] = melhor
    return saida


def combina(t: dict, obra: dict[str, str]) -> bool:
    """Frase que fala de braco so serve se for no braco. Sem saber, ela nao entra."""
    return all(obra.get(a) in valem for a, valem in t.get("so", {}).items())


def onde(arquivo: Path, e_obra: list[float] | None = None) -> dict:
    """Centro da obra e os 3 melhores detalhes: [x, y] de 0 a 1. Soma quanto ha de traco com o que o modelo de visao diz.

    Sem o modelo, vale o traco e a proximidade do meio, que e onde se costuma enquadrar.
    """
    im = abrir(arquivo, 1024)
    c = np.asarray(im.convert("L").resize((im.width // 4, im.height // 4), Image.Resampling.BOX), float)
    traco = np.hypot(np.gradient(c, axis=0), np.gradient(c, axis=1))
    y, x = np.mgrid[-1:1:c.shape[0] * 1j, -1:1:c.shape[1] * 1j]
    traco = np.minimum(traco, np.percentile(traco, 97)) * np.exp(-(x ** 2 + y ** 2) / (.9 if e_obra is None else 3))
    cs = pedacos(*im.size)
    nota = np.array([traco[int(b / 4):int(d / 4) + 1, int(a / 4):int(e / 4) + 1].mean() for a, b, e, d in cs])
    nota = np.sqrt(nota / max(nota.max(), 1e-6)) * (1 if e_obra is None else np.array(e_obra))
    centro = lambda q: [round(float(q[0] + q[2]) / 2 / im.width, 3), round(float(q[1] + q[3]) / 2 / im.height, 3)]
    peso = np.maximum(nota - .5 * nota.max(), 0) ** 2 + 1e-9
    meio = (np.array([centro(q) for q in cs]) * peso[:, None]).sum(0) / peso.sum()
    pontos: list[int] = []
    for k in np.argsort(-nota):
        perto = lambda a, b: abs(cs[a][0] - cs[b][0]) < .3 * im.width * PEDACO + 1 and abs(cs[a][1] - cs[b][1]) < .45 * (cs[a][3] - cs[a][1])
        if nota[k] >= .6 * nota.max() and not any(perto(k, p) for p in pontos):
            pontos.append(int(k))
        if len(pontos) == 3:
            break
    return {"foco": [round(float(v), 3) for v in meio], "pontos": [centro(cs[k]) for k in pontos], "deitada": im.width >= im.height}


# ---------- animar ----------
# jeito = {"m": efeito (ver efeitos.py), "c": centro [x, y], "p": detalhes, "de": a foto que estava antes na tela, "c2": centro dela, "v": segundo da virada,
#          "l": largura do detalhe, "cam": zoom e deslize (ver efeitos.mover)}
def animar(arquivo: Path, segundos: float, jeito: dict, destino: Path, tela: tuple[int, int] = (LARGURA, ALTURA), outra: Path | None = None) -> None:
    im, n, cam = abrir(arquivo, 2600), max(2, round(segundos * 30)), jeito.get("cam")
    final, tela = tela, tuple(round(x * .75) * 2 for x in tela) if cam and jeito["m"] in ("parada", "detalhe") else tela      # com zoom, parte de uma imagem maior
    antes = efeitos.Cena(abrir(outra, 2600), tela, 1, jeito.get("c2", (.5, .5))).cheia() if outra else None
    cena = efeitos.Cena(im, tela, n / 30, jeito.get("c", (.5, .5)), jeito.get("p", ()), antes, n, jeito.get("v"))
    cena.perto = jeito.get("l", cena.perto)
    fazer, tela = efeitos.EFEITOS[jeito["m"]](cena), final
    fixa = fazer(0) if jeito["m"] in ("parada", "detalhe") else None          # nestes so a camera anda: a imagem e uma so
    quadro = lambda k: (efeitos.mover(fixa or fazer(k / 30), cam, k / (n - 1), tela) if cam else fixa or fazer(k / 30)).tobytes()
    parado = fixa and not cam      # nada se mexe: desenha uma vez so e o ffmpeg repete
    r = subprocess.Popen(["nice", "-n", "10", "ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                          "-s", f"{tela[0]}x{tela[1]}", "-r", "30", "-i", "-", "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p" + (f",loop=loop={n - 1}:size=1" if parado else ""), "-frames:v", str(n),
                          "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
                          "-c:v", "libx264", "-preset", "ultrafast", "-crf", "12", str(destino)], stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        with ThreadPoolExecutor(3) as nucleos:
            for k in range(0, 1 if parado else n, 6):   # de 6 em 6, para nao encher a memoria
                for q in nucleos.map(quadro, range(k, min(k + 6, 1 if parado else n))):
                    r.stdin.write(q)
    except BrokenPipeError:
        pass
    _, erro = r.communicate()
    if r.returncode:
        raise subprocess.CalledProcessError(r.returncode, "ffmpeg", stderr=erro.decode(errors="replace"))


def filmar(clipes: list, jeitos: list, arquivos: dict, pasta: Path, tela: tuple[int, int] = (LARGURA, ALTURA), lembrar: bool = False, avisar=lambda feitas, total: None) -> tuple[list, dict]:
    """Troca cada foto por um videozinho com movimento. O resto da montagem nem fica sabendo.

    lembrar: na amostra do editor, a cena que nao mudou e aproveitada da vez anterior.
    """
    novos, extras = [], {}
    for k, ((midia, a, b), jeito) in enumerate(zip(clipes, jeitos)):
        avisar(k, len(clipes))
        if not e_foto(midia):
            novos.append([midia, a, b])
            continue
        nome, destino = f"cena{k}", pasta / f"cena{k}.mp4"
        if lembrar:
            marca = [str(arquivos[midia]), arquivos[midia].stat().st_mtime, round(b - a, 4), jeito, tela]
            destino = pasta / f"c_{hashlib.sha256(json.dumps(marca, sort_keys=True).encode()).hexdigest()[:20]}.mp4"
        if not (lembrar and destino.is_file()):
            novo = destino.with_name(f"n_{threading.get_ident()}_{destino.name}")
            animar(arquivos[midia], b - a, jeito, novo, tela, arquivos.get(jeito.get("de")))
            novo.replace(destino)
        novos.append([nome, 0, round(b - a, 4)])
        extras[nome] = destino
    return novos, extras
