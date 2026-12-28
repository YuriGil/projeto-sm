"""TikTok pela API oficial: entrar com a conta da pessoa, ler resultados e mandar RASCUNHO.

O rascunho chega como aviso no aplicativo do TikTok; quem revisa e publica e a pessoa, la dentro.
Regras do TikTok: app de uso proprio so funciona no modo Sandbox, com contas cadastradas como teste.
Chaves e tokens ficam em ~/sm-dados/tiktok.json (so o dono le) e nunca voltam para a tela.
"""
from __future__ import annotations

import hmac
import json
import os
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ENTRAR = "https://www.tiktok.com/v2/auth/authorize/"
BASE = os.environ.get("SM_TIKTOK", "https://open.tiktokapis.com")
ESCOPOS = "user.info.basic,user.info.stats,video.list,video.upload"
INTERVALO = 3 * 3600
PEDACO = 32_000_000
ESPERAS = (5, 10, 15, 30, 60, 60)
TRAVA = threading.RLock()


class Falha(Exception):
    """Erro ja traduzido para a pessoa, sem chaves."""


def ler(dados: Path) -> dict:
    try:
        return json.loads((dados / "tiktok.json").read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def guardar(dados: Path, d: dict) -> None:
    novo = dados / "tiktok.novo"
    novo.unlink(missing_ok=True)
    with os.fdopen(os.open(novo, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as h:
        json.dump(d, h)
    novo.replace(dados / "tiktok.json")


def guardar_chaves(dados: Path, d: dict) -> None:
    chave, segredo = (str(d.get(k) or "").strip() for k in ("client_key", "client_secret"))
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", chave) or not re.fullmatch(r"[A-Za-z0-9_-]{16,120}", segredo):
        raise ValueError("isso não parece a Client key e a Client secret do TikTok.")
    with TRAVA:
        guardar(dados, {"client_key": chave, "client_secret": segredo})


def desligar(dados: Path) -> None:
    with TRAVA:
        (dados / "tiktok.json").unlink(missing_ok=True)


def _abrir(pedido, tempo: int = 40) -> dict:
    try:
        with urllib.request.urlopen(pedido, timeout=tempo) as r:
            corpo = r.read()
        return json.loads(corpo) if corpo[:1] == b"{" else {}
    except urllib.error.HTTPError as e:
        try:
            with e:
                erro = json.load(e).get("error")
            codigo = erro.get("code") if isinstance(erro, dict) else erro
        except Exception:
            codigo = ""
        codigo = codigo if re.fullmatch(r"\w{1,60}", str(codigo or "")) else str(e.code)
        print("tiktok:", e.code, codigo, file=sys.stderr)
        raise Falha({"access_token_invalid": "O TikTok pediu para entrar de novo.",
                     "scope_not_authorized": "Faltou uma permissão. Entre de novo e aceite todas.",
                     "rate_limit_exceeded": "O TikTok pediu uma pausa. Tente mais tarde.",
                     "spam_risk_too_many_pending_share": "Já há 5 rascunhos esperando no TikTok. Publique ou apague algum lá."}
                    .get(codigo, f"O TikTok recusou ({codigo}).")) from None
    except (OSError, ValueError):
        raise Falha("Não consegui falar com o TikTok.") from None


# ---------- entrar ----------
def endereco_de_volta(celular: str) -> str:
    return f"https://{celular}/tiktok/volta"


def comecar(dados: Path, celular: str) -> str:
    """Link da tela oficial de entrada. O 'estado' garante que a volta e deste pedido."""
    with TRAVA:
        d = ler(dados)
        if not d.get("client_key"):
            raise ValueError("Guarde primeiro as chaves do TikTok.")
        if not celular:
            raise ValueError("Falta o endereço do celular.")
        d.update(estado=secrets.token_urlsafe(24), estado_ate=time.time() + 900)
        guardar(dados, d)
    return ENTRAR + "?" + urllib.parse.urlencode({"client_key": d["client_key"], "scope": ESCOPOS, "response_type": "code",
                                                  "redirect_uri": endereco_de_volta(celular), "state": d["estado"]})


def _trocar(d: dict, **q) -> dict:
    corpo = urllib.parse.urlencode({"client_key": d["client_key"], "client_secret": d["client_secret"], **q}).encode()
    r = _abrir(urllib.request.Request(f"{BASE}/v2/oauth/token/", corpo, {"Content-Type": "application/x-www-form-urlencoded"}))
    if not r.get("access_token"):
        raise Falha("O TikTok não confirmou a entrada. Tente de novo.")
    agora = time.time()
    return {**d, "acesso": r["access_token"], "vence": agora + int(r.get("expires_in", 7200)), "renovar": r.get("refresh_token", ""),
            "escopos": r.get("scope", "")}


def voltar(dados: Path, celular: str, q: dict) -> None:
    with TRAVA:
        d = ler(dados)
        certo = d.get("estado") and time.time() < d.get("estado_ate", 0) and hmac.compare_digest(d["estado"], q.get("state", ""))
        if not certo:
            raise ValueError("Este link de entrada venceu. Toque em Entrar com TikTok de novo.")
        d.pop("estado"), d.pop("estado_ate")
        guardar(dados, d)   # cada link vale uma vez so
        if not q.get("code"):
            raise ValueError("A entrada no TikTok foi cancelada.")
        try:
            guardar(dados, _trocar(d, code=q["code"], grant_type="authorization_code", redirect_uri=endereco_de_volta(celular)))
        except Falha as e:
            raise ValueError(str(e)) from None


def acesso(dados: Path) -> str:
    """Token valido. O de renovacao muda a cada uso: guardar sempre o ultimo."""
    with TRAVA:
        d = ler(dados)
        if not d.get("acesso"):
            raise Falha("O TikTok ainda não está ligado.")
        if time.time() > d["vence"] - 300:
            d = _trocar(d, grant_type="refresh_token", refresh_token=d["renovar"])
            guardar(dados, d)
        return d["acesso"]


def pedir(dados: Path, rota: str, corpo: dict | None = None) -> dict:
    r = _abrir(urllib.request.Request(f"{BASE}/v2/{rota}", None if corpo is None else json.dumps(corpo).encode(), {
        "Authorization": "Bearer " + acesso(dados), "Content-Type": "application/json; charset=UTF-8"}))
    return r.get("data", {})


# ---------- resultados ----------
def situacao(con) -> dict:
    x = con.execute("SELECT valor FROM ajustes WHERE chave='tiktok'").fetchone()
    return json.loads(x["valor"]) if x else {"conta": None, "quando": 0, "tentou": 0, "erro": ""}


def atualizar(banco, dados: Path, forcar: bool = False) -> bool:
    if not ler(dados).get("acesso"):
        return False
    with banco() as con:
        s = situacao(con)
    agora, linhas = int(time.time()), []
    if not forcar and agora - s["tentou"] < INTERVALO:
        return False
    s["tentou"] = agora
    try:
        u = pedir(dados, "user/info/?fields=display_name,follower_count,likes_count,video_count").get("user", {})
        s["conta"] = {k: u.get(k) for k in ("display_name", "follower_count", "likes_count", "video_count")}
        campos = "id,title,video_description,create_time,share_url,duration,view_count,like_count,comment_count,share_count"
        for v in pedir(dados, "video/list/?fields=" + campos, {"max_count": 20}).get("videos", []):
            n = {"views": v.get("view_count"), "likes": v.get("like_count"), "comments": v.get("comment_count"), "shares": v.get("share_count")}
            linhas.append((str(v["id"]), "tiktok", "VIDEO", (v.get("title") or v.get("video_description") or "")[:2200], v.get("share_url"),
                           datetime.fromtimestamp(v["create_time"], timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+0000"), json.dumps(n), agora))
        s.update(quando=agora, erro="")
    except Falha as e:
        s["erro"] = str(e)
    except (KeyError, TypeError, ValueError) as e:
        print("tiktok:", type(e).__name__, file=sys.stderr)
        s["erro"] = "O TikTok mandou uma resposta que não entendi."
    with banco() as con:
        con.executemany("INSERT OR REPLACE INTO resultados VALUES(?,?,?,?,?,?,?,?)", linhas)
        con.execute("INSERT OR REPLACE INTO ajustes VALUES('tiktok',?)", (json.dumps(s, ensure_ascii=False),))
    return not s["erro"]


# ---------- rascunho ----------
def pedacos(tamanho: int) -> list[tuple[int, int]]:
    """Pedacos em ordem; o ultimo leva a sobra. Ate 64 MB vai inteiro."""
    if tamanho <= 64_000_000:
        return [(0, tamanho)]
    n = tamanho // PEDACO
    return [(i * PEDACO, tamanho if i == n - 1 else (i + 1) * PEDACO) for i in range(n)]


def mandar_rascunho(banco, dados: Path, numero: int, arquivo: Path) -> None:
    def marcar(estado: str, erro: str = "") -> None:
        with banco() as con:
            con.execute("UPDATE publicacoes SET estado=?, erro=? WHERE id=?", (estado, erro, numero))
    try:
        tamanho = arquivo.stat().st_size
        partes = pedacos(tamanho)
        r = pedir(dados, "post/publish/inbox/video/init/", {"source_info": {
            "source": "FILE_UPLOAD", "video_size": tamanho, "chunk_size": partes[0][1], "total_chunk_count": len(partes)}})
        with arquivo.open("rb") as h:
            for a, b in partes:
                _abrir(urllib.request.Request(r["upload_url"], h.read(b - a), {
                    "Content-Type": "video/mp4", "Content-Range": f"bytes {a}-{b - 1}/{tamanho}"}, method="PUT"), 300)
        for espera in ESPERAS:
            time.sleep(espera)
            estado = pedir(dados, "post/publish/status/fetch/", {"publish_id": r["publish_id"]}).get("status")
            if estado in ("SEND_TO_USER_INBOX", "PUBLISH_COMPLETE"):
                return marcar("rascunho")
            if estado == "FAILED":
                raise Falha("O TikTok não conseguiu processar este vídeo.")
        marcar("rascunho", "O TikTok ainda está processando. O aviso pode demorar alguns minutos.")
    except Falha as e:
        marcar("falhou", str(e))
    except Exception as e:
        print("tiktok:", type(e).__name__, file=sys.stderr)
        marcar("falhou", "O envio parou no meio.")


def ver(con, dados: Path, celular: str) -> dict:
    d, s = ler(dados), situacao(con)
    return {"chaves": bool(d.get("client_key")), "ligado": bool(d.get("acesso")), "conta": s["conta"], "quando": s["quando"], "erro": s["erro"],
            "volta": endereco_de_volta(celular) if celular else "",
            "envios": {x["montagem"]: {"estado": x["estado"], "erro": x["erro"]} for x in
                       con.execute("SELECT * FROM publicacoes WHERE rede='tiktok' ORDER BY id")}}
