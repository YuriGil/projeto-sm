"""O que os Reels de quem a pessoa admira tem em comum quando vao bem.

- Le o video pelo endereco que a API oficial entrega, mede e guarda SO numeros: nenhum video ou imagem fica aqui.
- Quem desligou o download no Instagram nao entrega endereco: esses nao sao medidos.
- 'vezes' = visualizacoes / meio-termo do proprio perfil. Assim perfil grande nao ganha so por ser grande.
- Poucos exemplos nao viram regra. E andar junto nao prova causa: a tela diz isso.
"""
from __future__ import annotations

import math
import re
import subprocess
from datetime import datetime
from statistics import median

import numpy as np

import metricas

ESQUEMA = "CREATE TABLE IF NOT EXISTS medidas(link TEXT PRIMARY KEY, duracao REAL, cortes INTEGER, movimento REAL, buscado INTEGER);"
QPS, LARG, ALT = 6, 90, 160
MINIMO, PERFIS = 12, 4          # exemplos e perfis diferentes em cada grupo, antes de dizer qualquer coisa
DIFERENCA = 1.15
PADRAO = 15.0                   # segundos, enquanto nao ha medida
LIMITES = (12.0, 30.0)
FAIXAS = (("menos de 10 s", 0, 10), ("10 a 20 s", 10, 20), ("20 a 40 s", 20, 40), ("mais de 40 s", 40, 1e9))


def medir(endereco: str) -> dict | None:
    """Duracao, cortes e quanto a imagem mexe dentro de cada cena. So os primeiros 90 segundos."""
    if not endereco.startswith("https://"):
        return None
    try:
        d = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", endereco],
                           capture_output=True, text=True, timeout=40, check=True).stdout
        bruto = subprocess.run(["nice", "-n", "15", "ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-t", "90", "-i", endereco, "-an", "-vf",
                                f"fps={QPS},scale={LARG}:{ALT},format=gray", "-f", "rawvideo", "-"],
                               capture_output=True, timeout=150, check=True).stdout
        return {"duracao": round(float(d), 2), **contar(np.frombuffer(bruto, np.uint8).reshape(-1, ALT, LARG))}
    except (subprocess.SubprocessError, OSError, ValueError):   # a mensagem traz o endereco: nao registrar
        return None


def contar(quadros: np.ndarray) -> dict:
    if len(quadros) < 2:
        raise ValueError("curto")
    dif = np.abs(np.diff(quadros.astype(np.int16), axis=0)).mean((1, 2))
    # corte = salto bem acima do movimento em volta
    corte = [i for i, v in enumerate(dif) if v > 18 and v > 2.5 * np.median(dif[max(0, i - 6):i + 7])]
    resto = np.delete(dif, corte)
    return {"cortes": len(corte), "movimento": round(float(np.median(resto)) if len(resto) else 0.0, 2)}


def guardar(con, link: str, m: dict, agora: int) -> None:
    con.execute("INSERT OR REPLACE INTO medidas VALUES(?,?,?,?,?)", (link, m["duracao"], m["cortes"], m["movimento"], agora))


def medir_novos(banco, links: set[str], posts: list[dict], agora: int) -> None:
    """Um de cada vez, com prioridade baixa: isto nunca pode atrapalhar a montagem nem sobrecarregar a maquina."""
    with banco() as con:
        ja = {x["link"] for x in con.execute("SELECT link FROM medidas")}
    for p in posts:
        if p.get("permalink") in links - ja and p.get("media_url"):
            m = medir(p["media_url"])
            if m:
                with banco() as con:
                    guardar(con, p["permalink"], m, agora)


def limpar(con) -> None:
    """Saiu da lista de admirados: os numeros dele saem tambem."""
    con.execute("DELETE FROM medidas WHERE link NOT IN (SELECT link FROM admirados)")


def _grupo(nome: str, itens: list[dict]) -> dict | None:
    if len(itens) < MINIMO or len({x["perfil"] for x in itens}) < PERFIS:
        return None
    return {"nome": nome, "vezes": round(median(x["vezes"] for x in itens), 2), "n": len(itens)}


