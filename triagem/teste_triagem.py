#!/usr/bin/env python3
"""Testa a triagem com videos artificiais, em que a resposta certa e conhecida."""
import hashlib
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np

import placa
from triagem import analisar, dimensoes, medir, medir_parte

TOLERANCIA = 0.35  # segundos


def criar(destino: Path, filtro: str, segundos: int = 14) -> None:
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
         f"mandelbrot=size=480x854:rate=24:maxiter=60:end_scale=2.9:start_scale=3",
         "-t", str(segundos), "-vf", filtro, "-c:v", "libx264", "-preset", "ultrafast",
         "-pix_fmt", "yuv420p", str(destino)], check=True)


class TesteTriagem(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pasta = tempfile.TemporaryDirectory()
        cls.video = Path(cls.pasta.name) / "defeitos.mp4"
        # borrado 3-5 s, preto 7-8 s, camera tremendo 10-12 s
        criar(cls.video,
              "noise=alls=0,boxblur=12:2:enable='between(t,3,5)',"
              "drawbox=c=black:t=fill:enable='between(t,7,8)',"
              "crop=400:760:'40+if(between(t,10,12),38*sin(t*37),0)':"
              "'40+if(between(t,10,12),38*cos(t*29),0)'")
        cls.antes = hashlib.sha256(cls.video.read_bytes()).hexdigest()
        cls.r = analisar(cls.video)

    @classmethod
    def tearDownClass(cls):
        cls.pasta.cleanup()

    def conferir(self, motivo, inicio, fim):
        partes = [t for t in self.r["trechos_ruins"] if t["motivo"] == motivo]
        self.assertTrue(partes, f"{motivo} nao foi encontrado: {self.r}")
        self.assertAlmostEqual(partes[0]["inicio"], inicio, delta=TOLERANCIA)
        self.assertAlmostEqual(partes[-1]["fim"], fim, delta=TOLERANCIA)

    def test_borrado(self):
        self.conferir("borrado", 3, 5)

    def test_escuro(self):
        self.conferir("escuro", 7, 8)

    def test_tremor(self):
        self.conferir("tremido", 10, 12)

    def test_trechos_bons_e_capas_fogem_dos_defeitos(self):
        self.assertTrue(self.r["trechos_bons"])
        self.assertTrue(self.r["capas"])
        for a, b in ((3, 5), (7, 8), (10, 12)):
            for t in self.r["trechos_bons"]:
                self.assertLessEqual(min(t["fim"], b) - max(t["inicio"], a), TOLERANCIA)
            for c in self.r["capas"]:
                self.assertFalse(a + TOLERANCIA < c["segundo"] < b - TOLERANCIA)

    def test_passar_a_camera_devagar_e_aceito(self):
        suave = Path(self.pasta.name) / "suave.mp4"
        criar(suave, "crop=300:600:'t*20':'t*15'", segundos=8)
        r = analisar(suave)
        self.assertFalse([t for t in r["trechos_ruins"] if t["motivo"] == "tremido"])
        self.assertFalse(r["trechos_bons"][0]["cena_parada"])

    def test_cena_parada_perde_pontos(self):
        parado = Path(self.pasta.name) / "parado.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "1", "-i", str(self.video),
                        "-vf", "select='eq(n,0)',loop=95:1:0,setpts=N/24/TB", "-r", "24",
                        str(parado)], check=True)
        r = analisar(parado)
        self.assertTrue(r["trechos_bons"][0]["cena_parada"])
        self.assertLessEqual(r["trechos_bons"][0]["nota"], 50)
        self.assertEqual(len(r["capas"]), 1)  # nao sugere tres capas iguais

    def test_video_curtinho_so_rende_foto(self):
        curto = Path(self.pasta.name) / "curto.mp4"
        criar(curto, "null", segundos=1)
        r = analisar(curto)
        self.assertFalse(r["trechos_bons"])
        self.assertTrue(r["capas"])

    def grande(self) -> Path:
        """Como o celular grava: deitado, com a anotacao de girar."""
        deitado, v = (Path(self.pasta.name) / n for n in ("deitado.mp4", "grande.mp4"))
        if not v.exists():
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "mandelbrot=size=1920x1080:rate=24:maxiter=60:end_scale=2.9:start_scale=3",
                            "-f", "lavfi", "-i", "sine=f=500", "-t", "4", "-vf", "noise=alls=6:allf=t", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(deitado)], check=True)
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-display_rotation", "-90", "-i", str(deitado), "-c", "copy", str(v)], check=True)
        return v

    def test_copia_leve_e_medidas_saem_da_mesma_leitura(self):
        leve = Path(self.pasta.name) / "leve.mp4"
        so_analise, com_copia = analisar(self.grande()), analisar(self.grande(), leve)
        self.assertEqual({**so_analise, "tempo_de_analise": 0}, {**com_copia, "tempo_de_analise": 0})
        self.assertEqual(dimensoes(leve)[:2], (540, 960))           # em pe, como a pessoa ve
        self.assertEqual(np.load(leve.with_suffix(".npy")).shape, (2, 24))
        som = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_name", "-of", "csv=p=0", str(leve)],
                             capture_output=True, text=True).stdout.strip()
        self.assertEqual(som, "aac")
        mudo = Path(self.pasta.name) / "mudo.mp4"
        analisar(self.video, mudo)                                  # video sem som tambem ganha copia
        self.assertEqual(dimensoes(mudo)[:2], (400, 760))

    def test_placa_com_defeito_volta_para_o_processador(self):
        leve, certo = Path(self.pasta.name) / "volta.mp4", analisar(self.grande())
        original = placa.caminho
        placa.caminho = lambda: "" if placa.falhas >= placa.DESISTIR else "/dev/null"
        try:
            for vez in range(1, placa.DESISTIR + 2):
                r = analisar(self.grande(), leve)
                self.assertEqual({**r, "tempo_de_analise": 0}, {**certo, "tempo_de_analise": 0})
                self.assertEqual(placa.falhas, min(vez, placa.DESISTIR))   # depois de tres, para de tentar
            self.assertEqual(dimensoes(leve)[:2], (540, 960))
            placa.contar(True)
            self.assertEqual(placa.falhas, 0)
        finally:
            placa.caminho, placa.falhas = original, 0

    def test_so_usa_a_placa_anotada(self):
        arquivo = Path(self.pasta.name) / "placa.txt"
        self.assertEqual(placa.ler_endereco(arquivo), "")
        for texto, vale in (("0000:02:00.0\n", "0000:02:00.0"), ("/dev/dri/renderD128", ""), ("0000:02:00.0; rm -rf /", ""), ("", "")):
            arquivo.write_text(texto)
            self.assertEqual(placa.ler_endereco(arquivo), vale)
        self.assertEqual(placa.caminho(), "")                        # nada anotado
        placa.ENDERECO = "ffff:ff:1f.7"                              # anotada, mas nao existe mais nesta maquina
        self.assertEqual(placa.caminho(), "")
        original, placa.caminho = placa.caminho, lambda: "/dev/dri/x"
        try:
            antes, filtro = placa.reduzir(1728, 3840, 90, 960)       # 4K em pe, gravado deitado
            self.assertEqual(filtro, "scale_vaapi=w=1920:h=864:format=nv12,scale_vaapi=w=960:h=432:format=nv12,hwdownload,format=nv12,transpose=clock")
            self.assertIn("/dev/dri/x", antes)
            self.assertTrue(placa.reduzir(3840, 2160, 0, 960)[1].startswith("scale_vaapi=w=3412:h=1920:format=nv12,scale_vaapi=w=1706:h=960:"))
            self.assertEqual(placa.reduzir(1280, 720, 180, 960)[1], "scale_vaapi=w=1280:h=720:format=nv12,hwdownload,format=nv12,hflip,vflip")
            self.assertIsNone(placa.reduzir(432, 960, 0, 960))       # pequeno: o processador resolve na hora
            self.assertIsNone(placa.reduzir(1728, 3840, 45, 960))
        finally:
            placa.caminho, placa.ENDERECO = original, ""

    @unittest.skipUnless(os.environ.get("SM_PLACA"), "so no servidor: SM_PLACA=endereco da placa boa")
    def test_placa_de_verdade_ve_a_mesma_coisa(self):
        placa.ENDERECO = os.environ["SM_PLACA"]
        try:
            self.assertTrue(placa.caminho(), "sem acesso a placa")
            r = [analisar(self.grande(), Path(self.pasta.name) / "p0.mp4")]
        finally:
            placa.ENDERECO = ""
        self.assertEqual(placa.falhas, 0)
        r.append(analisar(self.grande(), Path(self.pasta.name) / "p1.mp4"))
        self.assertEqual(len(r[0]["trechos_bons"]), len(r[1]["trechos_bons"]))
        self.assertAlmostEqual(r[0]["medidas"]["brilho"], r[1]["medidas"]["brilho"], delta=1.5)
        a, b = (np.load(Path(self.pasta.name) / f"p{k}.npy") for k in range(2))
        self.assertLess(float(np.abs(a[1] - b[1]).mean()), .05)
        self.assertEqual(dimensoes(Path(self.pasta.name) / "p0.mp4")[:2], (540, 960))

    def test_contas_divididas_dao_o_mesmo_resultado(self):
        sorte = np.random.default_rng(1)
        q = np.cumsum(sorte.integers(-9, 10, (200, 96, 60)), 0).clip(-90, 90).astype(np.int16) + 120
        q = q.astype(np.uint8)
        junto, partes = medir_parte(q), medir(q)
        self.assertTrue(np.array_equal(partes["nitidez"], [x[0] for x in junto]))
        self.assertTrue(np.array_equal(partes["movimento"][1:], [x[2] for x in junto[1:]]))
        self.assertEqual({len(v) for v in partes.values()}, {200})
        self.assertEqual({len(v) for v in medir(q[:1]).values()}, {1})

    def test_origem_intacta(self):
        self.assertEqual(hashlib.sha256(self.video.read_bytes()).hexdigest(), self.antes)


if __name__ == "__main__":
    unittest.main()
