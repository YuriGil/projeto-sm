"""Identidade visual: cores, letras e elementos da pessoa, e as paginas desenhadas com eles.

Os elementos vem da pasta 02_IDENTIDADE do Drive (somente leitura) ou de arquivos enviados.
Tudo e copiado para ~/sm-dados/identidade; mudar ou apagar aqui nunca mexe no Drive.
"""
from __future__ import annotations

import io
import json
import re
import sqlite3
import subprocess
import zipfile
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageOps

import artes
import estudio

TIPOS = {"logo": "Logos", "carimbo": "Carimbos", "icone": "Ícones", "nuvem": "Nuvens e fumaças", "textura": "Texturas",
         "ilustracao": "Padrões e ilustrações", "moldura": "Molduras e cantos", "referencia": "Referências e rascunhos"}
PASTAS = {"00": "referencia", "01": "logo", "02": "carimbo", "03": "icone", "04": "nuvem", "05": "textura",
          "07": "ilustracao", "08": "moldura"}
CORES = {"papel": ("Papel", "#e8e3d4"), "escuro": ("Cor escura", "#1b3a2e"), "fogo": ("Destaque", "#d9422b"),
         "ouro": ("Detalhe", "#c49a4b"), "noite": ("Quase preto", "#0e1512")}
# papel de cada elemento nas artes e de que tipo ele pode ser
LUGARES = {"perfil": ("Foto do perfil", "logo"), "logo": ("Logo nas artes", "logo"), "carimbo": ("Carimbo", "carimbo"),
           "nuvem": ("Nuvem", "nuvem"), "claro": ("Fundo claro", "textura"), "vivo": ("Fundo vivo", "textura")}
LETRAS_TITULO = ("gravura", "classica", "medieval", "gotico", "revista", "cartaz")
LETRAS_IMPACTO = ("pincel", "medieval", "cartaz", "grafite", "impacto", "gotico")
LADO = artes.LADO

ESQUEMA = """
CREATE TABLE IF NOT EXISTS marca_itens(
  id INTEGER PRIMARY KEY, tipo TEXT, nome TEXT, origem TEXT UNIQUE, ativo INTEGER DEFAULT 1, apagado INTEGER DEFAULT 0);
"""


