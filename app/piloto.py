"""Piloto automatico: mantem 3 Reels prontos esperando a opiniao da pessoa. Nunca publica.

A pessoa so diz: eu postaria, me mostra outro ou nao gostei. Cada resposta abre lugar para um novo.
"""
from __future__ import annotations

import hashlib
import json

from formatos import FORMATOS, PASSO, combinam

PRONTOS = 3
VERSAO = 7    # mudou o jeito de montar: os Reels sem resposta do jeito antigo saem da frente
MODAS = 1     # por conjunto de trechos: moda e volatil e nao pode tomar conta
MAXIMO = 12   # por conjunto de trechos: depois disso, o que falta e video novo
# Letras que se leem num relance por cima de foto, e cores que nao escondem a obra. O gosto escolhe entre elas.
LETRAS = ("cartaz", "impacto", "limpo", "pixel", "oriental", "grafite", "manga", "rocker", "mao", "revista", "gotico", "terror")
VISUAIS = ("natural", "forte", "quente", "tinta")
NA_FILA, HA_POUCO = 1.2, .4      # quanto custa repetir o que esta esperando resposta, ou o que acabou de aparecer
INEDITO = .6                     # formato que este trabalho nunca mostrou: uma resposta sobre ele ensina mais do que repetir
SOB_MEDIDA = .5                  # frase escrita para aquele formato faz mais sentido do que uma que serve para todos


def base(trechos: list[dict], das_fotos: list[str] = ()) -> str:
    """Muda quando muda o material: os Reels antigos sem resposta saem da frente."""
    ensino = lambda t: t["visto"]["grupos"] if t.get("visto") and t["visto"]["certo"] else []
    pedacos = [VERSAO, *sorted([t["midia"], round(t["inicio"], 2), round(t["fim"], 2), ensino(t)] for t in trechos), *sorted(das_fotos)]
    return hashlib.sha256(json.dumps(pedacos).encode()).hexdigest()[:12]


def partes(trechos: list[dict], das_fotos: list[str] = ()) -> dict:
    """O material de agora, por video e foto: serve para saber se um Reel ja montado continua valendo."""
    saida: dict = {i: None for i in das_fotos}
    for t in trechos:
        x = saida.setdefault(t["midia"], {"ensino": t["visto"]["grupos"] if t.get("visto") and t["visto"]["certo"] else [], "trechos": []})
        x["trechos"].append((t["inicio"], t["fim"]))
    return saida


def vale(f: dict, partes: dict) -> bool:
    """Chegou video novo: o Reel que espera resposta fica. Sai se mudou o jeito de montar, ou se algo que ele usa saiu ou ganhou outro sentido."""
    if f.get("versao") != VERSAO:
        return False
    for m, a, b in f["clipes"]:
        x = partes.get(m, False)
        if x is False or (x and (x["ensino"] != f.get("ensinos", {}).get(str(m), []) or not any(i - .1 <= a and b <= z + .1 for i, z in x["trechos"]))):
            return False
    return True


def situacao(feitos: list[dict], atual: str, material: dict) -> dict:
    """feitos: receitas + 'acao'. Diz quantos faltam agora."""
    meus = [f for f in feitos if f.get("piloto") and f.get("base") == atual]
    esperando = [f for f in feitos if f.get("piloto") and not f.get("acao") and vale(f, material)]
    faltam = max(0, min(PRONTOS - len(esperando), MAXIMO - len(meus)))
    return {"meus": meus, "esperando": esperando, "faltam": faltam, "acabou": len(meus) >= MAXIMO}


def lembrar(feitos: list[dict], s: dict) -> list[dict]:
    """Reel automatico trocado por um mais novo antes da resposta nao conta: a pessoa talvez nem tenha visto, e a frase pode voltar."""
    na_fila = [f["id"] for f in s["esperando"]]
    return [f for f in feitos if f.get("acao") or not f.get("piloto") or f["id"] in na_fila]


def ideias(candidatas: list[dict], s: dict) -> list[dict]:
    """Som continuo (musica): as combinacoes prontas, da melhor para a pior; antes, as diferentes das que ja esperam resposta."""
    usados = {f["piloto"] for f in s["meus"]}
    livres = {c["nome"]: c for c in reversed(candidatas) if c["nome"] not in usados}   # nome repetido: vale a primeira
    if sum(bool(f.get("moda")) for f in s["meus"]) >= MODAS:
        livres = {n: c for n, c in livres.items() if not de_moda(c)}
    modelos = [f["modelo"] for f in s["esperando"]]
    # sorted e estavel: empate mantem a ordem do gosto e dos numeros das redes
    return sorted((c for c in candidatas if livres.get(c["nome"]) is c), key=lambda c: modelos.count(c["escolha"]["modelo"]))


