"""Efeitos que dao vida a uma foto parada. Sem IA e sem inventar imagem: tudo sai da propria foto.

Regra da casa: um efeito por Reel, e so quando combina com a frase. Zoom e deslize (ver mover) entram pouco e nunca sozinhos.
Cada efeito recebe a Cena e devolve uma funcao: segundo -> imagem. No fim de quase todos, a obra fica limpa e inteira.
"""
from __future__ import annotations

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter

PAPEL, MESA = (244, 239, 229), (38, 35, 33)
SUAVE, NITIDO = Image.Resampling.BILINEAR, Image.Resampling.LANCZOS


def vai(t: float, de: float, ate: float) -> float:
    """0 antes, 1 depois; comeca depressa e assenta devagar."""
    p = min(1.0, max(0.0, (t - de) / max(ate - de, 1e-6)))
    return 1 - (1 - p) ** 3


def recorte(im: Image.Image, tela: tuple[int, int], c=(.5, .5), l: float = 1.0) -> Image.Image:
    """Pedaco da foto que enche a tela, centrado em c. l: largura do pedaco (1 = o maior que cabe)."""
    larg = min(im.width, im.height * tela[0] / tela[1]) * l
    alt = larg * tela[1] / tela[0]
    x, y = min(max(c[0] * im.width - larg / 2, 0), im.width - larg), min(max(c[1] * im.height - alt / 2, 0), im.height - alt)
    return im.resize(tela, NITIDO, box=(x, y, x + larg, y + alt))


