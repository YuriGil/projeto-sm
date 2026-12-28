"""Fotos e videos que ja estao na nuvem da pessoa, para escolher sem sair do aplicativo.

Usa o rclone que ja esta ligado no servidor, SO PARA LEITURA: nada e apagado, movido ou enviado para a nuvem.
O mesmo caminho serve para Google Drive, OneDrive, Dropbox e outras: cada ligacao do rclone aparece aqui.
"""
from __future__ import annotations

import json
import subprocess
import threading
import time
from pathlib import Path

import artes
import trabalhos

VALE = 600                     # segundos ate olhar a nuvem de novo
# logos, copias pequenas, arquivo morto e pecas prontas do sistema antigo (o nome nao diz o trabalho: podem ser de um pausado)
FORA = ("01_EXPORTADOS", "02_IDENTIDADE", "03_ARQUIVO", "04_PROXIES")
NOMES = {"drive": "Google Drive", "onedrive": "OneDrive", "dropbox": "Dropbox", "pcloud": "pCloud", "box": "Box", "mega": "MEGA", "s3": "Nuvem S3"}
MAXIMO = 60                    # arquivos por vez
_lista: dict = {"quando": 0.0, "itens": [], "erro": "", "olhando": False}
_trava, _duas = threading.Lock(), threading.Semaphore(2)
trazendo: dict = {"total": 0, "feitos": 0, "falhas": [], "trabalho": ""}


def rclone(*args: str, limite: int = 120) -> bytes:
    return subprocess.run(["nice", "-n", "10", "rclone", *args], capture_output=True, check=True, timeout=limite, stdin=subprocess.DEVNULL).stdout


def ligacoes() -> list[tuple[str, str]]:
    """(nome no rclone, nome para a pessoa). So o tipo e lido: as chaves nunca saem do rclone."""
    linhas = rclone("listremotes", "--long", limite=20).decode().splitlines()
    return [(n.strip(), NOMES.get(t.strip(), t.strip())) for n, _, t in (x.partition(":") for x in linhas) if n.strip()]


def olhar(pausados: set[str]) -> None:
    itens, erro = [], ""
    try:
        for ligacao, nome in ligacoes():
            for x in json.loads(rclone("lsjson", ligacao + ":", "-R", "--files-only", "--fast-list", "--no-mimetype", limite=180)):
                final = "." + x["Name"].rsplit(".", 1)[-1].lower()
                partes = x["Path"].split("/")
                # trabalho pausado (sem consentimento) nao aparece, nem pelo nome do arquivo
                if final not in trabalhos.FOTOS | trabalhos.VIDEOS or any(p.startswith(FORA) for p in partes) or any(q in x["Path"] for q in pausados):
                    continue
                itens.append({"id": str(x.get("ID") or x["Path"]), "de": ligacao, "nuvem": nome, "caminho": x["Path"], "nome": x["Name"], "pasta": "/".join(partes[:-1]),
                              "tipo": "foto" if final in trabalhos.FOTOS else "video", "tamanho": x["Size"], "quando": x["ModTime"][:10]})
    except (subprocess.SubprocessError, OSError, ValueError, KeyError) as e:
        print("nuvem:", type(e).__name__)
        erro = "Não consegui falar com a nuvem agora."
    with _trava:
        _lista.update(quando=time.time(), itens=sorted(itens, key=lambda x: (x["quando"], x["nome"]), reverse=True) if not erro else _lista["itens"], erro=erro, olhando=False)


def listar(pausados: set[str], de_novo: bool = False) -> dict:
    """Responde na hora com o que ja sabe e, se estiver velho, olha a nuvem ao lado."""
    with _trava:
        if not _lista["olhando"] and (de_novo or time.time() - _lista["quando"] > VALE):
            _lista["olhando"] = True
            threading.Thread(target=olhar, args=(pausados,), daemon=True).start()
        return {"itens": [{k: v for k, v in x.items() if k not in ("caminho", "de")} for x in _lista["itens"]], "erro": _lista["erro"], "olhando": _lista["olhando"]}


def achar(i: str) -> dict:
    x = next((x for x in _lista["itens"] if x["id"] == i), None)
    if not x:
        raise ValueError("esse arquivo não está mais na nuvem.")
    return x


def miniatura(i: str, cache: Path) -> bytes:
    """A foto pequena, guardada para a proxima vez. O arquivo grande nao fica aqui."""
    x = achar(i)
    destino = cache / f"nuvem_{''.join(c for c in i if c.isalnum() or c in '_-')[-60:]}.jpg"
    if x["tipo"] != "foto":
        raise ValueError("vídeo ainda sem miniatura.")
    if not destino.is_file():
        with _duas:
            temporario = destino.with_name(f"n{threading.get_ident()}_{destino.name}")
            try:
                temporario.write_bytes(rclone("cat", f"{x['de']}:{x['caminho']}", limite=60))
                pequena = artes.miniatura(temporario)
                temporario.write_bytes(pequena)
                temporario.replace(destino)
            except (subprocess.SubprocessError, OSError):
                raise ValueError("não consegui abrir essa foto.") from None
            finally:
                temporario.unlink(missing_ok=True)
    return destino.read_bytes()


def trazer(ids: list, trabalho: str, pasta: Path, receber) -> None:
    """Copia da nuvem para o trabalho, um arquivo de cada vez. receber(arquivo aberto, tamanho, nome, trabalho)."""
    if not isinstance(ids, list) or not 1 <= len(ids) <= MAXIMO:
        raise ValueError(f"escolha de 1 a {MAXIMO} arquivos por vez.")
    quais = [achar(str(i)) for i in ids]
    with _trava:
        if trazendo["feitos"] + len(trazendo["falhas"]) < trazendo["total"]:
            raise ValueError("ainda estou trazendo os arquivos anteriores.")
        trazendo.update(total=len(quais), feitos=0, falhas=[], trabalho=trabalho)

    def copiar() -> None:
        for x in quais:
            temporario = pasta / f"da_nuvem_{threading.get_ident()}"
            try:
                rclone("copyto", f"{x['de']}:{x['caminho']}", str(temporario), limite=3600)
                with temporario.open("rb") as f:
                    receber(f, temporario.stat().st_size, x["nome"], trabalho)
                trazendo["feitos"] += 1
            except (subprocess.SubprocessError, OSError, ValueError) as e:
                trazendo["falhas"].append(x["nome"] + (": " + str(e) if type(e) is ValueError else ": a cópia falhou."))
            finally:
                temporario.unlink(missing_ok=True)
    threading.Thread(target=copiar, daemon=True).start()
