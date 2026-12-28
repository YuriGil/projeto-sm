"""O editor: qualquer Reel aberto cena por cena, com cada detalhe ao alcance da pessoa.

A edicao e o que a tela mostra (cenas, textos, cor, som). A receita e o que a montagem entende. Aqui uma vira a outra,
e nada do que chega da tela e usado sem conferir.
"""
from __future__ import annotations

import re

import efeitos
import estudio
import fotos
import montagem
from formatos import CONSTROI

CENAS, TOTAL, TEXTOS = 40, 90.0, 80
VERSO = ("rasgo", "tiras", "mosaico", "cortina")       # efeitos que trocam uma imagem por outra: a foto anterior ou o desenho a lapis
TIPOS = {"frase": "Frase", "pergunta": "Caixinha de pergunta", "selo": "Etiqueta", "camera": "Data de filmadora", "meme": "Texto de meme"}
MOLDURAS = {"": "Tela cheia", "claro": "Moldura branca", "escuro": "Moldura preta"}
CAMERA = ("z1", "z2", "x1", "x2", "y1", "y2")          # zoom (1 a 3) e lugar (0 a 1) no comeco e no fim da cena
# do que a receita antiga trazia, isto nao passa para a editada: deixou de ser do piloto, e os tempos sao outros
DO_PILOTO = ("piloto", "versao", "base", "ensinos", "legendas", "quando", "lugar", "velocidade", "vira", "etapas", "previa", "som", "porque", "transicoes")


def num(v, menor: float, maior: float, padrao: float | None = None) -> float:
    if v is None and padrao is not None:
        return padrao
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not menor - 1e-6 <= v <= maior + 1e-6:
        raise ValueError("um dos valores está fora do limite.")
    return min(max(float(v), menor), maior)


def ponto(v) -> list[float]:
    if not isinstance(v, (list, tuple)) or len(v) != 2:
        raise ValueError("enquadramento inválido.")
    return [round(num(x, 0, 1), 3) for x in v]


# ---------- da receita para a tela ----------
def abrir(r: dict) -> dict:
    n, vels = len(r["clipes"]), montagem.velocidades(r)
    jeitos, entradas = r.get("jeitos") or [{}] * n, r.get("transicoes") or [r.get("transicao", "seco")] * n
    z = r.get("zoom", 100) / 100              # o estudio antigo tinha um zoom so, para o Reel inteiro
    tudo = {"z1": z, "z2": z, "x1": .5, "x2": .5, "y1": .5, "y2": .5} if z > 1 else None
    cenas = []
    for (m, a, b), v, j, entra in zip(r["clipes"], vels, jeitos, entradas):
        c = {"midia": m, "dura": round((b - a) / v, 2), "entrada": entra, "camera": j.get("cam") or tudo}
        if fotos.e_foto(m):
            c |= {"efeito": j.get("m", "parada"), "foco": j.get("c", [.5, .5]), "pontos": j.get("p", []), "perto": j.get("l", .46), "vira": j.get("v"),
                  "verso": "anterior" if j.get("de") else "lapis"}
        else:
            c |= {"inicio": a, "vel": round(v, 2)}
        cenas.append(c)
    return {"projeto": r["projeto"], "cenas": cenas, "textos": _textos(r), "moldura": r.get("moldura") or "", **{k: r.get(k) for k in ("musica", "trilha")},
            "trilha_inicio": r.get("trilha_inicio", 0), "vol_original": r.get("vol_original", 0), "vol_trilha": r.get("vol_trilha", 80),
            "visual": r.get("visual", "natural"), "ajustes": {k: (r.get("ajustes") or {}).get(k, 0) for k in estudio.AJUSTES}, "estilo": r.get("estilo", "cartaz")}


def _textos(r: dict) -> list[dict]:
    total, estilo = montagem.duracao(r), r.get("estilo", "cartaz")
    if "letreiros" not in r:             # Reel do estudio antigo: um texto e as legendas da fala
        de, ate = {"inicio": (0, min(3, total)), "fim": (max(0, total - 3), total)}.get(r.get("quando"), (0, total))
        antigos = [{"texto": r["texto"], "lugar": r.get("lugar", "topo"), "cor": r.get("cor_texto", "auto"), "tamanho": r.get("tamanho", 100), "de": de, "ate": ate}] if r.get("texto") else []
        antigos += [{"texto": t, "lugar": "legenda", "cor": "branco", "tamanho": 80, "estilo": "limpo", "de": a, "ate": min(b, total)} for a, b, t in r.get("legendas") or []]
    else:
        antigos = r["letreiros"]
    saida: list[dict] = []
    for x in antigos:
        antes = saida[-1] if saida else None
        if antes and x.get("partes", 0) > 1 and antes.get("partes") == 1 and antes["texto"] == x["texto"] and abs(antes["ate"] - x["de"]) < .05:
            antes |= {"segunda": x["de"], "ate": x["ate"], "partes": 0}      # a mesma frase em dois tempos e uma frase so, com a hora da segunda linha
            continue
        tipo = x.get("tipo", "frase")
        saida.append({"tipo": tipo, "texto": x["texto"], "de": x["de"], "ate": x["ate"], "segunda": None, "bate": bool(x.get("pop")), "partes": x.get("partes", 0),
                      "estilo": x.get("estilo", estilo), "cor": x.get("cor", "auto"), "tamanho": x.get("tamanho", 100),
                      "altura": round(_altura(x) / 19.2) if tipo == "frase" else 0, **{k: x[k] for k in ("claro", "alto", "lado") if k in x}})
    for x in saida:
        x.pop("partes")
    return saida


