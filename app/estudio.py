"""Estudio: opcoes de edicao, textos, letreiros e combinacoes prontas."""
from __future__ import annotations

import io
from collections import Counter
from datetime import datetime
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

FONTES = Path(__file__).resolve().parent / "fontes"
# arquivo, nome, tamanho, cor, contorno, tudo maiusculo
LETRAS = {
    "impacto": ("Anton-Regular.ttf", "Impacto", 128, "#ffffff", 10, True),
    "manga": ("Bangers-Regular.ttf", "Mangá", 140, "#ffd23f", 12, True),
    "gotico": ("PirataOne-Regular.ttf", "Gótica", 150, "#ffffff", 8, False),
    "limpo": ("Poppins-Bold.ttf", "Limpa", 74, "#111111", 0, False),
    "mao": ("GochiHand-Regular.ttf", "Bilhete", 128, "#ffffff", 9, False),
    "grafite": ("SedgwickAve-Regular.ttf", "Grafite", 124, "#ffffff", 10, False),
    "oriental": ("Shojumaru-Regular.ttf", "Oriental", 96, "#ffffff", 9, False),
    "rocker": ("NewRocker-Regular.ttf", "Rocker", 118, "#ffffff", 9, False),
    "cartaz": ("BebasNeue-Regular.ttf", "Cartaz", 140, "#ffffff", 8, True),
    "revista": ("AbrilFatface-Regular.ttf", "Revista", 104, "#ffffff", 6, False),
    "cursiva": ("Pacifico-Regular.ttf", "Cursiva", 104, "#ffffff", 8, False),
    "terror": ("Creepster-Regular.ttf", "Terror", 138, "#ff4b3e", 10, False),
    "tinta": ("RubikWetPaint-Regular.ttf", "Tinta escorrendo", 104, "#ffffff", 8, False),
    "falha": ("RubikGlitch-Regular.ttf", "Falha digital", 100, "#ffffff", 7, False),
    "pixel": ("PressStart2P-Regular.ttf", "Videogame", 62, "#ffffff", 8, False),
    "gravura": ("IMFellEnglishSC.ttf", "Gravura", 116, "#ffffff", 6, False),
    "classica": ("CormorantSC-Bold.ttf", "Clássica", 116, "#ffffff", 6, False),
    "medieval": ("Almendra-Bold.ttf", "Medieval", 122, "#ffffff", 8, False),
    "pincel": ("ProtestRevolution.ttf", "Pincel seco", 142, "#ffffff", 8, True),
    "neon": ("Monoton-Regular.ttf", "Neon", 112, "#ff7ada", 2, True),
}
CORES = {"auto": None, "branco": "#ffffff", "preto": "#111111", "amarelo": "#ffd23f", "vermelho": "#ff4b3e",
         "roxo": "#b48cff", "verde": "#6fe39a"}
LUGARES = {"topo": 470, "meio": 960, "baixo": 1300, "legenda": 1490}   # longe dos botoes do Instagram e do TikTok
# Cada ajuste vai de -100 a 100 (vinheta: 0 a 100).
AJUSTES = {"brilho": "Brilho", "contraste": "Contraste", "cor": "Cor", "calor": "Frio ou quente",
           "desbote": "Desbotado", "vinheta": "Bordas escuras"}
