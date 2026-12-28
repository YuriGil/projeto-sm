"""Propostas de Reel que partem do que as redes mostram que esta funcionando.

De cada video em alta sao usados so fatos: assunto, titulo, duracao e visualizacoes, na ordem que a
rede deu (sem nota propria, regra do YouTube). O clima do titulo escolhe a frase e a edicao; a
duracao escolhe o ritmo quando o material da pessoa alcanca aquele tempo. Cor e letra vem do gosto da pessoa: nenhuma rede informa isso.

Outra rede entra aqui entregando a mesma lista: rede, video, link, titulo, assunto, vistas, publicado, duracao.
"""
from __future__ import annotations

import re
from collections import Counter

from tendencias import cita, simples

MAXIMO = 15   # tres rodadas de cinco


def climas(v: dict, nicho: dict) -> list[str]:
    """Climas do video, do mais forte para o mais fraco. Lista vazia: nao deu para saber."""
    if v["assunto"].startswith("Moda: "):
        return ["moda"]
    original, pontos = v.get("texto") or v["titulo"], Counter()
    titulo = simples(original)
    for tom, sinais in nicho["sinais"].items():
        palavras = [s for s in sinais if s[0].isalnum()]
        pontos[tom] = sum(cita(titulo, [p]) for p in palavras) + sum(
            s in (v["titulo"] if s == "?" else original) for s in sinais if s not in palavras)   # pergunta so vale na primeira frase
    do_assunto = nicho["clima_do_assunto"].get(v["assunto"])
    if do_assunto:
        pontos[do_assunto] += 1
    # Legenda de artista quase sempre so apresenta o trabalho: na falta de sinal, e "arte".
    return [t for t, n in pontos.most_common() if n] or (["arte"] if v["rede"] == "Instagram" else [])


def propostas(videos: list[dict], surpresas: list[dict], textos: list[dict], duracoes: dict, nicho: dict,
              vistas: list[dict] = ()) -> list[dict]:
    """Uma proposta por video, alternando os climas para as cinco da tela serem diferentes.

    videos: na ordem de importancia. surpresas: combinacoes ja na ordem do gosto. duracoes[modelo][ritmo][velocidade] em segundos.
    """
    filas: dict[str, list] = {}
    ja_foi = set()
    for v in videos:
        if v["video"] in ja_foi or not v["vistas"] or cita(simples(v.get("texto") or v["titulo"]), nicho["evitar"]):
            continue
        ja_foi.add(v["video"])
        tons = climas(v, nicho)
        if tons == ["moda"] and filas.get("moda"):
            continue   # uma moda por vez: ela passa e nao pode tomar conta
        if tons:
            # entre os climas do titulo, o que ainda tem menos videos: mais variedade
            tom = min(tons[:2], key=lambda t: len(filas.get(t, ())))
            filas.setdefault(tom, []).append(v)
    contagem = Counter(x.get("texto") for x in vistas)
    usadas, frases, saida = set(), set(), []
    while any(filas.values()) and len(saida) < MAXIMO:
        for tom, fila in filas.items():
            if not fila or len(saida) >= MAXIMO:
                continue
            v = fila.pop(0)
            servem = [s for s in surpresas if tom in s["tons"]]
            livres = [s for s in servem if s["nome"] not in usadas] or \
                     [s for s in surpresas if s["nome"] not in usadas and not {"moda", "aleatorio"} & set(s["tons"])] or servem
            if not livres:
                continue
            moda = v["assunto"][6:] if tom == "moda" else None
            ideias = sorted((t for t in textos if t.get("moda") == moda and (moda or t["tom"] == tom)
                             and t["texto"] not in frases), key=lambda t: contagem[t["texto"]])
            if moda and not ideias:
                continue
            s = livres[0]
            escolha = {**s["escolha"], "ajustes": dict(s["escolha"]["ajustes"])}
            escolha["texto"] = ideias[0]["texto"] if ideias else escolha["texto"]
            tempos = duracoes[escolha["modelo"]]
            # Video bem maior que o material nao diz nada sobre o ritmo: fica o da combinacao.
            alcanca = bool(v.get("duracao")) and v["duracao"] <= 1.2 * max(t[escolha["velocidade"]] for t in tempos.values())
            if alcanca:
                escolha["ritmo"] = min(tempos, key=lambda r: abs(tempos[r][escolha["velocidade"]] - v["duracao"]))
            usadas.add(s["nome"])
            frases.add(escolha["texto"])
            saida.append({"nome": s["nome"], "porque": s["porque"], "clima": tom, "usou_duracao": alcanca, "escolha": escolha,
                          "base": {k: v.get(k) for k in ("rede", "link", "titulo", "vistas", "publicado", "duracao", "perfil", "vezes")}})
    return saida
