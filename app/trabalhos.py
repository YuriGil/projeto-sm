"""Trabalhos: o que a pessoa enviou e o que ela escolheu usar.

Cada trabalho e uma pasta dentro da entrada. O nome que aparece na tela pode mudar; a pasta, nao.
midias.usar: 1 = a pessoa quer usar; 0 = nao quer; vazio = veio pela pasta de um trabalho que ela ainda nao aprovou, vale so o que ela aprovar.
"""
from __future__ import annotations

import re
import shutil
import sqlite3
import threading
from pathlib import Path

VIDEOS = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
FOTOS = {".jpg", ".jpeg", ".png", ".webp"}
LIMITE_VIDEO = 3_000_000_000
LIMITE_FOTO = 40_000_000
FOLGA = 8_000_000_000      # nunca encher o disco do servidor
POR_VIDEO = 2              # trechos e capas que entram sozinhos quando a pessoa ainda nao escolheu
COMPRIDO = 25.0            # trecho deste tamanho (segundos) entra mesmo sem estar entre os melhores: acelerado, ele conta o processo

ESQUEMA = """
CREATE TABLE IF NOT EXISTS trabalhos(
  pasta TEXT PRIMARY KEY, nome TEXT, tema TEXT DEFAULT '', autorizado INTEGER, quando TEXT DEFAULT CURRENT_TIMESTAMP);
"""


def preparar(con: sqlite3.Connection, entrada: Path) -> None:
    for tabela, coluna in (("midias", "usar INTEGER"), ("fotos", "projeto TEXT DEFAULT ''"), ("fotos", "usar INTEGER DEFAULT 1"),
                           ("trabalhos", "nicho TEXT DEFAULT 'tatuagem'")):
        if coluna.split()[0] not in {x["name"] for x in con.execute(f"PRAGMA table_info({tabela})")}:
            con.execute(f"ALTER TABLE {tabela} ADD COLUMN {coluna}")
    con.execute("INSERT OR IGNORE INTO trabalhos(pasta,nome) SELECT DISTINCT projeto,projeto FROM midias")
    for resto in entrada.glob("*/.recebendo_*"):   # envio que a queda de luz interrompeu
        resto.unlink(missing_ok=True)


def listar(con: sqlite3.Connection, pausados: set[str]) -> list[dict]:
    return [dict(x) for x in con.execute(
        """SELECT pasta,nome,tema,nicho,(SELECT COUNT(*) FROM midias WHERE projeto=pasta) AS videos,
           (SELECT COUNT(*) FROM fotos WHERE projeto=pasta) AS fotos FROM trabalhos ORDER BY rowid DESC""")
        if x["pasta"] not in pausados]


def atual(con: sqlite3.Connection, pausados: set[str]) -> str:
    x = con.execute("SELECT valor FROM ajustes WHERE chave='trabalho'").fetchone()
    pastas = [t["pasta"] for t in listar(con, pausados)]
    return x["valor"] if x and x["valor"] in pastas else (pastas or [""])[0]


def existe(con: sqlite3.Connection, pasta: str, pausados: set[str]) -> str:
    if pasta in pausados or not con.execute("SELECT 1 FROM trabalhos WHERE pasta=?", (pasta,)).fetchone():
        raise ValueError("esse trabalho não existe mais.")
    return pasta


def nome_limpo(texto) -> str:
    nome = " ".join("".join(c for c in str(texto or "") if c.isprintable()).split())
    if not 1 <= len(nome) <= 40:
        raise ValueError("dê um nome de até 40 letras para o trabalho.")
    return nome