VISUAIS = {
    "natural": ("Natural", {}),
    "forte": ("Cor forte", {"contraste": 35, "cor": 40}),
    "pb": ("Preto e branco", {"contraste": 35, "cor": -100}),
    "tinta": ("Destaca o traço", {"contraste": 70, "brilho": 12}),
    "filme": ("Filme antigo", {"desbote": 45, "calor": 30, "cor": -20, "vinheta": 45}),
    "noite": ("Madrugada", {"brilho": -15, "contraste": 40, "calor": -45, "vinheta": 65}),
    "quente": ("Fim de tarde", {"calor": 55, "cor": 15, "contraste": 10}),
    "frio": ("Estúdio frio", {"calor": -45, "contraste": 20, "cor": -15}),
    "desbotado": ("Suave", {"desbote": 60, "brilho": 10, "cor": -15}),
}
OPCOES = {
    "visual": {k: v[0] for k, v in VISUAIS.items()},
    "transicao": {"seco": "Corte seco", "flash": "Flash branco", "escuro": "Pisca escuro"},
    "velocidade": {"normal": "Normal", "lenta": "Câmera lenta", "rapida": "Acelerada"},
    "modelo": {"historia": "Começo, meio e fim", "resultado_primeiro": "Melhor parte primeiro",
               "so_resultado": "Só a melhor parte"},
    "ritmo": {"calmo": "Calmo", "medio": "Médio", "rapido": "Rápido"},
    "estilo": {k: v[1] for k, v in LETRAS.items()},
    "cor_texto": {"auto": "Automática", "branco": "Branco", "preto": "Preto", "amarelo": "Amarelo",
                  "vermelho": "Vermelho", "roxo": "Roxo", "verde": "Verde"},
    "lugar": {"topo": "Em cima", "meio": "No meio", "baixo": "Embaixo"},
    "quando": {"inicio": "Só no começo", "tudo": "O tempo todo", "fim": "Só no final"},
}
MARCAS = {"humor": "Engraçado", "ousado": "Ousado", "misterio": "Deu curiosidade", "emocao": "Emocionou",
          "arte": "Arte bonita", "musica": "Música", "edicao": "Edição", "gravar": "Quero gravar assim",
          "aleatorio": "Sem sentido"}
SINAIS = set(" \n.,!?…:;'\"“”‘’()-–—+%&/#@$ªº°")
LIMITE_TEXTO = 80
LUGAR_DA_MODA = 4   # quinta da fila: aparece, mas nao toma conta. Moda passa.

