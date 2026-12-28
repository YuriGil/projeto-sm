"""O que aparece em cada momento do video: resultado pronto, processo ou nada util.

Os grupos vem do arquivo do nicho ("visao"); trocar o JSON troca o que o app procura.
Sem o modelo instalado, ou se ele falhar, tudo continua funcionando so com nitidez e movimento.
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import tempfile
from pathlib import Path

import numpy as np

FERRAMENTA = os.environ.get("SM_VISAO", str(Path.home() / "sm-ferramentas" / "visao"))   # vazio: desligada
ESQUEMA = """
CREATE TABLE IF NOT EXISTS visoes(midia INTEGER PRIMARY KEY, quadros TEXT);
CREATE TABLE IF NOT EXISTS ensinos(midia INTEGER, segundo REAL, grupo TEXT, PRIMARY KEY(midia, segundo));
"""   # ensinos.segundo = -1: vale para o video inteiro
E_RESULTADO = 0.5   # media do trecho para dizer que ele mostra o resultado
E_INUTIL = 0.6
# Medido em 26/12/2026 com 57 quadros conferidos pela pessoa: o modelo acertou 23. Palpite nao vira certeza:
# so o que a pessoa confirmou diz que ha resultado, poe nome na etapa ou tira um trecho por falta de contexto.
PALPITE = 0.4


def ligada() -> bool:
    p = Path(FERRAMENTA)
    return bool(FERRAMENTA) and (p / "venv/bin/python").is_file() and (p / "vision_model.onnx").is_file()


LADO = 224   # tamanho da imagem que o modelo le


def comparar(imagens: np.ndarray, grupos: dict[str, list[str]]) -> np.ndarray:
    """Semelhanca de cada imagem (LADO x LADO, RGB) com cada grupo de frases."""
    with tempfile.TemporaryDirectory() as pasta:
        np.save(Path(pasta) / "imagens.npy", imagens)
        return np.array(_rodar(Path(pasta) / "imagens.npy", grupos))


def olhar(video: Path, nicho: dict) -> list:
    return _rodar(video, {k: v["frases"] for k, v in nicho["visao"].items()})


def _rodar(video: Path, grupos: dict) -> list:
    p = Path(FERRAMENTA)
    r = subprocess.run(["nice", "-n", "10", str(p / "venv/bin/python"), "-B", str(Path(__file__).with_name("visao_modelo.py")),
                        str(p), str(video)], input=json.dumps(grupos), capture_output=True, text=True, check=True, timeout=3600)
    return json.loads(r.stdout)


def pendente(con: sqlite3.Connection, pausados: set[str]) -> sqlite3.Row | None:
    return next((x for x in con.execute("""SELECT m.id,m.projeto FROM midias m LEFT JOIN visoes v ON v.midia=m.id
        WHERE m.estado='pronto' AND m.usar IS NOT 0 AND v.midia IS NULL
        AND m.id NOT IN (SELECT midia FROM ensinos) ORDER BY m.duracao""") if x["projeto"] not in pausados), None)


def guardar(con: sqlite3.Connection, midia: int, quadros: list) -> None:
    con.execute("INSERT OR REPLACE INTO visoes VALUES(?,?)", (midia, json.dumps(quadros)))


def preparar(con: sqlite3.Connection, nichos: dict[str, dict]) -> None:
    """Mudaram os grupos do nicho: esquece o palpite antigo e olha de novo. O que a pessoa ensinou fica."""
    for x in con.execute("""SELECT v.midia, v.quadros, t.nicho FROM visoes v JOIN midias m ON m.id=v.midia
                            JOIN trabalhos t ON t.pasta=m.projeto""").fetchall():
        q = json.loads(x["quadros"])
        if q and set(q[0][1]) != set(nichos[x["nicho"]]["visao"]):
            con.execute("DELETE FROM visoes WHERE midia=?", (x["midia"],))


def ensinar(con: sqlite3.Connection, midia: int, grupo: str, nicho: dict) -> None:
    if grupo not in nicho["visao"]:
        raise ValueError("Opção desconhecida.")
    con.execute("DELETE FROM ensinos WHERE midia=?", (midia,))
    con.execute("INSERT INTO ensinos VALUES(?,-1,?)", (midia, grupo))


def ler(con: sqlite3.Connection, nichos: dict[str, dict]) -> dict[int, dict]:
    """Por video: 't' (segundos), 'grupos' (um por momento), 'certo' e a forca de 'resultado', 'nada' e 'contexto'.

    'certo' = a pessoa confirmou. Video nem visto nem ensinado fica de fora.
    """
    ensinos, saida = {}, {}
    for x in con.execute("SELECT * FROM ensinos ORDER BY midia, segundo"):
        ensinos.setdefault(x["midia"], []).append((max(x["segundo"], 0.0), x["grupo"]))
    for x in con.execute("""SELECT m.id, t.nicho, v.quadros FROM midias m JOIN trabalhos t ON t.pasta=m.projeto
                            LEFT JOIN visoes v ON v.midia=m.id"""):
        dicas = nichos[x["nicho"]]["visao"]
        certos = [(s, g) for s, g in ensinos.get(x["id"], ()) if g in dicas]
        q = [[s, {g: 1.0}] for s, g in certos] or json.loads(x["quadros"] or "[]")
        if q:
            soma = lambda papel: np.array([sum(v for g, v in notas.items() if dicas.get(g, {}).get("papel") == papel) for _, notas in q])
            saida[x["id"]] = {"t": np.array([s for s, _ in q], float), "grupos": [max(n, key=n.get) for _, n in q],
                              "certo": bool(certos), "resultado": soma("resultado") * (1 if certos else PALPITE),
                              "nada": soma("nada"), "contexto": soma("contexto") if certos else np.zeros(len(q)), "dicas": dicas}
    return saida


def etapa(visto: dict | None, a: float, b: float) -> str | None:
    """O que a pessoa disse que aparece ali. None: ninguem confirmou."""
    if not visto or not visto["certo"]:
        return None
    perto = [g for s, g in zip(visto["t"], visto["grupos"]) if a - 0.5 <= s <= b + 0.5] or \
        [visto["grupos"][int(np.abs(visto["t"] - (a + b) / 2).argmin())]]
    return max(dict.fromkeys(perto), key=perto.count)


def resumo(visto: dict | None) -> dict | None:
    """Para a tela: o grupo mais comum do video e se e palpite ou certeza."""
    if not visto:
        return None
    return {"grupo": max(dict.fromkeys(visto["grupos"]), key=visto["grupos"].count), "certo": visto["certo"],
            "varios": visto["certo"] and len(set(visto["grupos"])) > 1}


def parece(visto: dict | None, papel: str, a: float, b: float) -> float:
    """Em que parte do pedaco o palpite mais forte e daquele papel (0 a 1). Continua sendo palpite."""
    dentro = [g for s, g in zip(visto["t"], visto["grupos"]) if a - .5 <= s <= b + .5] if visto else []
    return sum(visto["dicas"].get(g, {}).get("papel") == papel for g in dentro) / len(dentro) if dentro else 0.0


def media(visto: dict | None, papel: str, a: float, b: float) -> float | None:
    """Quanto do pedaco mostra aquilo. None: o video nao foi visto."""
    if not visto:
        return None
    dentro = (visto["t"] >= a) & (visto["t"] <= b)
    if not dentro.any():
        return float(np.interp((a + b) / 2, visto["t"], visto[papel]))
    return float(visto[papel][dentro].mean())
