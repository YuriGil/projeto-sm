"""Artes e carrosseis: monta paginas JPEG com as fotos aprovadas. Sem IA e sem internet.

Arte = {"modelo", "tema", "formato", "paginas": [{"tipo", "foto", "titulo", "texto", "zoom", "x", "y", "ajustes"}]}
foto = "c18" (capa aprovada de um video) ou "f3" (foto enviada pela pessoa).
Os textos do nicho ficam em perfil_<nicho>.json. Nada e publicado daqui.
"""
from __future__ import annotations

import io
import re
import zipfile
from datetime import datetime
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

import estudio

LADO = 1080
FORMATOS = {"feed": ("Post do feed", 1350), "story": ("Story", 1920)}
TIPOS = {"capa": "Capa", "foto": "Foto", "texto": "Só texto", "contato": "Contato"}
MAX_PAGINAS = 10
LIMITE_FOTO = 40_000_000
LIMITES = {"titulo": 60, "texto": 180}
# letra = chave de estudio.LETRAS: liga o tema ao gosto ja aprendido
TEMAS = {
    "tinta": {"nome": "Tinta preta", "letra": "gotico", "fundo": "#0e0f0e", "tinta": "#f3ede0", "destaque": "#c9b98f",
              "foto": "contraste", "corpo": 176},
    "papel": {"nome": "Caderno", "letra": "revista", "fundo": "#ece3cf", "tinta": "#1b1916", "destaque": "#9b2f22",
              "foto": "suave", "corpo": 118},
    "manga": {"nome": "Mangá", "letra": "manga", "fundo": "#ffffff", "tinta": "#0b0b0b", "destaque": "#ffd23f",
              "foto": "pb", "corpo": 168},
    "sol": {"nome": "Sol vermelho", "letra": "oriental", "fundo": "#f1e8d6", "tinta": "#17130f", "destaque": "#c0271d",
            "foto": "quente", "corpo": 104},
    "rua": {"nome": "Cartaz de rua", "letra": "cartaz", "fundo": "#f2c61f", "tinta": "#0d0d0d", "destaque": "#0d0d0d",
            "foto": "contraste", "corpo": 190},
}
# Desenhados em marca.py com as cores e os elementos da pessoa
DA_CASA = {"casa_noite": "Noite", "casa_papel": "Papel antigo", "casa_brasa": "Brasa"}
MESES = "jan fev mar abr mai jun jul ago set out nov dez".split()

ESQUEMA = """
CREATE TABLE IF NOT EXISTS artes(id INTEGER PRIMARY KEY, detalhe TEXT, quando TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS fotos(id INTEGER PRIMARY KEY, nome TEXT, quando TEXT DEFAULT CURRENT_TIMESTAMP);
"""


# ---------- escolhas ----------
def limpar(texto, limite: int) -> str:
    linhas = [" ".join(x.split()) for x in str(texto or "").split("\n")]
    texto = "\n".join(x for x in linhas if x)
    if len(texto) > limite or texto.count("\n") > 5:
        raise ValueError(f"Use no máximo {limite} letras e 6 linhas.")
    if any(not (c in estudio.SINAIS or (c.isalnum() and ord(c) < 0x180)) for c in texto):
        raise ValueError("Ainda não consigo escrever emoji ou esse símbolo.")
    return texto


def validar_ajustes(d) -> dict:
    d = d or {}
    if not isinstance(d, dict) or set(d) - set(estudio.AJUSTES):
        raise ValueError("Ajuste desconhecido.")
    return {k: v for k in estudio.AJUSTES if (v := estudio.numero(d.get(k), 0 if k == "vinheta" else -100, 100, 0))}


def validar(d: dict, fotos: set[str]) -> dict:
    if not isinstance(d, dict) or d.get("tema") not in {**TEMAS, **DA_CASA} or d.get("formato") not in FORMATOS:
        raise ValueError("Opção desconhecida.")
    paginas = d.get("paginas")
    if not isinstance(paginas, list) or not 1 <= len(paginas) <= MAX_PAGINAS:
        raise ValueError(f"Use de 1 a {MAX_PAGINAS} páginas.")
    limpas = []
    for p in paginas:
        if not isinstance(p, dict) or p.get("tipo") not in TIPOS:
            raise ValueError("Página desconhecida.")
        foto = p.get("foto") or None
        if foto is not None and foto not in fotos:
            raise ValueError("Essa foto não está mais disponível.")
        limpas.append({"tipo": p["tipo"], "foto": foto, **{k: limpar(p.get(k), v) for k, v in LIMITES.items()},
                       "zoom": estudio.numero(p.get("zoom"), 100, 300, 100), "x": estudio.numero(p.get("x"), 0, 100, 50),
                       "y": estudio.numero(p.get("y"), 0, 100, 46), "ajustes": validar_ajustes(p.get("ajustes"))})
    return {"modelo": str(d.get("modelo") or "")[:40], "tema": d["tema"], "formato": d["formato"], "paginas": limpas}