def _altura(x: dict) -> float:
    lugar = x.get("lugar", "topo")
    return lugar if isinstance(lugar, (int, float)) else estudio.LUGARES[lugar]


# ---------- da tela para a receita ----------
def fechar(ed: dict, antiga: dict, material: dict[str, dict], sons: set) -> dict:
    """material: o que este trabalho tem, por id ({"dura": segundos} nos videos). antiga: a receita de onde a edicao partiu."""
    cenas = ed.get("cenas")
    if not isinstance(cenas, list) or not 1 <= len(cenas) <= CENAS:
        raise ValueError(f"o Reel precisa ter de 1 a {CENAS} cenas.")
    clipes, vels, jeitos, entradas = [], [], [], []
    for c in cenas:
        m = c.get("midia")
        if str(m) not in material or fotos.e_foto(m) != ("dura" not in material[str(m)]):
            raise ValueError("uma das cenas usa um arquivo que não está mais neste trabalho.")
        dura = round(num(c.get("dura"), .3, 30) * 30) / 30
        cam = _camera(c.get("camera"))
        if c.get("entrada", "seco") not in montagem.TRANSICAO:
            raise ValueError("entrada de cena desconhecida.")
        if fotos.e_foto(m):
            clipes.append([m, 0, round(dura, 4)])
            vels.append(1.0)
            jeitos.append(_jeito(c, dura, clipes, jeitos) | ({"cam": cam} if cam else {}))
        else:
            tem, vel = material[m if m in material else str(m)]["dura"], num(c.get("vel"), .5, 40, 1.0)
            vel = max(.5, min(vel, tem / dura))
            dura = min(dura, tem / vel)
            a = min(num(c.get("inicio"), 0, 36000, 0.0), max(0.0, tem - dura * vel))
            clipes.append([m, round(a, 4), round(a + dura * vel, 4)])
            vels.append(round(vel, 4))
            jeitos.append({"cam": cam} if cam else {})
        entradas.append(c.get("entrada", "seco"))
    total = sum((b - a) / v for (_, a, b), v in zip(clipes, vels))
    if total > TOTAL + .1:
        raise ValueError(f"o Reel pode ter até {round(TOTAL)} segundos.")
    if ed.get("moldura", "") not in MOLDURAS:
        raise ValueError("moldura desconhecida.")
    textos = ed.get("textos") or []
    if not isinstance(textos, list) or len(textos) > TEXTOS:
        raise ValueError(f"use até {TEXTOS} textos.")
    if ed.get("trilha") is not None and ed["trilha"] not in sons:
        raise ValueError("esse som não existe mais.")
    letreiros = [y for x in textos for y in _letreiros(x, total)]
    base = {k: antiga.get(k) for k in ("ritmo", "modelo", "tom", "formato", "moda", "inspirado") if antiga.get(k) is not None}
    escolhas = estudio.validar({k: v for k, v in {**base, "visual": ed.get("visual"), "ajustes": ed.get("ajustes"), "estilo": ed.get("estilo")}.items() if k in (*estudio.OPCOES, "ajustes") and v is not None})
    frase = next((x["texto"] for x in textos if x.get("texto")), "")
    return {k: v for k, v in {**escolhas, **base}.items() if k not in DO_PILOTO} | {
        "projeto": antiga["projeto"], "texto": frase, "clipes": clipes, "vels": vels, "jeitos": jeitos, "transicoes": entradas, "transicao": "seco",
        "letreiros": letreiros, "moldura": ed.get("moldura") or None, "musica": _musica(ed.get("musica")), "trilha": ed.get("trilha"),
        "trilha_inicio": num(ed.get("trilha_inicio"), 0, 3600, 0.0), "vol_original": round(num(ed.get("vol_original"), 0, 100, 0.0)), "vol_trilha": round(num(ed.get("vol_trilha"), 0, 100, 80.0)),
        "efeito": next((j["m"] for j in jeitos if j.get("m") in efeitos.MINIMO), None)}