# Pecas que combinam entre si. "Me surpreenda" escolhe daqui; nao sorteia opcao por opcao.
# Nada aqui tira a cor da obra (pedido do dono em 26/12/2026). Preto e branco existe, mas so a pessoa liga, na aba Criar.
COMBINACOES = [
    {"nome": "Crônica da madrugada", "tons": ["real", "humor"], "estilo": "mao", "visual": "noite", "ritmo": "medio",
     "modelo": "historia", "lugar": "baixo", "quando": "fim",
     "porque": "Letra de bilhete e cor fria deixam com cara de relato seu. A frase espera {obra} aparecer."},
    {"nome": "Página de mangá", "tons": ["humor", "ousado"], "estilo": "manga", "visual": "forte", "ritmo": "rapido",
     "modelo": "resultado_primeiro", "transicao": "flash", "lugar": "topo", "quando": "inicio",
     "porque": "Cor forte, letra de quadrinho e flash no corte lembram páginas virando."},
    {"nome": "Rolo de filme", "tons": ["emocao", "real"], "estilo": "revista", "visual": "filme", "ritmo": "calmo",
     "modelo": "historia", "transicao": "escuro", "lugar": "baixo", "quando": "fim",
     "porque": "Cortes longos e cor de filme antigo pedem um texto com sentimento."},
    {"nome": "Cartaz de rua", "tons": ["ousado"], "estilo": "cartaz", "visual": "tinta", "ritmo": "rapido",
     "modelo": "resultado_primeiro", "lugar": "meio", "quando": "inicio",
     "porque": "Traço em destaque, letra grande e corte rápido: feito para parar o dedo."},
    {"nome": "Gótica lenta", "tons": ["misterio", "emocao"], "estilo": "gotico", "visual": "noite", "ritmo": "calmo",
     "modelo": "so_resultado", "velocidade": "lenta", "transicao": "escuro", "lugar": "meio", "quando": "fim",
     "porque": "Mostra {obra} devagar e só entrega a frase no final."},
    {"nome": "Conversa de grupo", "tons": ["humor"], "estilo": "limpo", "visual": "natural", "ritmo": "medio",
     "modelo": "historia", "lugar": "topo", "quando": "tudo",
     "porque": "Imagem sem filtro e texto simples: a graça fica na frase."},
    {"nome": "Muro grafitado", "tons": ["ousado", "humor"], "estilo": "grafite", "visual": "forte", "ritmo": "rapido",
     "modelo": "so_resultado", "transicao": "flash", "lugar": "baixo", "quando": "inicio",
     "porque": "Cor forte e letra de spray combinam com ritmo acelerado."},
    {"nome": "Só a linha", "tons": ["arte", "misterio"], "estilo": "limpo", "visual": "tinta", "ritmo": "calmo",
     "modelo": "so_resultado", "lugar": "baixo", "quando": "inicio",
     "porque": "Mais contraste e pouca letra levam o olho direto para o traço."},
    {"nome": "Templo", "tons": ["arte", "real"], "estilo": "oriental", "visual": "quente", "ritmo": "medio",
     "modelo": "resultado_primeiro", "transicao": "escuro", "lugar": "topo", "quando": "inicio",
     "porque": "Letra de pincel e luz quente seguem o seu lado oriental."},
    {"nome": "Lambe-lambe", "tons": ["ousado", "humor"], "estilo": "pincel", "visual": "natural", "ritmo": "rapido",
     "modelo": "resultado_primeiro", "transicao": "flash", "lugar": "meio", "quando": "inicio",
     "porque": "Pincelada grossa por cima da imagem, como cartaz colado no poste."},
    {"nome": "Dragão no entardecer", "tons": ["arte", "ousado"], "estilo": "pincel", "visual": "quente", "ritmo": "medio",
     "modelo": "resultado_primeiro", "transicao": "escuro", "lugar": "baixo", "quando": "inicio",
     "porque": "Mostra {obra} primeiro, com luz quente e letra feita no pincel."},
    {"nome": "Show de rock", "tons": ["ousado"], "estilo": "rocker", "visual": "tinta", "ritmo": "rapido",
     "modelo": "resultado_primeiro", "transicao": "flash", "lugar": "topo", "quando": "inicio",
     "porque": "Letra de banda, traço forte e corte na batida."},
    {"nome": "Gravura antiga", "tons": ["arte", "emocao"], "estilo": "gravura", "visual": "desbotado", "ritmo": "medio",
     "modelo": "resultado_primeiro", "lugar": "baixo", "quando": "inicio",
     "porque": "Cor suave e letra de livro velho, como uma gravura impressa."},
    {"nome": "Luz de neon", "tons": ["ousado", "misterio"], "estilo": "neon", "visual": "noite", "ritmo": "rapido",
     "modelo": "so_resultado", "transicao": "flash", "lugar": "meio", "quando": "inicio",
     "porque": "Fundo escuro e letra acesa, com cara de fachada de estúdio à noite."},
    {"nome": "Filme B", "tons": ["humor", "misterio"], "estilo": "terror", "visual": "forte", "ritmo": "rapido",
     "modelo": "so_resultado", "transicao": "escuro", "lugar": "topo", "quando": "inicio",
     "porque": "Letra de terror com frase leve: o contraste é a piada."},
    {"nome": "Tinta fresca", "tons": ["arte", "humor"], "estilo": "tinta", "visual": "forte", "ritmo": "medio",
     "modelo": "historia", "transicao": "flash", "lugar": "meio", "quando": "fim",
     "porque": "Do começo ao resultado. A frase escorre só quando {obra} aparece."},
    {"nome": "Capa de disco", "tons": ["emocao", "arte"], "estilo": "classica", "visual": "natural", "ritmo": "medio",
     "modelo": "resultado_primeiro", "transicao": "escuro", "lugar": "topo", "quando": "inicio",
     "porque": "Cor natural e letra elegante: {obra} é a capa."},
    {"nome": "Revelação", "tons": ["misterio", "real"], "estilo": "impacto", "visual": "frio", "ritmo": "rapido",
     "modelo": "historia", "transicao": "flash", "lugar": "baixo", "quando": "fim",
     "porque": "Segura a curiosidade com cortes rápidos e entrega a frase junto com o resultado."},
    {"nome": "Cartão de bom dia", "tons": ["aleatorio"], "estilo": "cursiva", "visual": "desbotado", "ritmo": "calmo",
     "modelo": "so_resultado", "lugar": "meio", "quando": "inicio",
     "porque": "Letra fofa e imagem suave com uma frase sem sentido: a graça é não explicar."},
    {"nome": "Interferência", "tons": ["aleatorio"], "estilo": "falha", "visual": "frio", "ritmo": "rapido",
     "modelo": "resultado_primeiro", "transicao": "flash", "lugar": "topo", "quando": "inicio",
     "porque": "Parece um sinal de TV invadido. Humor aleatório que não envelhece."},
    # So aparecem enquanto existir uma moda viva (ver "modas" no arquivo do nicho).
    {"nome": "Missão cumprida", "tons": ["moda"], "estilo": "pixel", "visual": "forte", "ritmo": "rapido",
     "modelo": "resultado_primeiro", "transicao": "flash", "lugar": "topo", "quando": "inicio",
     "porque": "Aproveita uma moda de agora, com letra de videogame. Moda passa: se gostar, poste logo."},
    {"nome": "Assunto do dia", "tons": ["moda"], "estilo": "cartaz", "visual": "quente", "ritmo": "rapido",
     "modelo": "so_resultado", "transicao": "seco", "lugar": "baixo", "quando": "inicio",
     "porque": "A frase entra no assunto que está todo mundo comentando. Moda passa: se gostar, poste logo."},
]


