"""Agenda de posts: etapas, datas, legenda e arquivo para o Google Agenda.

Nada e publicado daqui. "Publicado" e so uma marca que a pessoa coloca.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta, timezone

ETAPAS = {"ideia": "Ideias", "produzir": "Para gravar", "aprovar": "Para revisar", "pronto": "Pronto para postar",
          "publicado": "Publicado"}
REDES = {"instagram": "Instagram", "tiktok": "TikTok", "youtube": "YouTube", "facebook": "Facebook"}
LIMITE_LEGENDA = 2200  # limite do Instagram

ESQUEMA = """
CREATE TABLE IF NOT EXISTS cartoes(
  id INTEGER PRIMARY KEY, titulo TEXT, etapa TEXT, data TEXT, legenda TEXT, redes TEXT,
  montagem INTEGER REFERENCES sugestoes(id), quando TEXT DEFAULT CURRENT_TIMESTAMP);
"""


def preparar(con: sqlite3.Connection) -> None:
    """Bancos criados antes das artes ainda nao tem esta coluna."""
    if "arte" not in {x["name"] for x in con.execute("PRAGMA table_info(cartoes)")}:
        con.execute("ALTER TABLE cartoes ADD COLUMN arte INTEGER REFERENCES artes(id)")


def validar(con: sqlite3.Connection, d: dict) -> dict:
    titulo = " ".join(str(d.get("titulo") or "").split())
    if not 1 <= len(titulo) <= 80:
        raise ValueError("Dê um título de até 80 letras.")
    if d.get("etapa") not in ETAPAS:
        raise ValueError("Etapa desconhecida.")
    data = str(d.get("data") or "")
    if data:
        try:
            data = date.fromisoformat(data).isoformat()
        except ValueError:
            raise ValueError("Data inválida.") from None
    legenda = str(d.get("legenda") or "").strip()
    if len(legenda) > LIMITE_LEGENDA:
        raise ValueError("A legenda passou de 2.200 letras.")
    redes = d.get("redes") or []
    if not isinstance(redes, list) or any(r not in REDES for r in redes):
        raise ValueError("Rede desconhecida.")
    montagem = d.get("montagem") or None
    if montagem and not con.execute("SELECT 1 FROM sugestoes WHERE id=? AND tipo='montagem'", (int(montagem),)).fetchone():
        raise ValueError("Reel não encontrado.")
    arte = d.get("arte") or None
    if arte and not con.execute("SELECT 1 FROM artes WHERE id=?", (int(arte),)).fetchone():
        raise ValueError("Arte não encontrada.")
    return {"arte": int(arte) if arte else None, "titulo": titulo, "etapa": d["etapa"], "data": data, "legenda": legenda,
            "redes": json.dumps([r for r in REDES if r in redes]), "montagem": int(montagem) if montagem else None}


def salvar(con: sqlite3.Connection, d: dict) -> None:
    numero = int(d["id"]) if d.get("id") else None
    if numero and not con.execute("SELECT 1 FROM cartoes WHERE id=?", (numero,)).fetchone():
        raise ValueError("Esse post não existe mais.")
    if numero and d.get("apagar") is True:
        con.execute("DELETE FROM cartoes WHERE id=?", (numero,))
        return
    c = validar(con, d)
    if numero:
        con.execute("UPDATE cartoes SET titulo=:titulo, etapa=:etapa, data=:data, legenda=:legenda, redes=:redes, "
                    "montagem=:montagem, arte=:arte WHERE id=:id", {**c, "id": numero})
    else:
        con.execute("INSERT INTO cartoes(titulo,etapa,data,legenda,redes,montagem,arte) "
                    "VALUES(:titulo,:etapa,:data,:legenda,:redes,:montagem,:arte)", c)


def listar(con: sqlite3.Connection) -> list[dict]:
    return [{**dict(x), "redes": json.loads(x["redes"])} for x in con.execute(
        "SELECT id,titulo,etapa,data,legenda,redes,montagem,arte FROM cartoes ORDER BY data='', data, id")]


def guardar_reel(con: sqlite3.Connection, montagem: int, detalhe: str) -> None:
    """Reel com "Eu postaria" entra sozinho na agenda, uma vez so."""
    if con.execute("SELECT 1 FROM cartoes WHERE montagem=?", (montagem,)).fetchone():
        return
    r = json.loads(detalhe)
    titulo = " ".join((r.get("texto") or f"Reel {r['projeto']}").split())[:80]
    salvar(con, {"titulo": titulo, "etapa": "pronto", "redes": ["instagram"], "montagem": montagem})


def marcar_publicado(con: sqlite3.Connection, montagem: int, detalhe: str, legenda: str, dia: date) -> None:
    """O Reel saiu de verdade: o cartao dele vai para Publicado."""
    guardar_reel(con, montagem, detalhe)
    con.execute("UPDATE cartoes SET etapa='publicado', legenda=?, data=? WHERE montagem=?", (legenda, dia.isoformat(), montagem))


def montar_semana(con: sqlite3.Connection, ideias: list[dict], hoje: date) -> None:
    """Tres ideias do nicho em dias alternados e livres, sem repetir o que ja esta em andamento."""
    feitos = listar(con)
    abertas = {c["titulo"] for c in feitos if c["etapa"] != "publicado"}
    ocupados = {c["data"] for c in feitos}
    novas = [i for i in ideias if i["titulo"] not in abertas][:3]
    dias = [d for d in ((hoje + timedelta(days=n)).isoformat() for n in (1, 3, 5)) if d not in ocupados]
    if not dias:
        raise ValueError("sua semana já está montada.")
    if not novas:
        raise ValueError("todas as ideias já estão na agenda.")
    for ideia, dia in zip(novas, dias):
        salvar(con, {"titulo": ideia["titulo"], "etapa": "produzir", "data": dia, "redes": ["instagram"]})


def domingo(ano: int, mes: int, qual: int) -> date:
    primeiro = date(ano, mes, 1)
    return primeiro + timedelta(days=(6 - primeiro.weekday()) % 7 + 7 * (qual - 1))


def datas(hoje: date, dias: int = 60) -> list[dict]:
    """Datas comemorativas do Brasil nos proximos dias. Calculadas aqui, sem internet."""
    lista = []
    for ano in (hoje.year, hoje.year + 1):
        nov = date(ano, 11, 1)
        quinta = nov + timedelta(days=(3 - nov.weekday()) % 7 + 21)
        lista += [(date(ano, 1, 1), "Ano Novo"), (date(ano, 3, 8), "Dia da Mulher"), (domingo(ano, 5, 2), "Dia das Mães"),
                  (date(ano, 6, 12), "Dia dos Namorados"), (domingo(ano, 8, 2), "Dia dos Pais"),
                  (date(ano, 10, 12), "Dia das Crianças"), (date(ano, 10, 31), "Halloween"),
                  (quinta + timedelta(days=1), "Black Friday"), (date(ano, 12, 25), "Natal")]
        lista += [(date(ano, m, 13), "Sexta-feira 13") for m in range(1, 13) if date(ano, m, 13).weekday() == 4]
    return [{"data": d.isoformat(), "nome": n} for d, n in sorted(lista) if 0 <= (d - hoje).days <= dias]


def _linha(texto: str) -> str:
    """O formato .ics pede linhas de ate 75 bytes; o resto continua na linha de baixo."""
    saida, atual = [], ""
    for letra in texto:
        if len((atual + letra).encode()) > 73:
            saida.append(atual)
            atual = ""
        atual += letra
    return "\r\n ".join([*saida, atual])


def calendario(cartoes: list[dict]) -> bytes:
    """Arquivo .ics: o Google Agenda importa, e outros calendarios tambem."""
    def limpo(t: str) -> str:
        t = t.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
        return "\\n".join(t.splitlines())
    agora = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    linhas = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Projeto SM//Agenda//PT", "CALSCALE:GREGORIAN"]
    for c in cartoes:
        if not c["data"] or c["etapa"] == "publicado":
            continue
        dia = date.fromisoformat(c["data"])
        linhas += ["BEGIN:VEVENT", f"UID:post-{c['id']}@projeto-sm", f"DTSTAMP:{agora}", f"DTSTART;VALUE=DATE:{dia:%Y%m%d}",
                   f"DTEND;VALUE=DATE:{dia + timedelta(days=1):%Y%m%d}", "SUMMARY:" + limpo("Post: " + c["titulo"]),
                   "DESCRIPTION:" + limpo(ETAPAS[c["etapa"]] + "\n" + c["legenda"]), "END:VEVENT"]
    return ("\r\n".join(_linha(x) for x in [*linhas, "END:VCALENDAR"]) + "\r\n").encode()