def mudar(con: sqlite3.Connection, d: dict, entrada: Path, nichos: dict[str, dict], pausados: set[str]) -> None:
    """Cria, escolhe, renomeia ou apaga (so vazio) um trabalho."""
    tema, nicho = d.get("tema"), d.get("nicho")
    if nicho is not None and nicho not in nichos:
        raise ValueError("Área desconhecida.")
    do_trabalho = nicho or ("pasta" in d and (con.execute("SELECT nicho FROM trabalhos WHERE pasta=?", (str(d["pasta"]),)).fetchone() or [None])[0]) \
        or next(iter(nichos))
    if tema is not None and tema not in ["", *nichos[do_trabalho]["estilos"]]:
        raise ValueError("Tema desconhecido.")
    if "pasta" not in d:
        nome = nome_limpo(d.get("nome"))
        if d.get("autorizado") is not True:
            raise ValueError("confirme que você pode usar as imagens.")
        if con.execute("SELECT 1 FROM trabalhos WHERE lower(nome)=lower(?)", (nome,)).fetchone():
            raise ValueError("já existe um trabalho com esse nome.")
        base = re.sub(r"[^A-Za-z0-9]+", "_", nome).strip("_")[:40] or "trabalho"
        ocupadas = {p.name.lower() for p in entrada.iterdir()} | {p.lower() for p in pausados} \
            | {x["pasta"].lower() for x in con.execute("SELECT pasta FROM trabalhos")}
        pasta = next(p for p in (base, *(f"{base}_{n}" for n in range(2, 999))) if p.lower() not in ocupadas)
        (entrada / pasta).mkdir(mode=0o700)
        con.execute("INSERT INTO trabalhos(pasta,nome,tema,autorizado,nicho) VALUES(?,?,?,1,?)", (pasta, nome, tema or "", do_trabalho))
    else:
        pasta = existe(con, str(d["pasta"]), pausados)
        if d.get("apagar") is True:
            if con.execute("SELECT 1 FROM midias WHERE projeto=? UNION SELECT 1 FROM fotos WHERE projeto=?", (pasta, pasta)).fetchone():
                raise ValueError("apague primeiro os arquivos deste trabalho.")
            con.execute("DELETE FROM trabalhos WHERE pasta=?", (pasta,))
            try:
                (entrada / pasta).rmdir()
            except OSError:   # sobrou algo que nao veio pelo app: nao mexer
                pass
            return
        if "nome" in d:
            con.execute("UPDATE trabalhos SET nome=? WHERE pasta=?", (nome_limpo(d["nome"]), pasta))
        if nicho is not None:   # outra area: outros temas, e a visao precisa procurar outras coisas
            con.execute("UPDATE trabalhos SET nicho=?, tema='' WHERE pasta=? AND nicho<>?", (nicho, pasta, nicho))
            if con.execute("SELECT changes()").fetchone()[0]:
                for tabela in ("visoes", "ensinos"):
                    con.execute(f"DELETE FROM {tabela} WHERE midia IN (SELECT id FROM midias WHERE projeto=?)", (pasta,))
            if tema is None:
                return
        if tema is not None:
            con.execute("UPDATE trabalhos SET tema=? WHERE pasta=?", (tema, pasta))
            return
        if "nome" in d:
            return
    con.execute("INSERT OR REPLACE INTO ajustes VALUES('trabalho',?)", (pasta,))


def nome_de_arquivo(nome: str) -> str:
    """So o nome, sem caminho e sem caractere perigoso. A data que o celular poe no nome e preservada."""
    nome = re.sub(r"[^\w .()-]", "_", re.split(r"[\\/]", nome)[-1]).strip(" .")
    base, ponto, final = nome.rpartition(".")
    if not ponto or not base:
        raise ValueError("esse arquivo está sem nome ou sem tipo.")
    return base[:80] + "." + final.lower()


def receber_video(fonte, tamanho: int, nome: str, destino: Path) -> Path:
    """Grava aos poucos (video grande nao cabe na memoria) e so aparece quando chegou inteiro."""
    if shutil.disk_usage(destino).free - tamanho < FOLGA:
        raise ValueError("o servidor está quase sem espaço. Apague algo antes de enviar.")
    parcial = destino / f".recebendo_{threading.get_ident()}"
    try:
        falta = tamanho
        with parcial.open("wb") as saida:
            while falta:
                pedaco = fonte.read(min(falta, 1_000_000))
                if not pedaco:
                    raise ValueError("o envio parou no meio. Tente de novo.")
                saida.write(pedaco)
                falta -= len(pedaco)
        base, final = nome.rsplit(".", 1)
        pronto = next(p for p in (destino / nome, *(destino / f"{base}_{n}.{final}" for n in range(2, 999))) if not p.exists())
        parcial.rename(pronto)
        return pronto
    finally:
        parcial.unlink(missing_ok=True)