def _camera(cam) -> dict | None:
    if not cam:
        return None
    if not isinstance(cam, dict):
        raise ValueError("movimento inválido.")
    q = {k: round(num(cam.get(k), 1 if k[0] == "z" else 0, 3 if k[0] == "z" else 1, 1.0 if k[0] == "z" else .5), 4) for k in CAMERA}
    return None if q["z1"] == q["z2"] == 1 else q


def _jeito(c: dict, dura: float, clipes: list, jeitos: list) -> dict:
    ef = c.get("efeito", "parada")
    if ef not in efeitos.EFEITOS:
        raise ValueError("efeito desconhecido.")
    pontos = c.get("pontos") or []
    if not isinstance(pontos, list) or len(pontos) > 6:
        raise ValueError("enquadramento inválido.")
    j = {"m": ef, "c": ponto(c.get("foco") or [.5, .5]), "p": [ponto(p) for p in pontos]}
    if ef == "detalhe":
        j["l"] = round(num(c.get("perto"), .15, 1, .46), 3)
    if ef in CONSTROI and c.get("vira") is not None:
        j["v"] = round(min(num(c["vira"], .2, 30), max(.2, dura - .3)), 3)
    antes = clipes[-2][0] if len(clipes) > 1 else None
    if ef in VERSO and c.get("verso", "anterior") == "anterior" and fotos.e_foto(antes) and antes != c["midia"]:
        j |= {"de": antes, "c2": jeitos[-1]["c"]}
    return j


def _letreiros(x: dict, total: float) -> list[dict]:
    tipo, texto = x.get("tipo", "frase"), estudio.limpar_texto(x.get("texto", ""))
    if tipo not in TIPOS or x.get("estilo", "cartaz") not in estudio.LETRAS or x.get("cor", "auto") not in estudio.CORES:
        raise ValueError("texto com uma opção desconhecida.")
    de, ate = num(x.get("de"), 0, 1000, 0.0), min(num(x.get("ate"), 0, 1000, total), round(total, 3))
    if not texto or de >= ate - .05:      # a cena dele foi apagada, ou ainda esta em branco
        return []
    y = {"tipo": tipo, "texto": texto, "de": round(de, 3), "ate": round(ate, 3), **({"pop": 1} if x.get("bate") else {})}
    if tipo == "frase":
        y |= {"estilo": x.get("estilo", "cartaz"), "cor": x.get("cor", "auto"), "tamanho": round(num(x.get("tamanho"), 40, 200, 100.0)), "lugar": round(num(x.get("altura"), 5, 95, 25.0) * 19.2)}
        meio = x.get("segunda")
        if meio is not None and "\n" in texto and de < num(meio, 0, 1000) < ate:
            return [{**y, "ate": round(meio, 3), "partes": 1}, {**y, "de": round(meio, 3), "partes": 9, "pop": 1}]
    else:
        y |= {"dy": round(num(x.get("altura"), -80, 80, 0.0) * 19.2), **{k: bool(x[k]) for k in ("claro", "alto") if k in x}}
    return [y]


def _musica(m) -> dict | None:
    """So a ficha da musica: o arquivo quem junta e o Instagram, na publicacao."""
    if not m:
        return None
    if not isinstance(m, dict) or not re.fullmatch(r"\d{5,30}", str(m.get("id"))) or m.get("tipo") not in ("music", "original_sound"):
        raise ValueError("música desconhecida.")
    dura = m.get("duracao")
    return {"id": str(m["id"]), "titulo": str(m.get("titulo") or "Sem nome")[:80], "autor": str(m.get("autor") or "")[:60], "tipo": m["tipo"],
            "duracao": dura if isinstance(dura, (int, float)) else None, "link": f"https://www.instagram.com/reels/audio/{m['id']}/"}


def do_zero(projeto: str, midias: list, material: dict[str, dict]) -> dict:
    """Um comeco simples com o que a pessoa escolheu: cortes secos, na ordem dela."""
    cenas = []
    for m in midias:
        x = material.get(str(m))
        if x is None:
            continue
        c = {"midia": m, "entrada": "seco", "camera": None}
        cenas.append(c | ({"dura": round(min(4.0, x["dura"]), 2), "inicio": x.get("comeco", 0), "vel": 1.0} if "dura" in x else
                          {"dura": 3.0, "efeito": "parada", "foco": x["foco"], "pontos": x["pontos"], "perto": .46, "vira": None, "verso": "anterior"}))
    if not cenas:
        raise ValueError("escolha pelo menos um arquivo deste trabalho.")
    return abrir({"projeto": projeto, "clipes": [["f0", 0, 1]], "letreiros": []}) | {"cenas": cenas[:CENAS]}