def dia_e_hora(data: str) -> str:
    """'20260613020214' -> '13 jun, 2h'. So usa a data que o celular pos no nome do arquivo."""
    if not re.fullmatch(r"20\d{12}", data or ""):
        return ""
    d = datetime.strptime(data, "%Y%m%d%H%M%S")
    return f"{d.day} {MESES[d.month - 1]}, {d.hour}h"


def etapas(fotos: list[dict], quantas: int) -> list[dict]:
    """Uma foto por dia de gravacao, do comeco ao fim: conta a historia sem repetir imagem parecida."""
    dias: dict[str, dict] = {}
    for f in fotos:
        dias[f["data"][:8] or f["id"]] = f  # fica a ultima do dia
    lista = list(dias.values())
    if len(lista) <= quantas:
        return lista
    return [lista[round(i * (len(lista) - 1) / (quantas - 1))] for i in range(quantas)]


def sugerir(modelo: dict, fotos: list[dict], contato: str) -> list[dict]:
    """Preenche o modelo do nicho com as fotos da pessoa, da mais antiga para a mais nova."""
    datadas = [f for f in fotos if f["data"]] or fotos
    passos = etapas(datadas, 3)
    dias = 0
    if len(passos) > 1 and all(len(p["data"]) == 14 for p in (passos[0], passos[-1])):
        a, b = (datetime.strptime(p["data"][:8], "%Y%m%d") for p in (passos[0], passos[-1]))
        dias = (b - a).days
    paginas = []
    for p in modelo["paginas"]:
        qual = p.get("foto")
        if qual == "etapas":
            nomes = p["titulos"] if len(passos) >= 3 else [p["titulos"][0], p["titulos"][-1]]
            paginas += [{"tipo": p["tipo"], "foto": f["id"], "titulo": t, "texto": dia_e_hora(f["data"])}
                        for f, t in zip(passos, nomes)]
            continue
        foto = {"primeira": passos[0]["id"], "ultima": passos[-1]["id"]}.get(qual) if passos else None
        texto = p.get("texto", "")
        if "{dias}" in texto:
            texto = texto.format(dias=dias) if dias >= 2 else ""
        paginas.append({"tipo": p["tipo"], "foto": foto, "titulo": p.get("titulo", ""), "texto": texto.replace("{contato}", contato),
                        **{k: p[k] for k in ("zoom", "x", "y") if k in p}})
    return paginas


# ---------- fotos ----------
def receber(corpo: bytes, destino: Path) -> None:
    """Confere, desvira e regrava a foto. Regravar tambem tira o GPS e os dados do celular."""
    try:
        with Image.open(io.BytesIO(corpo), formats=("JPEG", "PNG", "WEBP")) as im:
            if im.width * im.height > 120_000_000 or min(im.size) < 200:
                raise ValueError
            im.draft("RGB", (3000, 3000))
            foto = ImageOps.exif_transpose(im).convert("RGB")
    except Exception:
        raise ValueError("não consegui ler essa foto. Use JPG ou PNG.") from None
    foto.thumbnail((2700, 2700), Image.Resampling.LANCZOS)
    novo = destino.with_suffix(".novo")
    foto.save(novo, "JPEG", quality=93)
    novo.replace(destino)


@lru_cache(maxsize=6)
def _abrir(arquivo: Path) -> Image.Image:
    with Image.open(arquivo) as im:
        return im.convert("RGB")


@lru_cache(maxsize=64)
def miniatura(arquivo: Path) -> bytes:
    im, saida = _abrir(arquivo).copy(), io.BytesIO()
    im.thumbnail((240, 427))
    im.save(saida, "JPEG", quality=85)
    return saida.getvalue()


