"""Roda o modelo de visao num processo separado, com o Python de ~/sm-ferramentas/visao/venv.

Uso: visao_modelo.py PASTA VIDEO < grupos.json     (imprime JSON: [[segundo, {grupo: 0 a 1}], ...])
     visao_modelo.py PASTA IMAGENS.npy < grupos.json     (imprime JSON: a semelhanca de cada imagem com cada grupo)
O modelo so compara imagem com frase; nao escreve nada e nao usa a internet.
Os textos viram numeros uma vez e ficam guardados: a parte pesada so carrega de novo se as frases mudarem.
"""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import onnxruntime as ort

# Medido em 26/12/2026 em 6 videos: com 1 quadro a cada 2, o palpite foi igual em todos e o "serve ou nao" em 99,7% dos momentos.
POR_SEGUNDO, LADO = 1, 224
QUADROS = 40      # video comprido: menos quadros por segundo, para nao levar meia hora em cada um


def sessao(arquivo):
    o = ort.SessionOptions()
    # medido no FX-6300: 3 nucleos (0,58 s por quadro) ganham de 6 (0,62 s), porque eles dividem a parte de calculo
    o.intra_op_num_threads = max(1, (os.cpu_count() or 2) // 2)
    return ort.InferenceSession(str(arquivo), o, providers=["CPUExecutionProvider"])


def direcao(s, entrada, dados):
    e = s.run(["pooler_output"], {entrada: dados})[0]
    return e / np.linalg.norm(e, axis=1, keepdims=True)


def dos_textos(pasta, grupos):
    marca = hashlib.sha256(json.dumps(grupos, sort_keys=True).encode()).hexdigest()[:16]
    guardado = pasta / f"textos_{marca}.npy"
    if guardado.is_file():
        return np.load(guardado)
    from tokenizers import Tokenizer
    tok = Tokenizer.from_file(str(pasta / "tokenizer.json")).compile()
    s, saida = sessao(pasta / "text_model.onnx"), []
    for frases in grupos.values():
        ids = [(list(tok.encode(f).ids)[:64] + [0] * 64)[:64] for f in frases]
        media = direcao(s, "input_ids", np.array(ids, np.int64)).mean(0)
        saida.append(media / np.linalg.norm(media))
    novo = guardado.with_name(f"novo_{os.getpid()}.npy")
    np.save(novo, np.stack(saida))
    novo.replace(guardado)
    return np.stack(saida)


def main():
    pasta, video = Path(sys.argv[1]), sys.argv[2]
    grupos = json.load(sys.stdin)
    textos = dos_textos(pasta, grupos)
    s = sessao(pasta / "vision_model.onnx")
    olhar = lambda q: 100 * direcao(s, "pixel_values", (q.astype(np.float32) / 127.5 - 1).transpose(2, 0, 1)[None])[0] @ textos.T
    if video.endswith(".npy"):
        return print(json.dumps([[round(float(v), 2) for v in olhar(q)] for q in np.load(video)]))
    dura = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", video], capture_output=True, text=True, check=True).stdout)
    taxa = round(min(POR_SEGUNDO, QUADROS / max(dura, 1)), 4)
    bruto = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", video, "-an", "-vf",
                            f"fps={taxa},scale={LADO}:{LADO}:flags=bilinear", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
                           capture_output=True, check=True).stdout
    quadros, saida = np.frombuffer(bruto, np.uint8).reshape(-1, LADO, LADO, 3), []
    for n, q in enumerate(quadros):
        nota = olhar(q)
        p = np.exp(nota - nota.max())
        saida.append([round(n / taxa, 2), {g: round(float(v), 3) for g, v in zip(grupos, p / p.sum())}])
    print(json.dumps(saida))


if __name__ == "__main__":
    main()