def liberar(con: sqlite3.Connection, pausados: set[str]) -> None:
    """Video posto na pasta de um trabalho que a pessoa ja autorizou ou aprovou entra sozinho, igual ao enviado pela tela. Um toque em "Usando" desliga."""
    livres = {x[0] for x in con.execute("""SELECT pasta FROM trabalhos WHERE autorizado=1 UNION SELECT m.projeto FROM decisoes d
        JOIN sugestoes s ON s.id=d.sugestao JOIN midias m ON m.id=s.midia WHERE d.acao IN ('gostei','trocar')""")} - pausados
    con.executemany("""UPDATE midias SET usar=1 WHERE usar IS NULL AND projeto=? AND NOT EXISTS
        (SELECT 1 FROM decisoes d JOIN sugestoes s ON s.id=d.sugestao WHERE s.midia=midias.id)""", [(p,) for p in livres])


def automaticos(con: sqlite3.Connection, tipo: str) -> list[dict]:
    """Melhores trechos ou capas dos videos que a pessoa marcou para usar e em que ela ainda nao escolheu nada."""
    saida, por_midia = [], {}
    for x in con.execute("""
        SELECT s.id, s.midia, m.projeto, m.arquivo, m.modificado, s.inicio, s.fim, s.nota,
          (SELECT d.acao FROM decisoes d WHERE d.sugestao=s.id ORDER BY d.id DESC LIMIT 1) AS acao,
          (SELECT d.acao FROM decisoes d JOIN sugestoes v ON v.id=d.sugestao WHERE v.midia=m.id AND v.tipo='video'
           ORDER BY d.id DESC LIMIT 1) AS video
        FROM sugestoes s JOIN midias m ON m.id=s.midia WHERE m.usar=1 AND s.tipo=? ORDER BY s.nota DESC, s.id""", (tipo,)):
        por_midia.setdefault(x["midia"], []).append(dict(x))
    for lista in por_midia.values():
        if any(x["acao"] in ("gostei", "trocar") for x in lista) or lista[0]["video"] == "descartar":
            continue
        livres = [x for x in lista if x["acao"] is None]
        saida += livres[:POR_VIDEO] + [x for x in livres[POR_VIDEO:] if tipo == "trecho" and x["fim"] - x["inicio"] >= COMPRIDO]
    return saida


def mudar_material(con: sqlite3.Connection, d: dict, entrada: Path, dados: Path, pausados: set[str]) -> list[Path]:
    """Liga, desliga ou apaga um video ou foto. Devolve os arquivos a apagar depois de gravar no banco."""
    i, tabela = int(d["id"]), {"video": "midias", "foto": "fotos"}[d["tipo"]]
    x = con.execute(f"SELECT * FROM {tabela} WHERE id=?", (i,)).fetchone()
    if not x or x["projeto"] in pausados:
        raise ValueError("esse arquivo não existe mais.")
    if d.get("apagar") is not True:
        con.execute(f"UPDATE {tabela} SET usar=? WHERE id=?", (int(d["usar"] is True), i))
        return []
    if tabela == "fotos":
        con.execute("DELETE FROM fotos WHERE id=?", (i,))
        return [dados / "fotos" / f"{i}.jpg"]
    if x["estado"] == "analisando":
        raise ValueError("espere a análise deste vídeo terminar.")
    sugestoes = [s["id"] for s in con.execute("SELECT id FROM sugestoes WHERE midia=?", (i,))]
    for s in sugestoes:
        con.execute("DELETE FROM decisoes WHERE sugestao=?", (s,))
    con.execute("DELETE FROM sugestoes WHERE midia=?", (i,))
    con.execute("DELETE FROM audios WHERE midia=?", (i,))
    con.execute("DELETE FROM visoes WHERE midia=?", (i,))
    con.execute("DELETE FROM ensinos WHERE midia=?", (i,))
    con.execute("DELETE FROM midias WHERE id=?", (i,))
    cache = dados / "cache"
    return [entrada / x["arquivo"], cache / f"{i}.mp4", cache / f"{i}.npy", *(cache / f"capa_{s}.jpg" for s in sugestoes),
            *(f for s in sugestoes for f in cache.glob(f"foto_c{s}_*.jpg"))]