def limpar_texto(texto: str) -> str:
    linhas = [" ".join(x.split()) for x in str(texto or "").split("\n")]
    texto = "\n".join(x for x in linhas if x)
    if len(texto) > LIMITE_TEXTO or texto.count("\n") > 3:
        raise ValueError(f"Use no máximo {LIMITE_TEXTO} letras e 4 linhas no texto.")
    if any(not (c in SINAIS or (c.isalnum() and ord(c) < 0x180)) for c in texto):
        raise ValueError("Ainda não consigo escrever emoji ou esse símbolo.")
    return texto


def numero(valor, menor: int, maior: int, padrao: int) -> int:
    if valor is None:
        return padrao
    if isinstance(valor, bool) or not isinstance(valor, (int, float)) or not menor <= valor <= maior:
        raise ValueError("Ajuste fora do limite.")
    return round(valor)


def validar(d: dict) -> dict:
    """Escolhas do estudio, sem nada que o sistema nao conheca. O que faltar usa a primeira opcao."""
    saida = {}
    for chave, opcoes in OPCOES.items():
        valor = d.get(chave, next(iter(opcoes)))
        if not isinstance(valor, str) or valor not in opcoes:
            raise ValueError("Opção desconhecida: " + chave)
        saida[chave] = valor
    base, mudou = VISUAIS[saida["visual"]][1], d.get("ajustes") or {}
    if not isinstance(mudou, dict) or set(mudou) - set(AJUSTES):
        raise ValueError("Ajuste desconhecido.")
    saida["ajustes"] = {k: numero(mudou.get(k), 0 if k == "vinheta" else -100, 100, base.get(k, 0)) for k in AJUSTES}
    saida["zoom"] = numero(d.get("zoom"), 100, 180, 100)
    saida["tamanho"] = numero(d.get("tamanho"), 60, 140, 100)
    return {**saida, "texto": limpar_texto(d.get("texto", ""))}


def matrizes(ajustes: dict) -> list[list[float]]:
    """Duas matrizes de cor 4x5. A amostra (SVG) e o video final (ffmpeg) usam os mesmos numeros."""
    a = {k: ajustes.get(k, 0) / 100 for k in AJUSTES}
    s = 1 + a["cor"] * (0.7 if a["cor"] > 0 else 1)
    ganho = (1 + 0.2 * a["calor"], 1.0, 1 - 0.2 * a["calor"])
    luma = (0.2126, 0.7152, 0.0722)
    primeira = [ganho[i] * ((1 - s) * luma[j] + (s if i == j else 0)) if j < 3 else 0.0
                for i in range(3) for j in range(5)]
    f = max(a["desbote"], -0.5)
    c = (1 + 0.5 * a["contraste"]) * (1 - 0.3 * f)
    soma = 0.5 - 0.5 * c + 0.25 * a["brilho"] + 0.05 * f
    segunda = [c if i == j else soma if j == 4 else 0.0 for i in range(3) for j in range(5)]
    return [[round(x, 4) for x in m] + [0, 0, 0, 1, 0] for m in (primeira, segunda)]


def filtro_de_cor(ajustes: dict) -> str:
    if not any(ajustes.get(k) for k in AJUSTES if k != "vinheta"):
        return ""
    partes = []
    for m in matrizes(ajustes):
        # coluna 'a' multiplica a transparencia, que vale 1: serve para somar uma constante
        partes.append("colorchannelmixer=" + ":".join(
            f"{'rgb'[i]}{c}={m[i * 5 + j]}" for i in range(3) for c, j in (("r", 0), ("g", 1), ("b", 2), ("a", 4))))
    return ",format=rgba," + ",".join(partes) + ",scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"


def quebrar(texto: str, fonte, largura: int) -> list[str]:
    linhas = []
    for pedaco in texto.split("\n"):
        linhas.append("")
        for palavra in pedaco.split():
            tentativa = (linhas[-1] + " " + palavra).strip()
            if fonte.getlength(tentativa) <= largura or not linhas[-1]:
                linhas[-1] = tentativa
            else:
                linhas.append(palavra)
    return linhas