def de_moda(c: dict) -> bool:
    return "moda" in (c.get("clima"), *c.get("tons", ()))


def ja_vistos(s: dict) -> dict[int, list]:
    """Momentos de cada video que ja apareceram nos Reels deste material."""
    saida: dict[int, list] = {}
    for f in s["meus"]:
        for midia, a, b in f["clipes"]:
            saida.setdefault(midia, []).append((a, b))
    return saida


def repetido(clipes: list, s: dict) -> bool:
    """Mesmos momentos de um Reel que ja existe: trocar so a letra e o filtro nao e outro Reel."""
    def segundos(cs):
        return {(m, round(a + k / 2)) for m, a, b in cs for k in range(int((b - a) * 2) + 1)}
    novo = segundos(clipes)
    return any(len(novo & segundos(f["clipes"])) >= 0.8 * max(len(novo), len(segundos(f["clipes"]))) for f in s["meus"])


def proxima(possiveis: list[str], textos: list[dict], perguntas: list[str], feitos: list[dict], s: dict, w: dict, bonus: dict, fora: set, tema: str = "") -> dict | None:
    """Formato, frase, letra, cor e ritmo com mais chance de agradar, entre o que ainda nao apareceu neste trabalho.

    feitos: tudo o que este trabalho ja mostrou, em qualquer versao do app: frase vista nao volta. w: peso de cada caracteristica (ver gosto.py).
    bonus: o que as redes mostram e o que ja saiu em outro trabalho da pessoa. fora: (formato, frase) que nao deram certo agora.
    """
    vistas = {f.get("texto") for f in feitos}
    recentes = [f for f in feitos if f.get("formato")][-4:]
    mostrados = {f.get("formato") for f in feitos}
    custo = lambda k, v: NA_FILA * sum(f.get(k) == v for f in s["esperando"]) + HA_POUCO * sum(f.get(k) == v for f in recentes)
    moda = sum(bool(f.get("moda")) for f in s["meus"]) < MODAS
    opcoes = []
    for f in possiveis:
        if FORMATOS[f]["tons"]:
            frases = [t for t in textos if t["tom"] in FORMATOS[f]["tons"] and (moda or t["tom"] != "moda") and f in t.get("formatos", (f,))]
        elif f == "pergunta":
            frases = [{"tom": "", "texto": x} for x in perguntas]
        else:                      # diario: os mesmos fatos, uma vez por material
            frases = [] if any(x.get("formato") == f for x in s["meus"]) else [{"tom": "", "texto": ""}]
        for t in frases:
            if t["texto"] in vistas - {""} or (f, t["texto"]) in fora:
                continue
            tom = t["tom"]
            valor = w["formato:" + f] + bonus.get("formato:" + f, 0) + INEDITO * (f not in mostrados) - custo("formato", f) + (w["tom:" + tom] + bonus.get("tom:" + tom, 0) - .4 * custo("tom", tom) if tom else 0) \
                + (w["texto:" + t["texto"]] + bonus.get("texto:" + t["texto"], 0) if t["texto"] else 0) + SOB_MEDIDA * ("formatos" in t)
            opcoes.append((valor, len(opcoes), f, t))
    if not opcoes:
        return None
    _, _, f, t = max(opcoes, key=lambda x: (x[0], -x[1]))
    servem = () if any(x.get("efeito") for x in feitos[-1:]) else combinam(f, t["tom"], tema)      # um Reel com efeito, o seguinte sem
    melhor = lambda k, valores, peso: max(valores, key=lambda v: w[f"{k}:{v}"] - peso * custo(k, v) + (k == "estilo" and v == t.get("letra")))   # frase de jogo pede letra de jogo
    return {"formato": f, "texto": t["texto"], "tom": t["tom"], "so_video": bool(t.get("so_video")), "precisa": set(t.get("precisa", ())),
            "estilo": melhor("estilo", LETRAS, .5), "visual": melhor("visual", VISUAIS, .3), "ritmo": melhor("ritmo", list(PASSO), .15), "efeito": melhor("efeito", servem, .6) if servem else None}


def frase(escolha: str, tons: list[str], textos: list[dict], etapas: list, s: dict) -> str:
    """A frase escolhida, se combina com o que aparece; senao, outra do mesmo clima. Sem nenhuma, fica sem texto."""
    aparecem, ja = set(etapas) - {None}, {f.get("texto") for f in s["meus"]}
    serve = lambda t: set(t.get("precisa", ())) <= aparecem and t["texto"] not in ja and "formatos" not in t
    if any(t["texto"] == escolha and serve(t) for t in textos):
        return escolha
    return next((t["texto"] for tom in tons for t in textos if t["tom"] == tom and serve(t)), "")