# ---------- biblioteca ----------
def preparar_imagem(origem, destino: Path, tipo: str) -> None:
    """Reduz, tira a sobra transparente e regrava em WebP (sem dados escondidos do arquivo original)."""
    try:
        with Image.open(origem, formats=("PNG", "JPEG", "WEBP")) as im:
            if im.width * im.height > 70_000_000 or min(im.size) < 32:
                raise ValueError
            im.draft("RGB", (2400, 2400))
            im = ImageOps.exif_transpose(im)
            transparente = "A" in im.getbands() or "transparency" in im.info
            im = im.convert("RGBA" if transparente else "RGB")
            if max(im.size) > 3200:
                im = im.reduce(max(im.size) // 1600)
    except Exception:
        raise ValueError("não consegui ler essa imagem. Use PNG, JPG ou WebP.") from None
    if transparente:
        caixa = im.getchannel("A").point(lambda v: 255 if v > 12 else 0).getbbox()
        im = im.crop(caixa) if caixa else im
    im.thumbnail((1600, 1920), Image.Resampling.LANCZOS)
    novo = destino.with_suffix(".novo")
    im.save(novo, "WEBP", quality=92, method=3)
    novo.replace(destino)


def importar_do_drive(banco, pasta: Path, remoto: str = "gdrive:02_IDENTIDADE") -> int:
    """Copia so o que ainda nao veio. O que a pessoa apagou aqui continua apagado."""
    drive, itens = pasta / "drive", pasta / "itens"
    for p in (drive, itens):
        p.mkdir(parents=True, exist_ok=True)
    if remoto:
        subprocess.run(["rclone", "copy", remoto, str(drive), "--filter", "- *7680x7680*", "--filter", "+ *.png", "--filter", "- *",
                        "--transfers", "4", "-q"], check=True, capture_output=True, timeout=900, stdin=subprocess.DEVNULL)
    novos = 0
    for f in sorted(drive.glob("*/**/*.png")):
        rel = f.relative_to(drive)
        tipo = PASTAS.get(rel.parts[0][:2])
        if not tipo or "7680x7680" in f.name:
            continue
        with banco() as con:
            if con.execute("SELECT 1 FROM marca_itens WHERE origem=?", (str(rel),)).fetchone():
                continue
        temporario = itens / "importando.webp"
        try:
            preparar_imagem(f, temporario, tipo)
        except ValueError:
            continue
        nome = re.sub(r"_?(8K|FullHD|FHD_\d+x\d+|transparente)", "", f.stem).replace("_", " ").strip()
        nome = TIPOS[tipo] if nome.startswith(("file ", "ChatGPT")) else nome
        with banco() as con:
            i = con.execute("INSERT INTO marca_itens(tipo,nome,origem) VALUES(?,?,?)", (tipo, nome[:60], str(rel))).lastrowid
            temporario.replace(itens / f"{i}.webp")
        novos += 1
    return novos


def listar(con: sqlite3.Connection) -> list[dict]:
    return [dict(x) for x in con.execute("SELECT id,tipo,nome,ativo FROM marca_itens WHERE apagado=0 ORDER BY id")]


def mudar_item(con: sqlite3.Connection, d: dict, itens: Path) -> None:
    i = int(d["id"])
    if not con.execute("SELECT 1 FROM marca_itens WHERE id=? AND apagado=0", (i,)).fetchone():
        raise ValueError("Esse elemento não existe mais.")
    if d.get("apagar") is True:
        con.execute("UPDATE marca_itens SET apagado=1 WHERE id=?", (i,))
        (itens / f"{i}.webp").unlink(missing_ok=True)
    elif d.get("tipo") is not None:
        if d["tipo"] not in TIPOS:
            raise ValueError("Tipo desconhecido.")
        con.execute("UPDATE marca_itens SET tipo=? WHERE id=?", (d["tipo"], i))
    else:
        con.execute("UPDATE marca_itens SET ativo=? WHERE id=?", (int(d.get("ativo") is True), i))


# ---------- escolhas ----------
def validar(d: dict, itens: list[dict]) -> dict:
    """Marca completa e segura. O que faltar usa o padrao; elemento apagado sai sozinho."""
    if not isinstance(d, dict):
        raise ValueError("Identidade inválida.")
    cores, mudou = {}, d.get("cores") or {}
    for k, (_, padrao) in CORES.items():
        valor = str(mudou.get(k) or padrao).lower()
        if not re.fullmatch(r"#[0-9a-f]{6}", valor):
            raise ValueError("Cor inválida.")
        cores[k] = valor
    titulo, impacto = d.get("titulo") or LETRAS_TITULO[0], d.get("impacto") or LETRAS_IMPACTO[0]
    if titulo not in LETRAS_TITULO or impacto not in LETRAS_IMPACTO:
        raise ValueError("Letra desconhecida.")
    por_id, usos, pedidos = {x["id"]: x for x in itens}, {}, d.get("usos") or {}
    for lugar, (_, tipo) in LUGARES.items():
        x = por_id.get(pedidos.get(lugar))
        usos[lugar] = x["id"] if x and x["tipo"] == tipo else None
    destaques = []
    for x in (d.get("destaques") or [])[:12]:
        nome = artes.limpar(x.get("nome"), 15)
        icone = por_id.get(x.get("icone"))
        if nome:
            destaques.append({"nome": nome, "icone": icone["id"] if icone and icone["tipo"] == "icone" else None})
    return {"nome": artes.limpar(d.get("nome"), 30), "frase": artes.limpar(d.get("frase"), 60), "cores": cores, "titulo": titulo,
            "impacto": impacto, "usos": usos, "destaques": destaques, "forca": estudio.numero(d.get("forca"), 0, 100, 70)}


def ler(con: sqlite3.Connection) -> dict:
    x = con.execute("SELECT valor FROM ajustes WHERE chave='marca'").fetchone()
    return validar(json.loads(x["valor"]) if x else {}, listar(con))


def pronta(marca: dict, itens: Path) -> dict:
    """Troca os numeros dos elementos pelos arquivos, para quem desenha."""
    return {**marca, "itens": itens, "arquivos": {k: itens / f"{v}.webp" for k, v in marca["usos"].items()
                                                  if v and (itens / f"{v}.webp").is_file()}}


# ---------- desenho ----------
def rgb(cor: str) -> tuple[int, int, int]:
    return tuple(int(cor[i:i + 2], 16) for i in (1, 3, 5))


def contraste(a: str, b: str) -> float:
    def luz(c):
        v = [x / 255 for x in rgb(c)]
        v = [x / 12.92 if x <= .03928 else ((x + .055) / 1.055) ** 2.4 for x in v]
        return .2126 * v[0] + .7152 * v[1] + .0722 * v[2]
    x, y = sorted((luz(a), luz(b)), reverse=True)
    return (x + .05) / (y + .05)


@lru_cache(maxsize=40)
def _peca(arquivo: Path, larg: int, alt: int, cor: str | None) -> tuple[Image.Image, bool]:
    """Elemento no tamanho certo. Devolve (imagem, multiplicar): logo com fundo de papel entra multiplicado."""
    with Image.open(arquivo) as im:
        im = im.convert("RGBA")
    im.thumbnail((larg, alt), Image.Resampling.LANCZOS)
    cantos = [im.getpixel(p) for p in ((2, 2), (im.width - 3, 2), (2, im.height - 3), (im.width - 3, im.height - 3))]
    if min(c[3] for c in cantos) > 200:  # sem transparencia: o tom do papel vira branco e some
        n = np.asarray(im.convert("RGB"), np.float32)
        papel = np.maximum(np.mean([c[:3] for c in cantos], 0), 1)
        n = np.clip(n / papel * 1.04, 0, 1)
        return Image.fromarray((n * 255).astype(np.uint8)), True
    if cor:
        tinta = Image.new("RGBA", im.size, cor)
        tinta.putalpha(im.getchannel("A"))
        im = tinta
    return im, False


def colar(tela: Image.Image, arquivo: Path | None, centro: tuple[int, int], larg: int, alt: int, cor: str | None = None,
          forca: float = 1, espelho: bool = False) -> None:
    if not arquivo or forca <= 0:
        return
    im, multiplica = _peca(arquivo, larg, alt, cor)
    if espelho:
        im = ImageOps.mirror(im)
    canto = (centro[0] - im.width // 2, centro[1] - im.height // 2)
    if multiplica:
        area = tela.crop((*canto, canto[0] + im.width, canto[1] + im.height))
        n = np.asarray(area, np.float32) * (1 - forca + forca * np.asarray(im, np.float32) / 255)
        tela.paste(Image.fromarray(n.astype(np.uint8)), canto)
    else:
        tela.paste(im, canto, im.getchannel("A").point(lambda v: round(v * forca)))


@lru_cache(maxsize=12)
def _fundo(arquivo: Path | None, cor: str, h: int, quanto: float) -> Image.Image:
    """Cor da marca com o relevo da textura por cima: trocar a cor muda tudo, ate a textura."""
    base = np.full((h, LADO, 3), rgb(cor), np.float32)
    if arquivo:
        with Image.open(arquivo) as im:
            n = np.asarray(ImageOps.fit(im.convert("L"), (LADO, h), Image.Resampling.LANCZOS), np.float32)
        base *= 1 + (n / max(float(n.mean()), 1) - 1)[..., None] * quanto
    else:
        base += artes._granulado(LADO, h)[..., None] * 7
    return Image.fromarray(np.clip(base, 0, 255).astype(np.uint8))


def _duas_cores(im: Image.Image, escuro: str, claro: str) -> Image.Image:
    return ImageOps.colorize(ImageOps.autocontrast(ImageOps.grayscale(im), cutoff=1), escuro, claro)


def _degrade(tela: Image.Image, cor: str, de: float) -> Image.Image:
    return artes._escurecer(tela, cor, de)


def desenhar(p: dict, tema: str, m: dict, foto: Path | None, n: int, total: int, h: int, story: bool, assinatura: str) -> Image.Image:
    """Uma pagina nos temas da casa: noite, papel ou brasa."""
    c, arq, forca = m["cores"], m["arquivos"], m["forca"] / 100
    com_foto, grande, contato = p["tipo"] in ("capa", "foto"), p["tipo"] == "capa", p["tipo"] == "contato"
    base, alto = h - (330 if story else 78), 250 if story else 0
    letra = m["impacto"] if tema == "casa_brasa" else m["titulo"]
    escuro = tema == "casa_noite" or (tema == "casa_brasa" and com_foto)
    fundo = {"casa_noite": c["noite"], "casa_papel": c["papel"], "casa_brasa": c["fogo"]}[tema]
    tinta = c["papel"] if tema != "casa_papel" else c["noite"]
    larg_txt = 900 if not com_foto else 720
    corpo = round(estudio.LETRAS[letra][2] * (1.22 if grande or not com_foto else .8) * (1.35 if len(p["titulo"]) <= 8 else 1))
    fonte, linhas, passo = artes.encaixar(p["titulo"], letra, corpo, larg_txt, 420 if grande else 240 if com_foto else 520) \
        if p["titulo"] else (None, [], 0)
    sub = artes.encaixar(p["texto"], "inter", 36 if com_foto else 44, larg_txt if com_foto else 860, 160 if com_foto else 380, 1.36) \
        if p["texto"] else (None, [], 0)
    risco = 54 if linhas else 0
    alt_txt = len(linhas) * passo + risco + len(sub[1]) * sub[2]

    def imagem(w, a):
        return artes.recortar(foto, w, a, p, "contraste") if foto else artes._falta_foto(w, a)

    if com_foto and tema == "casa_papel":
        tela = _fundo(arq.get("claro"), c["papel"], h, .55).copy()
        topo, fim = 84 + alto, base - 62 - alt_txt - 40
        ImageDraw.Draw(tela).ellipse((LADO - 420, topo - 150, LADO + 30, topo + 300), fill=c["fogo"])
        quadro = imagem(LADO - 200, fim - topo)
        tela.paste(quadro, (100, topo))
        ImageDraw.Draw(tela).rectangle((86, topo - 14, LADO - 87, fim + 13), outline=c["noite"], width=3)
        colar(tela, arq.get("nuvem"), (130, fim - 150), 420, 330, c["escuro"], min(1, forca * 1.3))
        colar(tela, arq.get("nuvem"), (LADO - 70, topo + 90), 380, 300, c["ouro"], min(1, forca * 1.2), True)
        y = fim + 48
    elif com_foto:
        tela = imagem(LADO, h)
        if tema == "casa_brasa":
            tela = _duas_cores(tela, c["noite"], c["papel"])
        y = base - 60 - alt_txt
        tela = _degrade(tela, c["noite"], max(.28, (y - 300) / h))
        colar(tela, arq.get("nuvem"), (LADO - 90, 150 + alto // 2), 620, 460, c["fogo"] if tema == "casa_brasa" else c["escuro"],
              forca * .95, True)
    else:
        textura = arq.get("claro") if tema == "casa_papel" else arq.get("vivo")
        tela = _fundo(textura, fundo, h, .55 if tema == "casa_papel" else .75).copy()
        mascote = contato and tema == "casa_papel" and arq.get("logo")  # no lugar do sol
        if tema != "casa_brasa" and not mascote:
            ImageDraw.Draw(tela).ellipse((LADO - 470, 90 + alto // 2, LADO - 90, 470 + alto // 2), fill=c["fogo"])
        y = max(alto + 110, min((base - alt_txt) / 2 + (40 if tema != "casa_brasa" else -60), base - alt_txt - 330))
        if tema != "casa_brasa":  # abaixo do sol
            y = max(y, min(520 + alto // 2, base - alt_txt - 60))
        cor_nuvem = {"casa_papel": c["escuro"], "casa_noite": c["escuro"], "casa_brasa": c["noite"]}[tema]
        # as nuvens ficam entre o fim do texto e o rodape: nunca por cima das palavras
        livre = round(base - 50 - (y + alt_txt + (50 if contato else 20)))
        if livre > 120:
            a = min(livre, 430)
            colar(tela, arq.get("nuvem"), (330, base - 50 - a // 3), 460, round(a * .62), c["ouro"], forca * .85)
            colar(tela, arq.get("nuvem"), (LADO - 190, base - 50 - a // 2), 720, a, cor_nuvem, forca, True)
        if tema != "casa_brasa" and not mascote:
            colar(tela, arq.get("nuvem"), (LADO - 420, 400 + alto // 2), 460, 320, cor_nuvem, forca)
        if mascote:
            colar(tela, arq["logo"], (LADO - 290, 330 + alto // 2), 620, 620)
    if escuro:
        ImageDraw.Draw(tela).rectangle((30, 30, LADO - 31, h - 31), outline=c["papel"], width=2)
    lapis = ImageDraw.Draw(tela)
    for linha in linhas:
        lapis.text((78, y + passo / 2), linha, font=fonte, fill=tinta, anchor="lm")
        y += passo
    if linhas:
        lapis.rectangle((80, y + 16, 190, y + 24), fill=c["ouro"] if tema == "casa_brasa" else c["fogo"])
        y += risco
    if contato and sub[1]:
        y += 26
        larg = max(sub[0].getlength(x) for x in sub[1])
        caixa = c["noite"] if tema == "casa_brasa" else c["fogo"]
        lapis.rectangle((78, y - 14, 78 + larg + 60, y + len(sub[1]) * sub[2] + 14), fill=caixa)
    for linha in sub[1]:
        cor = max((c["papel"], c["noite"]), key=lambda x: contraste(x, caixa)) if contato else tinta
        lapis.text((108 if contato else 80, y + sub[2] / 2), linha, font=sub[0], fill=cor, anchor="lm")
        y += sub[2]
    if com_foto:
        colar(tela, arq.get("carimbo"), (LADO - 152, base - 136), 148, 220, c["fogo"])
    nome = m["nome"] or assinatura
    pe = nome + ("  ·  " + m["frase"] if m["frase"] and total > 1 and n in (0, total - 1) else "")
    f = artes._fonte("inter", 27)
    # as nuvens passam por baixo do rodape: uma sombra da cor do fundo segura a leitura
    contorno = c["noite"] if escuro else fundo
    lapis.text((80, base), pe, font=f, fill=tinta, anchor="lm", stroke_width=4, stroke_fill=contorno)
    if total > 1:
        x = LADO - 80
        if n < total - 1:
            for larg, cor in ((13, contorno), (4, tinta)):
                lapis.line((x - 46, base, x, base), fill=cor, width=larg)
                lapis.line((x - 14, base - 12, x, base, x - 14, base + 12), fill=cor, width=larg, joint="curve")
            x -= 66
        lapis.text((x, base), f"{n + 1}/{total}", font=f, fill=tinta, anchor="rm", stroke_width=4, stroke_fill=contorno)
    return tela


def capa_de_destaque(m: dict, icone: int | None) -> Image.Image:
    """1080x1920 com o icone no centro: o Instagram corta em circulo."""
    tela = _fundo(m["arquivos"].get("claro"), m["cores"]["papel"], 1920, .4).copy()
    if icone:
        colar(tela, m["itens"] / f"{icone}.webp", (540, 960), 720, 720)
    return tela


def foto_do_perfil(m: dict) -> Image.Image:
    arquivo = m["arquivos"].get("perfil")
    if arquivo:
        with Image.open(arquivo) as im:
            im = im.convert("RGBA")
        if im.getextrema()[3][0] > 200:  # ja vem com fundo: usar como esta
            return ImageOps.fit(im.convert("RGB"), (1080, 1080), Image.Resampling.LANCZOS)
    tela = _fundo(m["arquivos"].get("claro"), m["cores"]["papel"], 1080, .4).copy()
    colar(tela, arquivo or m["arquivos"].get("carimbo"), (540, 540), 720, 720, None if arquivo else m["cores"]["fogo"])
    return tela


def jpeg(im: Image.Image, lado: int | None = None) -> bytes:
    if lado:
        im = im.copy()
        im.thumbnail((lado, lado * 2), Image.Resampling.LANCZOS)
    saida = io.BytesIO()
    im.convert("RGB").save(saida, "JPEG", quality=92, subsampling=0)
    return saida.getvalue()


def kit(m: dict) -> bytes:
    saida = io.BytesIO()
    with zipfile.ZipFile(saida, "w", zipfile.ZIP_STORED) as z:
        z.writestr("00_foto_do_perfil.jpg", jpeg(foto_do_perfil(m)))
        for i, x in enumerate(m["destaques"]):
            nome = re.sub(r"[^\w-]+", "_", x["nome"]).strip("_") or "destaque"
            z.writestr(f"{i + 1:02d}_destaque_{nome}.jpg", jpeg(capa_de_destaque(m, x["icone"])))
    return saida.getvalue()


def css(m: dict) -> bytes:
    """As cores da pessoa no proprio app, para quem escolher isso em Conta, desde que continue legivel."""
    c = m["cores"]
    if contraste(c["noite"], c["papel"]) < 9 or contraste(c["ouro"], "#1a1405") < 4.5:
        return b""
    def misturar(a, b, q):
        return "#%02x%02x%02x" % tuple(round(x * (1 - q) + y * q) for x, y in zip(rgb(a), rgb(b)))
    return (f":root{{color-scheme:dark;--forte:{c['ouro']};--noforte:#1a1405;--apagado:#1a1405;--bege:{misturar(c['noite'], c['papel'], .14)};--fraco:{misturar(c['noite'], c['papel'], .72)};"
            f"--fundo:{c['noite']};--painel:{misturar(c['noite'], c['papel'], .06)};--linha:{misturar(c['noite'], c['papel'], .2)};"
            f"--texto:{c['papel']};--ouro:{c['ouro']};--fogo:{c['fogo']}}}#topo{{border-top:2px solid var(--fogo)}}").encode()