def png(tela: Image.Image) -> bytes:
    saida = io.BytesIO()
    tela.save(saida, "PNG", compress_level=3)
    return saida.getvalue()


@lru_cache(maxsize=48)
def imagem_do_texto(texto: str, estilo: str, lugar: str | int, cor: str = "auto", tamanho: int = 100, partes: int = 0) -> bytes:
    """PNG transparente 1080x1920. A amostra e o video final usam esta mesma imagem.

    partes > 0: so aparecem as primeiras frases, no lugar que terao com o texto todo; da segunda em diante, em destaque.
    """
    arquivo, _, corpo, padrao, contorno, maiusculo = LETRAS[estilo]
    corpo = round(corpo * tamanho / 100)
    texto = texto.upper() if maiusculo else texto
    while True:
        fonte = ImageFont.truetype(str(FONTES / arquivo), corpo)
        frases = [quebrar(x, fonte, 840) for x in texto.split("\n")]
        linhas = [x for f in frases for x in f]
        if corpo <= 34 or (len(linhas) <= 5 and all(fonte.getlength(x) <= 840 for x in linhas)):
            break
        corpo -= 5
    tela = Image.new("RGBA", (1080, 1920))
    lapis = ImageDraw.Draw(tela)
    passo = round(corpo * (1.55 if estilo in ("limpo", "pixel") else 1.2))
    y = LUGARES.get(lugar, lugar) - passo * (len(linhas) - 1) / 2
    normal = CORES[cor] or padrao
    destaque = {"#ffd23f": "#ffffff", "#111111": "#111111"}.get(normal, "#ffd23f")
    for n, linha in ((n, x) for n, f in enumerate(frases) for x in f):
        if partes and n >= partes:
            break
        tinta = destaque if partes and n else normal
        if estilo == "limpo":
            meia = fonte.getlength(linha) / 2 + 28
            lapis.rounded_rectangle((540 - meia, y - passo / 2 + 2, 540 + meia, y + passo / 2 - 2), 18,
                                    fill="#ffffff" if tinta == "#111111" else "#111111")
        lapis.text((540, y), linha, font=fonte, fill=tinta, anchor="mm", stroke_width=contorno,
                   stroke_fill="#ffffff" if cor == "preto" else "#000000")
        y += passo
    return png(tela)


def _paragrafo(lapis, texto: str, corpo: int, largura: int, linhas: int, letra: str = "limpo"):
    """A maior letra em que o texto cabe na largura e no numero de linhas."""
    while True:
        fonte = ImageFont.truetype(str(FONTES / LETRAS[letra][0]), corpo)
        saida = quebrar(texto, fonte, largura)
        if corpo <= 30 or (len(saida) <= linhas and all(fonte.getlength(x) <= largura for x in saida)):
            return fonte, saida
        corpo -= 3


MOLDURA = (1080, 1344, 440)   # largura, altura e topo da imagem no formato de meme


