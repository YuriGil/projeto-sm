"""Comeca o app de novo, como na primeira vez, sem esquecer o gosto da pessoa. Rode com o app parado.

Nada e apagado: videos, fotos, Reels e uma copia completa do banco vao para uma pasta guardada, fora do app.
Os Reels antigos viram lembrancas (tipo 'aprendido'): nao aparecem na tela, mas continuam ensinando o que ela gosta e quais frases ja viu.
Uso: python3 zerar.py PASTA_NOVA_ONDE_GUARDAR
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

DO_MATERIAL = ("audios", "visoes", "ensinos", "fichas", "fotos", "midias", "cartoes", "trabalhos")


def zerar(entrada: Path, dados: Path, guardar: Path, pausados: set[str]) -> dict:
    guardar.mkdir(mode=0o700, parents=True)               # se ja existir, para aqui: nunca mistura duas vezes
    con = sqlite3.connect(dados / "sm.db")
    copia = sqlite3.connect(guardar / "sm.db")
    con.backup(copia)
    if copia.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise RuntimeError("a copia do banco nao ficou boa: nada foi mudado")
    copia.close()
    conta = lambda t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
    saida = {"videos": conta("midias"), "fotos": conta("fotos")}
    with con:
        for i, d in con.execute("SELECT id,detalhe FROM sugestoes WHERE tipo='montagem'").fetchall():
            d = json.loads(d)
            d["projeto"] = "antes de zerar: " + d["projeto"]          # um trabalho novo com o mesmo nome nao herda estes Reels
            con.execute("UPDATE sugestoes SET tipo='aprendido', detalhe=? WHERE id=?", (json.dumps(d, ensure_ascii=False), i))
        con.execute("DELETE FROM decisoes WHERE sugestao IN (SELECT id FROM sugestoes WHERE tipo<>'aprendido')")
        con.execute("DELETE FROM sugestoes WHERE tipo<>'aprendido'")
        for t in DO_MATERIAL:
            con.execute(f"DELETE FROM {t}")
        con.execute("DELETE FROM ajustes WHERE chave='trabalho'")
        saida["lembrancas"] = con.execute("SELECT COUNT(*) FROM decisoes").fetchone()[0]
        # dentro da mesma gravacao: se uma mudanca de pasta falhar, o banco volta a ser o de antes
        (guardar / "entrada").mkdir()
        feitas: list[tuple[Path, Path]] = []
        try:
            for p in sorted(entrada.iterdir()):
                if p.name not in pausados:
                    feitas.append((p, guardar / "entrada" / p.name))
                    p.rename(feitas[-1][1])
            for nome in ("cache", "fotos"):
                feitas.append((dados / nome, guardar / nome))
                (dados / nome).rename(guardar / nome)
        except OSError:
            for de, para in reversed(feitas):
                if para.exists() and not de.exists():
                    para.rename(de)
            raise
        for nome in ("cache", "fotos"):
            (dados / nome).mkdir()
    con.close()
    return saida


if __name__ == "__main__":
    import app
    print(zerar(app.ENTRADA, app.DADOS, Path(sys.argv[1]), app.PAUSADOS))
