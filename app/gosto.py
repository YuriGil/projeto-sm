"""O gosto da pessoa, aprendido com poucos toques. Regressao logistica pequena, sem internet e sem IA pronta.

Cada escolha vira uma lista de caracteristicas ("letra:cartaz", "visual:forte"...). O modelo divide a culpa entre elas:
recusar um Reel nao condena tudo o que havia nele, e o que venceu em varios duelos continua valendo.
Ele tambem sabe o quanto NAO sabe: por isso arrisca de vez em quando, em vez de repetir sempre o mesmo.
"""
from __future__ import annotations

import numpy as np

CHAVES = ("formato", "visual", "estilo", "ritmo", "modelo", "transicao", "velocidade", "lugar", "quando", "tom", "som", "efeito")
FIXAS = ("modelo", "transicao", "velocidade", "quando")   # nos formatos nao sao escolha: nao levam culpa nem merito
SEM_LETRA = ("meme", "pergunta")                          # formatos em que a letra e sempre a mesma
DUVIDA = 1.0        # quanto uma caracteristica pode pesar antes de haver prova (desvio-padrao)
PARTIDA = -0.4      # a maioria das montagens nao agrada: sem saber nada, a chance e menor que a metade
# O motivo que a pessoa tocou diz em que a recusa pesa.
MOTIVOS = {"frase": ("tom", "texto"), "letra": ("estilo", "lugar", "quando"), "cor": ("visual",),
           "imagens": ("formato", "modelo", "efeito"), "ritmo": ("ritmo", "transicao", "velocidade"), "musica": ("som",)}


def tracos(e: dict, so: tuple = ()) -> list[str]:
    """Caracteristicas de uma montagem. Sem frase, letra e lugar nao contam."""
    fora = set() if e.get("texto") else {"estilo", "lugar", "quando", "tom"}
    if e.get("formato"):
        fora |= {*FIXAS, *(("estilo", "lugar") if e["formato"] in SEM_LETRA else ())}
    elif e.get("piloto"):      # Reel de antes dos formatos: parte da culpa era do jeito de montar, que ja mudou
        e = {**e, "formato": "antigo"}
    saida = [f"{k}:{e[k]}" for k in CHAVES if e.get(k) and k not in fora and (not so or k in so)]
    if e.get("texto") and (not so or "texto" in so):
        saida.append("texto:" + e["texto"])
    return saida


class Gosto:
    def __init__(self, provas: list[tuple[dict, float, float]]):
        """provas: (caracteristicas com peso +1/-1, 1 se agradou ou 0, quanto vale)."""
        self.nomes = {n: i for i, n in enumerate(sorted({n for x, _, _ in provas for n in x}))}
        d = len(self.nomes) + 1
        x = np.zeros((len(provas), d))
        for i, (tem, _, _) in enumerate(provas):
            for n, v in tem.items():
                x[i, self.nomes[n]] = v
            x[i, -1] = float(sum(tem.values()) > 0)     # duelo compara duas: a chance geral nao entra
        y = np.array([p[1] for p in provas], float)
        w = np.array([p[2] for p in provas], float)
        centro = np.zeros(d)
        centro[-1] = PARTIDA
        certeza = np.full(d, 1 / DUVIDA ** 2)
        self.peso = centro.copy()
        for _ in range(25):       # Newton: com este tamanho, para em menos de 10 voltas
            p = 1 / (1 + np.exp(-np.clip(x @ self.peso, -30, 30)))
            h = (x * (w * p * (1 - p))[:, None]).T @ x + np.diag(certeza)
            passo = np.linalg.solve(h, x.T @ (w * (y - p)) - certeza * (self.peso - centro))
            self.peso += passo
            if np.abs(passo).max() < 1e-6:
                break
        p = 1 / (1 + np.exp(-np.clip(x @ self.peso, -30, 30)))
        self.incerteza = np.linalg.inv((x * (w * p * (1 - p))[:, None]).T @ x + np.diag(certeza)) if len(provas) else np.diag(1 / certeza)

    def nota(self, tem: list[str]) -> float:
        """Quanto maior, mais chance de agradar."""
        return float(self.peso[-1] + sum(self.peso[self.nomes[n]] for n in tem if n in self.nomes))

    def palpite(self, sorte: np.random.Generator, ousadia: float) -> "Palpite":
        return Palpite(self, sorte, ousadia)

    def pontos(self) -> dict[str, dict[str, float]]:
        """Peso de cada opcao, para a tela e para ordenar as sugestoes."""
        saida: dict[str, dict[str, float]] = {k: {} for k in CHAVES}
        for n, i in self.nomes.items():
            k, v = n.split(":", 1)
            if k in saida:
                saida[k][v] = round(float(self.peso[i]), 2)
        return saida


