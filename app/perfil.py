"""Propoe nome e bio do perfil. O texto do nicho fica em perfil_<nicho>.json.

So usa o que a pessoa informou: nao inventa experiencia, premio nem numero.
"""
from __future__ import annotations

LIMITE_BIO = 150
LIMITE_NOME = 30  # as fontes divergem (30 ou 64); 30 cabe nos dois casos


def juntar(itens: list[str]) -> str:
    itens = [x.lower() for x in itens]
    return itens[0] if len(itens) == 1 else ", ".join(itens[:-1]) + " e " + itens[-1]


def nome_do_perfil(p: dict, nicho: dict) -> str:
    """O nome entra na busca, por isso leva o servico e a cidade quando cabem."""
    for tentativa in (f"{p['nome']} | {nicho['servico']} {p['cidade']}", f"{p['nome']} | {nicho['servico']}"):
        if len(tentativa) <= LIMITE_NOME:
            return tentativa
    return p["nome"][:LIMITE_NOME]


def bios(p: dict, nicho: dict) -> list[dict]:
    if not (p["nome"] and p["cidade"] and p["estilos"]):
        return []
    saida = []
    for modelo in nicho["bios"]:
        if not set(modelo.get("precisa", [])) <= set(p["estilos"]):
            continue
        for quantos in range(len(p["estilos"]), 0, -1):  # se nao couber, cita menos estilos
            texto = "\n".join(modelo["linhas"]).format(
                estilos=juntar(p["estilos"][:quantos]), cidade=p["cidade"], contato=nicho["contatos"][p["contato"]])
            texto = "\n".join(x[:1].upper() + x[1:] for x in texto.split("\n"))
            if len(texto) <= LIMITE_BIO:
                saida.append({"modelo": modelo["nome"], "texto": texto})
                break
    return saida


def validar(d: dict, nicho: dict, capas_aprovadas: set[int]) -> dict:
    """Devolve um perfil limpo; recusa o que nao reconhece."""
    def curto(chave: str) -> str:
        valor = " ".join(str(d.get(chave) or "").split())
        if len(valor) > 40:
            raise ValueError("Use no máximo 40 letras.")
        return valor
    estilos = d.get("estilos") or []
    if not isinstance(estilos, list) or len(estilos) > 3 or any(e not in nicho["estilos"] for e in estilos):
        raise ValueError("Escolha até 3 estilos da lista.")
    contato = d.get("contato") or "direct"
    if contato not in nicho["contatos"]:
        raise ValueError("Forma de contato desconhecida.")
    modelo = d.get("bio") or ""
    if modelo and modelo not in {b["nome"] for b in nicho["bios"]}:
        raise ValueError("Bio desconhecida.")
    grade = d.get("grade") or {}
    if not isinstance(grade, dict):
        raise ValueError("Grade inválida.")
    limpa = {}
    for lugar, capa in grade.items():
        if not str(lugar).isdigit() or int(lugar) >= len(nicho["grade"]):
            raise ValueError("Posição desconhecida.")
        if capa in capas_aprovadas:  # capa descartada depois sai da grade
            limpa[str(int(lugar))] = capa
    return {"nome": curto("nome"), "cidade": curto("cidade"), "estilos": estilos,
            "contato": contato, "bio": modelo, "grade": limpa}
