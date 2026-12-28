"""Instagram pela API oficial da Meta: publicar um Reel que a pessoa aprovou e ler os resultados.

- Nada e publicado sozinho: so com o pedido da pessoa, um Reel por vez.
- Se a resposta da publicacao se perder, o estado vira "incerto" e NUNCA tentamos de novo sozinhos.
- A chave vai so no cabecalho. As respostas trazem links ("paging") com a chave dentro: nunca guardar nem mostrar.
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from statistics import median

import aprendizado

VERSAO = "v27.0"
BASE = os.environ.get("SM_INSTAGRAM", "https://graph.facebook.com")
ENVIO = os.environ.get("SM_INSTAGRAM_ENVIO", "https://rupload.facebook.com")
INTERVALO = 3 * 3600
PAUSA_ENTRE_PERFIS = 1.0
MINIMO = 5             # posts com numeros, antes de aprender qualquer coisa
MADURO = 48 * 3600     # a Meta pode levar ate 48 h para fechar os numeros
ESPERAS = (10, 20, 30, 60, 60, 60, 60)   # segundos entre as perguntas "ja processou?"
LIMITE_LEGENDA, LIMITE_ARQUIVO = 2200, 300_000_000
METRICAS = {"REELS": "views,reach,likes,comments,saved,shares,ig_reels_avg_watch_time",
            "FEED": "views,reach,likes,comments,saved,shares"}
TRAVA, TRAVA_PUBLICAR = threading.Lock(), threading.Lock()

ESQUEMA = """
CREATE TABLE IF NOT EXISTS publicacoes(
  id INTEGER PRIMARY KEY, rede TEXT, montagem INTEGER REFERENCES sugestoes(id), legenda TEXT, estado TEXT,
  erro TEXT DEFAULT '', media TEXT, link TEXT, quando INTEGER);
CREATE TABLE IF NOT EXISTS resultados(
  media TEXT PRIMARY KEY, rede TEXT, tipo TEXT, legenda TEXT, link TEXT, publicado TEXT, numeros TEXT, buscado INTEGER);
CREATE TABLE IF NOT EXISTS admirados(
  link TEXT PRIMARY KEY, perfil TEXT, legenda TEXT, publicado TEXT, vistas INTEGER, vezes REAL, buscado INTEGER);
CREATE TABLE IF NOT EXISTS comentarios(
  id TEXT PRIMARY KEY, media TEXT, autor TEXT, texto TEXT, quando TEXT, resposta TEXT, estado TEXT DEFAULT 'novo');