def licoes(con) -> dict:
    """Comparacoes com exemplos suficientes, a duracao que mais aparece nos que se destacaram e o ritmo."""
    todos = [dict(x) for x in con.execute("""SELECT a.perfil, a.legenda, a.vezes, m.duracao, m.cortes, m.movimento
                                             FROM admirados a LEFT JOIN medidas m ON m.link=a.link""")]
    medidos = [x for x in todos if x["duracao"]]
    lista = []

    def comparar(assunto: str, grupos: list[tuple[str, list[dict]]]) -> None:
        g = [x for x in (_grupo(n, i) for n, i in grupos) if x]
        if len(g) > 1:
            g.sort(key=lambda x: -x["vezes"])
            lista.append({"assunto": assunto, "grupos": g, "claro": g[0]["vezes"] >= DIFERENCA * g[-1]["vezes"]})
    comparar("Duração", [(n, [x for x in medidos if a <= x["duracao"] < b]) for n, a, b in FAIXAS])
    comparar("Cortes", [("sem nenhum corte", [x for x in medidos if not x["cortes"]]),
                        ("poucos cortes", [x for x in medidos if x["cortes"] and x["duracao"] / x["cortes"] > 3]),
                        ("corte a cada 3 s ou menos", [x for x in medidos if x["cortes"] and x["duracao"] / x["cortes"] <= 3])])
    comparar("Movimento", [("imagem quase parada, como foto", [x for x in medidos if x["movimento"] < 1.5]),
                           ("imagem com movimento", [x for x in medidos if x["movimento"] >= 1.5])])
    limpa = lambda x: re.sub(r"[#@]\S+", "", x["legenda"] or "").strip()
    comparar("Tamanho da legenda", [("até 60 letras", [x for x in todos if len(limpa(x)) <= 60]),
                                 ("61 a 200 letras", [x for x in todos if 60 < len(limpa(x)) <= 200]),
                                 ("mais de 200 letras", [x for x in todos if len(limpa(x)) > 200])])
    comparar("Pergunta na legenda", [("com pergunta", [x for x in todos if "?" in limpa(x)]), ("sem pergunta", [x for x in todos if "?" not in limpa(x)])])
    return {"itens": lista, "reels": len(todos), "medidos": len(medidos), "perfis": len({x["perfil"] for x in todos}), "alvo": alvo(medidos)}


def puxa_pergunta(l: dict) -> dict[str, float]:
    """Se legenda com pergunta rende mais, o formato que pergunta ganha um empurrao do mesmo tamanho (e perde, se render menos)."""
    x = next((x for x in l["itens"] if x["assunto"] == "Pergunta na legenda" and x["claro"]), None)
    if not x:
        return {}
    peso = math.log(x["grupos"][0]["vezes"] / max(x["grupos"][-1]["vezes"], .05))
    return {"formato:pergunta": round(peso if x["grupos"][0]["nome"] == "com pergunta" else -peso, 3)}


def climas(con, nicho: dict, agora: float) -> dict[str, dict]:
    """Por clima da legenda: quanto rendeu perto do normal de cada perfil e os melhores exemplos recentes.

    'peso' cresce com o numero de exemplos: poucos Reels nao mandam em nada.
    """
    grupos: dict[str, list[dict]] = {}
    for x in con.execute("SELECT link,perfil,legenda,publicado,vezes FROM admirados ORDER BY vezes DESC"):
        titulo = next((l for l in (x["legenda"] or "").split("\n") if l.strip()), "")
        tons = metricas.climas({"assunto": "", "titulo": titulo, "texto": x["legenda"] or titulo, "rede": "Instagram"}, nicho)
        if tons:
            grupos.setdefault(tons[0], []).append(dict(x))
    todos = [x["vezes"] for g in grupos.values() for x in g]
    if len(todos) < MINIMO:
        return {}
    recente = lambda x: x["publicado"] and agora - datetime.strptime(x["publicado"], "%Y-%m-%dT%H:%M:%S%z").timestamp() < 183 * 86400
    return {tom: {"n": len(g), "vezes": round(median(x["vezes"] for x in g), 2),
                  "peso": round(math.log(max(median(x["vezes"] for x in g), .05) / max(median(todos), .05)) * len(g) / (len(g) + MINIMO), 3) if len({x["perfil"] for x in g}) >= PERFIS else 0.0,
                  "exemplos": [{k: x[k] for k in ("perfil", "link", "vezes")} for x in g if x["vezes"] >= 1.5 and recente(x)][:8]} for tom, g in grupos.items()}


def alvo(medidos: list[dict]) -> float:
    """Duracao de referencia: a que e comum entre os que passaram de 1,5 vez o normal; com poucos, entre todos."""
    for grupo in ([x["duracao"] for x in medidos if x["vezes"] >= 1.5], [x["duracao"] for x in medidos]):
        if len(grupo) >= MINIMO:
            return round(min(max(median(grupo), LIMITES[0]), LIMITES[1]), 1)
    return PADRAO