class Cena:
    """Uma foto, o tamanho da tela e onde estao a obra e os detalhes dela."""

    def __init__(self, im: Image.Image, tela: tuple[int, int], segundos: float, foco=(.5, .5), pontos=(), outra: Image.Image | None = None, semente: int = 1, vira: float | None = None):
        self.im, self.tela, self.segundos, self.foco, self.outra = im, tela, segundos, tuple(foco), outra
        self.pontos = [tuple(p) for p in pontos] or [self.foco]
        self.sorte = np.random.default_rng(semente)
        self.perto = .46                         # largura do pedaco no corte para um detalhe
        self.vira = vira                         # segundo da virada da musica: a revelacao cai nele

    def cheia(self) -> Image.Image:
        """A obra na tela toda. Foto deitada perderia as laterais: vira um cartao sobre ela mesma, escura e borrada."""
        im, (w, h) = self.im, self.tela
        if im.width / im.height <= 1.05 * max(w / h, 3 / 4):
            return recorte(im, self.tela, self.foco)
        fundo = recorte(im.resize((im.width // 8 or 1, im.height // 8 or 1), Image.Resampling.BOX), (w // 8, h // 8)).filter(ImageFilter.GaussianBlur(w / 120)).resize(self.tela, SUAVE)
        fundo = ImageEnhance.Brightness(fundo).enhance(.45)
        larg = round(w * .92)
        alt = min(round(larg * im.height / im.width), round(h * .8))
        fundo.paste(im.resize((larg, alt), NITIDO), ((w - larg) // 2, (h - alt) // 2))
        return fundo

    def onde(self, p) -> tuple[float, float]:
        """Um ponto da foto, na tela (vale para a foto que enche a tela)."""
        im, (w, h) = self.im, self.tela
        if im.width / im.height > 1.05 * max(w / h, 3 / 4):
            larg = w * .92
            alt = min(larg * im.height / im.width, h * .8)
            return (w - larg) / 2 + p[0] * larg, (h - alt) / 2 + p[1] * alt
        larg = min(im.width, im.height * w / h)
        alt = larg * h / w
        x, y = min(max(self.foco[0] * im.width - larg / 2, 0), im.width - larg), min(max(self.foco[1] * im.height - alt / 2, 0), im.height - alt)
        return min(max((p[0] * im.width - x) / larg, .12), .88) * w, min(max((p[1] * im.height - y) / alt, .15), .8) * h

    def nuvem(self, grao: int) -> np.ndarray:
        """Manchas suaves de 0 a 1, em um quarto do tamanho: a borda irregular da tinta e do lapis."""
        w, h = self.tela[0] // 4, self.tela[1] // 4
        a = Image.fromarray((self.sorte.random((max(2, h // grao), max(2, w // grao))) * 255).astype(np.uint8)).resize((w, h), Image.Resampling.BICUBIC)
        return np.asarray(a, np.float32) / 255

    def distancia(self, c: tuple[float, float]) -> np.ndarray:
        """0 em cima da obra, 1 no canto mais longe. Tambem em um quarto do tamanho."""
        y, x = np.mgrid[0:self.tela[1] // 4, 0:self.tela[0] // 4].astype(np.float32)
        d = np.hypot(x - c[0] / 4, y - c[1] / 4)
        return d / d.max()


def lapis(im: Image.Image) -> Image.Image:
    """O desenho por baixo da foto: so os tracos, em grafite sobre papel."""
    g = im.convert("L").filter(ImageFilter.MedianFilter(3))
    fundo = np.asarray(g.resize((g.width // 4, g.height // 4), Image.Resampling.BOX).filter(ImageFilter.GaussianBlur(3)).resize(g.size, SUAVE), np.float32)
    forca = np.clip((np.asarray(g, np.float32) + 6) / (fundo + 1), 0, 1) ** 2.6
    forca = np.clip((forca - .12) / .8, 0, 1)[..., None]
    return Image.fromarray((np.array(PAPEL, np.float32) * forca + np.array((46, 44, 48), np.float32) * (1 - forca)).astype(np.uint8))


def _mascara(ordem: np.ndarray, p: float, borda: float, tela: tuple[int, int]) -> Image.Image:
    """O que ja apareceu quando o efeito esta em p. ordem: quando cada ponto chega (0 a 1)."""
    return Image.fromarray((np.clip((p * (1 + borda) - ordem) / borda, 0, 1) * 255).astype(np.uint8)).resize(tela, SUAVE)


def _ordem(a: np.ndarray) -> np.ndarray:
    return (a - a.min()) / max(float(np.ptp(a)), 1e-6)


def traco(c: Cena):
    """A foto se desenha sozinha a lapis; depois a cor entra como tinta, a partir da obra."""
    cor = c.cheia()
    risco, papel = lapis(cor), Image.new("RGB", c.tela, PAPEL)
    y, x = np.mgrid[0:c.tela[1] // 4, 0:c.tela[0] // 4].astype(np.float32)
    vaivem = (x + y * .6) / (c.tela[0] / 4 * .22) % 1            # o lapis hachura em faixas inclinadas
    ordem = _ordem(c.distancia(c.onde(c.foco)) + .22 * vaivem + .15 * c.nuvem(10))
    tinta = _ordem(c.distancia(c.onde(c.foco)) + .5 * c.nuvem(26) + .12 * c.nuvem(6))
    a, b = .42 * c.segundos, .84 * c.segundos                     # risca ate a, pinta de comeca ate b
    comeca = a
    if c.vira:
        a, comeca, b = .8 * c.vira, c.vira, min(c.vira + .9, c.segundos * .97)

    def quadro(t: float) -> Image.Image:
        if t < a:
            return Image.composite(risco, papel, _mascara(ordem, .12 + .88 * (t / a) ** .8, .10, c.tela))      # ja abre com traco na tela
        p = min(1.0, max(0.0, (t - comeca) / (b - comeca)))
        return cor if p >= 1 else Image.composite(cor, risco, _mascara(tinta, p * p * (3 - 2 * p), .06, c.tela))
    return quadro


def lanterna(c: Cena):
    """Tudo escuro: uma luz passeia pelos detalhes e, no fim, acende tudo."""
    cor = c.cheia()
    escuro = ImageEnhance.Brightness(cor).enhance(.07)
    raio = round(c.tela[0] * .27)
    luz = Image.new("L", (raio * 2, raio * 2))
    ImageDraw.Draw(luz).ellipse((raio * .16, raio * .16, raio * 1.84, raio * 1.84), fill=255)
    luz = luz.filter(ImageFilter.GaussianBlur(raio * .09))
    caminho = [c.onde(p) for p in c.pontos] + [c.onde(c.foco)]
    if len(caminho) < 3:
        x, y = caminho[-1]
        caminho = [(x - raio * .7, y - raio), (x + raio * .7, y), (x, y + raio * .5)]
    acende = c.vira or c.segundos * .7

    def quadro(t: float) -> Image.Image:
        if t >= acende:
            p = vai(t, acende, acende + .18)
            return cor if p >= 1 else Image.blend(escuro, cor, p)
        q = t / acende * (len(caminho) - 1)
        k = min(int(q), len(caminho) - 2)
        s = q - k
        s = s * s * (3 - 2 * s)
        x, y = (round(caminho[k][i] + (caminho[k + 1][i] - caminho[k][i]) * s) for i in (0, 1))
        m = Image.new("L", c.tela)
        m.paste(luz, (x - raio, y - raio))
        return Image.composite(cor, escuro, m)
    return quadro


def lupa(c: Cena):
    """A foto fica inteira e parada; uma lupa passa por cima mostrando o traco de perto."""
    cor, raio = c.cheia(), round(c.tela[0] * .25)
    base = ImageEnhance.Brightness(cor).enhance(.72)
    grande = cor.resize((c.tela[0] * 2, c.tela[1] * 2), Image.Resampling.BICUBIC)
    m = Image.new("L", (raio * 2, raio * 2))
    ImageDraw.Draw(m).ellipse((0, 0, raio * 2 - 1, raio * 2 - 1), fill=255)
    sombra = Image.new("L", (raio * 3, raio * 3))
    ImageDraw.Draw(sombra).ellipse((raio * .5, raio * .58, raio * 2.5, raio * 2.58), fill=170)
    sombra = sombra.filter(ImageFilter.GaussianBlur(raio * .12))
    pts = [c.onde(p) for p in c.pontos]
    if len(pts) < 2:
        pts += [(c.tela[0] * .32, pts[0][1] + raio * .8), (c.tela[0] * .66, pts[0][1] - raio * .5)]
    solta_em = c.vira or c.segundos * .86
    vez = solta_em / len(pts)

    def quadro(t: float) -> Image.Image:
        solta = vai(t, solta_em, solta_em + min(.4, c.segundos * .1))
        if solta >= 1:
            return cor
        k = min(int(t / vez), len(pts) - 1)
        de = pts[k - 1] if k else (pts[0][0], -raio)
        s = vai(t - k * vez, 0, min(.45, vez * .6))              # para em cada detalhe, para dar tempo de olhar
        x, y = (round(de[i] + (pts[k][i] - de[i]) * s) for i in (0, 1))
        y = round(y + solta * (c.tela[1] + raio - y))
        saida = Image.blend(base, cor, solta) if solta else base.copy()
        saida.paste((0, 0, 0), (x - raio * 3 // 2, y - raio * 3 // 2), sombra)
        saida.paste(grande.crop((2 * x - raio, 2 * y - raio, 2 * x + raio, 2 * y + raio)), (x - raio, y - raio), m)
        ImageDraw.Draw(saida).ellipse((x - raio, y - raio, x + raio, y + raio), outline="white", width=max(3, raio // 28))
        return saida
    return quadro


def mosaico(c: Cena):
    """Ladrilhos viram um a um, como placa de aeroporto. Do outro lado: a outra foto, ou o desenho a lapis desta."""
    cor = c.cheia()
    verso = Cena(c.outra, c.tela, 1).cheia() if c.outra else lapis(cor)
    colunas, linhas = 4, 7
    xs, ys = [round(c.tela[0] * k / colunas) for k in range(colunas + 1)], [round(c.tela[1] * k / linhas) for k in range(linhas + 1)]
    fim, volta = c.segundos * .8, .34
    pecas = []
    for j in range(linhas):
        for i in range(colunas):
            quando = .3 * c.segundos * .2 + (fim - volta - .06 * c.segundos) * ((i / colunas + j / linhas) / 2 * .75 + .25 * float(c.sorte.random()))
            pecas.append(((xs[i], ys[j], xs[i + 1], ys[j + 1]), quando))

    def quadro(t: float) -> Image.Image:
        if t >= fim:
            return cor
        saida = verso.copy()
        for q, quando in pecas:
            p = (t - quando) / volta
            if p <= 0:
                continue
            if p >= 1:
                saida.paste(cor.crop(q), q[:2])
                continue
            w, h, aberto = q[2] - q[0], q[3] - q[1], abs(np.cos(np.pi * p))
            lado = (cor if p > .5 else verso).crop(q).resize((w, max(1, round(h * aberto))), SUAVE)
            saida.paste((18, 17, 17), q)
            saida.paste(ImageEnhance.Brightness(lado).enhance(.55 + .45 * aberto), (q[0], q[1] + (h - lado.height) // 2))
        return saida
    return quadro


def tiras(c: Cena):
    """A foto chega cortada em tiras, uma de cima e outra de baixo, e se encaixa."""
    cor, n = c.cheia(), 5
    fundo = lapis(cor)
    xs = [round(c.tela[0] * k / n) for k in range(n + 1)]
    passo = min(.16, c.segundos * .1)

    def quadro(t: float) -> Image.Image:
        if t >= passo * n + .4:
            return cor
        saida = fundo.copy()
        for k in range(n):
            p = vai(t, k * passo, k * passo + .4)
            if p > 0:
                y = round((1 - p) * c.tela[1] * (-1 if k % 2 else 1))
                saida.paste(cor.crop((xs[k], 0, xs[k + 1], c.tela[1])), (xs[k], y))
                if p < .995:
                    ImageDraw.Draw(saida).line((xs[k], 0, xs[k], c.tela[1]), fill="white", width=4)
        return saida
    return quadro


def fotos_na_mesa(c: Cena):
    """Fotos impressas caem uma sobre a outra na mesa: os detalhes primeiro, a obra inteira por ultimo."""
    w, h = c.tela
    grao = Image.fromarray((c.sorte.normal(0, 5, (h // 2, w // 2)) + 128).clip(0, 255).astype(np.uint8)).resize(c.tela, SUAVE)
    mesa = ImageChops.add(Image.new("RGB", c.tela, MESA), Image.merge("RGB", [grao] * 3), 1, -128)
    lista = []
    if c.outra:
        lista.append(recorte(c.outra, (round(w * .60), round(w * .75))))
    for p in c.pontos[:3 - len(lista)]:
        lista.append(recorte(c.im, (round(w * .56), round(w * .70)), p, .55))
    alt = min(round(w * .78 * c.im.height / c.im.width), round(h * .64))
    lista.append(recorte(c.im, (round(w * .78), alt), c.foco))
    lugares = [(.33, .27, -9), (.68, .42, 7), (.34, .68, -5)][:len(lista) - 1] + [(.5, .49, 2.5)]
    prontas = []
    for foto, (x, y, giro) in zip(lista, lugares):
        m = round(w * .028)
        cartao = Image.new("RGBA", (foto.width + 2 * m, foto.height + round(m * 4.6)), (250, 248, 243, 255))
        cartao.paste(foto, (m, m))
        folga = m * 2
        cheio = Image.new("RGBA", (cartao.width + 2 * folga, cartao.height + 2 * folga))
        cheio.paste(cartao, (folga, folga))
        cheio = cheio.rotate(giro, Image.Resampling.BICUBIC, expand=True)
        sombra = cheio.getchannel("A").filter(ImageFilter.GaussianBlur(m * .7)).point(lambda v: v * .55)
        prontas.append((cheio, sombra, round(x * w - cheio.width / 2), round(y * h - cheio.height / 2), m))
    # a ultima chega cedo: a obra inteira precisa de tempo na tela
    horas = [(c.vira or .62 * c.segundos) * k / max(1, len(prontas) - 1) for k in range(len(prontas))]
    montes = [mesa]
    for cheio, sombra, x, y, m in prontas:
        monte = montes[-1].copy()
        monte.paste((0, 0, 0), (x + m // 3, y + m // 2), sombra)
        monte.paste(cheio, (x, y), cheio)
        montes.append(monte)

    def quadro(t: float) -> Image.Image:
        k = max(i for i, q in enumerate(horas) if q <= t + 1e-9)
        p = vai(t, horas[k], horas[k] + .24)
        if p >= .995:
            return montes[k + 1]
        cheio, sombra, x, y, m = prontas[k]
        cai, saida = 1 + .45 * (1 - p), montes[k].copy()
        tam = round(cheio.width * cai), round(cheio.height * cai)
        x, y = x - (tam[0] - cheio.width) // 2, y - (tam[1] - cheio.height) // 2
        longe = round(m * (.4 + 5 * (1 - p)))                     # quanto mais alta, mais longe a sombra
        saida.paste((0, 0, 0), (x + longe, y + longe), sombra.resize(tam, SUAVE).point(lambda v: v * (.35 + .65 * p)))
        grande = cheio.resize(tam, SUAVE)
        saida.paste(grande, (x, y), grande)
        return saida
    return quadro


def rasgo(c: Cena):
    """Uma folha com o desenho rasga ao meio e a obra aparece atras."""
    cor = c.cheia()
    folha = Cena(c.outra, c.tela, 1).cheia() if c.outra else lapis(cor)
    w, h = c.tela
    n = 46
    passeio = np.cumsum(c.sorte.normal(0, 1, n))
    meio = w * .5 + (passeio - np.linspace(passeio[0], passeio[-1], n)) * w * .012 + c.sorte.normal(0, w * .007, n)
    ys = np.linspace(-10, h + 10, n)
    fibra = w * .016 + c.sorte.random(n) * w * .014
    linha, dentro_e, dentro_d = ([(float(a), float(b)) for a, b in zip(meio + d, ys)] for d in (0, -fibra, fibra))
    lados = []
    for borda, dentro, canto in ((linha, dentro_e, 0), (linha, dentro_d, w)):
        fora, limpo = Image.new("L", c.tela), Image.new("L", c.tela)
        ImageDraw.Draw(fora).polygon([(canto, -10), *borda, (canto, h + 10)], fill=255)
        ImageDraw.Draw(limpo).polygon([(canto, -10), *dentro, (canto, h + 10)], fill=255)
        lado = Image.new("RGB", c.tela, (252, 250, 246))
        lado.paste(folha, (0, 0), limpo)                          # a fibra branca do papel fica na beirada
        lados.append((lado, fora, fora.resize((w // 4, h // 4)).filter(ImageFilter.GaussianBlur(w / 160)).resize(c.tela, SUAVE).point(lambda v: v * .6)))
    comeca, termina = c.segundos * .22, c.segundos * .22 + min(.9, c.segundos * .4)

    def quadro(t: float) -> Image.Image:
        if t <= comeca:
            return folha
        p = min(1.0, (t - comeca) / (termina - comeca))
        if p >= 1:
            return cor
        abre, saida = round(w * .62 * p ** 1.8 + w * .015 * min(1, p * 8)), cor.copy()
        for (lado, m, sombra), s in zip(lados, (-1, 1)):
            saida.paste((0, 0, 0), (s * (abre - w // 60), w // 90), sombra)
            saida.paste(lado, (s * abre, 0), m)
        return saida
    return quadro


def quadrinhos(c: Cena):
    """Pagina de gibi: os detalhes entram quadro a quadro, e o ultimo mostra a obra inteira."""
    w, h = c.tela
    g = round(w * .022)
    cima, baixo = round(h * .30), round(h * .30) + g
    caixas = [(g, g, round(w * .56), cima), (round(w * .56) + g, g, w - g, cima), (g, baixo, w - g, h - g)]
    pts = (c.pontos * 2)[:2]
    if len(c.pontos) < 2:
        pts = [(max(0, c.foco[0] - .12), max(0, c.foco[1] - .12)), (min(1, c.foco[0] + .12), min(1, c.foco[1] + .12))]
    partes = [recorte(c.im, (q[2] - q[0], q[3] - q[1]), p, l) for q, p, l in zip(caixas, [*pts, c.foco], (.42, .38, 1))]
    horas = [0, c.vira / 2, c.vira] if c.vira else [0, .2 * c.segundos, .4 * c.segundos]
    pagina = Image.new("RGB", c.tela, (250, 248, 243))
    for q, parte in zip(caixas, partes):                          # o rascunho da pagina ja esta la; a cor chega por cima
        pagina.paste(Image.blend(lapis(parte), Image.new("RGB", parte.size, (250, 248, 243)), .45), q[:2])

    def quadro(t: float) -> Image.Image:
        saida = pagina.copy()
        d = ImageDraw.Draw(saida)
        for k, (q, parte, hora) in enumerate(zip(caixas, partes, horas)):
            p = vai(t, hora, hora + .22)
            if t < hora:
                continue
            dx = round((1 - p) * w * (-1 if k % 2 == 0 else 1)) if k < 2 else 0
            dy = round((1 - p) * h * .8) if k == 2 else 0
            saida.paste(parte, (q[0] + dx, q[1] + dy))
            d.rectangle((q[0] + dx, q[1] + dy, q[2] + dx, q[3] + dy), outline=(20, 19, 19), width=max(3, g // 4))
        return saida
    return quadro


def parada(c: Cena):
    cor = c.cheia()
    return lambda t: cor


def detalhe(c: Cena):
    """Corte seco para um pedaco bem de perto, parado."""
    perto = recorte(c.im, c.tela, c.pontos[0], c.perto)
    return lambda t: perto


def cortina(c: Cena):
    """Uma linha atravessa a tela e troca uma imagem pela outra."""
    cor, w = c.cheia(), c.tela[0]
    antes = Cena(c.outra, c.tela, 1).cheia() if c.outra else lapis(cor)

    def quadro(t: float) -> Image.Image:
        x, saida = round(w * (1 - np.cos(np.pi * min(1, t / c.segundos))) / 2), antes.copy()
        saida.paste(cor.crop((0, 0, x, c.tela[1])), (0, 0))
        if 0 < x < w:
            saida.paste("white", (max(0, x - 5), 0, min(w, x + 5), c.tela[1]))
        return saida
    return quadro


def mover(im: Image.Image, cam: dict, p: float, tela: tuple[int, int]) -> Image.Image:
    """Camera: zoom e deslize por cima do quadro pronto. p: 0 no comeco da cena, 1 no fim."""
    z, x, y = (cam[k + "1"] + (cam[k + "2"] - cam[k + "1"]) * p for k in "zxy")
    w, h = im.width / z, im.height / z
    a, b = (im.width - w) * x, (im.height - h) * y
    return im.resize(tela, SUAVE, box=(a, b, a + w, b + h))


EFEITOS = {"traco": traco, "lanterna": lanterna, "lupa": lupa, "mosaico": mosaico, "tiras": tiras, "mesa": fotos_na_mesa, "rasgo": rasgo,
           "quadrinhos": quadrinhos, "cortina": cortina, "parada": parada, "detalhe": detalhe}
NOMES = {"traco": "Desenho que vira cor", "lanterna": "Lanterna", "lupa": "Lupa", "mosaico": "Ladrilhos", "tiras": "Tiras que encaixam",
         "mesa": "Fotos na mesa", "rasgo": "Papel rasgado", "quadrinhos": "Gibi", "cortina": "Linha que troca", "parada": "Sem efeito", "detalhe": "Detalhe de perto"}
MINIMO = {"traco": 2.4, "lanterna": 2.0, "lupa": 2.2, "mosaico": 1.8, "tiras": 1.3, "mesa": 2.2, "rasgo": 1.4, "quadrinhos": 1.5}      # segundos para dar tempo de ver