"""


class Falha(Exception):
    """Erro ja traduzido para a pessoa. Nunca contem a chave."""


class Pausa(Falha):
    """Nao adianta insistir agora: limite de uso ou chave vencida."""


class Incerto(Falha):
    """O pedido saiu, mas a resposta se perdeu."""


def preparar(con) -> None:
    con.execute("UPDATE publicacoes SET estado='incerto', erro='O servidor reiniciou no meio do envio.' WHERE estado='publicando'")
    con.execute("UPDATE publicacoes SET estado='falhou', erro='O servidor reiniciou no meio do envio. Nada foi publicado.' WHERE estado='enviando'")
    con.execute("UPDATE comentarios SET estado='incerto' WHERE estado='enviando'")


def ler_chave(dados: Path) -> str:
    try:
        chave = (dados / "instagram.key").read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return ""
    return chave if re.fullmatch(r"[\w-]{60,900}", chave) else ""


def _abrir(pedido, tempo: int) -> dict:
    try:
        with urllib.request.urlopen(pedido, timeout=tempo) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            with e:
                erro = json.load(e)["error"]
        except Exception:
            erro = {}
        codigo = erro.get("code")
        print("instagram:", e.code, codigo, erro.get("error_subcode"), file=sys.stderr)
        if codigo == 190:
            raise Pausa("A chave do Instagram venceu ou foi cancelada. Gere outra e rode LIGAR_INSTAGRAM.cmd.") from None
        if codigo in (4, 17, 32, 613, 80002) or e.code == 429:
            raise Pausa("O Instagram pediu uma pausa. Tente de novo mais tarde.") from None
        if codigo in (10, 200):
            raise Falha("Falta uma permissão no app da Meta para fazer isso.") from None
        if e.code >= 500:
            raise Incerto("O Instagram está com problema agora.") from None
        raise Falha(f"O Instagram recusou (código {codigo or e.code}).") from None
    except (OSError, ValueError):
        raise Incerto("Não consegui falar com o Instagram.") from None


def pedir(chave: str, rota: str, dados: dict | None = None, **q) -> dict:
    """GET, ou POST quando houver 'dados'."""
    corpo = urllib.parse.urlencode(dados).encode() if dados is not None else None
    endereco = f"{BASE}/{VERSAO}/{rota}" + ("?" + urllib.parse.urlencode(q) if q else "")
    return _abrir(urllib.request.Request(endereco, corpo, {"Authorization": "Bearer " + chave}), 60)


# ---------- publicar ----------
def validar_legenda(texto) -> str:
    texto = str(texto or "").strip()
    if len(texto) > LIMITE_LEGENDA:
        raise ValueError("A legenda passou de 2.200 letras.")
    if len(re.findall(r"#\w", texto)) > 30 or len(re.findall(r"@\w", texto)) > 20:
        raise ValueError("O Instagram aceita até 30 hashtags e 20 marcações por post.")
    return texto


def mandar_video(chave: str, conta: str, arquivo: Path, legenda: str, musica: dict | None = None) -> str:
    """Envia o arquivo e espera o Instagram processar. Ainda NAO publica. Devolve o numero do envio."""
    tamanho = arquivo.stat().st_size
    if tamanho > LIMITE_ARQUIVO:
        raise Falha("O vídeo passou de 300 MB, o limite do Instagram.")
    pedido = {"media_type": "REELS", "upload_type": "resumable", "caption": legenda}
    if musica:
        pedido["audio_configuration"] = json.dumps(musica)
    caixa = pedir(chave, f"{conta}/media", pedido)["id"]
    with arquivo.open("rb") as h:
        r = _abrir(urllib.request.Request(f"{ENVIO}/ig-api-upload/{VERSAO}/{caixa}", h, {
            "Authorization": "OAuth " + chave, "offset": "0", "file_size": str(tamanho), "Content-Length": str(tamanho),
            "Content-Type": "application/octet-stream"}), 600)
    if not r.get("success"):
        raise Falha("O Instagram não recebeu o vídeo inteiro.")
    for espera in ESPERAS:
        time.sleep(espera)
        estado = pedir(chave, caixa, fields="status_code")["status_code"]
        if estado == "FINISHED":
            return caixa
        if estado != "IN_PROGRESS":
            raise Falha("O Instagram não conseguiu processar este vídeo.")
    raise Falha("O Instagram demorou demais para processar o vídeo.")


def pedir_publicacao(con, d: dict, dados: Path, pausados: set) -> dict:
    """Confere tudo e registra o pedido. Quem chama dispara publicar() em segundo plano."""
    montagem, legenda = int(d["montagem"]), validar_legenda(d.get("legenda"))
    s = situacao(con)
    if not ler_chave(dados) or not s.get("conta"):
        raise ValueError("O Instagram ainda não está ligado.")
    if d.get("conta") != s["conta"]["username"]:
        raise ValueError("A conta mudou. Atualize a página e confira.")
    if d.get("autorizado") is not True:
        raise ValueError("Confirme que quem aparece autorizou este post.")
    musica = None
    if d.get("musica"):
        numero, volume = str(d["musica"].get("id")), d.get("vol_musica", 100)
        if not re.fullmatch(r"\d{5,30}", numero) or isinstance(volume, bool) or not isinstance(volume, int) or not 1 <= volume <= 100:
            raise ValueError("Escolha a música de novo.")
        musica = {"audio_id": numero, "audio_volume": volume}
    x = con.execute("SELECT detalhe FROM sugestoes WHERE id=? AND tipo='montagem'", (montagem,)).fetchone()
    if not x or json.loads(x["detalhe"])["projeto"] in pausados:
        raise ValueError("Reel não encontrado.")
    arquivo = dados / "cache" / f"montagem_{montagem}.mp4"
    if not arquivo.is_file():
        raise ValueError("O arquivo deste Reel não existe mais. Monte de novo.")
    if con.execute("SELECT 1 FROM publicacoes WHERE rede='instagram' AND estado IN ('enviando','publicando')").fetchone():
        raise ValueError("Já estou publicando outro. Espere terminar.")
    anterior = con.execute("SELECT estado FROM publicacoes WHERE rede='instagram' AND montagem=? ORDER BY id DESC LIMIT 1", (montagem,)).fetchone()
    if anterior and anterior["estado"] == "publicado":
        raise ValueError("Este Reel já foi publicado.")
    if anterior and anterior["estado"] == "incerto" and d.get("conferi") is not True:
        raise ValueError("Confira no Instagram se este Reel já apareceu lá.")
    i = con.execute("INSERT INTO publicacoes(rede,montagem,legenda,estado,quando) VALUES('instagram',?,?,'enviando',?)",
                    (montagem, legenda, int(time.time()))).lastrowid
    return {"id": i, "montagem": montagem, "legenda": legenda, "arquivo": arquivo, "conta": s["conta"]["id"], "musica": musica}


def publicar(banco, dados: Path, p: dict, ao_publicar=lambda con, p: None) -> None:
    def marcar(estado: str, erro: str = "", media: str | None = None, link: str | None = None) -> None:
        with banco() as con:
            con.execute("UPDATE publicacoes SET estado=?, erro=?, media=?, link=? WHERE id=?", (estado, erro, media, link, p["id"]))
            if estado == "publicado":
                ao_publicar(con, p)
    with TRAVA_PUBLICAR:
        chave = ler_chave(dados)
        try:
            caixa = mandar_video(chave, p["conta"], p["arquivo"], p["legenda"], p["musica"])
        except Exception as e:
            print("publicar:", type(e).__name__, file=sys.stderr)
            return marcar("falhou", (str(e) if isinstance(e, Falha) else "O envio parou no meio.") + " Nada foi publicado.")
        marcar("publicando")
        try:
            media = pedir(chave, f"{p['conta']}/media_publish", {"creation_id": caixa})["id"]
        except Falha as e:
            if isinstance(e, Incerto):
                return marcar("incerto", str(e))
            return marcar("falhou", str(e) + " Nada foi publicado.")
        except Exception:
            return marcar("incerto", "Não entendi a resposta do Instagram.")
        try:
            link = pedir(chave, media, fields="permalink").get("permalink")
        except Exception:   # ja esta publicado; o link chega na proxima leitura
            link = None
        marcar("publicado", "", media, link)


# ---------- resultados ----------
def situacao(con) -> dict:
    x = con.execute("SELECT valor FROM ajustes WHERE chave='instagram'").fetchone()
    return json.loads(x["valor"]) if x else {"conta": None, "quando": 0, "tentou": 0, "erro": ""}


def segundos(texto: str) -> float:
    return datetime.strptime(texto, "%Y-%m-%dT%H:%M:%S%z").timestamp()


def numeros(chave: str, m: dict) -> dict:
    n = {"likes": m.get("like_count"), "comments": m.get("comments_count")}
    metricas = METRICAS.get(m.get("media_product_type"))
    if metricas:
        try:
            for x in pedir(chave, m["id"] + "/insights", metric=metricas).get("data", []):
                n[x["name"]] = x["values"][0]["value"]
        except Falha:   # post sem numeros ainda: fica so o que ja veio
            pass
    if n.get("ig_reels_avg_watch_time") is not None:
        n["tempo_medio"] = round(n.pop("ig_reels_avg_watch_time") / 1000, 1)
    return n


def atualizar(banco, dados: Path, forcar: bool = False) -> bool:
    chave = ler_chave(dados)
    if not chave:
        return False
    with TRAVA:
        with banco() as con:
            s = situacao(con)
        agora = int(time.time())
        if not forcar and agora - s["tentou"] < INTERVALO:
            return False
        s["tentou"], linhas, falas = agora, [], []
        try:
            contas = pedir(chave, "me/assigned_instagram_accounts", fields="id,username").get("data", [])
            if not contas:
                raise Falha("A chave não dá acesso a nenhuma conta do Instagram.")
            c = pedir(chave, contas[0]["id"], fields="id,username,name,followers_count,media_count")
            s["conta"] = {k: c.get(k) for k in ("id", "username", "name", "followers_count", "media_count")}
            posts = pedir(chave, c["id"] + "/media", limit=30,
                          fields="id,caption,media_type,media_product_type,permalink,timestamp,like_count,comments_count").get("data", [])
            for m in posts:
                linhas.append((m["id"], "instagram", m.get("media_product_type", ""), (m.get("caption") or "")[:2200], m.get("permalink"),
                               m["timestamp"], json.dumps(numeros(chave, m)), agora))
            falas = ler_comentarios(chave, s["conta"]["username"], posts)
            s["quando"], s["erro"] = agora, ""
        except Falha as e:
            s["erro"] = str(e)
        except (KeyError, TypeError, ValueError, IndexError) as e:
            print("instagram:", type(e).__name__, file=sys.stderr)
            s["erro"] = "O Instagram mandou uma resposta que não entendi."
        with banco() as con:
            con.executemany("INSERT OR REPLACE INTO resultados VALUES(?,?,?,?,?,?,?,?)", linhas)
            con.executemany("""INSERT INTO comentarios(id,media,autor,texto,quando,estado) VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                texto=excluded.texto, estado=CASE WHEN excluded.estado='respondido' THEN 'respondido' ELSE comentarios.estado END""", falas)
            if not s["erro"]:   # apagado no Instagram, some daqui tambem
                limite = min((x[5] for x in linhas), default="") if len(linhas) == 30 else ""
                con.execute("DELETE FROM resultados WHERE rede='instagram' AND buscado<? AND publicado>=?", (agora, limite))
            for p in con.execute("SELECT * FROM publicacoes WHERE rede='instagram' AND (estado='incerto' OR (estado='publicado' AND link IS NULL))").fetchall():
                achado = next((x for x in linhas if x[0] == p["media"] or
                               (p["estado"] == "incerto" and x[3] == p["legenda"] and segundos(x[5]) >= p["quando"])), None)
                if achado:
                    con.execute("UPDATE publicacoes SET estado='publicado', erro='', media=?, link=? WHERE id=?", (achado[0], achado[4], p["id"]))
            con.execute("INSERT OR REPLACE INTO ajustes VALUES('instagram',?)", (json.dumps(s, ensure_ascii=False),))
        return not s["erro"]


# ---------- comentarios ----------
def ler_comentarios(chave: str, conta: str, posts: list[dict]) -> list[tuple]:
    """Comentarios dos ultimos posts da propria conta. Resposta dada no aplicativo tambem conta como respondida."""
    saida = []
    for m in [m for m in posts if m.get("comments_count")][:15]:
        try:
            lista = pedir(chave, m["id"] + "/comments", limit=50, fields="id,text,timestamp,username,from,replies{username,from}").get("data", [])
        except Pausa:
            raise
        except Falha:
            continue
        for c in lista:
            quem = lambda x: x.get("username") or (x.get("from") or {}).get("username") or ""
            if quem(c) == conta:
                continue
            respondido = any(quem(r) == conta for r in (c.get("replies") or {}).get("data", []))
            saida.append((c["id"], m["id"], quem(c) or "alguém", c.get("text", "")[:2200], c["timestamp"], "respondido" if respondido else "novo"))
    return saida


def sugerir(texto: str, nicho: dict, contato: str, vez: int) -> list[str]:
    """Respostas prontas do nicho para o assunto do comentario; 'vez' alterna para nao repetir sempre a mesma."""
    from tendencias import simples
    def fala(p: str) -> bool:   # palavra curta precisa ser exata: "dor" nao e "dormir"
        return bool(re.search(rf"\b{re.escape(p)}" + (r"\b" if len(p) <= 4 else ""), simples(texto))) if p[0].isalnum() else p in texto
    grupo = next((g for g in nicho["respostas"] if any(map(fala, g["quando"]))), nicho["respostas"][-1])
    t = grupo["textos"]
    return [x.format(contato=contato) for x in (t[vez % len(t):] + t[:vez % len(t)])[:3]]


def responder(banco, dados: Path, d: dict) -> None:
    """Uma resposta por comentario, so com o clique da pessoa."""
    numero, texto = str(d["id"]), str(d.get("texto") or "").strip()
    with banco() as con:
        x = con.execute("SELECT * FROM comentarios WHERE id=? AND estado IN ('novo','incerto')", (numero,)).fetchone()
        if not x:
            raise ValueError("Este comentário já foi respondido ou não existe mais.")
        if d.get("ignorar") is True:
            con.execute("UPDATE comentarios SET estado='ignorado' WHERE id=?", (numero,))
            return
        if not 1 <= len(texto) <= 1000:
            raise ValueError("Escreva uma resposta de até 1.000 letras.")
        if x["estado"] == "incerto" and d.get("conferi") is not True:
            raise ValueError("Confira no Instagram se a resposta já saiu.")
        if con.execute("UPDATE comentarios SET estado='enviando', resposta=? WHERE id=? AND estado=?", (texto, numero, x["estado"])).rowcount != 1:
            raise ValueError("Esta resposta já está saindo.")
    estado, erro = "respondido", None
    try:
        pedir(ler_chave(dados), numero + "/replies", {"message": texto})["id"]
    except Incerto as e:
        estado, erro = "incerto", e
    except Falha as e:
        estado, erro = "novo", e
    except Exception:
        estado, erro = "incerto", "Não entendi a resposta do Instagram."
    with banco() as con:
        con.execute("UPDATE comentarios SET estado=? WHERE id=?", (estado, numero))
    if erro:
        raise ValueError(str(erro))


def ver_comentarios(con, nicho: dict, contato: str) -> list[dict]:
    return [{"id": x["id"], "autor": x["autor"], "texto": x["texto"], "quando": x["quando"], "estado": x["estado"], "post": (x["legenda"] or "")[:60],
             "sugestoes": sugerir(x["texto"], nicho, contato, sum(map(ord, x["id"])))} for x in con.execute(
        """SELECT c.*, r.legenda FROM comentarios c LEFT JOIN resultados r ON r.media=c.media
           WHERE c.estado IN ('novo','incerto') ORDER BY c.quando DESC LIMIT 40""")]


# ---------- quem a pessoa admira ----------
def ajuste(con, nome: str, padrao: dict) -> dict:
    x = con.execute("SELECT valor FROM ajustes WHERE chave=?", (nome,)).fetchone()
    return json.loads(x["valor"]) if x else padrao


def gravar(con, nome: str, valor: dict) -> None:
    con.execute("INSERT OR REPLACE INTO ajustes VALUES(?,?)", (nome, json.dumps(valor, ensure_ascii=False)))


def destacar(perfil: str, lista: list[dict], agora: int) -> list[tuple]:
    """Reels com visualizacoes, comparados com o meio-termo do proprio perfil."""
    reels = [m for m in lista if m.get("media_product_type") == "REELS" and m.get("view_count") and m.get("permalink")]
    if len(reels) < 4:
        return []
    meio = median(m["view_count"] for m in reels)
    return [(m["permalink"], perfil, (m.get("caption") or "")[:2200], m["timestamp"], m["view_count"], round(m["view_count"] / meio, 2), agora)
            for m in reels]


def atualizar_admirados(banco, dados: Path) -> bool:
    """Numeros publicos dos perfis profissionais da lista (business_discovery). Duas vezes por dia, ou quando entra perfil novo."""
    chave = ler_chave(dados)
    with banco() as con:
        s, a = situacao(con), ajuste(con, "admirados", {"quando": 0, "feitos": {}, "fora": [], "erro": ""})
        nomes = [x["link"].split("/")[3] for x in con.execute("SELECT link FROM referencias WHERE tipo='perfil' ORDER BY id")]
    agora = int(time.time())
    faltam = [n for n in nomes if re.fullmatch(r"[A-Za-z0-9._]{1,30}", n) and agora - a["feitos"].get(n, 0) > 12 * 3600]
    if not chave or not s.get("conta") or not faltam:
        return False
    a["erro"], a["fora"] = "", [n for n in a["fora"] if n not in faltam and n in nomes]
    for n in faltam:
        linhas = None
        try:
            posts = pedir(chave, s["conta"]["id"], fields=f"business_discovery.username({n}){{media.limit(30){{caption,"
                              "media_product_type,timestamp,view_count,permalink,media_url}}").get("business_discovery", {}).get("media", {}).get("data", [])
            linhas = destacar(n, posts, agora)
        except (Pausa, Incerto) as e:
            a["erro"] = str(e)
            break
        except (Falha, KeyError, TypeError, ValueError):
            a["fora"].append(n)
        a["feitos"][n] = agora
        with banco() as con:
            if linhas is not None:
                con.execute("DELETE FROM admirados WHERE perfil=?", (n,))
                con.executemany("INSERT OR REPLACE INTO admirados VALUES(?,?,?,?,?,?,?)", linhas)
                aprendizado.limpar(con)
            gravar(con, "admirados", a)
        if linhas:
            aprendizado.medir_novos(banco, {x[0] for x in linhas}, posts, agora)
        time.sleep(PAUSA_ENTRE_PERFIS)
    a["quando"] = agora
    with banco() as con:
        gravar(con, "admirados", a)
    return not a["erro"]


def ver_admirados(con) -> dict:
    a = ajuste(con, "admirados", {"quando": 0, "fora": [], "erro": ""})
    itens, nomes = [], {x["link"].split("/")[3] for x in con.execute("SELECT link FROM referencias WHERE tipo='perfil'")}
    for x in con.execute("SELECT * FROM admirados WHERE vezes>=1.5 ORDER BY vezes DESC"):
        if x["perfil"] in nomes and time.time() - segundos(x["publicado"]) < 183 * 86400:
            titulo = next((l.strip() for l in x["legenda"].split("\n") if re.search(r"\w{2}", l)), "Reel sem legenda")
            itens.append({"perfil": x["perfil"], "link": x["link"], "titulo": titulo[:120], "publicado": x["publicado"], "vistas": x["vistas"],
                          "vezes": x["vezes"]})
    return {"quando": a["quando"], "fora": a["fora"], "erro": a["erro"], "itens": itens[:40]}


# ---------- musicas ----------
def musicas(chave: str, conta: str, tipo: str, busca: str = "") -> list[dict]:
    q = {"search_query": busca} if busca else {}
    saida = []
    for m in pedir(chave, "ig_audio", user_id=conta, audio_type=tipo, **q).get("audio", []):
        numero = str(m.get("audio_id", ""))
        if re.fullmatch(r"\d{5,30}", numero):
            autor = m.get("display_artist") or ("@" + m["ig_username"] if m.get("ig_username") else "")
            saida.append({"id": numero, "titulo": str(m.get("title") or "Sem nome")[:80], "autor": autor[:60], "tipo": tipo,
                          "duracao": round(m["duration_in_ms"] / 1000) if m.get("duration_in_ms") else None,
                          "link": f"https://www.instagram.com/reels/audio/{numero}/"})
    return saida


def atualizar_musicas(banco, dados: Path) -> bool:
    chave = ler_chave(dados)
    with banco() as con:
        s, m = situacao(con), ajuste(con, "musicas", {"tentou": 0, "itens": []})
    if not chave or not s.get("conta") or time.time() - m["tentou"] < 6 * 3600:
        return False
    m["tentou"] = int(time.time())
    try:
        m["itens"] = musicas(chave, s["conta"]["id"], "music")[:15] + musicas(chave, s["conta"]["id"], "original_sound")[:10]
    except (Falha, KeyError, TypeError, ValueError) as e:
        print("musicas:", type(e).__name__, file=sys.stderr)
    with banco() as con:
        gravar(con, "musicas", m)
    return True


def buscar_musica(banco, dados: Path, texto: str) -> list[dict]:
    texto = " ".join(texto.split())[:60]
    with banco() as con:
        s = situacao(con)
    if not texto or not s.get("conta"):
        raise ValueError("escreva o nome da música.")
    try:
        return musicas(ler_chave(dados), s["conta"]["id"], "music", texto)[:12]
    except Falha as e:
        raise ValueError(str(e)) from None


def posts(con, rede: str = "instagram") -> list[dict]:
    return [{**dict(x), "numeros": json.loads(x["numeros"])} for x in con.execute(
        """SELECT r.media, r.tipo, r.legenda, r.link, r.publicado, r.numeros, p.montagem FROM resultados r
           LEFT JOIN publicacoes p ON p.media=r.media AND p.estado='publicado' WHERE r.rede=? ORDER BY r.publicado DESC""", (rede,))]


def votos(con) -> list[tuple[dict, bool]]:
    """Reels do app acima e abaixo do meio-termo da propria conta. Poucos posts: ainda nao conclui nada."""
    prontos = [x for x in posts(con) if x["montagem"] and x["numeros"].get("views") is not None
               and time.time() - segundos(x["publicado"]) >= MADURO]
    if len(prontos) < MINIMO:
        return []
    meio, saida = median(x["numeros"]["views"] for x in prontos), []
    for x in prontos:
        r = con.execute("SELECT detalhe FROM sugestoes WHERE id=?", (x["montagem"],)).fetchone()
        if r and x["numeros"]["views"] != meio:
            saida.append((json.loads(r["detalhe"]), x["numeros"]["views"] > meio))
    return saida


def ver(con, dados: Path, nicho: dict, contato: str) -> dict:
    s = situacao(con)
    ultimas = {x["montagem"]: {k: x[k] for k in ("estado", "erro", "link")} for x in con.execute("SELECT * FROM publicacoes WHERE rede='instagram' ORDER BY id")}
    todos = posts(con)
    maduros = sum(1 for x in todos if x["montagem"] and x["numeros"].get("views") is not None
                  and time.time() - segundos(x["publicado"]) >= MADURO)
    return {"ligado": bool(ler_chave(dados)), "conta": s["conta"], "quando": s["quando"], "erro": s["erro"], "posts": todos,
            "publicacoes": ultimas, "maduros": maduros, "minimo": MINIMO, "admirados": ver_admirados(con),
            "musicas": ajuste(con, "musicas", {"itens": []})["itens"], "comentarios": ver_comentarios(con, nicho, contato)}