class Palpite(dict):
    """Um sorteio dos pesos dentro da duvida: o que ja foi provado quase nao muda; o que ninguem julgou pode subir e ser testado."""

    def __init__(self, g: Gosto, sorte: np.random.Generator, ousadia: float):
        pesos = sorte.multivariate_normal(g.peso, g.incerteza * ousadia ** 2, method="cholesky") if ousadia else g.peso
        super().__init__({n: float(pesos[i]) for n, i in g.nomes.items()})
        self.sorte, self.ousadia = sorte, ousadia

    def __missing__(self, nome: str) -> float:
        self[nome] = float(self.sorte.normal(0, DUVIDA * self.ousadia)) if self.ousadia else 0.0
        return self[nome]


def aprender(montagens: list[dict], duelos: list, resultados: list, marcas: list[list[str]], textos: list[dict]) -> dict:
    """O gosto de agora: o modelo, o peso de cada opcao e as frases da mais provavel de agradar para a menos."""
    g = Gosto(provas(montagens, duelos, resultados, marcas, {t["texto"]: t["tom"] for t in textos}))
    peso = lambda n: float(g.peso[g.nomes[n]]) if n in g.nomes else 0.0
    return {"modelo": g, "pontos": g.pontos(), "textos": sorted(textos, key=lambda t: -peso("tom:" + t["tom"]) - peso("texto:" + t["texto"]))}


def provas(montagens: list[dict], duelos: list[tuple[dict, dict, str]] = (), resultados: list[tuple[dict, bool]] = (),
           marcas: list[list[str]] = (), tons: dict[str, str] | None = None) -> list[tuple[dict, float, float]]:
    """Junta tudo o que a pessoa ja respondeu. 'tons' = clima de cada frase conhecida."""
    com_tom = lambda e: {**e, "tom": e.get("tom") or (tons or {}).get(e.get("texto", ""), "")}
    um = lambda ts: {t: 1.0 for t in ts}
    saida = []
    for a, b, venceu in duelos:
        ta, tb = set(tracos(com_tom(a))), set(tracos(com_tom(b)))
        if venceu in ("a", "b"):          # so o que muda entre as duas explica a escolha
            saida.append(({**um(ta - tb), **{t: -1.0 for t in tb - ta}}, float(venceu == "a"), 1.0))
        else:                             # nenhuma: as duas desagradaram, sem muita certeza do motivo
            saida += [(um(ta), 0.0, 0.35), (um(tb), 0.0, 0.35)]
    for m in montagens:
        e, acao = com_tom(m), m.get("acao")
        if acao == "gostei":
            saida.append((um(tracos(e)), 1.0, 2.0))
        elif acao == "descartar":
            so = MOTIVOS.get(m.get("motivo") or "", ())
            saida.append((um(tracos(e, so)), 0.0, 1.5 if so else 1.0))
        elif acao == "outro":             # "me mostra outro" quase nao e critica
            saida.append((um(tracos(e)), 0.0, 0.25))
        elif not m.get("piloto"):         # montou no estudio: escolheu cada peca
            saida.append((um(tracos(e)), 1.0, 0.5))
    saida += [(um(tracos(com_tom(e))), float(bem), 1.0) for e, bem in resultados]
    saida += [({"tom:" + m: 1.0}, 1.0, 0.5) for grupo in marcas for m in grupo]
    return [p for p in saida if p[0]]