def recortar(arquivo: Path, larg: int, alt: int, p: dict, jeito: str) -> Image.Image:
    im = _abrir(arquivo)
    escala = min(im.width / larg, im.height / alt) / (p["zoom"] / 100)
    w, h = larg * escala, alt * escala
    a, b = (im.width - w) * p["x"] / 100, (im.height - h) * p["y"] / 100
    im = im.resize((larg, alt), Image.Resampling.LANCZOS, box=(a, b, a + w, b + h))
    n = np.asarray(im, np.float32) / 255
    if jeito == "pb":
        n = np.repeat((n @ np.array([.3, .59, .11], np.float32))[..., None], 3, 2)
        n = (n - .5) * 1.35 + .52
    elif jeito == "contraste":
        n = (n - .5) * 1.12 + .49
    elif jeito == "quente":
        n = n * np.array([1.04, 1.0, .92], np.float32)
    elif jeito == "suave":
        n = n * .93 + .05
    if p.get("ajustes"):      # as mesmas contas de cor dos videos
        for m in np.asarray(estudio.matrizes(p["ajustes"]), np.float32).reshape(2, 4, 5):
            n = np.clip(n @ m[:3, :3].T + m[:3, 4], 0, 1)
        if v := p["ajustes"].get("vinheta"):
            y, x = np.ogrid[-1:1:alt * 1j, -1:1:larg * 1j]
            n = n * (1 - v / 100 * .8 * np.clip((x * x + y * y) / 2 - .12, 0, 1))[..., None].astype(np.float32)
    return Image.fromarray((np.clip(n, 0, 1) * 255).astype(np.uint8))


# ---------- desenho ----------
def _fonte(letra: str, corpo: int):
    if letra == "inter":  # so para textos pequenos; nao aparece na lista de letras
        f = ImageFont.truetype(str(estudio.FONTES / "Inter.ttf"), corpo)
        f.set_variation_by_axes([14, 600])
        return f
    return ImageFont.truetype(str(estudio.FONTES / estudio.LETRAS[letra][0]), corpo)


def encaixar(texto: str, letra: str, corpo: int, larg: int, alt: int, passo: float = 1.08):
    """Maior letra que cabe no espaco. Devolve (fonte, linhas, altura de cada linha)."""
    if letra in estudio.LETRAS and estudio.LETRAS[letra][5]:
        texto = texto.upper()
    while True:
        fonte = _fonte(letra, corpo)
        linhas = estudio.quebrar(texto, fonte, larg)
        cabe = len(linhas) * corpo * passo <= alt and all(fonte.getlength(x) <= larg for x in linhas)
        if cabe or corpo <= 30:
            return fonte, linhas, round(corpo * passo)
        corpo -= 4