def letreiro(x: dict, estilo: str = "cartaz") -> Image.Image:
    """Um elemento escrito sobre o video: frase, data de camera, caixinha de pergunta, meme ou selo."""
    tipo = x.get("tipo", "frase")
    if tipo == "frase":
        return Image.open(io.BytesIO(imagem_do_texto(x["texto"], x.get("estilo", estilo), x.get("lugar", "topo"), x.get("cor", "auto"), x.get("tamanho", 100), x.get("partes", 0))))
    tela = Image.new("RGBA", (1080, 1920))
    lapis = ImageDraw.Draw(tela)
    if tipo == "camera":          # data e hora de verdade, como nas filmadoras antigas
        fonte = ImageFont.truetype(str(FONTES / LETRAS["pixel"][0]), 38)
        lapis.ellipse((70, 262, 102, 294), fill="#ff3b30", outline="#000000", width=3)
        lapis.text((122, 278), "REC", font=fonte, fill="#ffffff", anchor="lm", stroke_width=5, stroke_fill="#000000")
        for n, linha in enumerate(x["texto"].split("\n")):
            lapis.text((70, 1330 + 62 * n), linha, font=fonte, fill="#ffffff", anchor="lm", stroke_width=5, stroke_fill="#000000")
    elif tipo == "pergunta":      # caixinha de pergunta: convida a responder
        fonte, linhas = _paragrafo(lapis, x["texto"], 60, 740, 4)
        passo, y = round(fonte.size * 1.28), 330
        altura = passo * len(linhas) + 230
        lapis.rounded_rectangle((104, y + 10, 976, y + altura + 10), 44, fill=(0, 0, 0, 90))
        lapis.rounded_rectangle((104, y, 976, y + altura), 44, fill="#ffffff")
        for n, linha in enumerate(linhas):
            lapis.text((540, y + 62 + passo * (n + .5)), linha, font=fonte, fill="#141414", anchor="mm")
        base = y + 62 + passo * len(linhas) + 26
        lapis.rounded_rectangle((160, base, 920, base + 96), 48, fill="#eceff1")
        lapis.text((540, base + 48), "responde nos comentários", font=ImageFont.truetype(str(FONTES / LETRAS["limpo"][0]), 36), fill="#7b8794", anchor="mm")
    elif tipo == "meme":
        fonte, linhas = _paragrafo(lapis, x["texto"], 70, 960, 4)
        passo = round(fonte.size * 1.3)
        y = MOLDURA[2] - 44 - passo * (len(linhas) - .5)
        for n, linha in enumerate(linhas):
            lapis.text((60, y + passo * n), linha, font=fonte, fill="#111111" if x.get("claro", True) else "#ffffff", anchor="lm")
    elif tipo == "selo":
        fonte = ImageFont.truetype(str(FONTES / LETRAS["limpo"][0]), 46)
        meia, meio, y = fonte.getlength(x["texto"]) / 2 + 34, 540 + 250 * x.get("lado", 0), 330 if x.get("alto") else 1330
        lapis.rounded_rectangle((meio - meia, y - 44, meio + meia, y + 44), 44, fill="#ffffff")
        lapis.text((meio, y), x["texto"], font=fonte, fill="#141414", anchor="mm")
    if x.get("dy"):                   # a pessoa subiu ou desceu no editor
        fora, tela = tela, Image.new("RGBA", tela.size)
        tela.paste(fora, (0, x["dy"]))
    return tela


POP = (.82, .95, 1.05)   # tamanho nos tres primeiros quadros: o texto "bate" na tela


def camadas(letreiros: list[dict], estilo: str, total: float) -> list[tuple[float, float, bytes]]:
    """Junta os letreiros que aparecem ao mesmo tempo: [(inicio, fim, PNG)], sem buraco."""
    q = lambda t: round(min(max(t, 0), total) * 30)
    pecas = [{**x, "a": q(x["de"]), "b": q(x["ate"])} for x in letreiros]
    marcos = sorted({0, q(total), *(p[k] for p in pecas for k in "ab"), *(p["a"] + n for p in pecas if p.get("pop") for n in (1, 2, 3) if p["a"] + n < p["b"])})
    prontas = {}
    def desenho(i, escala):
        if (i, escala) not in prontas:
            im = letreiro(pecas[i], estilo) if escala == 1 else desenho(i, 1)
            if escala != 1:
                caixa = im.getbbox() or (0, 0, 1, 1)
                peca = im.crop(caixa)
                novo = peca.resize((max(1, round(peca.width * escala)), max(1, round(peca.height * escala))), Image.Resampling.BILINEAR)
                im = Image.new("RGBA", im.size)
                im.paste(novo, (round((caixa[0] + caixa[2] - novo.width) / 2), round((caixa[1] + caixa[3] - novo.height) / 2)))
            prontas[i, escala] = im
        return prontas[i, escala]
    saida = []
    for a, b in zip(marcos, marcos[1:]):
        tela = Image.new("RGBA", (1080, 1920))
        for i, p in enumerate(pecas):
            if p["a"] <= a < p["b"]:
                n = a - p["a"]
                tela.alpha_composite(desenho(i, POP[n] if p.get("pop") and n < 3 else 1))
        saida.append((a / 30, b / 30, png(tela)))
    return saida


def imagem_da_legenda(texto: str, alto: bool = False) -> bytes:
    """Tarja simples e facil de ler. Vai para cima quando o texto principal ja esta embaixo."""
    return imagem_do_texto(texto, "limpo", "topo" if alto else "legenda", "branco", 80) if texto.strip() else png(
        Image.new("RGBA", (1080, 1920)))


