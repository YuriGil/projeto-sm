"""Formatos de Reel: cada um conta a obra de um jeito. Regras simples, sem IA.

Um formato recebe o material e a musica e devolve a montagem inteira: cenas cortadas na batida, letreiros e moldura.
Com duas fotos ja da para fazer quase todos: fazer muito com pouco e metade do trabalho.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

import efeitos
import fotos
import montagem
import visao
from trabalhos import COMPRIDO

# tons = climas de frase que combinam; [] = o formato tem o proprio texto. musica = clima do som quando a frase nao diz
FORMATOS = {
    "dois_tempos": {"nome": "Antes e virada", "tons": ["humor", "ousado", "emocao", "misterio", "moda", "real", "minha"],
                    "porque": "Segura a curiosidade no processo e mostra {obra} quando a música vira."},
    "detalhes": {"nome": "De perto", "tons": ["arte", "misterio", "minha"],
                 "porque": "Começa tão perto que não dá para saber o que é. Na virada da música, aparece {obra} inteira."},
    "uma_foto": {"nome": "Uma foto e uma frase", "tons": ["emocao", "humor", "ousado", "real", "aleatorio", "minha"],
                 "porque": "Uma ou duas fotos, uma frase boa e música. Simples, e é isso que costuma rodar."},
    "meme": {"nome": "Meme", "tons": ["humor", "aleatorio", "moda", "minha"],
             "porque": "A frase fica fora da imagem, com cara de meme: dá vontade de mandar para um amigo."},
    "diario": {"nome": "Diário", "tons": [], "musica": "real",
               "porque": "Data e hora de verdade em cada cena. Ninguém mais tem essa história."},
    "cortina": {"nome": "Do começo ao fim", "tons": ["arte", "misterio", "emocao", "humor", "minha"],
                "porque": "Uma linha atravessa a tela e o começo vira {obra}."},
    "pergunta": {"nome": "Pergunta", "tons": [], "musica": "arte",
                 "porque": "Convida a responder: comentário é o que mais aproxima quem está vendo."},
    "acelerado": {"nome": "Processo acelerado", "tons": ["real", "arte", "misterio", "humor", "minha"],
                  "porque": "Minutos de trabalho passam em segundos. Quando a música vira, aparece {obra}."},
}
PASSO = {"calmo": 3.0, "medio": 2.0, "rapido": 1.1}    # segundos por cena, antes de encaixar na batida
CURTO = 13.0          # uma foto so e meme nao seguram mais que isto
VIZINHO = timedelta(hours=3)   # foto e video tirados perto um do outro mostram a mesma etapa
MESES = "JAN FEV MAR ABR MAI JUN JUL AGO SET OUT NOV DEZ".split()
ACELERA = {"processo": 3.0, "contexto": 1.5, "resultado": 1.0}
# Efeitos de foto: os que constroem ate a obra aparecer e os que a revelam de uma vez
CONSTROI, REVELA = ("traco", "lanterna", "mesa", "quadrinhos", "lupa"), ("rasgo", "tiras", "mosaico")
# Efeito so com motivo: o clima da frase ou o assunto pedem. Humor e meme ficam com corte seco, que e como as pessoas fazem.
POR_CLIMA = {"misterio": ("lanterna", "lupa"), "emocao": ("mesa", "traco"), "arte": ("traco", "lupa"), "real": ("traco", "mesa"), "ousado": ("rasgo",), "moda": ("rasgo", "mosaico")}
POR_FORMATO = {"pergunta": ("mesa", "quadrinhos"), "detalhes": ("lupa", "lanterna"), "acelerado": ("rasgo",), "diario": ("mesa",), "meme": (), "cortina": ()}
CHEGA_PERTO = {"z1": 1.0, "z2": 1.07, "x1": .5, "x2": .5, "y1": .5, "y2": .5}      # zoom discreto, so na ultima cena, depois dos cortes
APROXIMA = (.5, .36, .62)     # largura dos cortes de detalhe: variam, como quem trocou a lente
SOBRA = {"mesa", "quadrinhos", "detalhe"}                     # nao terminam com a obra na tela toda
FIRME = .002                  # para passar um trecho comprido inteiro acelerado, a camera tem de estar parada (na mao, acelerar da enjoo)
JUNTOS, PARECE = 60.0, .9      # segundos somados que valem a pena; sem a pessoa confirmar, quanto o modelo precisa ter visto de trabalho


def combinam(formato: str, clima: str, tema: str = "") -> tuple[str, ...]:
    """Efeitos que fazem sentido para esta frase. Nenhum: so cortes."""
    servem = POR_FORMATO.get(formato, POR_CLIMA.get(clima, ()))
    return servem if "nime" not in tema and "ang" not in tema.lower() or formato in ("meme", "cortina") else tuple(dict.fromkeys((*servem, "quadrinhos")))


def hora(data: str) -> datetime | None:
    try:
        return datetime.strptime(data, "%Y%m%d%H%M%S")
    except ValueError:
        return None


class Material:
    """Tudo o que ha de um trabalho, separado em obra pronta, comeco e processo."""

    def __init__(self, imagens: list[dict], trechos: list[dict], usos: Counter, cache: Path, nicho: dict):
        self.cache, self.nicho, self.acelera = cache, nicho, not nicho["som"]     # com som proprio, acelerar estragaria o som
        self.resultado = next(g for g, d in nicho["visao"].items() if d["papel"] == "resultado")
        videos = []
        for t in trechos:
            g = visao.etapa(t.get("visto"), t["inicio"], t["fim"])
            dica = t["visto"]["dicas"][g] if g else {}
            videos.append({"id": t["midia"], "t": {**t, "usados": list(t.get("usados", ()))}, "quando": hora(t.get("data", "")) if t.get("data_certa", True) else None, "etapa": g,
                           "papel": dica.get("papel", ""), "pede": dica.get("pede", ()), "ordem": dica.get("ordem", 0)})
        certos = [v for v in videos if v["etapa"] and v["quando"]]
        quadros = []
        for f in imagens:
            q = {**f, "quando": hora(f["data"]), "etapa": None, "papel": ""}
            perto = min(certos, key=lambda v: abs(v["quando"] - q["quando"]), default=None) if q["quando"] else None
            if perto and abs(perto["quando"] - q["quando"]) <= VIZINHO:
                q |= {"etapa": perto["etapa"], "papel": perto["papel"]}
            elif perto and q["quando"].date() > max(v["quando"] for v in certos).date():
                q |= {"etapa": self.resultado, "papel": "resultado"}       # depois do ultimo dia de trabalho, so pode ser a obra pronta
            quadros.append(q)
        prontos = [q for q in quadros if q["papel"] == "resultado"]
        if not prontos and quadros:            # ninguem confirmou nada: o ultimo dia e o mais provavel
            dia = max(q["data"][:8] for q in quadros)
            prontos = [q for q in quadros if q["data"][:8] == dia]
        # a primeira e a que mostra a obra inteira; entre as parecidas nisso, a que apareceu menos
        unicas = fotos.distintas(prontos)
        toda = lambda f: f.get("inteira") or 0
        maior = max(map(toda, unicas), default=0)
        self.prontas = fotos.variadas(sorted(unicas, key=lambda f: (toda(f) < maior - 1.2, usos[f["id"]], -toda(f))), 6)
        comeco = nicho.get("cortina", {}).get("etapa")
        self.comeco = sorted((q for q in fotos.distintas(quadros) if comeco and q["etapa"] == comeco), key=lambda f: usos[f["id"]])
        self.resto = [q for q in fotos.distintas(quadros) if q not in prontos and q["papel"] != "contexto"]
        self.obra = fotos.atributos(unicas)      # parte do corpo, tamanho e cor
        finais = [v for v in videos if v["papel"] == "resultado"]
        if not finais and not self.prontas and videos:
            # sem imagem da obra pronta, vale o ponto mais adiantado a que ela chegou
            onde = lambda v: (v["ordem"], v["t"].get("data", "")[:8])
            finais = [v for v in videos if onde(v) == max(map(onde, videos))]
        self.finais = finais
        # video que ninguem disse o que e: so entra no diario, onde a data e a hora explicam a cena
        self.processo = [v for v in videos if v not in finais and (v["papel"] == "processo" or (v["papel"] == "" and not certos))]
        self.soltos = [v for v in videos if v["papel"] == "" and certos]
        self.contexto = [v for v in videos if v["papel"] == "contexto"]
        trabalho = lambda v, t: v["papel"] == "processo" or not v["papel"] and visao.parece(t.get("visto"), "processo", t["inicio"], t["fim"]) >= PARECE
        self.longos = [v for v in videos if self.acelera and v["t"]["fim"] - v["t"]["inicio"] >= COMPRIDO and v["t"].get("tremor", 1) <= FIRME and trabalho(v, v["t"])]

    def compridos(self, n: int) -> list[list]:
        """N pedacos do trabalho, na ordem em que aconteceram: primeiro um de cada dia, depois os maiores. Faltou video, o maior vira dois."""
        dia = lambda p: p[0]["quando"] and p[0]["quando"].date()
        maiores = sorted(([v, v["t"]["inicio"], v["t"]["fim"]] for v in self.longos), key=lambda p: p[1] - p[2])
        dias = [dia(p) for p in maiores]
        saida = [maiores[k] for k in sorted(range(len(maiores)), key=lambda k: (dias[k] in dias[:k], k))[:n]]
        while len(saida) < n:
            v, a, z = saida.pop(max(range(len(saida)), key=lambda k: saida[k][2] - saida[k][1]))
            saida += [[v, a, (a + z) / 2], [v, (a + z) / 2, z]]
        return sorted(saida, key=lambda p: (p[0]["quando"] or datetime.min, p[1]))

    def caminho(self, n: int) -> list[dict]:
        """N imagens do processo, em ordem, passando por todas as etapas em vez de parar numa so. Video antes de foto: ele mexe."""
        grupos: dict = {}
        for p in sorted(self.processo or self.resto, key=lambda p: p["quando"] or datetime.min):
            grupos.setdefault(p["etapa"] or (p["quando"].date() if p["quando"] else ""), []).append(p)
        etapas = list(grupos)
        if not etapas:
            return []
        saida = []
        for k in range(n):
            g = grupos[etapas[k * len(etapas) // n] if n >= len(etapas) else etapas[round(k * (len(etapas) - 1) / max(1, n - 1))]]
            g.sort(key=lambda p: (len(p["t"]["usados"]) if "t" in p else 0, sum(q is p for q in saida)))      # estavel: empate fica na ordem do relogio
            saida.append(g[0])
        return saida

    def folego(self) -> float:
        """Ate quantos segundos da para ir sem cansar de ver a mesma cena. Foto rende: cada volta mostra outro pedaco."""
        return 99.0 if self.prontas else max(6.0, 1.5 * sum(v["t"]["fim"] - v["t"]["inicio"] for v in [*self.finais, *self.processo]))

    def dias(self) -> int:
        datas = [p["quando"].date() for p in [*self.prontas, *self.resto, *self.processo, *self.soltos, *self.finais] if p["quando"]]
        return (max(datas) - min(datas)).days if datas else 0

    def da(self, formato: str) -> bool:
        obra = self.prontas or self.finais
        return bool({"dois_tempos": obra, "detalhes": self.prontas, "uma_foto": self.prontas, "meme": obra, "pergunta": obra,
                     "diario": obra and self.dias() >= 2, "cortina": self.comeco and self.prontas,
                     "acelerado": obra and sum(v["t"]["fim"] - v["t"]["inicio"] for v in self.longos) >= JUNTOS}[formato])

    def nome(self, formato: str) -> str:
        return self.nicho["cortina"]["nome"] if formato == "cortina" else FORMATOS[formato]["nome"]

    def etapas(self, clipes: list) -> set[str]:
        """O que aparece nestas cenas. Frase que fala do decalque so serve se ele aparecer."""
        fotos_, videos = {q["id"]: q["etapa"] for q in [*self.prontas, *self.resto, *self.comeco]}, [*self.processo, *self.soltos, *self.finais, *self.contexto]
        saida = {fotos_.get(m) if fotos.e_foto(m) else next((v["etapa"] for v in videos if v["id"] == m and v["t"]["inicio"] - .1 <= a and b <= v["t"]["fim"] + .1), None)
                 for m, a, b in clipes}
        return saida - {None}


class Batida:
    """Onde cortar. Sem musica, um pulso de meio segundo mantem o ritmo regular."""

    def __init__(self, musica: dict | None):
        b = (musica or {}).get("batidas") or [k / 2 for k in range(1, 121)]
        self.b = sorted({round(x * 30) / 30 for x in b if x > .2})
        v = (musica or {}).get("virada") or 4.0
        self.fim = (musica or {}).get("duracao") or 99.0
        self.virada = self.perto(v if 2.4 <= v <= 7.5 else 4.0)

    def perto(self, t: float) -> float:
        return min(self.b, key=lambda x: abs(x - t))

    def cortes(self, ini: float, fim: float, passo: float) -> list[float]:
        """Fins de cena entre dois instantes, sempre com o mesmo numero de batidas (1, 2, 4 ou 8), contadas a partir da virada."""
        media = (self.b[-1] - self.b[0]) / (len(self.b) - 1)
        n = min((1, 2, 4, 8), key=lambda k: abs(k * media - passo))
        eixo = self.b.index(self.virada)
        meio = [x for i, x in enumerate(self.b) if (i - eixo) % n == 0 and ini + .6 * passo < x < fim - .6 * passo]
        return [*meio, fim]


class Linha:
    """Vai pondo as cenas uma depois da outra."""

    def __init__(self, material: Material, assinatura: str | None = None):
        self.m, self.t, self.assinatura = material, 0.0, assinatura      # assinatura: o efeito principal deste Reel
        self.clipes, self.jeitos, self.vels = [], [], []       # jeito de video e {}: ele ja se mexe

    def foto(self, f: dict, ate: float, m: str = "", ponto: int | None = None, cam: dict | None = None) -> bool:
        """m: o efeito. Sem dizer, corte limpo: a foto inteira ou, se ela acabou de aparecer inteira, um detalhe dela."""
        ultimo = self.jeitos[-1] if self.clipes and fotos.e_foto(self.clipes[-1][0]) else None
        antes = self.clipes[-1][0] if ultimo and self.clipes[-1][0] != f["id"] and ultimo["m"] not in SOBRA else None
        m = m or ("detalhe" if ultimo and self.clipes[-1][0] == f["id"] and ultimo["m"] != "detalhe" else "parada")
        jeito = {"m": m, "c": f["foco"], "p": f["pontos"]}
        if m == "detalhe":
            vistos = sum(c[0] == f["id"] and j.get("m") == "detalhe" for c, j in zip(self.clipes, self.jeitos))
            pts = f["pontos"] or [f["foco"]]
            n = (vistos if ponto is None else ponto) % len(pts)
            jeito |= {"p": pts[n:] + pts[:n], "l": APROXIMA[vistos % len(APROXIMA)]}
        if antes and m in REVELA:      # a foto que estava na tela e que rasga ou vira
            jeito |= {"de": antes, "c2": ultimo["c"]}
        if cam:
            jeito["cam"] = cam
        self.clipes.append([f["id"], 0, round(ate - self.t, 4)])
        self.jeitos.append(jeito)
        self.vels.append(1.0)
        self.t = ate
        return True

    def cabe(self, quais: tuple, dura: float) -> bool:
        """O efeito deste Reel e um destes, ainda nao apareceu e tem tempo para acontecer."""
        return self.assinatura in quais and efeitos.MINIMO[self.assinatura] <= dura + .05 and all(j.get("m") != self.assinatura for j in self.jeitos)

    def video(self, v: dict, ate: float) -> bool:
        """Processo passa acelerado. Trecho curto demais para a cena fica de fora (camera lenta sem querer parece defeito)."""
        dura, t = ate - self.t, v["t"]
        vel = min(ACELERA.get(v["papel"], 2.0) if self.m.acelera else 1.0, (t["fim"] - t["inicio"]) / dura)
        if vel < .75:
            return False
        a = montagem.melhor_janela(t, dura * vel, self.m.cache)[1]
        a = max(t["inicio"], min(a, t["fim"] - dura * vel))
        t["usados"].append((a, a + dura * vel))
        self.clipes.append([v["id"], round(a, 4), round(a + dura * vel, 4)])
        self.jeitos.append({})
        self.vels.append(round(vel, 4))
        self.t = ate
        return True

    def peca(self, p: dict, ate: float, **mais) -> bool:
        return self.video(p, ate) if "t" in p else self.foto(p, ate, **mais)

    def acelerar(self, cortes: list[float]) -> float:
        """Cada cena e um trecho comprido inteiro. Devolve quantos segundos de trabalho passaram."""
        total = 0.0
        for (v, a, z), ate in zip(self.m.compridos(len(cortes)), cortes):
            self.clipes.append([v["id"], round(a, 4), round(z, 4)])
            self.jeitos.append({})
            self.vels.append(round((z - a) / (ate - self.t), 4))
            total, self.t = total + z - a, ate
        return total

    def antes(self, cortes: list[float]) -> None:
        """O caminho ate a obra."""
        for k, ate in enumerate(cortes):
            fila = self.m.caminho(len(cortes))      # refeito a cada cena: quem ja apareceu vai para o fim
            if not (fila and self.peca(fila[k], ate) or any(self.peca(p, ate) for p in self.m.processo)):
                self.misterio(k, ate)

    def abre(self, cortes: list[float], vira: float, ate: float) -> None:
        """Do comeco ate a obra ficar na tela. Se o efeito deste Reel constroi a foto, ele termina junto com a virada da musica."""
        so_a_obra = self.m.prontas and not self.m.processo and not self.m.resto
        if so_a_obra and self.cabe(CONSTROI, vira - self.t):
            inicio = self.t
            self.foto(self.m.prontas[0], ate, self.assinatura)
            self.jeitos[-1]["v"] = round(vira - inicio, 3)
        else:
            self.antes(cortes)
            self.principal(ate)

    def misterio(self, k: int, ate: float) -> None:
        if self.m.prontas:
            self.foto(self.m.prontas[k % len(self.m.prontas)], ate, "detalhe", k // len(self.m.prontas))
        else:
            self.principal(ate)

    def principal(self, ate: float) -> None:
        """A obra inteira."""
        if self.m.prontas:
            self.foto(self.m.prontas[0], ate, self.assinatura if self.cabe(REVELA, ate - self.t) else "parada")
        else:
            any(self.video(v, ate) for v in sorted(self.m.finais, key=lambda v: len(v["t"]["usados"])))

    def obra(self, cortes: list[float]) -> None:
        """Cenas da obra pronta em cortes limpos: inteira, detalhe, outra foto. Fecha com ela inteira, chegando perto bem de leve."""
        ps, usos = self.m.prontas, Counter(c[0] for c in self.clipes)
        if not ps:
            for ate in cortes:
                self.principal(ate)
            return
        for k, ate in enumerate(cortes):
            if k == len(cortes) - 1:
                self.foto(ps[0], ate, "parada", cam=CHEGA_PERTO)
                break
            antes, penultima = self.clipes[-1][0] if self.clipes else None, k == len(cortes) - 2
            f = min(ps, key=lambda f: 9 * (f["id"] == antes) + 10 * (penultima and f is ps[0] and len(ps) > 1) + 2 * usos[f["id"]])
            usos[f["id"]] += 1
            efeito = self.assinatura if self.cabe(CONSTROI + REVELA, ate - self.t) and not (penultima and len(ps) == 1) else ""
            self.foto(f, ate, efeito or ("detalhe" if penultima and len(ps) == 1 else ""))


DEPOIS = "depois…"


def _frase(texto: str, vira: float, fim: float, lugar: str, trabalho: bool = False) -> list[dict]:
    """Frase de duas linhas: a primeira prepara, a segunda chega na virada. De uma linha: sai na virada e deixa a obra limpa.

    trabalho: antes da virada aparece o trabalho sendo feito. Ai "9 horas depois…" espera a obra pronta.
    """
    if not texto:
        return []
    base = {"texto": texto, "lugar": lugar}
    if trabalho and texto.endswith(DEPOIS):
        return [{**base, "de": vira, "ate": fim, "pop": 1}]
    if "\n" not in texto:
        return [{**base, "de": 0, "ate": fim}]
    return [{**base, "de": 0, "ate": vira, "partes": 1}, {**base, "de": vira, "ate": fim, "partes": 9, "pop": 1}]


def _lugar(m: Material) -> str:
    """O texto foge da obra: se ela esta no alto da foto, vai para baixo."""
    return "baixo" if m.prontas and m.prontas[0]["foco"][1] < .4 else "topo"


def montar(formato: str, m: Material, musica: dict | None, texto: str, ritmo: str, alvo: float, assinatura: str | None = None) -> dict | None:
    """A montagem inteira, ou None quando o material nao alcanca."""
    if not m.da(formato):
        return None
    b, l, passo = Batida(musica), Linha(m, assinatura), PASSO[ritmo]
    alvo = min(m.folego(), max(9.0, min(alvo, b.fim - .3, CURTO if formato in ("meme", "uma_foto") else 99)))
    fim = b.perto(alvo)
    if b.virada > fim - 3:
        b.virada = b.perto(fim * .45)
    vira, moldura = b.virada, None
    lugar = _lugar(m)
    if formato == "dois_tempos":
        segura = b.perto(vira + 2.6)
        l.abre(b.cortes(0, vira, min(passo, vira / 2)), vira, segura)
        l.obra(b.cortes(segura, fim, passo))
        letreiros = _frase(texto, vira, segura, lugar, bool(m.processo or m.resto))
    elif formato == "detalhes":
        segura = b.perto(vira + 3)
        for k, ate in enumerate(b.cortes(0, vira, 1.0)):
            l.misterio(k, ate)
        l.principal(segura)
        l.obra(b.cortes(segura, fim, passo))
        letreiros = _frase(texto, vira, vira if "\n" not in texto else segura, lugar)
    elif formato == "uma_foto":
        segura = b.perto(vira + 2.2)
        if l.cabe(CONSTROI, vira):
            l.abre([vira], vira, segura)
        else:
            l.foto(m.prontas[0], vira, "parada")
        l.obra(b.cortes(l.t, fim, passo))
        letreiros = _frase(texto, vira, b.perto(l.t - l.clipes[-1][2]), lugar)      # a ultima cena fica limpa
    elif formato == "meme":
        moldura = "claro"
        escolha = m.prontas[:2] or m.finais[:1]
        for k, ate in enumerate(b.cortes(0, fim, 4.5)):
            p = escolha[k % len(escolha)]
            if not l.peca(p, ate):
                l.principal(ate)
        letreiros = [{"tipo": "meme", "texto": texto, "de": 0, "ate": fim, "claro": True}]
    elif formato == "cortina":
        d, selos = m.comeco[0], m.nicho["cortina"]["selos"]
        l.foto(d, vira, "parada")
        passou = b.perto(vira + 1.6)
        f = m.prontas[0]
        l.foto(f, passou, "cortina")
        l.jeitos[-1] |= {"de": d["id"], "c2": d["foco"]}
        segura = b.perto(passou + 2.2)
        l.foto(f, segura)
        l.obra(b.cortes(segura, fim, passo))
        letreiros = _frase(texto, vira, vira if "\n" not in texto else segura, "topo") + [
            {"tipo": "selo", "texto": selos[0], "de": 0, "ate": vira}, {"tipo": "selo", "texto": selos[1], "de": passou, "ate": segura, "pop": 1}]
    elif formato == "pergunta":
        l.obra(b.cortes(0, fim, passo))
        some = b.perto(max(4.5, fim * .4))
        letreiros = [{"tipo": "pergunta", "texto": texto, "de": 0, "ate": some}, {"tipo": "pergunta", "texto": texto, "de": b.perto(fim - 2.5), "ate": fim, "pop": 1}]
    elif formato == "acelerado":
        v = (musica or {}).get("virada") or 0
        b.virada = vira = b.perto(v if 5 <= v <= fim - 4 else fim * .55)      # o trabalho precisa de mais tempo de tela que um "antes"
        total = l.acelerar(b.cortes(0, vira, max(2.0, 1.3 * passo)))         # da tempo de ver o desenho crescer
        segura = b.perto(vira + 2.6)
        l.principal(segura)
        l.obra(b.cortes(segura, fim, passo))
        chega = texto.endswith(DEPOIS)
        letreiros = _frase(texto, vira, segura if chega or "\n" in texto else vira, lugar, True)
        conta = "hora" in texto or any(c.isdigit() for c in texto)       # duas contas de tempo ao mesmo tempo confundem
        if total >= 120 and (chega or not conta):
            letreiros.append({"tipo": "selo", "texto": f"{int(total / 60)} min em {round(vira)} s", "de": 0, "ate": vira, "alto": lugar == "baixo"})
    elif formato == "diario":
        letreiros, texto = _diario(m, b, l, passo, fim)
    if not l.clipes or l.t < fim - .5:
        return None
    return {"clipes": l.clipes, "jeitos": l.jeitos, "vels": l.vels, "letreiros": letreiros, "moldura": moldura, "texto": texto,
            "vira": round(vira, 3), "lugar": lugar, "etapas": sorted(m.etapas(l.clipes))}


def _diario(m: Material, b: Batida, l: Linha, passo: float, fim: float) -> tuple[list[dict], str]:
    """O caminho em ordem, com data e hora de cada imagem. Abre com a obra pronta, para dar vontade de ver como chegou la."""
    por_dia: dict = {}
    for p in sorted((p for p in [*m.contexto, *m.processo, *m.soltos, *m.resto] if p["quando"]), key=lambda p: p["quando"]):
        por_dia.setdefault(p["quando"].date(), []).append(p)
    titulo = f"{m.dias()} dias\nem {round(fim)} segundos"
    abre, volta = b.perto(2.2), b.perto(fim - max(5.0, .3 * fim))
    l.principal(abre)
    letreiros = [{"texto": titulo, "lugar": "topo", "de": 0, "ate": abre, "partes": 9}]
    cortes = b.cortes(abre, volta, min(passo, max(1.0, (volta - abre) / max(1, 2 * len(por_dia)))))
    # cada dia recebe um numero parecido de cenas, na ordem do relogio
    vagas = [d for k, d in enumerate(sorted(por_dia)) for _ in range(round((k + 1) * len(cortes) / len(por_dia)) - round(k * len(cortes) / len(por_dia)))]
    fila = []
    for d in dict.fromkeys(vagas):
        n, ps = vagas.count(d), por_dia[d]
        uteis = [p for p in ps if p["papel"] != "contexto" or any(q["etapa"] in p["pede"] for q in ps if q["quando"] > p["quando"])] or ps
        fila += [uteis[round(k * (len(uteis) - 1) / max(1, n - 1))] for k in range(n)]
    datas = []
    for p, ate in zip(fila, cortes):
        de = l.t
        if not l.peca(p, ate):
            p = next((q for q in por_dia[p["quando"].date()] if "t" not in q or q["t"]["fim"] - q["t"]["inicio"] >= ate - de), None)
            if not p or not l.peca(p, ate):
                l.principal(ate)
                continue
        datas.append((de, ate, p["quando"]))
    de = l.t
    if m.prontas and m.prontas[0]["quando"]:
        datas.append((de, b.perto(de + 2.6), m.prontas[0]["quando"]))
    segura = b.perto(de + 2.6)
    l.principal(segura)
    l.obra(b.cortes(segura, fim, passo))
    for a, z, q in datas:
        letreiros.append({"tipo": "camera", "texto": f"{q.day:02d} {MESES[q.month - 1]} {q.year}\n{q:%H:%M}", "de": a, "ate": z})
    return letreiros, titulo