def _pontos(tela: Image.Image, cor: str, inverso: bool = False) -> None:
    """Reticula de quadrinho que cresce num canto."""
    lapis = ImageDraw.Draw(tela)
    w, h = tela.size
    for y in range(0, h + 26, 26):
        for x in range(13 if (y // 26) % 2 else 0, w + 26, 26):
            d = ((w - x) / w + y / h) / 2 if inverso else (x / w + (h - y) / h) / 2
            r = (d - .56) * 26
            if r > .8:
                lapis.ellipse((x - r, y - r, x + r, y + r), fill=cor)


@lru_cache(maxsize=4)
def _granulado(w: int, h: int) -> np.ndarray:
    g = np.random.default_rng(7).normal(0, 1, (h, w)).astype(np.float32)
    borrado = Image.fromarray(np.uint8(np.clip(g * 40 + 128, 0, 255))).filter(ImageFilter.GaussianBlur(1.1))
    return (np.asarray(borrado, np.float32) - 128) / 40


def _fundo(t: dict, tema: str, w: int, h: int) -> Image.Image:
    tela = Image.new("RGB", (w, h), t["fundo"])
    if tema == "manga":
        _pontos(tela, "#d9d9d9")
    if tema == "sol":
        ImageDraw.Draw(tela).ellipse((w - 560, -170, w + 170, 560), fill=t["destaque"])
    if tema in ("papel", "sol", "tinta"):
        n = np.asarray(tela, np.float32) + _granulado(w, h)[..., None] * (9 if tema != "tinta" else 5)
        tela = Image.fromarray(np.clip(n, 0, 255).astype(np.uint8))
    return tela


def _escurecer(foto: Image.Image, cor: str, de: float) -> Image.Image:
    """Mancha a parte de baixo com a cor do tema, para o texto ficar legivel."""
    w, h = foto.size
    y = np.linspace(0, 1, h)[:, None]
    mascara = Image.fromarray((np.clip((y - de) / (.86 - de), 0, 1) ** 1.1 * 238).astype(np.uint8)).resize((w, h))
    return Image.composite(Image.new("RGB", (w, h), cor), foto, mascara)


def _falta_foto(w: int, h: int) -> Image.Image:
    im = Image.new("RGB", (w, h), "#8b8b86")
    ImageDraw.Draw(im).text((w / 2, h / 2), "Escolha uma foto", font=_fonte("limpo", 52), fill="#ffffff", anchor="mm")
    return im


def _rodape(tela: Image.Image, t: dict, cor: str, nome: str, n: int, total: int, base: int) -> None:
    lapis, f = ImageDraw.Draw(tela), _fonte("limpo", 30)
    if nome:
        lapis.text((76, base), nome, font=f, fill=cor, anchor="lm")
    if total > 1:
        x = LADO - 76
        if n < total - 1:  # seta desenhada: nem toda fonte tem esse sinal
            lapis.line((x - 46, base, x, base), fill=cor, width=5)
            lapis.line((x - 15, base - 13, x, base, x - 15, base + 13), fill=cor, width=5, joint="curve")
            x -= 66
        lapis.text((x, base), f"{n + 1}/{total}", font=f, fill=cor, anchor="rm")


def _com_foto(p: dict, tema: str, t: dict, foto: Path | None, h: int, story: bool) -> tuple[Image.Image, str, int]:
    """Capa e pagina de foto. Devolve tela, cor do rodape e altura do rodape."""
    grande = p["tipo"] == "capa"
    corpo = round(t["corpo"] * (1.5 if len(p["titulo"]) <= 8 else 1)) if grande else round(t["corpo"] * .6)
    base = h - (330 if story else 74)
    alto = 250 if story else 0

    def imagem(w, a):
        return recortar(foto, w, a, p, t["foto"]) if foto else _falta_foto(w, a)

    sub = encaixar(p["texto"], "limpo", 38, 900, 170, 1.3) if p["texto"] else (None, [], 0)
    alt_sub = len(sub[1]) * sub[2]
    espaco = (430 if grande else 190)
    fonte, linhas, passo = encaixar(p["titulo"], t["letra"], corpo, 900, espaco) if p["titulo"] else (None, [], 0)
    alt_txt = len(linhas) * passo + (alt_sub + 18 if alt_sub else 0)

    if tema in ("papel", "sol"):  # foto emoldurada, texto embaixo
        tela = _fundo(t, tema, LADO, h)
        topo, fim = 70 + alto, base - 62 - alt_txt - (34 if alt_txt else 0)
        w, a = LADO - 152, fim - topo
        quadro = imagem(w, a)
        if tema == "papel":
            folha = Image.new("RGBA", (w + 36, a + 36), "#fbf8f0")
            folha.paste(quadro, (18, 18))
            grau = -1.3 if grande else .9
            sombra = Image.new("RGBA", folha.size, (0, 0, 0, 90)).rotate(grau, expand=True, resample=Image.Resampling.BICUBIC)
            folha = folha.rotate(grau, expand=True, resample=Image.Resampling.BICUBIC)
            canto = ((LADO - folha.width) // 2, topo - 18 - (folha.height - a - 36) // 2)
            tela.paste("#6b5f49", (canto[0] + 8, canto[1] + 12), sombra.getchannel("A"))
            tela.paste(folha, canto, folha)
            fita = Image.new("RGBA", (230, 62), (201, 176, 120, 205)).rotate(-3 if grande else 4, expand=True)
            tela.paste(fita, (LADO // 2 - 115, max(4, topo - 44)), fita)
        else:
            tela.paste(quadro, (76, topo))
            ImageDraw.Draw(tela).rectangle((76, topo, 76 + w - 1, topo + a - 1), outline=t["tinta"], width=6)
        y = fim + 34
        cor_t, cor_s, contorno, rod = t["tinta"], t["destaque"], 0, t["tinta"]
    else:
        tela = imagem(LADO, h)
        y = base - 58 - alt_txt
        if tema == "tinta":
            tela = _escurecer(tela, t["fundo"], max(.3, (y - 260) / h))
            ImageDraw.Draw(tela).rectangle((34, 34, LADO - 35, h - 35), outline=t["destaque"], width=3)
            cor_t, cor_s, contorno, rod = t["tinta"], t["destaque"], 0, t["tinta"]
        elif tema == "manga":
            _pontos(tela, "#0b0b0b", True)
            tela = _escurecer(tela, "#0b0b0b", max(.45, (y - 120) / h))
            ImageDraw.Draw(tela).rectangle((0, 0, LADO - 1, h - 1), outline="#ffffff", width=26)
            ImageDraw.Draw(tela).rectangle((26, 26, LADO - 27, h - 27), outline="#0b0b0b", width=8)
            cor_t, cor_s, contorno, rod = t["destaque"], "#ffffff", max(6, corpo // 14), "#ffffff"
        else:  # rua: cada linha do titulo numa tarja colada
            tela = _escurecer(tela, "#0d0d0d", .62)
            cor_t, cor_s, contorno, rod = t["tinta"], "#ffffff", 0, "#ffffff"
    lapis = ImageDraw.Draw(tela)
    for i, linha in enumerate(linhas):
        meio = y + passo / 2
        if tema == "rua":
            lapis.rectangle((76, y + 3, 76 + fonte.getlength(linha) + 44, y + passo - 5), fill=t["fundo"])
        lapis.text((98 if tema == "rua" else 76, meio), linha, font=fonte, fill=cor_t, anchor="lm", stroke_width=contorno,
                   stroke_fill="#0b0b0b")
        y += passo
    y += 18
    for linha in sub[1]:
        lapis.text((76, y + sub[2] / 2), linha, font=sub[0], fill=cor_s, anchor="lm")
        y += sub[2]
    return tela, rod, base


def _so_texto(p: dict, tema: str, t: dict, foto: Path | None, h: int, story: bool) -> tuple[Image.Image, str, int]:
    """Pagina de texto e de contato, com a foto bem apagada ao fundo quando houver."""
    tela = _fundo(t, tema, LADO, h)
    base = h - (330 if story else 74)
    if foto:
        fundo = ImageOps.grayscale(recortar(foto, LADO, h, p, "pb"))
        escuro = tema == "tinta"
        # no tema escuro o traco preto vira claro; nos claros ele fica escuro
        mascara = ImageOps.invert(fundo).point(lambda v: round(max(0, v - 70) * (.30 if escuro else .20)))
        tela.paste(t["tinta"], (0, 0), mascara)
    corpo = round(t["corpo"] * (1.6 if len(p["titulo"]) <= 8 else 1.05))
    fonte, linhas, passo = encaixar(p["titulo"], t["letra"], corpo, 900, 560) if p["titulo"] else (None, [], 0)
    contato = p["tipo"] == "contato"
    sub = encaixar(p["texto"], "limpo", 46, 840 if contato else 900, 380, 1.35) if p["texto"] else (None, [], 0)
    alt = len(linhas) * passo + (60 + len(sub[1]) * sub[2] if sub[1] else 0)
    y = max(230 if story else 110, (base - alt) / 2)
    if tema == "sol":  # abaixo do sol
        y = max(y, min(610, base - alt - 60))
    lapis = ImageDraw.Draw(tela)
    for linha in linhas:
        lapis.text((76, y + passo / 2), linha, font=fonte, fill=t["tinta"], anchor="lm")
        y += passo
    if sub[1]:
        y += 60
        if contato:
            larg = max(sub[0].getlength(x) for x in sub[1])
            lapis.rectangle((76, y - 26, 76 + larg + 60, y + len(sub[1]) * sub[2] + 22), fill=t["destaque"])
        cor = {"tinta": "#0e0f0e", "manga": "#0b0b0b", "rua": t["fundo"]}.get(tema, "#fbf6ea") if contato else t["tinta"]
        for linha in sub[1]:
            lapis.text((106 if contato else 76, y + sub[2] / 2), linha, font=sub[0], fill=cor, anchor="lm")
            y += sub[2]
    if tema == "tinta":
        lapis.rectangle((34, 34, LADO - 35, h - 35), outline=t["destaque"], width=3)
    if tema == "manga":
        lapis.rectangle((26, 26, LADO - 27, h - 27), outline="#0b0b0b", width=8)
    return tela, t["tinta"], base


def desenhar(arte: dict, n: int, foto: Path | None, assinatura: str, marca: dict | None = None) -> bytes:
    """Uma pagina pronta em JPEG (o unico formato de imagem que a API do Instagram aceita)."""
    p, tema = arte["paginas"][n], arte["tema"]
    h, story = FORMATOS[arte["formato"]][1], arte["formato"] == "story"
    if tema in DA_CASA:
        import marca as casa
        return casa.jpeg(casa.desenhar(p, tema, marca, foto, n, len(arte["paginas"]), h, story, assinatura))
    t = TEMAS[tema]
    faz = _com_foto if p["tipo"] in ("capa", "foto") else _so_texto
    tela, cor, base = faz(p, tema, t, foto, h, story)
    _rodape(tela, t, cor, assinatura, n, len(arte["paginas"]), base)
    saida = io.BytesIO()
    tela.convert("RGB").save(saida, "JPEG", quality=92, subsampling=0)
    return saida.getvalue()


def pacote(arquivos: list[Path]) -> bytes:
    saida = io.BytesIO()
    with zipfile.ZipFile(saida, "w", zipfile.ZIP_STORED) as z:
        for i, f in enumerate(arquivos):
            z.writestr(f"pagina_{i + 1:02d}.jpg", f.read_bytes())
    return saida.getvalue()