@lru_cache(maxsize=8)
def imagem_da_vinheta(forca: int) -> bytes:
    y, x = np.mgrid[-1:1:480j, -1:1:270j]
    alfa = np.clip((np.hypot(x, y) - 0.45) / 0.85, 0, 1) ** 1.4 * 235 * forca / 100
    tela = np.zeros((480, 270, 4), np.uint8)
    tela[..., 3] = alfa.astype(np.uint8)
    return png(Image.fromarray(tela, "RGBA").resize((1080, 1920), Image.Resampling.BICUBIC))


@lru_cache(maxsize=2)
def icone(lado: int) -> bytes:
    """Logo provisoria do aplicativo; a marca da pessoa aparece no perfil e nos posts, nao aqui."""
    with Image.open(Path(__file__).with_name("logo_sm.png")) as logo:
        return png(logo.convert("RGB").resize((lado, lado), Image.Resampling.LANCZOS))


def fatos(datas: list[str], olhando: str = "e eu olhando pra essa linha", das_fotos: list[str] = ()) -> list[dict]:
    """Frases com fatos reais, tirados da data e hora que o celular grava no nome do arquivo.

    A sessao vem dos videos. O tempo total vai ate a ultima foto, que costuma ser a da obra pronta.
    """
    ler = lambda xs: sorted(datetime.strptime(x, "%Y%m%d%H%M%S") for x in xs if len(x) == 14)
    d, tudo = ler(datas) or ler(das_fotos), ler([*datas, *das_fotos])
    if not d:
        return []
    fim, saida = d[-1], []
    sessao = [x for x in d if (fim - x).total_seconds() < 16 * 3600]
    horas = round((fim - sessao[0]).total_seconds() / 3600)
    madrugada = 1 <= fim.hour <= 4
    if horas >= 2 and madrugada and sessao[0].hour >= 12:
        saida.append(f"das {sessao[0].hour}h às {fim.hour}h\nsim, da manhã")
    if madrugada:
        saida += [f"{fim.hour}h da manhã\n{olhando}", "enquanto você dormia:", f"ninguém:\neu, às {fim.hour}h da manhã:"]
    dias = (tudo[-1].date() - tudo[0].date()).days
    if dias >= 2:
        saida += [f"{dias} dias entre o começo e isso aqui", f"“é rapidinho”\n{dias} dias depois:"]
    if horas >= 2:
        saida.append(f"{horas} horas depois…")
    return [{"tom": "real", "texto": x} for x in saida]


def surpresas(textos: list[dict], pontos: dict, vistas: list[dict] = (), obra: str = "a tatuagem") -> list[dict]:
    """Combinacoes completas, da mais proxima do gosto para a mais distante, cada uma com um texto.

    'vistas' sao as escolhas ja mostradas em duelos: a frase menos vista vem antes, e 'vezes' deixa
    o duelo mostrar primeiro o que a pessoa ainda nao viu.
    """
    frases = Counter(v.get("texto") for v in vistas)
    pares = Counter((v.get("estilo"), v.get("visual")) for v in vistas)
    def valor(c: dict) -> float:
        chaves = [k for k in OPCOES if k in c]
        return sum(pontos[k].get(c[k], 0) for k in chaves) / len(chaves) \
            + max(pontos["tom"].get(t, 0) for t in c["tons"])
    usados, saida = set(), []
    ordem = sorted(COMBINACOES, key=lambda c: -valor(c))
    modas = [c for c in ordem if c["tons"] == ["moda"]]
    ordem = [c for c in ordem if c not in modas]
    if modas and pontos["tom"].get("moda", 0) >= 0:   # uma so por vez
        ordem.insert(LUGAR_DA_MODA, modas[len(vistas) // 2 % len(modas)])
    for c in ordem:
        serve = [t for tom in c["tons"] for t in textos if t["tom"] == tom]
        if not serve and c["tons"] == ["moda"]:
            continue
        serve = sorted(serve or [t for t in textos if t["tom"] != "moda"], key=lambda t: frases[t["texto"]])
        texto = next((t for t in serve if t["texto"] not in usados), serve[0] if serve else {"texto": ""})
        usados.add(texto["texto"])
        saida.append({"nome": c["nome"], "porque": c["porque"].format(obra=obra), "tons": c["tons"], "vezes": pares[(c["estilo"], c["visual"])],
                      "escolha": validar({**c, "texto": texto["texto"]})})
    return saida
