#!/usr/bin/env python3
"""Testa a tela de ponta a ponta com pastas temporarias (nao toca nos dados reais)."""
import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlencode

RAIZ = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.environ["SM_ENTRADA"] = RAIZ.name + "/entrada"
os.environ["SM_DADOS"] = RAIZ.name + "/dados"
os.environ["SM_PAUSADOS"] = "PAUSADO"
os.environ["SM_ESPERA"] = "1"
os.environ["SM_VISAO"] = ""  # sem o modelo: os testes usam respostas de mentira
os.environ["SM_DRIVE_MARCA"] = ""  # nunca falar com o Drive de verdade nos testes
sys.path.insert(0, str(Path(__file__).resolve().parent))
import app  # noqa: E402


class TesteApp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for p in ("PROJ", "PAUSADO", "RUIM"):
            (app.ENTRADA / p).mkdir(parents=True)
        cls.video = app.ENTRADA / "PROJ" / "a.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=360x640:rate=24", "-t", "4",
                        "-pix_fmt", "yuv420p", str(cls.video)], check=True)
        (app.ENTRADA / "PAUSADO" / "b.mp4").write_bytes(cls.video.read_bytes())
        (app.ENTRADA / "RUIM" / "c.mp4").write_bytes(b"isto nao e um video")
        cls.original = cls.video.read_bytes()
        app.preparar()
        time.sleep(5.2)  # a tela espera 5 s para nao pegar arquivo pela metade
        cls.parar = threading.Event()
        threading.Thread(target=app.trabalhador, args=(cls.parar,), daemon=True).start()
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Pagina)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        fim = time.time() + 40
        while time.time() < fim:
            m = cls.pedir("GET", "/api/estado")[1]["midias"]
            if len(m) == 2 and all(x["estado"] in ("pronto", "erro") for x in m):
                break
            time.sleep(.2)
        cls.midias = {x["projeto"]: x for x in m}

    @classmethod
    def tearDownClass(cls):
        cls.parar.set()
        cls.srv.shutdown()
        cls.srv.server_close()
        RAIZ.cleanup()

    @classmethod
    def pedir(cls, metodo, rota, corpo=None, **cab):
        c = http.client.HTTPConnection("127.0.0.1", cls.srv.server_port, timeout=10)
        cab = {k.replace("_", "-"): v for k, v in cab.items()}
        if corpo is not None:
            cab.setdefault("Content-Type", "application/json")
        c.request(metodo, rota, json.dumps(corpo) if corpo is not None else None, cab)
        r = c.getresponse()
        dados = r.read()
        c.close()
        return r.status, json.loads(dados) if "json" in r.getheader("Content-Type") else dados

    @staticmethod
    def imagem(i, dia, hora="120000", **mais):
        """Ficha de foto de mentira, como a que o app guarda."""
        n = int(i[1:])
        return {"id": i, "data": dia + hora, "nitidez": 50 + n, "marca": f"{(0xF0F0F0F0F0F0F0F0 >> n) ^ (n * 0x1234567) & (2**64 - 1):016x}", "foco": [.5, .5],
                "pontos": [[.3, .3], [.7, .6]], "deitada": False, "inteira": None, "atributos": {}, **mais}

    def sugestao(self, tipo):
        m = [x for x in self.pedir("GET", "/api/estado")[1]["midias"] if x["projeto"] == "PROJ"][0]
        return next(s for s in m["sugestoes"] if s["tipo"] == tipo)

    def test_analisa_e_isola_video_ruim(self):
        self.assertEqual(self.midias["PROJ"]["estado"], "pronto")
        self.assertEqual(self.midias["RUIM"]["estado"], "erro")

    def test_olhar_e_ouvir_nao_seguram_a_fila(self):
        solta, passos = threading.Event(), []
        demorada = lambda: (passos.append("comecou"), solta.wait(9), passos.append("acabou"))
        try:
            t = time.time()
            self.assertTrue(all(app.ao_lado("teste", demorada) for _ in range(3)))   # continua trabalhando...
            self.assertLess(time.time() - t, 3)                                      # ...e a volta nao espera por ela
            self.assertEqual(passos, ["comecou"])                                    # uma por vez, nunca tres
            self.assertFalse(app.ao_lado("outra", lambda: None))                     # cada nome tem a sua vez
            solta.set()
            app.LADOS["teste"].join(5)
            self.assertEqual(passos, ["comecou", "acabou"])
            self.assertFalse(app.ao_lado("teste", lambda: passos.append("de novo")))
            self.assertEqual(passos[-1], "de novo")
        finally:
            solta.set()
            app.LADOS.pop("teste", None), app.LADOS.pop("outra", None)

    def test_resposta_da_pessoa_nao_espera_um_video_comprido_ser_ouvido(self):
        """O trabalhador continua montando enquanto a fala de outro video e lida."""
        solta, original, pedidos = threading.Event(), app.ouvir_pendentes, app.atender_pedidos
        voltas = []
        try:
            app.ouvir_pendentes = lambda: solta.wait(20)
            fim = time.time() + 20
            while time.time() < fim and not ("ouvir" in app.LADOS and app.LADOS["ouvir"].is_alive()):
                time.sleep(.05)
            self.assertTrue(app.LADOS["ouvir"].is_alive())
            app.atender_pedidos = lambda: voltas.append(time.time())
            while time.time() < fim and len(voltas) < 2:
                time.sleep(.05)
            self.assertTrue(app.LADOS["ouvir"].is_alive())
            self.assertGreaterEqual(len(voltas), 2)
        finally:
            solta.set()
            app.ouvir_pendentes, app.atender_pedidos = original, pedidos

    def test_medidas_do_video_ficam_guardadas(self):
        leve = app.DADOS / "cache" / f"{self.midias['PROJ']['id']}.mp4"
        medidas = leve.with_suffix(".npy")
        self.assertTrue(medidas.is_file())             # a analise ja deixou prontas
        copia = Path(RAIZ.name) / "medir.mp4"
        copia.write_bytes(leve.read_bytes())
        antigo = app.montagem.interesse(copia)         # video processado antes desta versao: mede uma vez e guarda
        self.assertTrue(copia.with_suffix(".npy").is_file())
        original, app.montagem.ler_quadros = app.montagem.ler_quadros, None
        try:
            app.montagem.interesse.cache_clear()
            self.assertTrue((app.montagem.interesse(copia) == antigo).all())
            self.assertEqual(len(app.montagem.interesse(leve)), len(antigo))
        finally:
            app.montagem.ler_quadros = original

    def test_projeto_pausado_nao_entra(self):
        self.assertNotIn("PAUSADO", self.midias)
        with app.banco() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM midias WHERE projeto='PAUSADO'").fetchone()[0], 0)

    def test_guarda_escolhas_e_historico(self):
        s = self.sugestao("trecho")
        with app.banco() as con:
            antes = con.execute("SELECT COUNT(*) FROM decisoes WHERE sugestao=?", (s["id"],)).fetchone()[0]
        self.assertEqual(self.pedir("POST", "/api/decisao", {"sugestao": s["id"], "acao": "gostei"})[0], 200)
        self.assertEqual(self.pedir("POST", "/api/decisao",
                                    {"sugestao": s["id"], "acao": "trocar", "inicio": 1, "fim": 2.5})[0], 200)
        novo = self.sugestao("trecho")
        self.assertEqual((novo["acao"], novo["novo_inicio"], novo["novo_fim"]), ("trocar", 1, 2.5))
        with app.banco() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM decisoes WHERE sugestao=?", (s["id"],)).fetchone()[0], antes + 2)

    def test_monta_reel_com_o_aprovado(self):
        s = self.sugestao("trecho")
        self.pedir("POST", "/api/decisao", {"sugestao": s["id"], "acao": "trocar", "inicio": 0.5, "fim": 3})
        fim, m = time.time() + 150, []
        certo = lambda x: x.get("piloto") and all(c[1] >= 0.5 and c[2] <= 3 for c in x["clipes"])
        while time.time() < fim and not any(map(certo, m)):
            time.sleep(.5)
            m = self.pedir("GET", "/api/estado")[1]["montagens"]
        m = next(x for x in m if certo(x))
        self.assertEqual(m["projeto"], "PROJ")
        self.assertTrue(m["texto"] and m["porque"])
        d = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json",
                                       str(app.DADOS / "cache" / f"montagem_{m['id']}.mp4")],
                                      capture_output=True, check=True).stdout)
        self.assertEqual([(x["width"], x["height"]) for x in d["streams"]], [(1080, 1920)])
        self.assertAlmostEqual(float(d["format"]["duration"]), m["fim"], delta=0.15)
        self.assertEqual(self.pedir("GET", f"/montagem/{m['id']}", Range="bytes=0-99")[0], 206)
        self.assertEqual(self.pedir("POST", "/api/decisao", {"sugestao": m["id"], "acao": "gostei"})[0], 200)
        self.assertEqual(self.pedir("POST", "/api/decisao",
                                    {"sugestao": m["id"], "acao": "trocar", "inicio": 0, "fim": 1})[0], 400)

    def visto(self, *grupos, certo=True, nicho="tatuagem"):
        import numpy as np
        d = app.NICHOS[nicho]["visao"]
        papel = lambda p: np.array([float(d[g]["papel"] == p) for g in grupos])
        return {"t": np.arange(len(grupos), dtype=float), "grupos": list(grupos), "certo": certo, "dicas": d,
                "resultado": papel("resultado") * (1 if certo else .4), "nada": papel("nada"), "contexto": papel("contexto") * certo}

    def test_roteiro_usa_o_que_a_pessoa_confirmou(self):
        import numpy as np
        def t(midia, a, b, video="gostei", etapa=None, certo=True):
            return {"midia": midia, "inicio": a, "fim": b, "video": video, "data": f"2026010{midia}",
                    "visto": etapa and self.visto(etapa, certo=certo)}
        r = lambda ts, modelo, ritmo="medio": app.montagem.roteiro(ts, modelo, ritmo, Path(RAIZ.name))
        n = lambda *a: [c[0] for c in r(*a)]
        ts = [t(1, 0, 2.2, "descartar"), t(2, 0, 2.5), t(3, 1, 3), t(4, 0, 0.9)]
        self.assertEqual(n(ts, "historia"), [1, 2, 3])              # ordem; o de 0,9 s fica fora
        self.assertEqual(n(ts, "resultado_primeiro"), [3, 2])       # ninguem confirmou nada: abre com o ultimo gravado
        self.assertEqual(n(ts, "so_resultado"), [3])
        ts = [t(1, 0, 2.5, etapa="desenho"), t(2, 0, 2.5, etapa="tatuando"), t(3, 0, 2.5, etapa="decalque")]
        self.assertEqual(n(ts, "resultado_primeiro"), [2, 1, 3])
        self.assertEqual(n(ts, "so_resultado"), [2])
        ts[1] = t(2, 0, 2.5, etapa="pronta", certo=False)           # palpite nao vira resultado
        self.assertEqual(n(ts, "so_resultado"), [3])
        self.assertEqual(n([], "historia"), [])
        # preparo: so com o desenho logo depois, curto, uma vez e so na historia
        fita, desenho, pele = t(1, 0, 2.5, etapa="preparo"), t(2, 0, 2.5, etapa="desenho"), t(3, 0, 2.5, etapa="tatuando")
        c = r([fita, desenho, pele], "historia")
        self.assertEqual(([x[0] for x in c], c[0][2] - c[0][1]), ([1, 2, 3], 1.5))
        self.assertEqual(n([fita, pele], "historia"), [3])
        self.assertEqual(n([fita, desenho, pele], "resultado_primeiro"), [3, 2])
        self.assertEqual(n([fita], "historia"), [1])                # so tem isso: melhor que nada
        self.assertEqual(n([t(1, 0, 2.5, etapa="nada"), pele], "historia"), [3])
        vistos = {x["midia"]: x["visto"] for x in (fita, desenho, pele)}
        self.assertEqual(app.montagem.nomes_das_etapas(c, vistos, "normal"),
                         [[0, 1.5, "preparando o papel"], [1.5, 4, "o desenho"], [4, 6.5, "tatuando"]])
        self.assertEqual(app.montagem.nomes_das_etapas(c, {**vistos, 2: None}, "normal"), [])
        self.assertEqual(app.montagem.nomes_das_etapas(c[2:], vistos, "normal"), [])
        # dentro do trecho: foge do inutil e do que os outros Reels ja mostraram
        original, app.montagem.interesse = app.montagem.interesse, lambda _: np.ones(72)
        try:
            base = {"midia": 1, "inicio": 0, "fim": 12}
            j = lambda **k: app.montagem.melhor_janela({**base, **k}, 4, Path())[1]
            self.assertGreaterEqual(j(visto=self.visto(*["nada"] * 6, *["tatuando"] * 7)), 5)
            self.assertGreaterEqual(j(usados=[(0, 4)]), 4)
            self.assertEqual(app.montagem.interesse(0).sum(), 72)   # a conta guardada nao pode ser estragada
        finally:
            app.montagem.interesse = original

    def test_nichos_tem_etapas_validas(self):
        for n in app.NICHOS.values():
            for g, v in n["visao"].items():
                self.assertLessEqual(set(v.get("pede", ())), set(n["visao"]))
                self.assertEqual(v["ordem"] == 0, v["papel"] == "nada", g)
                if v["papel"] != "nada":
                    app.estudio.limpar_texto(v["legenda"])
            for t in n["textos"]:
                self.assertLessEqual(set(t.get("precisa", ())), set(n["visao"]))

    def test_ensinar_com_um_toque(self):
        m = self.midias["PROJ"]["id"]
        etapa = lambda: next(x for x in self.pedir("GET", "/api/estado")[1]["midias"] if x["id"] == m)["etapa"]
        try:
            for ruim in ({"midia": m, "grupo": "inventado"}, {"midia": 99999, "grupo": "nada"}, {"midia": m}):
                self.assertEqual(self.pedir("POST", "/api/ensinar", ruim)[0], 400)
            with app.banco() as con:
                antes = app.piloto.base([{"midia": m, "inicio": 0, "fim": 3, "visto": app.visao.ler(con, app.NICHOS).get(m)}])
            self.assertEqual(self.pedir("POST", "/api/ensinar", {"midia": m, "grupo": "decalque"})[0], 200)
            self.assertEqual(etapa(), {"grupo": "decalque", "certo": True, "varios": False})
            with app.banco() as con:
                v = app.visao.ler(con, app.NICHOS)[m]
                self.assertEqual(app.visao.etapa(v, 1, 3), "decalque")
                self.assertNotEqual(app.piloto.base([{"midia": m, "inicio": 0, "fim": 3, "visto": v}]), antes)   # ensinou: refaz
                con.execute("DELETE FROM ensinos")
                con.executemany("INSERT INTO ensinos VALUES(?,?,?)", [(m, 0, "nada"), (m, 1, "tatuando"), (m, 2, "tatuando"), (m, 3, "tatuando")])
                v = app.visao.ler(con, app.NICHOS)[m]
                self.assertEqual((app.visao.etapa(v, 0, .3), app.visao.etapa(v, 2, 3)), ("nada", "tatuando"))
            self.assertEqual(etapa(), {"grupo": "tatuando", "certo": True, "varios": True})
            with app.banco() as con:       # grupos do nicho mudaram: olha de novo, mas nao esquece o que a pessoa disse
                con.execute("INSERT OR REPLACE INTO visoes VALUES(?,?)", (m, json.dumps([[0, {"grupo_antigo": 1}]])))
                app.visao.preparar(con, app.NICHOS)
                self.assertEqual([con.execute(f"SELECT COUNT(*) FROM {x}").fetchone()[0] for x in ("visoes", "ensinos")], [0, 4])
        finally:
            with app.banco() as con:
                con.execute("DELETE FROM ensinos")

    def test_visao_guarda_descarta_o_inutil_e_nao_trava(self):
        app_visao, m = app.visao, self.midias["PROJ"]["id"]
        antes = app_visao.ligada, app_visao.olhar
        grupos = list(app.NICHO["visao"])
        self.assertEqual({v["papel"] for v in app.NICHO["visao"].values()}, {"resultado", "processo", "contexto", "nada"})
        try:
            app_visao.ligada = lambda: True
            app_visao.olhar = lambda *_: [[0, {g: float(g == "nada") for g in grupos}], [4, {g: float(g == "nada") for g in grupos}]]
            self.assertTrue(app.olhar_pendentes() or True)          # o trabalhador pode ter chegado antes
            fim = time.time() + 90
            while time.time() < fim:
                with app.banco() as con:
                    v = app_visao.ler(con, app.NICHOS)
                if m in v:
                    break
                time.sleep(.2)
            self.assertEqual(app_visao.media(v[m], "nada", 0, 4), 1)
            self.assertIsNone(app_visao.media(None, "nada", 0, 4))
            def quebra(*_):
                raise OSError("sem modelo")
            app_visao.olhar = quebra
            with app.banco() as con:
                con.execute("DELETE FROM visoes")
            fim = time.time() + 90
            while time.time() < fim:
                with app.banco() as con:
                    if not app_visao.pendente(con, app.PAUSADOS):
                        break
                time.sleep(.2)
            with app.banco() as con:
                self.assertIsNone(app_visao.pendente(con, app.PAUSADOS))   # falhou, mas a fila andou
                self.assertEqual(app_visao.ler(con, app.NICHOS), {})
        finally:
            app_visao.ligada, app_visao.olhar = antes
            with app.banco() as con:
                con.execute("DELETE FROM visoes")

    def test_cada_nicho_esta_completo(self):
        self.assertEqual(list(app.NICHOS), ["tatuagem", "gastronomia", "musica"])
        nomes = [a["nome"] for n in app.NICHOS.values() for a in n["artes"]]
        self.assertEqual(len(nomes), len(set(nomes)))              # a tela acha o modelo pelo nome
        tons = {t for c in app.estudio.COMBINACOES for t in c["tons"]} - {"moda"}
        for n in app.NICHOS.values():
            for chave in ("nome", "obra", "som", "continuo", "olhando", "estilos", "textos", "artes", "visao"):
                self.assertIn(chave, n, n["nicho"])
            self.assertEqual({v["papel"] for v in n["visao"].values()}, {"resultado", "processo", "contexto", "nada"})
            self.assertEqual(len({t["texto"] for t in n["textos"]}), len(n["textos"]))
            for t in n["textos"]:
                app.estudio.limpar_texto(t["texto"])
                self.assertLessEqual(set(t.get("temas", ())), set(n["estilos"]))
                self.assertLessEqual(set(t.get("formatos", ())), {f for f, d in app.formatos.FORMATOS.items() if t["tom"] in d["tons"]}, t["texto"])
            if n is not app.NICHO:
                self.assertLessEqual(tons, {t["tom"] for t in n["textos"] if "temas" not in t})
                self.assertNotRegex(json.dumps(n, ensure_ascii=False).lower(), "tatu|tattoo|agulha|pele")
            for s in app.estudio.surpresas(n["textos"], app.aprendiz.aprender([], [], [], [], n["textos"])["pontos"], (), n["obra"]):
                self.assertNotIn("{", s["porque"])
                if n is not app.NICHO:
                    self.assertNotIn("tatuagem", s["porque"])
            for q in n["perguntas"]:
                self.assertEqual(app.estudio.limpar_texto(q), q)
            self.assertLessEqual({"inteira", "perto", "obra", "fora"}, set(n["na_foto"]))
            atributos = n["na_foto"].get("atributos", {})
            for t in n["textos"]:                                  # frase que depende da obra so cita o que a visao sabe dizer
                for a, valem in t.get("so", {}).items():
                    self.assertLessEqual(set(valem), set(atributos.get(a, {})), t["texto"])
            if n["continuo"]:
                continue
            for f, d in app.formatos.FORMATOS.items():             # todo formato tem frase e musica nos nichos que o usam
                self.assertNotIn("{", d["porque"].format(obra=n["obra"]))
                self.assertTrue(not d["tons"] or {t["tom"] for t in n["textos"] if "so" not in t and "temas" not in t} & set(d["tons"]), f)
                self.assertLessEqual({d["musica"]} if "musica" in d else set(d["tons"]) - {"minha", "moda"}, set(n["musicas"]))
            self.assertIn(n["visao"][n["cortina"]["etapa"]]["papel"], ("processo", "contexto"))

    def test_video_da_pasta_entra_sozinho_em_trabalho_aprovado(self):
        import sqlite3
        tb, con = app.trabalhos, sqlite3.connect(":memory:")
        con.row_factory = sqlite3.Row
        con.executescript(app.ESQUEMA + app.artes.ESQUEMA + tb.ESQUEMA)
        tb.preparar(con, Path(RAIZ.name))
        def video(i, projeto, *trechos, usar=None):
            con.execute("INSERT INTO midias(id,projeto,arquivo,tamanho,modificado,estado,usar) VALUES(?,?,?,1,1,'pronto',?)", (i, projeto, f"{projeto}/{i}.mp4", usar))
            for k, (a, b, nota) in enumerate(trechos):
                con.execute("INSERT INTO sugestoes(id,midia,tipo,inicio,fim,nota) VALUES(?,?,'trecho',?,?,?)", (i * 10 + k, i, a, b, nota))
        video(1, "NOVO", (0, 9, 50))
        video(2, "APROVADO", (0, 5, 90))
        video(3, "APROVADO", (0, 3, 99), (3, 6, 98), (6, 9, 97), (10, 60, 20))
        video(4, "APROVADO", (0, 9, 9), usar=0)
        video(5, "APROVADO", (0, 9, 9))
        video(6, "PARADO", (0, 9, 9))
        video(7, "PARADO", (0, 9, 9))
        usar = lambda: {x["id"]: x["usar"] for x in con.execute("SELECT id,usar FROM midias")}
        tb.liberar(con, {"PARADO"})
        self.assertEqual(usar(), {1: None, 2: None, 3: None, 4: 0, 5: None, 6: None, 7: None})       # ninguem aprovou nada ainda
        con.executemany("INSERT INTO decisoes(sugestao,acao) VALUES(?,?)", [(20, "gostei"), (50, "descartar"), (60, "gostei")])
        tb.liberar(con, {"PARADO"})
        self.assertEqual(usar(), {1: None, 2: None, 3: 1, 4: 0, 5: None, 6: None, 7: None})          # o desligado, o ja respondido e o trabalho pausado ficam como estavam
        self.assertEqual([(x["midia"], x["inicio"]) for x in tb.automaticos(con, "trecho")], [(3, 0), (3, 3), (3, 10)])      # os dois melhores e o comprido
        con.execute("INSERT INTO trabalhos(pasta,nome,autorizado) VALUES('NOVO','NOVO',1)")
        tb.liberar(con, {"PARADO"})
        self.assertEqual(usar()[1], 1)

    def test_visao_so_descarta_se_sobrar_algo(self):
        import numpy as np
        ruim = {"t": np.array([0., 9.]), "resultado": np.zeros(2), "nada": np.ones(2)}
        original = app.trabalhos.automaticos, app.visao.ler
        app.trabalhos.automaticos = lambda *_: [{"midia": k, "projeto": "SO_TESTE", "arquivo": "x", "modificado": 0, "inicio": 0, "fim": 9} for k in (901, 902)]
        try:
            for vistos, ficam in (({901: ruim}, [902]), ({901: ruim, 902: ruim}, [901, 902]), ({}, [901, 902])):
                app.visao.ler = lambda *_: vistos
                self.assertEqual([x["midia"] for x in app.trechos_aprovados()["SO_TESTE"]], ficam)
        finally:
            app.trabalhos.automaticos, app.visao.ler = original

    def test_piloto_de_musica_espera_medir_o_som(self):
        trecho = {"midia": 903, "projeto": "SO_MUSICA", "inicio": 0, "fim": 9, "continuo": True}
        escolha = app.estudio.validar({"texto": "oi"})
        ideia = {"nome": "x", "porque": "y", "tons": ["humor"], "escolha": {**escolha, "vol_original": 100}}
        receitas, falhas = [], set()
        def finge(r):
            receitas.append(r)
            raise OSError("so olhando")
        trocas = {"trechos_aprovados": lambda: {"SO_MUSICA": [trecho]}, "renderizar": finge,
                  "ver_estudio": lambda: {"projetos": {"SO_MUSICA": {"propostas": [], "surpresas": [ideia], "textos": []}}}}
        antes, roteiro, mudou = {k: getattr(app, k) for k in trocas}, app.montagem.roteiro, app.ULTIMA_MUDANCA[0]
        self.parar.set()      # o trabalhador nao pode usar as funcoes de mentira
        time.sleep(3)
        try:
            for k, v in trocas.items():
                setattr(app, k, v)
            app.montagem.roteiro, app.ULTIMA_MUDANCA[0] = lambda *_: [[903, 0, 9]], 0
            with app.banco() as con:
                con.execute("INSERT INTO trabalhos(pasta,nome,nicho) VALUES('SO_MUSICA','SO_MUSICA','musica')")
                con.execute("UPDATE decisoes SET quando='2020-01-01'")
            app.pilotar(falhas)
            self.assertEqual((receitas, falhas), ([], set()))
            with app.banco() as con:
                con.execute("INSERT INTO audios VALUES(903,1.5,'[]')")
            app.pilotar(falhas, True)
            self.assertEqual(receitas, [])                               # trabalho novo com video na fila: espera ver tudo
            app.pilotar(falhas)
            self.assertEqual([r["vol_original"] for r in receitas], [100])
            self.trocar(app, feitos_por_projeto=lambda con: {"SO_MUSICA": [{"piloto": "x", "base": "", "acao": "descartar", "clipes": []}]})
            app.pilotar(set(), True)
            self.assertEqual(len(receitas), 2)                           # quem ja esta respondendo nao para de receber
        finally:
            for k, v in antes.items():
                setattr(app, k, v)
            app.montagem.roteiro, app.ULTIMA_MUDANCA[0] = roteiro, mudou
            with app.banco() as con:
                con.execute("DELETE FROM trabalhos WHERE pasta='SO_MUSICA'")
                con.execute("DELETE FROM audios WHERE midia=903")
            self.parar.clear()
            threading.Thread(target=app.trabalhador, args=(self.parar,), daemon=True).start()

    def test_musica_sai_inteira_e_com_som(self):
        import numpy as np
        original, app.montagem.interesse = app.montagem.interesse, lambda _: np.ones(600)
        try:
            ts = [{"midia": k, "inicio": 0, "fim": f, "video": None, "continuo": True} for k, f in ((1, 12), (2, 90), (3, 30))]
            r = lambda m, ritmo: app.montagem.roteiro(ts, m, ritmo, Path())
            self.assertEqual([(len(r("historia", x)), r("historia", x)[0][0], r("historia", x)[0][2] - r("historia", x)[0][1])
                              for x in ("rapido", "medio", "calmo")], [(1, 2, 15), (1, 2, 25), (1, 2, 40)])
            self.assertEqual({r(m, "medio")[0][0] for m in app.estudio.OPCOES["modelo"]}, {1, 2, 3})
        finally:
            app.montagem.interesse = original

    def test_trabalho_de_outra_area(self):
        estado = lambda: self.pedir("GET", "/api/estado")[1]
        antes, pasta = estado()["trabalho"], None
        novo = {"nome": "Bolo de teste", "autorizado": True, "nicho": "gastronomia"}
        try:
            self.assertEqual(self.pedir("POST", "/api/trabalho", {**novo, "nicho": "astrologia"})[0], 400)
            self.assertEqual(self.pedir("POST", "/api/trabalho", {**novo, "tema": "Anime"})[0], 400)     # tema de outra area
            self.assertEqual(self.pedir("POST", "/api/trabalho", {**novo, "tema": "Doces"})[0], 200)
            pasta = estado()["trabalho"]
            meu = lambda: next(t for t in estado()["trabalhos"] if t["pasta"] == pasta)
            self.assertEqual((meu()["nicho"], meu()["tema"]), ("gastronomia", "Doces"))
            textos = lambda: [t["texto"] for t in app.textos_do_projeto([{"projeto": pasta, "data": "", "arquivo": "x"}])]
            self.assertIn("sobremesa primeiro\na vida é curta", textos())
            self.assertNotIn("uma linha de cada vez", textos())
            self.pedir("POST", "/api/frase", {"texto": "bolo da casa", "acao": "minha"})
            self.assertIn("bolo da casa", textos())
            self.assertNotIn("bolo da casa", [t["texto"] for t in app.textos_do_projeto([])])
            self.assertEqual(self.pedir("POST", "/api/trabalho", {"pasta": pasta, "nicho": "musica"})[0], 200)
            self.assertEqual((meu()["nicho"], meu()["tema"]), ("musica", ""))
            self.assertIn("aumenta o volume\ndepois a gente conversa", textos())
            self.assertNotIn("bolo da casa", textos())
        finally:
            if pasta:
                self.pedir("POST", "/api/trabalho", {"pasta": pasta, "apagar": True})
            self.pedir("POST", "/api/trabalho", {"pasta": antes})
            with app.banco() as con:
                con.execute("DELETE FROM ajustes WHERE chave='frases'")

    def test_piloto_mantem_tres_e_nao_vota_sozinho(self):
        p, m = app.piloto, ("historia", "historia", "so_resultado", "resultado_primeiro")
        ideias = [{"nome": f"n{i}", "escolha": {"modelo": m[i % 4], "texto": f"t{i}"}} for i in range(20)]
        feitos, material = [], p.partes([{"midia": 1, "inicio": 0, "fim": 60}])
        s = lambda atual="b": p.situacao(feitos, atual, material)
        for _ in range(3):
            c = p.ideias(ideias, s())[0]
            feitos.append({"piloto": c["nome"], "base": "b", "versao": p.VERSAO, "acao": None, "clipes": [[1, len(feitos) * 3, len(feitos) * 3 + 2]], **c["escolha"]})
        self.assertEqual({f["modelo"] for f in feitos}, set(m))          # tres montagens diferentes
        self.assertEqual(s()["faltam"], 0)
        feitos[0]["acao"] = "outro"
        self.assertEqual(s()["faltam"], 1)
        self.assertFalse({c["nome"] for c in p.ideias(ideias, s())} & {f["piloto"] for f in feitos})
        self.assertTrue(p.repetido([[1, 0, 2]], s()))                    # mesma cena com outra letra nao e outro Reel
        self.assertFalse(p.repetido([[1, 10, 12]], s()))
        self.assertEqual(p.ja_vistos(s()), {1: [(0, 2), (3, 5), (6, 8)]})
        textos = [{"tom": "misterio", "texto": "roxo", "precisa": ["decalque"]}, {"tom": "misterio", "texto": "geral"}, {"tom": "misterio", "texto": "t0"}]
        self.assertEqual(p.frase("roxo", ["misterio"], textos, ["decalque", None], s()), "roxo")
        self.assertEqual(p.frase("roxo", ["misterio"], textos, ["tatuando"], s()), "geral")
        self.assertEqual(p.frase("t0", ["misterio"], textos[2:], [None], s()), "")          # ja foi usada
        self.assertEqual(s("material novo")["faltam"], 1)                # chegou video novo: os dois que esperam resposta continuam valendo
        cheios = [{"piloto": f"n{i}", "base": "b", "acao": "outro"} for i in range(p.MAXIMO)]
        self.assertEqual([p.situacao(cheios, "b", {})[k] for k in ("faltam", "acabou")], [0, True])
        self.assertEqual(p.ideias([], p.situacao([], "b", {})), [])

    def test_reel_pronto_so_sai_se_o_material_mudou_de_sentido(self):
        p = app.piloto
        visto = lambda g: {"grupos": g, "certo": True}
        partes = lambda g=("preparo",), fotos=("f1",), fim=9: p.partes([{"midia": 1, "inicio": 0, "fim": fim, "visto": visto(list(g))}], fotos)
        f = {"versao": p.VERSAO, "clipes": [["f1", 0, 2], [1, 3, 5]], "ensinos": {"1": ["preparo"]}}
        self.assertTrue(p.vale(f, partes()))
        self.assertTrue(p.vale(f, {**partes(), "f9": None, 7: {"ensino": [], "trechos": [(0, 5)]}}))   # material a mais nao atrapalha
        for ruim in (partes(g=("desenho",)), partes(fotos=()), partes(fim=4), {}):
            self.assertFalse(p.vale(f, ruim))
        self.assertFalse(p.vale({**f, "versao": p.VERSAO - 1}, partes()))

    def test_outro_so_vale_para_o_piloto(self):
        s = self.sugestao("trecho")
        self.assertEqual(self.pedir("POST", "/api/decisao", {"sugestao": s["id"], "acao": "outro"})[0], 400)
        with app.banco() as con:
            i, k = (con.execute("INSERT INTO sugestoes(tipo,inicio,fim,detalhe) VALUES('montagem',0,2,?)", (json.dumps(
                {**self.PEDIDO, "projeto": "SO_TESTE", "clipes": [[1, 0, 2]], "base": "x", "porque": "", **extra}),)).lastrowid
                for extra in ({}, {"piloto": "x"}))
        try:
            self.assertEqual(self.pedir("POST", "/api/decisao", {"sugestao": i, "acao": "outro"})[0], 400)
            self.assertEqual(self.pedir("POST", "/api/decisao", {"sugestao": k, "acao": "gostei"})[0], 200)
            tela = lambda: [x["id"] for x in self.pedir("GET", "/api/estado")[1]["montagens"]]
            self.assertIn(k, tela())
            self.assertEqual(self.pedir("POST", "/api/decisao", {"sugestao": k, "acao": "outro"})[0], 200)
            self.assertNotIn(k, tela())
        finally:
            with app.banco() as con:
                for x in (i, k):
                    con.execute("DELETE FROM cartoes WHERE montagem=?", (x,))
                    con.execute("DELETE FROM decisoes WHERE sugestao=?", (x,))
                    con.execute("DELETE FROM sugestoes WHERE id=?", (x,))

    def test_ordem_segue_a_data_da_gravacao(self):
        # Copiados no mesmo dia, na ordem trocada: vale a data que o celular pos no nome.
        self.assertLess(app.gravado_em("P/VID_20260612_170000070.mp4", 1781484704),
                        app.gravado_em("P/VID_20260613_020214699.mp4", 1781484701))
        self.assertTrue(app.gravado_em("P/sem_data.mp4", 1781484701).startswith("2026"))

    def test_perfil_propoe_bios_e_guarda_a_grade(self):
        capa = self.sugestao("capa")["id"]
        base = {"nome": "Fulano", "cidade": "Recife", "estilos": ["Floral", "Fineline"], "contato": "direct"}
        self.assertEqual(self.pedir("POST", "/api/perfil", {**base, "grade": {"0": capa}})[0], 200)
        p = self.pedir("GET", "/api/estado")[1]["perfil"]
        self.assertEqual((p["nome"], p["dados"]["grade"]), ("Fulano | Tattoo Recife", {}))  # capa ainda nao aprovada
        self.assertGreaterEqual(len(p["bios"]), 4)
        self.assertNotIn("Letra", [b["modelo"] for b in p["bios"]])  # so aparece para quem faz lettering
        self.assertIn("floral e fineline", p["bios"][0]["texto"])
        self.pedir("POST", "/api/decisao", {"sugestao": capa, "acao": "gostei"})
        self.pedir("POST", "/api/perfil", {**base, "grade": {"0": capa}, "bio": "Direta"})
        self.assertEqual(self.pedir("GET", "/api/estado")[1]["perfil"]["dados"]["grade"], {"0": capa})
        for ruim in ({"estilos": ["Inventado"]}, {"nome": "x" * 41}, {"grade": {"99": capa}}, {"contato": "fax"}):
            self.assertEqual(self.pedir("POST", "/api/perfil", {**base, **ruim})[0], 400)

    def test_textos_do_perfil_cabem_nos_limites(self):
        maior = sorted(app.NICHO["estilos"], key=len)[-3:]
        for contato in app.NICHO["contatos"]:
            p = {"nome": "N" * 40, "cidade": "C" * 40, "estilos": maior, "contato": contato}
            self.assertLessEqual(len(app.perfil.nome_do_perfil(p, app.NICHO)), 30)
            textos = app.perfil.bios({**p, "estilos": ["Anime", "Oriental", "Lettering"]}, app.NICHO)
            self.assertEqual(len(textos), len(app.NICHO["bios"]))
            textos += app.perfil.bios(p, app.NICHO)
            self.assertTrue(all(len(b["texto"]) <= 150 for b in textos))

    def test_cortes_rapidos_nao_ficam_colados(self):
        app.montagem.interesse.cache_clear()
        original, app.montagem.interesse = app.montagem.interesse, lambda _: app.montagem.np.ones(120)
        try:
            c = app.montagem.roteiro([{"midia": 1, "inicio": 0, "fim": 12, "video": "gostei"}], "historia", "rapido", Path())
        finally:
            app.montagem.interesse = original
        self.assertEqual(len(c), 3)
        self.assertTrue(all(b[1] - a[2] >= 0.5 for a, b in zip(c, c[1:])), c)

    PEDIDO = {"projeto": "PROJ", "modelo": "historia", "ritmo": "rapido", "estilo": "manga", "lugar": "topo",
              "quando": "tudo", "visual": "pb", "texto": "Ação, coração!"}

    def test_estudio_monta_com_texto(self):
        s = self.sugestao("trecho")
        self.pedir("POST", "/api/decisao", {"sugestao": s["id"], "acao": "trocar", "inicio": 0.5, "fim": 3})
        e = self.pedir("GET", "/api/estudio")[1]
        self.assertTrue(e["projetos"]["PROJ"]["roteiros"]["historia"]["rapido"])
        self.assertEqual(self.pedir("POST", "/api/montar", self.PEDIDO)[0], 200)
        fim, m = time.time() + 150, {}
        while time.time() < fim and m.get("tipo") not in ("montagem", "falhou"):
            time.sleep(.3)
            m = next(x for x in self.pedir("GET", "/api/estado")[1]["montagens"] if x.get("texto") == self.PEDIDO["texto"])
        self.assertEqual(m["tipo"], "montagem")
        # O letreiro amarelo tem que aparecer por cima do video em preto e branco.
        q = subprocess.run(["ffmpeg", "-v", "error", "-ss", "0.5", "-i", str(app.DADOS / "cache" / f"montagem_{m['id']}.mp4"),
                            "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
        amarelo = lambda y0, y1: sum(q[i] - q[i + 2] > 120 for y in range(y0, y1, 4)
                                     for i in range(y * 3240, (y + 1) * 3240, 12))
        self.assertGreater(amarelo(300, 650), 300)
        self.assertEqual(amarelo(900, 1900), 0)
        self.assertEqual(self.pedir("POST", "/api/montar", self.PEDIDO)[0], 400)  # repetido

    def test_cor_do_video_igual_a_da_amostra(self):
        import numpy as np
        pasta = Path(RAIZ.name)

        def centro(video, w, h):
            q = subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-frames:v", "1", "-f", "rawvideo",
                                "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
            return np.frombuffer(q, np.uint8).reshape(h, w, 3)[h // 2, w // 2].astype(float)
        fonte, saida = pasta / "cor.mp4", pasta / "cor_saida.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=0xB45A3C:size=360x640:rate=24", "-t", "2",
                        "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-colorspace", "bt709", str(fonte)], check=True)
        cor = centro(fonte, 360, 640)
        for nome, (_, ajustes) in app.estudio.VISUAIS.items():
            r = {"clipes": [[1, 0, 0.5]], "ajustes": ajustes}
            app.ffmpeg(*app.montagem.comando(r, {1: fonte}), str(saida))
            veio = centro(saida, 1080, 1920)
            espera = np.array([*cor, 255]) / 255
            for m in app.estudio.matrizes(ajustes):
                espera = np.clip(np.array(m).reshape(4, 5) @ [*espera, 1], 0, 1)
            self.assertTrue((abs(veio - espera[:3] * 255) <= 6).all(), f"{nome}: {veio} x {espera * 255}")

    def test_ajustes_extremos_cabem_no_ffmpeg(self):
        from itertools import product
        for valores in product((-100, 100), repeat=5):
            a = dict(zip(("brilho", "contraste", "cor", "calor", "desbote"), valores))
            self.assertLessEqual(max(abs(x) for m in app.estudio.matrizes(a) for x in m), 2, a)

    def test_velocidade_transicao_e_zoom(self):
        saida = Path(RAIZ.name) / "rapido.mp4"
        r = {"clipes": [[1, 0, 1.5], [1, 2, 3.5]], "velocidade": "rapida", "transicao": "flash", "zoom": 137, "quando": "fim"}
        self.assertEqual(app.montagem.duracao(r), 2.0)
        app.ffmpeg(*app.montagem.comando(r, {1: self.video}), str(saida))
        w, h, d = app.montagem.ler_quadros.__globals__["dimensoes"](saida)
        self.assertEqual((w, h), (1080, 1920))
        self.assertAlmostEqual(d, 2.0, delta=0.15)

    def test_fatos_vem_da_hora_real(self):
        t = [x["texto"] for x in app.estudio.fatos(["20251222145404", "20260612170000", "20260613020214"])]
        self.assertIn("das 17h às 2h\nsim, da manhã", t)
        self.assertIn("173 dias entre o começo e isso aqui", t)
        self.assertIn("9 horas depois…", t)
        self.assertEqual(app.estudio.fatos(["20260612170000"]), [])
        self.assertEqual(app.estudio.fatos([]), [])

    def test_surpresas_sao_combinacoes_validas_e_seguem_o_gosto(self):
        textos, aprender = app.NICHO["textos"], app.aprendiz.aprender
        l = app.estudio.surpresas(textos, aprender([], [], [], [], textos)["pontos"])
        self.assertEqual(len(l), sum(c["tons"] != ["moda"] for c in app.estudio.COMBINACOES))   # sem moda viva
        self.assertEqual(len({x["escolha"]["texto"] for x in l}), len(l))  # sem repetir frase
        gotica = next(x["escolha"] for x in l if x["nome"] == "Gótica lenta")
        g = aprender([], [], [(gotica, True), (gotica, True)], [], textos)
        self.assertEqual(app.estudio.surpresas(textos, g["pontos"])[0]["nome"], "Gótica lenta")

    def test_duelo_varia_e_moda_nao_toma_conta(self):
        textos = app.NICHO["textos"] + [{"tom": "moda", "texto": t} for t in app.NICHO["modas"][0]["textos"]]
        for t in textos:
            app.estudio.limpar_texto(t["texto"])
        self.assertEqual(len({t["texto"] for t in textos}), len(textos))
        gosto = lambda: app.aprendiz.aprender([], duelos, [], [], textos)["pontos"]
        duelos, pares, frases = [], set(), []
        for _ in range(10):   # igual a tela: mostra as duas menos vistas
            l = app.estudio.surpresas(textos, gosto(), [e for a, b, _ in duelos for e in (a, b)])
            a, b = sorted(l, key=lambda x: x["vezes"])[:2]
            pares |= {a["nome"], b["nome"]}
            frases += [a["escolha"]["texto"], b["escolha"]["texto"]]
            duelos.append((a["escolha"], b["escolha"], "a"))
        self.assertGreaterEqual(len(pares), 19)            # quase nada se repete em 10 duelos
        self.assertGreaterEqual(len(set(frases)), 16)
        duelos = []
        l = [x["tons"] == ["moda"] for x in app.estudio.surpresas(textos, gosto())]
        self.assertEqual((l.index(True), sum(l)), (app.estudio.LUGAR_DA_MODA, 1))

    def test_nada_automatico_tira_a_cor(self):
        e, p = app.estudio, app.piloto
        for c in e.COMBINACOES:
            self.assertGreaterEqual(e.VISUAIS[c["visual"]][1].get("cor", 0), -20, c["nome"])
        for v in p.VISUAIS:
            self.assertGreaterEqual(e.VISUAIS[v][1].get("cor", 0), 0, v)
        voto = {**self.PEDIDO, "acao": "gostei"}     # gostar de um em preto e branco nao faz todos virarem
        w = app.aprendiz.aprender([voto] * 5, [], [], [], [])["modelo"].palpite(app.np.random.default_rng(1), 0)
        self.assertGreater(w["visual:pb"], .3)
        s = p.situacao([], "b", {})
        self.assertIn(p.proxima(["meme"], [{"tom": "humor", "texto": "x"}], [], [], s, w, {}, set())["visual"], p.VISUAIS)
        self.assertEqual(e.validar({"visual": "pb"})["ajustes"]["cor"], -100)   # a pessoa continua podendo

    def test_moda_adormece_quando_a_rede_para(self):
        antes, app.NICHO["modas"][0]["ate"] = app.NICHO["modas"][0]["ate"], "2999-01-01"
        nomes = lambda: [m["nome"] for m in app.modas_em_uso()]
        def alta(dias):
            quando = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - dias * 86400))
            with app.banco() as con:
                con.execute("DELETE FROM em_alta WHERE assunto='Moda: GTA 6'")
                con.executemany("INSERT INTO em_alta(assunto,janela,ordem,video,publicado) VALUES('Moda: GTA 6','moda',?,?,?)", [(k, f"v{k}", quando) for k in range(3)])
        try:
            alta(2)
            self.assertEqual(nomes(), ["GTA 6"])
            alta(20)
            self.assertEqual(nomes(), [])
            self.assertEqual([m["nome"] for m in app.modas_vivas()], ["GTA 6"])   # continua sendo procurada: pode voltar
        finally:
            app.NICHO["modas"][0]["ate"] = antes
            with app.banco() as con:
                con.execute("DELETE FROM em_alta WHERE assunto='Moda: GTA 6'")
        s = app.piloto.situacao([{"piloto": "x", "base": "b", "moda": True, "modelo": "historia", "acao": "gostei", "clipes": []}], "b", {})
        c = [{"nome": "m", "tons": ["moda"], "escolha": {"modelo": "historia"}}, {"nome": "n", "tons": ["humor"], "escolha": {"modelo": "historia"}}]
        self.assertEqual([x["nome"] for x in app.piloto.ideias(c, s)], ["n"])
        textos = [{"tom": "moda", "texto": "moda"}, {"tom": "humor", "texto": "de sempre"}]
        w = {**{f"formato:{f}": 0 for f in app.formatos.FORMATOS}, "tom:moda": 9, "tom:humor": 0, "texto:moda": 0, "texto:de sempre": 0,
             **{f"estilo:{x}": 0 for x in app.piloto.LETRAS}, **{f"visual:{x}": 0 for x in app.piloto.VISUAIS}, **{f"ritmo:{x}": 0 for x in app.formatos.PASSO},
             **{f"efeito:{x}": 0 for x in app.formatos.CONSTROI + app.formatos.REVELA}}
        qual = lambda s: app.piloto.proxima(["meme"], textos, [], [], s, w, {}, set())["texto"]
        self.assertEqual([qual(app.piloto.situacao([], "b", {})), qual(s)], ["moda", "de sempre"])   # uma por material, por mais que agrade

    def foto(self, destino, cor=(200, 60, 40), tamanho=(900, 1200), tracos=0):
        from PIL import Image, ImageDraw
        im = Image.new("RGB", tamanho, cor)
        lapis = ImageDraw.Draw(im)
        for k in range(tracos):
            lapis.line((k * 40, 0, tamanho[0] - k * 25, tamanho[1]), fill=(20, 20, 20), width=5)
        im.save(destino, "JPEG", quality=92)

    def test_escolhe_fotos_boas_e_recentes(self):
        f = app.fotos
        a, b, c = 0, 2**32 - 1, (2**32 - 1) << 32
        nova = lambda i, dia, nit, marca: self.imagem(i, dia, nitidez=nit, marca=f"{marca:016x}")
        lista = [nova("f1", "20260612", 99, a), nova("f2", "20260711", 50, a), nova("f3", "20260711", 80, a | 7), nova("f4", "20260711", 60, b), nova("f5", "20260612", 70, c)]
        self.assertEqual([x["id"] for x in f.distintas(lista[1:4])], ["f3", "f4"])      # das quase iguais, a mais nitida
        self.assertEqual([x["id"] for x in f.variadas([lista[0], lista[1], lista[3]], 2)], ["f1", "f4"])
        m = app.formatos.Material(lista, [], app.Counter(), Path(RAIZ.name), app.NICHO)
        self.assertEqual({x["id"] for x in m.prontas}, {"f3", "f4"})                    # ninguem disse nada: a obra pronta e a do ultimo dia
        self.assertEqual([x["id"] for x in f.para_ver(lista, False)], ["f3", "f4"])     # a visao comeca pela obra pronta
        self.assertEqual({x["id"] for x in f.para_ver(lista, True)}, {"f1", "f3", "f4", "f5"})
        self.assertEqual(f.para_ver([{**x, "inteira": 0} for x in lista], True), [])
        inteira = [{**x, "inteira": v} for x, v in zip(lista[2:4], (.2, 3.7))]
        self.assertEqual(app.formatos.Material(inteira, [], app.Counter(f4=9), Path(), app.NICHO).prontas[0]["id"], "f4")   # abre com a que mostra a obra toda
        pasta = Path(RAIZ.name)
        self.foto(pasta / "lisa.jpg")
        self.foto(pasta / "traco.jpg", tracos=20)
        self.assertGreater(f.ficha(pasta / "traco.jpg")[0], f.ficha(pasta / "lisa.jpg")[0] + 10)

    def test_efeitos_deixam_a_foto_parada_e_terminam_com_a_obra(self):
        from PIL import Image, ImageDraw
        ef, np = app.efeitos, app.np
        def nova(t, tinta=(20, 60, 90)):
            im = Image.new("RGB", t, (214, 184, 162))
            for k in range(12):
                ImageDraw.Draw(im).ellipse((t[0] * (.2 + .02 * k), t[1] * (.3 + .015 * k), t[0] * (.8 - .02 * k), t[1] * (.7 - .015 * k)), outline=tinta, width=4)
            return im
        difere = lambda a, b: float(np.abs(np.asarray(a, np.int16) - np.asarray(b, np.int16)).mean())
        self.assertLessEqual(set(app.formatos.CONSTROI + app.formatos.REVELA), set(ef.EFEITOS))
        self.assertEqual(set(ef.MINIMO), set(ef.NOMES) - {"cortina", "parada", "detalhe"})
        for tamanho in ((900, 1200), (1200, 800), (300, 1600)):
            for tela in ((270, 480), (260, 232)):                            # tela cheia e a janela do meme
                for nome, fazer in ef.EFEITOS.items():
                    for foco, pontos, outra in (((.5, .5), (), None), ((1, .9), ((0, 0), (1, .9), (.4, .6)), nova((800, 1000), (150, 20, 20)))):
                        dura, onde = ef.MINIMO.get(nome, 1.5), (nome, tamanho, tela, foco)
                        cena = ef.Cena(nova(tamanho), tela, dura, foco, pontos, outra)
                        q = fazer(cena)
                        quadros = [q(dura * k / 12) for k in range(13)]
                        self.assertTrue(all(x.size == tela and x.mode == "RGB" for x in quadros), onde)
                        if nome not in ("parada", "detalhe"):
                            self.assertGreater(max(difere(quadros[0], x) for x in quadros), 1, onde)     # algo acontece
                        if nome not in app.formatos.SOBRA:
                            self.assertLess(difere(quadros[-1], cena.cheia()), .5, onde)                 # termina com a obra limpa, no lugar de sempre: sem zoom nem deslize
                        if nome != "lanterna":
                            self.assertGreater(np.asarray(quadros[0]).std(), 3, onde)                    # nunca abre com a tela vazia
        self.assertEqual(difere(ef.parada(cena)(0), ef.parada(cena)(1)), 0)

    def test_a_obra_aparece_na_virada_da_musica(self):
        from PIL import Image, ImageDraw
        ef, np = app.efeitos, app.np
        im = Image.new("RGB", (900, 1600), (40, 120, 200))
        for k in range(8):
            ImageDraw.Draw(im).ellipse((250 + 20 * k, 500 + 20 * k, 650 - 20 * k, 1100 - 20 * k), outline=(200, 30, 30), width=8)
        for nome in app.formatos.CONSTROI:
            for vira, dura in ((2.6, 4.8), (4.0, 6.6), (7.0, 9.6)):
                q = ef.EFEITOS[nome](ef.Cena(im, (270, 480), dura, (.5, .5), ((.5, .5), (.3, .4)), vira=vira))
                a = lambda t: np.asarray(q(t), np.int16)
                antes, depois, fim = (np.abs(a(t) - a(dura)).mean() for t in (vira - .05, vira + .95, dura))
                self.assertTrue(antes > 3 * max(depois, .5) and depois < 1.5, (nome, vira, antes, depois))
        r = app.formatos.montar("dois_tempos", app.formatos.Material([self.imagem("f1", "20260711")], [], app.Counter(), Path(), app.NICHO), None, "a\nb", "medio", 15.9, "traco")
        self.assertEqual((r["jeitos"][0]["m"], r["jeitos"][0]["v"]), ("traco", r["vira"]))

    def test_zerar_guarda_tudo_e_nao_esquece_o_gosto(self):
        import sqlite3
        import zerar
        casa = Path(tempfile.mkdtemp(dir=RAIZ.name))
        entrada, dados, guarda = casa / "entrada", casa / "dados", casa / "guardado"
        for p in (entrada / "OBRA", entrada / "PAUSADO", dados / "cache", dados / "fotos"):
            p.mkdir(parents=True)
        for f in (entrada / "OBRA/a.mp4", entrada / "PAUSADO/b.mp4", dados / "cache/montagem_3.mp4", dados / "fotos/1.jpg"):
            f.write_text(f.name)
        with app.banco() as de:
            con = sqlite3.connect(dados / "sm.db")
            de.backup(con)
        for t in ("decisoes", "sugestoes", *zerar.DO_MATERIAL):
            con.execute(f"DELETE FROM {t}")
        reel = {"projeto": "OBRA", "piloto": "Meme", "formato": "meme", "estilo": "pixel", "visual": "forte", "ritmo": "medio", "texto": "", "clipes": [["f1", 0, 3]]}
        con.execute("INSERT INTO midias(id,projeto,arquivo,estado) VALUES(1,'OBRA','OBRA/a.mp4','pronto')")
        con.execute("INSERT INTO fotos(id,nome,projeto) VALUES(1,'x.jpg','OBRA')")
        con.execute("INSERT INTO trabalhos(pasta,nome) VALUES('OBRA','Obra')")
        con.execute("INSERT INTO sugestoes(id,midia,tipo,inicio,fim) VALUES(1,1,'trecho',0,3)")
        con.execute("INSERT INTO sugestoes(id,tipo,inicio,fim,detalhe) VALUES(3,'montagem',0,9,?)", (json.dumps(reel),))
        con.executemany("INSERT INTO decisoes(sugestao,acao) VALUES(?,?)", [(1, "gostei"), (3, "descartar")])
        con.commit()
        con.close()
        antigos = app.DADOS, app.ENTRADA
        self.parar.set()                                                   # o trabalhador nao pode ver as pastas de mentira
        time.sleep(2.5)
        try:
            app.DADOS, app.ENTRADA = dados, entrada
            gosto, viu = app.gosto(app.NICHO["textos"])["pontos"], app.estado()
            self.assertTrue(viu["fotos"] and viu["midias"] and gosto["formato"]["meme"] < 0)
            self.assertEqual(zerar.zerar(entrada, dados, guarda, {"PAUSADO"}), {"videos": 1, "fotos": 1, "lembrancas": 1})
            e = app.estado()
            self.assertEqual([e[k] for k in ("midias", "fotos", "trabalhos", "montagens", "trabalho")], [[], [], [], [], ""])
            self.assertEqual(app.gosto(app.NICHO["textos"])["pontos"], gosto)              # o gosto e exatamente o mesmo
            self.assertEqual([f.read_text() for f in (guarda / "entrada/OBRA/a.mp4", guarda / "cache/montagem_3.mp4", guarda / "fotos/1.jpg", entrada / "PAUSADO/b.mp4")],
                             ["a.mp4", "montagem_3.mp4", "1.jpg", "b.mp4"])                # nada se perdeu, e o pausado nem foi tocado
            self.assertEqual(sqlite3.connect(guarda / "sm.db").execute("SELECT COUNT(*) FROM decisoes").fetchone()[0], 2)
            self.assertRaises(FileExistsError, zerar.zerar, entrada, dados, guarda, set())
        finally:
            app.DADOS, app.ENTRADA = antigos
            self.parar.clear()
            threading.Thread(target=app.trabalhador, args=(self.parar,), daemon=True).start()

    def test_um_efeito_so_e_com_motivo(self):
        fm = app.formatos
        fs = [self.imagem(f"f{k}", "20260711", f"1{k}0000", marca=f"{m:016x}") for k, m in enumerate((0, 2**32 - 1, (2**32 - 1) << 32, 0x5555555555555555), 1)]
        faz = lambda f, ef, usos={}, n=4: fm.montar(f, fm.Material(fs[:n], [], app.Counter(usos), Path(), app.NICHO), None, "a\nb", "medio", 15.9, ef)
        for f in ("dois_tempos", "uma_foto"):
            for ef in (*fm.CONSTROI, *fm.REVELA, None):
                for n in (1, 2, 3, 4):
                    r = faz(f, ef, n=n)
                    usados = [j["m"] for j in r["jeitos"] if j["m"] in app.efeitos.MINIMO]
                    self.assertEqual(usados, [ef] if ef else [], (f, ef, n))                         # o escolhido aparece uma vez, e nenhum outro
                    self.assertEqual([k for k, j in enumerate(r["jeitos"]) if "cam" in j], [len(r["jeitos"]) - 1])      # zoom so no fim, e leve
                    self.assertLessEqual(r["jeitos"][-1]["cam"]["z2"], 1.1)
                    self.assertEqual(r["clipes"][-1][0], fm.Material(fs[:n], [], app.Counter(), Path(), app.NICHO).prontas[0]["id"])       # fecha com a obra
        for k, j in enumerate(faz("dois_tempos", "rasgo")["jeitos"]):
            if "de" in j:
                self.assertNotEqual(j["de"], faz("dois_tempos", "rasgo")["clipes"][k][0])
        self.assertEqual((fm.combinam("meme", "humor"), fm.combinam("uma_foto", "humor")), ((), ()))      # piada: corte seco
        self.assertEqual(fm.combinam("dois_tempos", "misterio"), ("lanterna", "lupa"))
        self.assertIn("quadrinhos", fm.combinam("dois_tempos", "arte", "Anime"))
        self.assertLessEqual({e for v in (*fm.POR_CLIMA.values(), *fm.POR_FORMATO.values()) for e in v}, set(fm.CONSTROI + fm.REVELA))

    def test_editor_abre_muda_e_devolve_tudo(self):
        ed, fm = app.edicao, app.formatos
        fs = [self.imagem(f"f{k}", "20260711", f"1{k}0000", marca=f"{m:016x}") for k, m in enumerate((0, 2**32 - 1, (2**32 - 1) << 32), 1)]
        material = {**{f"f{k}": {"nome": "x", "foco": [.5, .5], "pontos": []} for k in (1, 2, 3)}, "7": {"nome": "v", "dura": 10.0, "comeco": 1}}
        for formato, ef in (("dois_tempos", "traco"), ("dois_tempos", "rasgo"), ("pergunta", "mesa"), ("meme", None), ("detalhes", "lupa")):
            r = {"projeto": "X", "estilo": "manga", "visual": "natural", "ajustes": {}, "ritmo": "medio", "piloto": "p", "versao": 9, "musica": None, "trilha": None,
                 **fm.montar(formato, fm.Material(fs, [], app.Counter(), Path(), app.NICHO), None, "comeco:\nfim", "medio", 15.9, ef)}
            aberto = json.loads(json.dumps(ed.abrir(r)))
            n = ed.fechar(aberto, r, material, set())
            self.assertEqual([c[0] for c in n["clipes"]], [c[0] for c in r["clipes"]])
            self.assertAlmostEqual(app.montagem.duracao(n), app.montagem.duracao(r), delta=.2)
            for a, b in zip(r["jeitos"], n["jeitos"]):                                    # abrir e salvar sem mexer nao muda nada
                self.assertEqual({k: v for k, v in a.items() if k in ("m", "c", "cam", "de")}, {k: v for k, v in b.items() if k in ("m", "c", "cam", "de")}, formato)
            quais = lambda x: [(y.get("tipo", "frase"), y["texto"], y.get("partes", 0) > 0) for y in x["letreiros"]]
            self.assertEqual(quais(n), quais(r), formato)
            self.assertNotIn("piloto", n)
        base = {**aberto, "cenas": [{"midia": "f1", "dura": 2, "efeito": "parada", "camera": {"z1": 1, "z2": 1.4}, "entrada": "flash"}, {"midia": 7, "dura": 3, "inicio": 2, "vel": 2, "entrada": "escuro"}],
                "textos": [{"tipo": "frase", "texto": "a\nb", "de": 1, "ate": 4, "segunda": 2, "altura": 60, "cor": "branco", "estilo": "mao"}], "musica": {"id": "12345", "titulo": "m", "autor": "a", "tipo": "music", "link": "http://mal"}}
        n = ed.fechar(base, r, material, {3})
        self.assertEqual((n["clipes"], n["vels"], n["transicoes"]), ([["f1", 0, 2.0], [7, 2.0, 8.0]], [1.0, 2.0], ["flash", "escuro"]))
        self.assertEqual([(x["de"], x["ate"], x["lugar"], x["partes"]) for x in n["letreiros"]], [(1, 2, 1152, 1), (2, 4, 1152, 9)])
        self.assertTrue(n["musica"]["link"].startswith("https://www.instagram.com/") and n["jeitos"][0]["cam"]["z2"] == 1.4)
        longa = ed.fechar({**base, "cenas": [{"midia": 7, "dura": 30, "inicio": 9, "vel": 1}]}, r, material, set())      # pediu mais do que o video tem
        self.assertEqual(longa["clipes"], [[7, 0, 10.0]])
        cena = base["cenas"][0]
        for ruim in ({"cenas": []}, {"cenas": [{**cena, "midia": "f99"}]}, {"cenas": [{**cena, "efeito": "../x"}]}, {"cenas": [{**cena, "dura": "2"}]}, {"cenas": [{**cena, "dura": float("nan")}]},
                     {"cenas": [{**cena, "camera": {"z1": 99}}]}, {"cenas": [{**cena, "entrada": "x"}]}, {"trilha": 8}, {"musica": {"id": "../1", "tipo": "music"}}, {"moldura": "x"}, {"cenas": [cena] * 41}):
            with self.assertRaises(ValueError, msg=ruim):
                ed.fechar({**base, **ruim}, r, material, {3})

    def test_editor_na_tela_da_amostra_ao_reel_novo(self):
        estado = lambda: self.pedir("GET", "/api/estado")[1]
        m = self.midias["PROJ"]["id"]
        st, a = self.pedir("GET", f"/api/editor?projeto=PROJ&midias={m}")
        self.assertEqual((st, a["edicao"]["cenas"][0]["midia"]), (200, m))
        self.assertEqual(self.pedir("GET", "/api/editor?projeto=PAUSADO&midias=1")[0], 400)
        c = {**a["edicao"]["cenas"][0], "dura": 1.0, "inicio": 0}
        e = {**a["edicao"], "cenas": [{**c, "camera": {"z1": 1, "z2": 2, "x1": 0, "x2": 1, "y1": .5, "y2": .5}}, {**c, "entrada": "flash", "vel": 2}],
             "textos": [{"tipo": "frase", "texto": "do editor", "de": 0, "ate": 2, "altura": 50, "estilo": "mao", "cor": "branco", "tamanho": 120}]}
        c1 = http.client.HTTPConnection("127.0.0.1", self.srv.server_port, timeout=90)
        c1.request("POST", "/api/editor_ver", json.dumps({"edicao": e}), {"Content-Type": "application/json"})
        v = json.loads(c1.getresponse().read())
        self.assertAlmostEqual(v.get("dura", 0), 2.0, delta=.05, msg=v)
        pequeno = app.DADOS / "cache" / "amostras" / f"{v['nome']}.mp4"
        medidas = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=width,height,nb_frames", "-of", "csv=p=0", str(pequeno)], capture_output=True, text=True).stdout.strip()
        self.assertEqual(medidas, "360,640,60")
        self.assertEqual(self.pedir("GET", "/amostra/" + v["nome"])[1][4:8], b"ftyp")
        st, r = self.pedir("POST", "/api/editor_salvar", {"edicao": e})
        self.assertEqual(st, 200)
        fim, novo = time.time() + 120, {}
        while time.time() < fim and novo.get("tipo") not in ("montagem", "falhou"):
            time.sleep(.3)
            novo = next(x for x in estado()["montagens"] if x["id"] == r["id"])
        self.assertEqual((novo["tipo"], novo["editado_de"], novo["texto"]), ("montagem", 0, "do editor"))
        de_novo = self.pedir("GET", f"/api/editor?id={r['id']}")[1]["edicao"]
        self.assertEqual((de_novo["cenas"][0]["camera"]["z2"], de_novo["cenas"][1]["vel"], de_novo["textos"][0]["altura"]), (2, 2, 50))
        with app.banco() as con:      # como se fosse um Reel automatico: depois de editado, nao some da tela
            con.execute("UPDATE sugestoes SET detalhe=json_set(detalhe,'$.piloto','Meme') WHERE id=?", (r["id"],))
        self.assertEqual(self.pedir("POST", "/api/editor_salvar", {"id": r["id"], "edicao": {**e, "visual": "forte"}})[0], 200)
        self.assertEqual(next(x["acao"] for x in estado()["montagens"] if x["id"] == r["id"]), "outro")      # a original segue guardada
        self.assertEqual(self.pedir("POST", "/api/editor_legendas", {"edicao": e})[0], 200)
        for rota in ("/editor.js", "/midia.js", "/api/trilhas", "/visual/estilo.css", "/visual/casa.svg", "/visual/inter.woff2"):
            self.assertEqual(self.pedir("GET", rota)[0], 200)

    def test_parado_o_app_quase_nao_trabalha(self):
        """Sem novidade ele descansa; uma mudanca no banco acorda na volta seguinte."""
        antes, voltas = (app.ATIVO, app.DESCANSO, app.atender_pedidos), []
        parar = threading.Event()
        class Relogio:                     # as esperas de 2 s viram um instante
            is_set = staticmethod(parar.is_set)
            wait = staticmethod(lambda _: parar.wait(.01))
        self.parar.set()
        time.sleep(2.5)                    # o trabalhador dos outros testes para
        app.ATIVO, app.DESCANSO, app.atender_pedidos = .3, 60, lambda: voltas.append(1)
        try:
            t = threading.Thread(target=app.trabalhador, args=(Relogio,), daemon=True)
            t.start()
            fim = time.time() + 20
            while time.time() < fim:
                n = len(voltas)
                time.sleep(1)
                if n and len(voltas) == n:
                    break
            self.assertEqual(len(voltas), n)
            with app.banco() as con:
                con.execute("CREATE TABLE teste_descanso(a)")
            time.sleep(1)
            self.assertGreater(len(voltas), n)
        finally:
            parar.set()
            app.ATIVO, app.DESCANSO, app.atender_pedidos = antes
            with app.banco() as con:
                con.execute("DROP TABLE IF EXISTS teste_descanso")
            self.parar.clear()
            threading.Thread(target=app.trabalhador, args=(self.parar,), daemon=True).start()

    def test_andamento_conta_o_que_o_servidor_faz(self):
        ver = lambda: self.pedir("GET", "/api/andamento")[1]["tarefas"]
        with app.fazendo("teste", "Montando", "PROJ", "Começando"):
            app.passo("teste", "Cena 2 de 4", .35)
            t = next(x for x in ver() if x["nome"] == "teste")
            self.assertEqual((t["texto"], t["passo"], t["parte"], t["projeto"]), ("Montando", "Cena 2 de 4", .35, "PROJ"))
        self.assertFalse([x for x in ver() if x["nome"] == "teste"])
        with app.fazendo("teste", "x", "PAUSADO"):
            self.assertFalse([x for x in ver() if x["nome"] == "teste"])      # trabalho pausado nao aparece
        with self.assertRaises(ValueError):
            with app.fazendo("teste", "x"):
                raise ValueError
        self.assertNotIn("teste", app.ANDAMENTO)                              # deu erro: nao fica girando para sempre
        app.passo("nada", "x")
        self.assertNotIn("nada", app.ANDAMENTO)
        app.nuvem.trazendo.update(total=4, feitos=1, falhas=[], trabalho="PROJ")
        try:
            self.assertEqual([(x["passo"], x["parte"]) for x in ver() if x["nome"] == "nuvem"], [("1 de 4 arquivos", .25)])
        finally:
            app.nuvem.trazendo.update(total=0, feitos=0, falhas=[], trabalho="")
        self.assertEqual(self.pedir("GET", "/carregando.js")[0], 200)

    def test_cena_parada_tem_todos_os_quadros(self):
        pasta = Path(RAIZ.name)
        self.foto(pasta / "parada.jpg", tracos=9)
        for jeito, k in (({"m": "parada"}, 0), ({"m": "detalhe", "p": [[.4, .4]]}, 1), ({"m": "parada", "cam": {"z1": 1, "z2": 1.1, "x1": .5, "x2": .5, "y1": .5, "y2": .5}}, 2)):
            app.fotos.animar(pasta / "parada.jpg", 1.4, jeito, pasta / f"p{k}.mp4", (180, 320))
            r = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries", "stream=nb_read_frames,duration", "-of", "csv=p=0", str(pasta / f"p{k}.mp4")], capture_output=True, text=True).stdout
            self.assertEqual(r.strip(), "1.400000,42")

    def test_camera_anda_so_o_que_a_pessoa_pediu(self):
        from PIL import Image
        im = Image.new("RGB", (270, 480), (200, 0, 0))
        im.paste((0, 0, 200), (135, 0, 270, 480))
        cam = {"z1": 1, "z2": 2, "x1": 0, "x2": 1, "y1": .5, "y2": .5}
        self.assertEqual(app.np.abs(app.np.asarray(app.efeitos.mover(im, cam, 0, im.size), app.np.int16) - app.np.asarray(im, app.np.int16)).max(), 0)
        fim = app.efeitos.mover(im, cam, 1, im.size)
        self.assertEqual((fim.size, fim.getpixel((20, 200))), (im.size, (0, 0, 200)))                    # aproximou no lado direito

    def test_nuvem_so_le_e_nao_mostra_o_pausado(self):
        nv, chamadas = app.nuvem, []
        lista = [{"ID": i, "Path": p, "Name": p.split("/")[-1], "Size": 9, "ModTime": "2026-07-11T10:00:00Z"} for i, p in
                 (("a", "00_BRUTOS/OBRA/1.jpg"), ("b", "00_BRUTOS/PAUSADO/2.jpg"), ("c", "00_BRUTOS/PAUSADO_3.mp4"), ("d", "02_IDENTIDADE/logo.png"), ("g", "01_EXPORTADOS/REELS/9.mp4"), ("e", "00_BRUTOS/4.mp4"), ("f", "00_BRUTOS/nota.txt"))]
        def falso(*args, limite=0):
            chamadas.append(args[0])
            if args[0] == "copyto":
                Path(args[2]).write_bytes(b"x")
            return {"listremotes": b"gdrive: drive\n", "lsjson": json.dumps(lista).encode()}.get(args[0], b"")
        antes, nv.rclone = nv.rclone, falso
        try:
            nv.olhar({"PAUSADO"})
            l = nv.listar({"PAUSADO"})
            self.assertEqual({x["id"]: (x["tipo"], x["nuvem"]) for x in l["itens"]}, {"a": ("foto", "Google Drive"), "e": ("video", "Google Drive")})
            with self.assertRaises(ValueError):
                nv.trazer(["b"], "OBRA", Path(RAIZ.name), None)
            vieram = []
            nv.trazer(["a", "e"], "OBRA", Path(RAIZ.name), lambda f, n, nome, t: vieram.append((f.read(), n, nome, t)))
            fim = time.time() + 5
            while time.time() < fim and nv.trazendo["feitos"] < 2:
                time.sleep(.02)
            self.assertEqual(vieram, [(b"x", 1, "1.jpg", "OBRA"), (b"x", 1, "4.mp4", "OBRA")])
            self.assertLessEqual(set(chamadas), {"listremotes", "lsjson", "cat", "copyto"})          # nada que mude a nuvem
        finally:
            nv.rclone = antes
            nv._lista.update(quando=0.0, itens=[])
            nv.trazendo.update(total=0, feitos=0, falhas=[])

    def test_acha_a_obra_e_so_diz_o_que_esta_claro(self):
        from PIL import Image, ImageDraw
        f, foto = app.fotos, Path(RAIZ.name) / "canto.jpg"
        im = Image.new("RGB", (900, 1200), (210, 180, 160))
        for k in range(14):
            ImageDraw.Draw(im).ellipse((520 + 9 * k, 760 + 9 * k, 840 - 9 * k, 1080 - 9 * k), outline=(20, 20, 20), width=3)
        im.save(foto, quality=92)
        o = f.onde(foto)
        self.assertGreater(o["foco"][0], .55)
        self.assertGreater(o["foco"][1], .6)
        self.assertFalse(o["deitada"])
        voto = lambda braco: {"atributos": {"parte": {"braco": braco, "costas": round(1 - braco, 2)}}}
        self.assertEqual(f.atributos([voto(.9), voto(.8)]), {"parte": "braco"})
        self.assertEqual(f.atributos([voto(.9), voto(.2)]), {})          # em duvida, nao diz
        self.assertEqual(f.atributos([]), {})
        frase = {"texto": "manga curta o ano inteiro", "so": {"parte": ["braco"]}}
        self.assertEqual([f.combina(frase, o) for o in ({"parte": "braco"}, {"parte": "perna"}, {})], [True, False, False])
        self.assertTrue(f.combina({"texto": "geral"}, {}))

    def test_reel_so_com_fotos_do_envio_ao_video(self):
        estado = lambda: self.pedir("GET", "/api/estado")[1]
        antes, pasta = estado()["trabalho"], None
        try:
            self.assertEqual(self.pedir("POST", "/api/trabalho", {"nome": "So fotos", "autorizado": True, "nicho": "tatuagem"})[0], 200)
            pasta = estado()["trabalho"]
            for k in range(2):
                f = Path(RAIZ.name) / f"IMG_2026071{k}_211500.jpg"
                self.foto(f, tracos=4 + 9 * k)
                app.receber_foto(f.name, f.read_bytes(), pasta)
            fim, m = time.time() + 200, None
            while time.time() < fim and not m:
                time.sleep(.5)
                m = next((x for x in estado()["montagens"] if x.get("projeto") == pasta and x["tipo"] == "montagem"), None)
            self.assertTrue(m, "nao montou")
            self.assertIn(m["formato"], app.formatos.FORMATOS)
            self.assertEqual({c[0][0] for c in m["clipes"]}, {"f"})
            self.assertGreaterEqual(m["fim"], 12)
            arquivo = app.DADOS / "cache" / f"montagem_{m['id']}.mp4"
            d = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(arquivo)], capture_output=True, check=True).stdout)
            self.assertEqual((d["streams"][0]["width"], d["streams"][0]["height"]), (1080, 1920))
            self.assertAlmostEqual(float(d["format"]["duration"]), m["fim"], delta=.2)
            import numpy as np
            ver = lambda *onde: np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", *onde, "-i", str(arquivo), "-vf", "fps=5,scale=90:160", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                                                             capture_output=True, check=True).stdout, np.uint8).reshape(-1, 160, 90, 3).astype(float)
            q = ver()
            self.assertGreater(np.abs(q - q[0]).mean((1, 2, 3)).max(), 1)    # algo acontece com a foto
            q = ver("-sseof", "-0.6")
            self.assertGreater((q[..., 0] - q[..., 2]).mean(), 40)           # pode abrir a lapis, mas termina colorida
        finally:
            if pasta:
                with app.banco() as con:
                    con.execute("UPDATE fotos SET usar=0 WHERE projeto=?", (pasta,))
                    ids = [x["id"] for x in con.execute("SELECT id FROM fotos WHERE projeto=?", (pasta,))]
                for i in ids:
                    self.pedir("POST", "/api/material_mudar", {"tipo": "foto", "id": i, "apagar": True})
                self.pedir("POST", "/api/trabalho", {"pasta": pasta, "apagar": True})
            self.pedir("POST", "/api/trabalho", {"pasta": antes})

    def test_formatos_cortam_na_batida_e_enchem_o_tempo(self):
        import random
        fm, original = app.formatos, app.montagem.interesse
        app.montagem.interesse = lambda _: app.np.ones(600)
        passo = .53
        musica = {"batidas": [round(.31 + passo * k, 3) for k in range(80)], "virada": round(.31 + passo * 8, 3), "duracao": 60.0}
        def trecho(i, dia, etapa, fim=30):
            return {"midia": i, "inicio": 0, "fim": fim, "data": dia, "video": None, "visto": etapa and self.visto(*[etapa] * 31)}
        so_fotos = [self.imagem("f1", "20260711"), self.imagem("f2", "20260711", "130000")]
        tudo = [*so_fotos, self.imagem("f5", "20251222", "150500"), self.imagem("f7", "20260612", "170000")]
        videos = [trecho(1, "20251222150000", "desenho"), trecho(2, "20260612150000", "tatuando"), trecho(3, "20260613020000", None)]
        longos = [*videos, {**trecho(4, "20251222213000", "desenho", 300), "tremor": 0.0}, {**trecho(6, "20260109024500", None, 58), "tremor": 0.0, "visto": self.visto(*["desenho"] * 59, certo=False)}]
        try:
            for nome, imagens, trechos in (("fotos", so_fotos, []), ("uma", so_fotos[:1], []), ("tudo", tudo, videos), ("videos", [], videos[:2]), ("longos", tudo, longos)):
                m = fm.Material(imagens, trechos, app.Counter(), Path(), app.NICHO)
                da = {f for f in fm.FORMATOS if m.da(f)}
                self.assertEqual(da, {"fotos": {"dois_tempos", "detalhes", "uma_foto", "meme", "pergunta"}, "uma": {"dois_tempos", "detalhes", "uma_foto", "meme", "pergunta"},
                                      "tudo": set(fm.FORMATOS) - {"acelerado"}, "videos": {"dois_tempos", "meme", "pergunta", "diario"}, "longos": set(fm.FORMATOS)}[nome], nome)
                for f in da:
                    for ritmo in fm.PASSO:
                        for toca in (musica, None):
                            onde = (nome, f, ritmo, bool(toca))
                            r = fm.montar(f, fm.Material(imagens, trechos, app.Counter(), Path(), app.NICHO), toca, "começo:\nfim", ritmo, 15.9)
                            self.assertTrue(r, onde)
                            cenas = [(b - a) / v for (_, a, b), v in zip(r["clipes"], r["vels"])]
                            total = sum(cenas)
                            self.assertTrue(12 <= total <= 16.5, (onde, total))
                            self.assertAlmostEqual(app.montagem.duracao(r), total, delta=.05)
                            batidas, fins, t = (musica["batidas"] if toca else [k / 2 for k in range(80)]), [], 0
                            for c in cenas:
                                t += c
                                fins.append(t)
                            self.assertLess(max(min(abs(x - b) for b in batidas) for x in fins), .034, onde)      # todo corte cai na batida (um quadro de folga)
                            self.assertEqual(len({len(r[k]) for k in ("clipes", "jeitos", "vels")}), 1)
                            seguidas = [(a, ja["m"]) for a, b, ja, jb in zip(r["clipes"], r["clipes"][1:], r["jeitos"], r["jeitos"][1:])
                                        if a[0] == b[0] and ja and jb and ja["m"] == jb["m"] and ja["p"][:1] == jb["p"][:1] and ja.get("cam") == jb.get("cam")]
                            self.assertFalse(seguidas, onde)                                                     # nunca a mesma imagem do mesmo jeito duas vezes seguidas
                            for (i, a, b), v in zip(r["clipes"], r["vels"]):
                                if not isinstance(i, str):
                                    self.assertTrue(0 <= a < b <= {4: 300.01, 6: 58.01}.get(i, 30.01) and (.74 <= v <= 3.01 or f == "acelerado" and v > 8), onde)
                            for x in r["letreiros"]:
                                self.assertTrue(0 <= x["de"] < x["ate"] <= total + .05, (onde, x))
                if nome == "tudo":
                    r = fm.montar("diario", fm.Material(imagens, trechos, app.Counter(), Path(), app.NICHO), musica, "", "medio", 15.9)
                    datas = [x["texto"] for x in r["letreiros"] if x.get("tipo") == "camera"]
                    self.assertEqual((r["texto"].split("\n")[0], datas[0][:11], datas[-1][:11]), ("201 dias", "22 DEZ 2025", "11 JUL 2026"))
                    r = fm.montar("cortina", fm.Material(imagens, trechos, app.Counter(), Path(), app.NICHO), musica, "a\nb", "medio", 15.9)
                    self.assertEqual((r["clipes"][0][0], r["jeitos"][1]["m"], r["jeitos"][1]["de"]), ("f5", "cortina", "f5"))
                    for f, espera in (("dois_tempos", True), ("uma_foto", False)):
                        r = fm.montar(f, fm.Material(imagens, trechos, app.Counter(), Path(), app.NICHO), musica, "9 horas depois…", "medio", 15.9)
                        self.assertEqual([round(x["de"], 3) for x in r["letreiros"]], [r["vira"] if espera else 0], f)
            # um video curtinho: Reel curto, em vez de quinze segundos da mesma cena
            curto = lambda f: fm.montar(f, fm.Material([], [trecho(9, "20260612150000", None, 3)], app.Counter(), Path(), app.NICHO), musica, "oi", "rapido", 15.9)
            self.assertTrue(all(sum((b - a) / v for (_, a, b), v in zip(r["clipes"], r["vels"])) < 7 for r in map(curto, ("dois_tempos", "pergunta"))))
            self.assertIsNone(fm.montar("diario", fm.Material(so_fotos, [], app.Counter(), Path(), app.NICHO), musica, "", "medio", 15.9))
        finally:
            app.montagem.interesse = original

    def test_processo_acelerado_conta_na_ordem(self):
        fm, original = app.formatos, app.montagem.interesse
        app.montagem.interesse = lambda _: app.np.ones(3000)
        def t(i, dia, fim, etapa="desenho", certo=True, tremor=0.0):
            return {"midia": i, "inicio": 0, "fim": fim, "data": dia, "video": None, "tremor": tremor, "visto": self.visto(*[etapa] * 9, certo=certo)}
        musica = {"batidas": [round(.5 * k, 3) for k in range(1, 80)], "virada": 7.0, "duracao": 60.0}
        fotos_ = [self.imagem("f1", "20260711")]
        m = lambda *ts: fm.Material(fotos_, list(ts), app.Counter(), Path(), app.NICHO)
        def faz(*ts, texto="começou assim\ne virou isto"):
            return fm.montar("acelerado", m(*ts), musica, texto, "medio", 15.9)
        try:
            muitos = [t(9, "20251222213000", 320), t(8, "20251222151900", 226), t(6, "20251222150000", 212), t(13, "20260109024500", 58, certo=False), t(5, "20260612170000", 30)]
            r = faz(*muitos)
            videos = [c for c in r["clipes"] if not isinstance(c[0], str)]
            quando = {6: 0, 8: 1, 9: 2, 13: 3, 5: 4}
            self.assertEqual([c[0] for c in videos], sorted((c[0] for c in videos), key=quando.get))       # na ordem em que aconteceu
            self.assertLessEqual({9, 13, 5}, {c[0] for c in videos})                       # um de cada dia, mesmo o mais curto
            self.assertGreaterEqual(min((b - a) / v for (_, a, b), v in zip(videos, r["vels"])), 1.9)
            self.assertAlmostEqual(sum((b - a) / v for (_, a, b), v in zip(videos, r["vels"])), 7.0, delta=.04)      # a obra aparece na virada da musica
            self.assertEqual(r["clipes"][len(videos)][0], "f1")
            total = sum(b - a for _, a, b in videos)
            self.assertIn(f"{int(total / 60)} min em 7 s", [x["texto"] for x in r["letreiros"]])
            self.assertEqual([x["texto"] for x in r["letreiros"]][:1], ["começou assim\ne virou isto"])
            depois, dias = (faz(*muitos, texto=x)["letreiros"] for x in ("9 horas depois…", "171 dias entre o começo e isso aqui"))
            self.assertEqual([(x["texto"], x["de"]) for x in depois], [("9 horas depois…", 7.0), (f"{int(total / 60)} min em 7 s", 0)])      # so quando a obra aparece
            self.assertEqual(len(dias), 1)                                                 # duas contas de tempo juntas confundem
            um = [c for c in faz(t(1, "20251222213000", 90))["clipes"] if c[0] == 1]        # um video so: em pedacos seguidos, sem repetir
            self.assertTrue(len(um) > 1 and um[0][1] == 0 and um[-1][2] == 90 and all(a[2] == b[1] for a, b in zip(um, um[1:])), um)
            for ruim in (t(1, "20251222213000", 90, tremor=.006), t(1, "20251222213000", 90, "nada", False), t(1, "20251222213000", 40), {**t(1, "20251222213000", 90), "visto": None},
                         t(1, "20251222213000", 90, "preparo")):
                self.assertFalse(m(ruim).da("acelerado"), ruim)                            # na mao, inutil, curto, desconhecido ou so preparo
            self.assertFalse(fm.Material([], [t(1, "20251222213000", 90)], app.Counter(), Path(), app.NICHOS["musica"]).da("acelerado"))      # acelerar estragaria o som
        finally:
            app.montagem.interesse = original

    def test_acelerado_fica_fluido_e_nao_depende_da_placa(self):
        pasta, np, mt = Path(RAIZ.name), app.np, app.montagem
        celular, editado = pasta / "celular.mp4", pasta / "editado.mp4"
        for f, distancia in ((celular, 24), (editado, 480)):             # imagem completa: uma por segundo, ou uma a cada vinte
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=white:size=180x320:rate=24:duration=44", "-vf", "fade=t=in:st=0:d=44",
                            "-g", str(distancia), "-keyint_min", str(distancia), "-sc_threshold", "0", "-pix_fmt", "yuv420p", str(f)], check=True)
        self.assertEqual([round(mt.completas(f), 1) for f in (celular, editado)], [1.0, .1])
        r = {"clipes": [[1, 0, 40], [2, 0, 40], [1, 4, 8]], "vels": [20.0, 20.0, 2.0], "jeitos": [{}] * 3, "transicao": "seco", "ajustes": {}}
        def filma():
            novo, extras = mt.adiantar(r, {1: celular, 2: editado}, pasta / "cenas", (1080, 1920))
            self.assertEqual((novo["clipes"], novo["vels"], sorted(extras)), ([["rapida0", 0, 2.0], ["rapida1", 0, 2.0], [1, 4, 8]], [1.0, 1.0, 2.0], ["rapida0", "rapida1"]))
            app.ffmpeg(*mt.comando(novo, {1: celular, 2: editado, **extras}), str(pasta / "acelerado.mp4"))
            q = np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", "-i", str(pasta / "acelerado.mp4"), "-vf", "scale=18:32", "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True, check=True).stdout, np.uint8).reshape(-1, 32, 18)
            self.assertEqual(len(q), 180)                                # 2 s de cada cena, sem quadro a mais nem a menos
            for cena, minimo in ((q[:60], 36), (q[60:120], 50)):
                claro = cena.mean((1, 2))
                self.assertTrue((np.diff(claro) > -1.5).all() and claro[-1] > claro[0] + 150, claro)      # o desenho so cresce, do comeco ao fim
                self.assertGreater((np.diff(claro) > .5).sum(), minimo)  # e anda quase a cada quadro, em vez de virar slides
        antes = app.placa.falhas
        try:
            filma()
            self.trocar(app.placa, reduzir=lambda *a: (["-hwaccel", "vaapi", "-hwaccel_device", "/dev/nada"], "hwdownload"))
            app.placa.falhas = 0
            filma()                                                      # placa quebrada: o processador entrega o mesmo
            self.assertEqual(app.placa.falhas, 2)
        finally:
            app.placa.falhas = antes
        lento = {"clipes": [[1, 4, 8]], "vels": [2.0]}
        self.assertEqual(mt.adiantar(lento, {}, pasta / "cenas", (1080, 1920)), (lento, {}))

    def test_diario_nao_inventa_data(self):
        t = lambda **k: {"midia": 1, "inicio": 0, "fim": 20, "data": "20260101101010", "visto": None, **k}
        m = lambda *ts: app.formatos.Material([self.imagem("f1", "20260711"), self.imagem("f2", "", "")], list(ts), app.Counter(), Path(), app.NICHO)
        self.assertEqual(m(t()).dias(), 191)
        self.assertEqual(m(t(data_certa=False)).dias(), 0)               # data do arquivo copiado nao e a da gravacao
        self.assertFalse(m(t(data_certa=False)).da("diario"))

    def test_o_nao_nunca_e_esquecido(self):
        p, textos = app.piloto, [{"tom": "humor", "texto": f"frase {k}"} for k in range(6)]
        w = app.aprendiz.aprender([], [], [], [], textos)["modelo"].palpite(app.np.random.default_rng(3), 0)
        feitos, saiu = [{"texto": "frase 0", "acao": "descartar", "piloto": "antigo", "base": "outro material", "versao": 1, "clipes": []}], []
        for k in range(12):
            c = p.proxima(["meme", "uma_foto", "pergunta", "diario"], textos, ["Qual?", "Quando?"], feitos, p.situacao(feitos, "b", {}), w, {}, set())
            if not c:
                break
            saiu.append((c["formato"], c["texto"]))
            feitos.append({**c, "piloto": c["formato"], "base": "b", "versao": p.VERSAO, "acao": None if k > 8 else "descartar", "clipes": []})
        self.assertEqual(len(saiu), 8)                                   # 5 frases, 2 perguntas e o diario: depois disso, acabou
        self.assertEqual(len({t for _, t in saiu}), 8)
        self.assertNotIn("frase 0", {t for _, t in saiu})                # recusada numa versao antiga do app: continua recusada
        c = p.proxima(["meme"], textos, [], [], p.situacao([], "b", {}), w, {f"texto:frase {k}": -2 for k in range(5)}, set())
        self.assertEqual(c["texto"], "frase 5")                          # as outras ja sairam em outro trabalho do mesmo perfil
        letra = lambda **k: p.proxima(["meme"], [{"tom": "humor", "texto": "x", **k}], [], [], p.situacao([], "b", {}), w, {}, set())["estilo"]
        self.assertEqual((letra(letra="pixel"), letra() != "pixel"), ("pixel", True))
        self.assertLessEqual({m["letra"] for n in app.NICHOS.values() for m in n.get("modas", []) if "letra" in m}, set(p.LETRAS))
        # os que esperam resposta ficam diferentes entre si
        esperando = []
        for _ in range(3):
            c = p.proxima(["meme", "uma_foto", "dois_tempos"], textos, [], esperando, p.situacao(esperando, "b", {}), w, {}, set())
            esperando.append({**c, "piloto": c["formato"], "base": "b", "versao": p.VERSAO, "acao": None, "clipes": []})
        for k in ("formato", "estilo", "visual"):
            self.assertEqual(len({f[k] for f in esperando}), 3, k)
        velhos = [{"texto": f"v{k}", "formato": f, "acao": "gostei", "piloto": f, "base": "outra", "versao": 1, "clipes": []} for k, f in enumerate(("meme", "uma_foto", "meme", "uma_foto", "pergunta", "pergunta"))]
        zero = p.proxima(["meme", "uma_foto", "acelerado"], textos + [{"tom": "real", "texto": "x"}], [], velhos, p.situacao(velhos, "b", {}), app.Counter(), {}, set())
        self.assertEqual(zero["formato"], "acelerado")                   # o que nunca apareceu neste trabalho passa na frente
        medida = [*textos, {"tom": "humor", "texto": "sob medida", "formatos": ["acelerado"]}]
        fala = lambda f: p.proxima([f], medida, [], [], p.situacao([], "b", {}), app.Counter(), {}, set())["texto"]
        self.assertEqual((fala("acelerado"), fala("meme")), ("sob medida", "frase 0"))
        r = [{"id": 1, "piloto": "x", "acao": None}, {"id": 2, "piloto": "x", "acao": None}, {"id": 3, "piloto": "x", "acao": "descartar"}, {"id": 4, "acao": None}]
        self.assertEqual([f["id"] for f in p.lembrar(r, {"esperando": [r[1]]})], [2, 3, 4])      # trocado antes da resposta: a frase pode voltar

    def test_letreiros_somem_e_aparecem_na_hora(self):
        import io
        from PIL import Image
        e = app.estudio
        dois = [{"texto": "um\ndois", "lugar": "topo", "de": 0, "ate": 2, "partes": 1}, {"texto": "um\ndois", "lugar": "topo", "de": 2, "ate": 4, "partes": 9, "pop": 1},
                {"tipo": "selo", "texto": "na pele", "de": 3, "ate": 4}]
        c = e.camadas(dois, "cartaz", 5)
        self.assertEqual((c[0][0], c[-1][1]), (0, 5))
        self.assertTrue(all(abs(a[1] - b[0]) < 1e-9 for a, b in zip(c, c[1:])))           # sem buraco entre um e outro
        def tinta(t):
            im = Image.open(io.BytesIO(next(x[2] for x in c if x[0] <= t < x[1]))).getchannel("A")
            return [int((app.np.asarray(im)[a:b] > 0).sum()) for a, b in ((300, 700), (1250, 1400))]
        self.assertGreater(tinta(2.5)[0], tinta(1)[0] * 1.5)                             # a segunda frase chega depois
        self.assertEqual([tinta(1)[1], tinta(4.5)], [0, [0, 0]])
        self.assertGreater(tinta(3.5)[1], 1000)
        for tipo in ("camera", "pergunta", "meme"):
            self.assertTrue(e.letreiro({"tipo": tipo, "texto": "Você faria esse desenho em qual parte do corpo?\n10:20"}).getbbox())

    def test_musica_batida_epoca_e_escolha(self):
        from datetime import date
        tr, np = app.trilha, app.np
        som, taxa = np.zeros(20 * app.trilha.TAXA, np.float32), app.trilha.TAXA
        for k in range(38):                                              # 120 por minuto, e cresce no compasso dos 4 segundos
            i = int((.5 + k * .5) * taxa)
            som[i:i + 900] += (.9 if k >= 8 else .25) * np.sin(np.arange(900) * (.03 if k % 4 == 0 else .3)) * np.exp(-np.arange(900) / 200)
        b = tr.batidas(som)
        self.assertAlmostEqual(b["bpm"], 120, delta=2)
        self.assertLess(max(min(abs(x - (.5 + .5 * k)) for k in range(38)) for x in b["batidas"][1:-1]), .04)
        self.assertAlmostEqual(b["virada"], 4.5, delta=.06)
        self.assertIsNone(tr.batidas(np.zeros(20 * taxa, np.float32)))
        for titulo, dia, fora in (("Feliz Natal", date(2026, 12, 26), True), ("Feliz Natal", date(2026, 12, 20), False), ("Happy New Year", date(2027, 1, 1), False), ("Happy New Year", date(2027, 1, 2), True),
                                  ("Noite boa", date(2026, 7, 1), False)):
            self.assertEqual(tr.fora_de_epoca(titulo, dia), fora, (titulo, dia))
        def pedir(rota, **q):
            m = lambda n, **k: {"audio_id": str(n), "title": f"m{n}", "duration_in_ms": 30000, "download_url": None, **k}
            return {"audio": [m(12345), m(12346, duration_in_ms=5000), m(12347, title="Jingle Bells")] if q["audio_type"] == "music" else [m(54321, ig_username="alguem")]}
        achadas = tr.candidatas(pedir, "1", {"humor": ["a"], "arte": ["b"]}, date(2026, 12, 26))
        self.assertEqual({i: (x["tipo"], x["climas"]) for i, x in achadas.items()}, {"12345": ("music", ["humor", "arte"]), "54321": ("original_sound", [])})
        t = lambda i, climas=(), tipo="music", virada=4.0, forca=5.0: {"id": i, "climas": list(climas), "tipo": tipo, "virada": virada, "impacto": 1, "forca": forca, "duracao": 40}
        l = [t("a", ["humor"]), t("b", ["humor"], forca=4), t("c", ["arte"]), t("d", tipo="original_sound"), t("e", ["humor"], virada=None, forca=9)]
        qual = lambda formato="meme", usos=(), fora=(), vez=0, clima="humor": (tr.escolher(l, clima, formato, app.Counter(usos), set(fora), 16, vez) or {}).get("id")
        self.assertEqual([qual(), qual(usos=["e"]), qual(fora=["e", "a"]), qual("dois_tempos"), qual(vez=2)], ["e", "a", "b", "a", "d"])
        self.assertTrue(qual("acelerado"))                               # nenhuma vira entre 5,5 e 9 s: melhor com musica do que sem
        l.append(t("tarde", ["humor"], virada=7.2, forca=1))
        self.assertEqual(qual("acelerado"), "tarde")
        l.pop()
        self.assertEqual(qual(clima="real"), "d")                        # clima sem musica: uma em alta
        self.assertIsNone(tr.escolher([], "humor", "meme", app.Counter(), set(), 16, 0))
        for u in ("http://x.fbcdn.net/a", "https://fbcdn.net.golpe.com/a", "file:///etc/passwd", None):
            self.assertIsNone(tr.endereco(lambda *a, **k: {"download_url": u}, "1", "2"))
        self.assertTrue(tr.endereco(lambda *a, **k: {"download_url": "https://video.xx.fbcdn.net/a.mp4"}, "1", "2"))

    def test_previa_tem_musica_e_o_arquivo_de_postar_nao(self):
        ig, tr, pasta = app.instagram, app.trilha, app.DADOS / "cache"
        faixas = lambda f: [x["codec_type"] for x in json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(f)], capture_output=True, check=True).stdout)["streams"]]
        def baixar(_, destino):
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=440:duration=9", "-c:a", "aac", str(destino)], check=True)
        with app.banco() as con:
            i = con.execute("INSERT INTO sugestoes(tipo,inicio,fim,detalhe) VALUES('montagem',0,2,?)", (json.dumps(
                {**self.PEDIDO, "projeto": "SO_TESTE", "clipes": [["f999", 0, 2]], "vels": [1.0], "base": "x", "piloto": "Meme", "formato": "meme", "versao": app.piloto.VERSAO,
                 "musica": {"id": "12345", "titulo": "m", "autor": "", "tipo": "music", "duracao": 30, "link": ""}}),)).lastrowid
        video, previa = pasta / f"montagem_{i}.mp4", pasta / f"previa_{i}.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(self.video), "-t", "2", "-an", str(video)], check=True)
        self.trocar(app, material_atual=lambda: {"SO_TESTE": {"partes": {"f999": None}, "trechos": [], "fotos": [], "base": "x"}})
        de_verdade = ig.situacao
        self.trocar(ig, ler_chave=lambda _: "chave", situacao=lambda con: {**de_verdade(con), "conta": {"id": "1", "username": "x", "followers_count": 1, "media_count": 1}})
        self.trocar(tr, endereco=lambda *a: "https://x.fbcdn.net/a", baixar=baixar)
        minha = lambda: next((x for x in self.pedir("GET", "/api/estado")[1]["montagens"] if x["id"] == i), None)
        try:
            fim = time.time() + 20
            while time.time() < fim and not previa.is_file():
                time.sleep(.3)                                           # o trabalhador cuida disso sozinho
            self.assertEqual((sorted(faixas(previa)), faixas(video)), (["audio", "video"], ["video"]))
            self.assertFalse((pasta / "musica.m4a").exists())            # a musica solta nao fica guardada
            self.assertTrue(minha()["previa"])
            self.assertEqual(self.pedir("GET", f"/previa/{i}", Range="bytes=0-9")[0], 206)
            os.utime(previa, (time.time() - tr.VALIDADE - 60,) * 2)      # o endereco oficial vence: a previa velha e refeita
            while time.time() < fim + 20 and time.time() - previa.stat().st_mtime > 3600:
                time.sleep(.3)
            self.assertLess(time.time() - previa.stat().st_mtime, 3600)
            self.assertEqual(self.pedir("POST", "/api/decisao", {"sugestao": i, "acao": "gostei", "motivo": "musica"})[0], 400)     # motivo e so da recusa
            self.assertEqual(self.pedir("POST", "/api/decisao", {"sugestao": i, "acao": "descartar", "motivo": "inventado"})[0], 400)
            self.assertEqual(self.pedir("POST", "/api/decisao", {"sugestao": i, "acao": "descartar", "motivo": "musica"})[0], 200)
            with app.banco() as con:
                f = next(f for f in app.feitos_por_projeto(con)["SO_TESTE"] if f["id"] == i)
            self.assertEqual((f["acao"], f["motivo"]), ("descartar", "musica"))
            while time.time() < fim + 40 and previa.is_file():
                time.sleep(.3)
            self.assertFalse(previa.is_file())                           # recusado: a previa sai
        finally:
            with app.banco() as con:
                con.execute("DELETE FROM decisoes WHERE sugestao=?", (i,))
                con.execute("DELETE FROM sugestoes WHERE id=?", (i,))
            video.unlink(missing_ok=True)
            previa.unlink(missing_ok=True)

    def test_licoes_das_redes(self):
        import sqlite3
        ap = app.aprendizado
        con = sqlite3.connect(":memory:")
        con.row_factory = sqlite3.Row
        con.executescript(ap.ESQUEMA + app.instagram.ESQUEMA)
        self.assertEqual((ap.licoes(con)["itens"], ap.licoes(con)["alvo"]), ([], ap.PADRAO))
        for k in range(48):
            pergunta = k % 2
            con.execute("INSERT INTO admirados VALUES(?,?,?,'',1,?,0)", (f"l{k}", f"p{k % 5}", "o que acha?" if pergunta else "obra", 2.0 if pergunta else 1.0))
            ap.guardar(con, f"l{k}", {"duracao": 20 if k % 4 < 2 else 8, "cortes": 0, "movimento": 5}, 0)
        l = {x["assunto"]: x for x in ap.licoes(con)["itens"]}
        self.assertEqual((l["Pergunta na legenda"]["claro"], l["Pergunta na legenda"]["grupos"][0]["nome"]), (True, "com pergunta"))
        self.assertFalse(l["Duração"]["claro"])
        self.assertNotIn("Cortes", l)                                         # um grupo so nao se compara
        self.assertEqual(ap.licoes(con)["alvo"], 14.0)
        con.execute("DELETE FROM admirados WHERE perfil<>'p1'")               # um perfil so nao vira regra
        self.assertEqual(ap.licoes(con)["itens"], [])
        ap.limpar(con)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM medidas").fetchone()[0], 10)
        con.close()
        import numpy as np
        self.assertEqual(ap.puxa_pergunta({"itens": [{**l["Pergunta na legenda"]}]}), {"formato:pergunta": .693})     # rende o dobro: ln 2
        self.assertEqual(ap.puxa_pergunta({"itens": [{**l["Pergunta na legenda"], "claro": False}]}), {})
        parado = np.full((30, 160, 90), 40, np.uint8)
        parado[15:] = 200
        self.assertEqual(ap.contar(parado), {"cortes": 1, "movimento": 0.0})
        self.assertIsNone(ap.medir("file:///etc/passwd"))

    def test_moda_tem_prazo_e_a_pessoa_manda(self):
        nomes = lambda: self.pedir("GET", "/api/estado")[1]["alta"]["modas"]
        antes, app.NICHO["modas"][0]["ate"] = app.NICHO["modas"][0]["ate"], "2999-01-01"
        try:
            self.assertEqual(nomes(), ["GTA 6"])
            self.assertEqual(self.pedir("POST", "/api/moda", {"nome": "Filme Novo"})[0], 200)
            self.assertEqual(nomes(), ["Filme Novo", "GTA 6"])
            self.assertIn("Filme Novo, mas na pele", [t["texto"] for t in app.textos_do_projeto([])])
            self.pedir("POST", "/api/moda", {"nome": "gta 6", "tirar": True})
            self.assertEqual(nomes(), ["Filme Novo"])
            self.pedir("POST", "/api/moda", {"nome": "Meme Antigo", "sempre": True})
            self.assertEqual(self.pedir("GET", "/api/estado")[1]["alta"]["sempre"], ["Meme Antigo"])
            self.assertIn({"tom": "aleatorio", "texto": "Meme Antigo, mas na pele", "moda": "Meme Antigo"}, app.textos_do_projeto([]))
            for ruim in ("", "x" * 31, "a|b", "<b>", "{moda}"):
                self.assertEqual(self.pedir("POST", "/api/moda", {"nome": ruim})[0], 400, ruim)
            with app.banco() as con:
                con.execute("UPDATE ajustes SET valor=replace(valor, ?, '2020-01-01') WHERE chave='modas'", (app.hoje().isoformat(),))
            self.assertEqual(nomes(), ["Meme Antigo"])         # moda vence; classico fica
            self.pedir("POST", "/api/moda", {"nome": "Meme Antigo", "tirar": True})
            self.pedir("POST", "/api/moda", {"nome": "GTA 6"})
            app.NICHO["modas"][0]["ate"] = "2020-01-01"
            self.assertEqual(nomes(), [])
        finally:
            app.NICHO["modas"][0]["ate"] = antes
            with app.banco() as con:
                con.execute("DELETE FROM ajustes WHERE chave='modas'")

    def test_assuntos_do_dia(self):
        rss = Path(RAIZ.name) / "dia.xml"
        rss.write_text('<rss xmlns:ht="https://trends.google.com/trending/rss"><channel><item><title>filme tal</title><ht:news_item>'
                       '<ht:news_item_title>Estreou</ht:news_item_title></ht:news_item></item><item><title>a &lt;b&gt;</title></item></channel></rss>')
        antes, app.tendencias.DO_DIA = app.tendencias.DO_DIA, rss.as_uri()
        try:
            app.tendencias.renovar_do_dia(app.banco)
            self.assertEqual(self.pedir("GET", "/api/estado")[1]["alta"]["do_dia"], [{"nome": "filme tal", "noticia": "Estreou"}])
            rss.write_text("quebrado")
            with app.banco() as con:
                con.execute("UPDATE ajustes SET valor=json_set(valor,'$.tentou',0) WHERE chave='do_dia'")
            app.tendencias.renovar_do_dia(app.banco)           # falha nao derruba nada
        finally:
            app.tendencias.DO_DIA = antes

    def test_trabalho_do_envio_ao_estudio(self):
        def enviar(nome, corpo, pasta):
            return self.enviar_som(corpo, rota="/api/material?" + urlencode({"nome": nome, "trabalho": pasta}))
        estado = lambda: self.pedir("GET", "/api/estado")[1]
        original = estado()["trabalho"]
        self.assertEqual(self.pedir("POST", "/api/trabalho", {"nome": "Anime no braço", "tema": "Anime"})[0], 400)   # sem autorizacao
        try:
            self.assertEqual(self.pedir("POST", "/api/trabalho", {"nome": "Anime no braço", "tema": "Anime", "autorizado": True})[0], 200)
            pasta = estado()["trabalho"]
            self.assertRegex(pasta, r"^[A-Za-z0-9_]+$")
            self.assertEqual(self.pedir("POST", "/api/trabalho", {"nome": "ANIME NO BRAÇO".lower(), "autorizado": True})[0], 400)
            for nome, corpo, onde in (("a.exe", b"x", pasta), ("a.mp4", b"x", "PAUSADO"), ("a.mp4", b"x", "../fora"), ("a.heic", b"x", pasta), ("f.jpg", b"x", pasta)):
                self.assertEqual(enviar(nome, corpo, onde), 400, nome)
            self.assertEqual(enviar("../../VID_20260101_100000.mp4", self.original, pasta), 200)
            self.assertEqual(enviar("VID_20260101_100000.mp4", self.original, pasta), 200)      # nao sobrescreve
            self.assertEqual(sorted(x.name for x in (app.ENTRADA / pasta).iterdir()), ["VID_20260101_100000.mp4", "VID_20260101_100000_2.mp4"])
            meus = lambda: [m for m in estado()["midias"] if m["projeto"] == pasta]
            fim = time.time() + 40
            while time.time() < fim and not all(m["estado"] == "pronto" for m in meus()):
                time.sleep(.3)
            a, b = meus()
            # Sem clicar em nada: ja da para criar, com frases do tema certo.
            e = self.pedir("GET", "/api/estudio")[1]["projetos"]
            self.assertEqual(next(iter(e)), pasta)
            textos = [t["texto"] for t in e[pasta]["textos"]]
            self.assertIn("episódio 1:\no rabisco", textos)
            self.assertNotIn("essa flor não precisa de água", textos)
            self.assertEqual({c[0] for c in e[pasta]["roteiros"]["historia"]["medio"]}, {a["id"], b["id"]})
            self.assertTrue(any(f["projeto"] == pasta for f in self.pedir("GET", "/api/artes")[1]["fotos"]))
            # Desligou um: sai de tudo, mas continua guardado.
            self.pedir("POST", "/api/material_mudar", {"tipo": "video", "id": a["id"], "usar": False})
            e = self.pedir("GET", "/api/estudio")[1]["projetos"]
            self.assertEqual({c[0] for c in e[pasta]["roteiros"]["historia"]["medio"]}, {b["id"]})
            self.assertEqual(self.pedir("GET", f"/original/video/{a['id']}")[1], self.original)
            self.assertEqual(self.pedir("POST", "/api/trabalho", {"pasta": pasta, "apagar": True})[0], 400)    # tem arquivos
            for m in (a, b):
                self.assertEqual(self.pedir("POST", "/api/material_mudar", {"tipo": "video", "id": m["id"], "apagar": True})[0], 200)
            self.assertEqual(meus(), [])
            self.assertFalse((app.DADOS / "cache" / f"{a['id']}.mp4").exists())
            self.assertEqual(self.pedir("POST", "/api/trabalho", {"pasta": pasta, "apagar": True})[0], 200)
            self.assertFalse((app.ENTRADA / pasta).exists())
            self.assertNotIn(pasta, [t["pasta"] for t in estado()["trabalhos"]])
        finally:
            self.pedir("POST", "/api/trabalho", {"pasta": original})

    def test_envio_cortado_nao_deixa_sobra(self):
        import io
        with self.assertRaises(ValueError):
            app.trabalhos.receber_video(io.BytesIO(b"abc"), 10, "x.mp4", app.ENTRADA / "PROJ")
        self.assertEqual([x.name for x in (app.ENTRADA / "PROJ").iterdir()], ["a.mp4"])

    def test_nome_do_produto_e_um_so(self):
        pagina = self.pedir("GET", "/")[1].decode()
        self.assertIn("<title>" + app.PRODUTO, pagina)
        self.assertNotIn("MOLOTOV", pagina)
        self.assertNotIn("{{", pagina)

    def test_moda_separa_quem_e_do_nicho(self):
        t, m = app.tendencias, app.NICHO["modas"][0]
        def v(titulo, canal="Canal", categoria="22", descricao=""):
            return {"snippet": {"title": titulo, "channelTitle": canal, "categoryId": categoria, "description": descricao}}
        moda, *_, geral = t.assuntos(app.NICHO, [], [m])
        def ok(video, a=moda, copias=1):
            return t.serve(video, a, app.NICHO, [m], copias)
        self.assertTrue(ok(v("as TATUAGENS REALISTAS no GTA 6!", "Lucas | Tatuado")))
        self.assertTrue(ok(v("Minha tattoo no GTA 6", descricao="sou tatuador em SP")))
        self.assertFalse(ok(v("BEST TATTOO LOCATIONS IN GTA 6")))
        self.assertTrue(ok(v("His GTA 6 Tattoo Might Be Permanent"), copias=3))
        self.assertFalse(ok(v("Tatuagem escondida no GTA 6 #tatuador")))
        self.assertFalse(ok(v("Tatuador no GTA 6", "Tattoo", "20")))       # jogo puro
        self.assertFalse(ok(v("Nova missão no GTA 6", "Tattoo")))          # nao fala de tatuagem
        self.assertTrue(ok(v("Tatuador recria GTA 6", "Tattoo"), geral))   # tambem entra na lista comum
        self.assertFalse(ok(v("Tatuagem secreta do GTA 6"), geral))
        self.assertEqual(t.chave_do_titulo("His GTA 6 Tattoo Might Be 💀 #gta"), t.chave_do_titulo("His GTA6 tattoo might be"))

    def test_surpresa_nao_poe_frase_sobre_o_comeco_da_historia(self):
        for c in app.estudio.COMBINACOES:
            self.assertFalse(c["modelo"] == "historia" and c["quando"] == "inicio", c["nome"])

    def test_instagram_publica_so_com_aprovacao_e_le_resultados(self):
        """Usa um Instagram de mentira; nao sai para a internet."""
        from http.server import BaseHTTPRequestHandler
        ig, pedidos, modo = app.instagram, [], {"publicar": 200, "estado": "FINISHED"}
        chave = "E" * 70
        posts = []

        class Falso(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def responder(self):
                tamanho = int(self.headers.get("Content-Length") or 0)
                corpo, rota = self.rfile.read(tamanho), self.path.split("?")[0].removeprefix("/v27.0")
                pedidos.append((self.command, self.path, corpo, self.headers.get("Authorization")))
                codigo, d = 200, {}
                if rota == "/me/assigned_instagram_accounts":
                    d = {"data": [{"id": "77", "username": "teste"}], "paging": {"next": "https://x/?access_token=" + chave}}
                elif rota == "/77/media" and self.command == "POST":
                    d = {"id": "900"}
                elif rota == "/77/media":
                    d = {"data": posts}
                elif rota == "/77/media_publish":
                    codigo, d = modo["publicar"], {"id": "m1"} if modo["publicar"] == 200 else {"error": {"code": 9}}
                elif rota.endswith("/insights"):
                    d = {"data": [{"name": "views", "values": [{"value": 120}]}, {"name": "ig_reels_avg_watch_time", "values": [{"value": 4260}]}]}
                elif rota.startswith("/ig-api-upload/"):
                    d = {"success": True}
                elif rota == "/900":
                    d = {"status_code": modo["estado"]}
                elif rota == "/77":
                    d = {"id": "77", "username": "teste", "followers_count": 2, "media_count": 0}
                else:
                    d = {"permalink": "https://www.instagram.com/reel/abc/"}
                corpo = json.dumps(d).encode()
                self.send_response(codigo)
                self.send_header("Content-Length", str(len(corpo)))
                self.end_headers()
                self.wfile.write(corpo)
            do_GET = do_POST = responder

        def publicacoes():
            return sum("media_publish" in p[1] for p in pedidos)

        def esperar(montagem):
            fim = time.time() + 90
            while time.time() < fim:
                p = self.pedir("GET", "/api/estado")[1]["instagram"]["publicacoes"].get(str(montagem), {})
                if p.get("estado") not in ("enviando", "publicando"):
                    return p
                time.sleep(.05)
            return p

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Falso)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        antes = ig.BASE, ig.ENVIO, ig.ESPERAS
        ig.BASE = ig.ENVIO = f"http://127.0.0.1:{srv.server_port}"
        ig.ESPERAS = (0, 0)
        arquivo = app.DADOS / "instagram.key"
        ids = []
        try:
            self.assertFalse(ig.atualizar(app.banco, app.DADOS))   # sem chave, nao fala com ninguem
            self.assertEqual(pedidos, [])
            arquivo.write_text(chave)
            self.assertTrue(ig.atualizar(app.banco, app.DADOS))
            receita = {"projeto": "PROJ", "modelo": "historia", "texto": "oi", "clipes": [], "estilo": "cartaz"}
            with app.banco() as con:
                for k in range(6):
                    ids.append(con.execute("INSERT INTO sugestoes(tipo,inicio,fim,detalhe) VALUES('montagem',0,5,?)", (json.dumps({**receita, "n": k}),)).lastrowid)
                    (app.DADOS / "cache" / f"montagem_{ids[-1]}.mp4").write_bytes(b"video" * 50)
                pausado = con.execute("INSERT INTO sugestoes(tipo,inicio,fim,detalhe) VALUES('montagem',0,5,?)", (json.dumps({**receita, "projeto": "PAUSADO"}),)).lastrowid
            certo = {"montagem": ids[0], "conta": "teste", "legenda": "Olá #tattoo", "autorizado": True}
            for ruim in ({"autorizado": False}, {"conta": "outra"}, {"montagem": 99999}, {"montagem": pausado}, {"legenda": "#a " * 31}, {"legenda": "a" * 2201}):
                self.assertEqual(self.pedir("POST", "/api/publicar", {**certo, **ruim})[0], 400, ruim)
            self.assertEqual(publicacoes(), 0)
            modo["estado"] = "ERROR"
            self.pedir("POST", "/api/publicar", certo)
            self.assertEqual(esperar(ids[0])["estado"], "falhou")
            self.assertEqual(publicacoes(), 0)
            modo["estado"] = "FINISHED"
            self.assertEqual(self.pedir("POST", "/api/publicar", certo)[0], 200)
            self.assertEqual(esperar(ids[0]), {"estado": "publicado", "erro": "", "link": "https://www.instagram.com/reel/abc/"})
            self.assertEqual(self.pedir("POST", "/api/publicar", certo)[0], 400)   # nunca duas vezes
            self.assertEqual(publicacoes(), 1)
            self.assertIn(b"video" * 50, [p[2] for p in pedidos])
            cartao = next(c for c in self.pedir("GET", "/api/estado")[1]["agenda"]["cartoes"] if c["montagem"] == ids[0])
            self.assertEqual((cartao["etapa"], cartao["legenda"]), ("publicado", "Olá #tattoo"))
            # a resposta se perdeu: nao tenta de novo sozinho; acha o post pela legenda
            modo["publicar"] = 503
            outro = {**certo, "montagem": ids[1], "legenda": "segunda"}
            self.pedir("POST", "/api/publicar", outro)
            self.assertEqual(esperar(ids[1])["estado"], "incerto")
            self.assertEqual(self.pedir("POST", "/api/publicar", outro)[0], 400)
            velho = "2026-01-01T00:00:00+0000"
            posts += [{"id": "m1", "caption": "Olá #tattoo", "media_product_type": "REELS", "permalink": "p1", "timestamp": velho, "like_count": 3, "comments_count": 0},
                      {"id": "m2", "caption": "segunda", "media_product_type": "REELS", "permalink": "p2", "timestamp": "2999-01-01T00:00:00+0000"}]
            self.assertTrue(ig.atualizar(app.banco, app.DADOS, True))
            tela = self.pedir("GET", "/api/estado")[1]["instagram"]
            self.assertEqual(tela["publicacoes"][str(ids[1])]["estado"], "publicado")
            m1 = next(p for p in tela["posts"] if p["media"] == "m1")
            self.assertEqual((m1["numeros"]["views"], m1["numeros"]["tempo_medio"], m1["numeros"]["likes"], m1["montagem"]), (120, 4.3, 3, ids[0]))
            self.assertNotIn(chave, json.dumps(tela))
            self.assertTrue(all(chave not in p[1] and chave.encode() not in p[2] and chave in p[3] for p in pedidos))
            # aprender: so com 5 posts maduros, comparando com o meio da propria conta
            with app.banco() as con:
                self.assertEqual(ig.votos(con), [])
                con.execute("DELETE FROM resultados")
                con.execute("DELETE FROM publicacoes")
                for k, i in enumerate(ids[:5]):
                    con.execute("INSERT INTO publicacoes(rede,montagem,estado,media,quando) VALUES('instagram',?,'publicado',?,0)", (i, f"x{k}"))
                    con.execute("INSERT INTO resultados VALUES(?,'instagram','REELS','','',?,?,0)", (f"x{k}", velho, json.dumps({"views": k * 10})))
                self.assertEqual([(r["n"], v) for r, v in ig.votos(con)], [(0, False), (1, False), (3, True), (4, True)])
        finally:
            ig.BASE, ig.ENVIO, ig.ESPERAS = antes
            arquivo.unlink(missing_ok=True)
            srv.shutdown()
            srv.server_close()
            with app.banco() as con:
                for t in ("resultados", "publicacoes"):
                    con.execute(f"DELETE FROM {t}")
                con.execute("DELETE FROM ajustes WHERE chave='instagram'")
                for i in ids + [pausado]:
                    con.execute("DELETE FROM cartoes WHERE montagem=?", (i,))
                    con.execute("DELETE FROM sugestoes WHERE id=?", (i,))

    def falso(self, respostas):
        """Servidor de mentira: respostas(metodo, rota, consulta, corpo) -> (codigo, dict)."""
        from http.server import BaseHTTPRequestHandler
        from urllib.parse import parse_qs, urlparse
        pedidos = []

        class Falso(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def responder(self):
                corpo, u = self.rfile.read(int(self.headers.get("Content-Length") or 0)), urlparse(self.path)
                pedidos.append((self.command, u.path, corpo, dict(self.headers)))
                codigo, d = respostas(self.command, u.path, {k: v[0] for k, v in parse_qs(u.query).items()}, corpo)
                saida = json.dumps(d).encode()
                self.send_response(codigo)
                self.send_header("Content-Length", str(len(saida)))
                self.end_headers()
                self.wfile.write(saida)
            do_GET = do_POST = do_PUT = responder
        srv = ThreadingHTTPServer(("127.0.0.1", 0), Falso)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_port}", pedidos

    def trocar(self, modulo, **valores):
        for k, v in valores.items():
            self.addCleanup(setattr, modulo, k, getattr(modulo, k))
            setattr(modulo, k, v)

    def limpar_redes(self):
        with app.banco() as con:
            for t in ("resultados", "publicacoes", "admirados", "comentarios"):
                con.execute(f"DELETE FROM {t}")
            con.execute("DELETE FROM ajustes WHERE chave IN ('instagram','admirados','musicas','tiktok')")
            con.execute("DELETE FROM referencias WHERE link LIKE '%/teste_%'")
        for f in ("instagram.key", "tiktok.json"):
            (app.DADOS / f).unlink(missing_ok=True)

    def test_admirados_musicas_e_comentarios(self):
        ig, modo = app.instagram, {"resposta": 200}
        agora = time.strftime("%Y-%m-%dT%H:%M:%S+0000", time.gmtime(time.time() - 86400))

        def reel(perfil, k, vistas, legenda="Black and grey"):
            return {"caption": legenda, "media_product_type": "REELS", "timestamp": agora, "view_count": vistas,
                    "permalink": f"https://www.instagram.com/reel/{perfil}{k}/"}

        def respostas(metodo, rota, q, corpo):
            rota = rota.removeprefix("/v27.0")
            if rota == "/me/assigned_instagram_accounts":
                return 200, {"data": [{"id": "77", "username": "dono"}]}
            if rota == "/77/media":
                return 200, {"data": [{"id": "m1", "caption": "Meu post", "timestamp": agora, "comments_count": 4, "permalink": "p"}]}
            if rota == "/m1/comments":
                c = lambda i, t, quem, **e: {"id": i, "text": t, "timestamp": agora, "username": quem, **e}
                return 200, {"data": [c("1", "Ficou linda! Quanto custa?", "ana"), c("2", "Fui dormir pensando nisso", "bia"), c("3", "obrigado", "dono"),
                                      c("4", "top", "caio", replies={"data": [{"username": "dono"}]})]}
            if rota.endswith("/replies"):
                return modo["resposta"], {"id": "r1"} if modo["resposta"] == 200 else {"error": {"code": 1}}
            if rota == "/ig_audio":
                self.assertIn(q["audio_type"], ("music", "original_sound"))
                return 200, {"audio": [{"audio_id": "12345678", "title": q.get("search_query", "Alta"), "display_artist": "Banda", "duration_in_ms": 61000},
                                       {"audio_id": "../x", "title": "ruim"}]}
            campos = q.get("fields", "")
            if "username(teste_a)" in campos:
                return 200, {"business_discovery": {"media": {"data": [reel("a", k, 100) for k in range(4)] + [reel("a", 9, 700, "\n.\nQual o segredo desta tattoo?\n#x")]}}}
            if "username(teste_b)" in campos:
                return 400, {"error": {"code": 110}}
            if "username(teste_c)" in campos:
                return 200, {"business_discovery": {"media": {"data": [reel("c", 1, 9), reel("c", 2, 999)]}}}
            return 200, {"id": "77", "username": "dono", "followers_count": 2, "media_count": 1}
        base, pedidos = self.falso(respostas)
        self.trocar(ig, BASE=base, PAUSA_ENTRE_PERFIS=0)
        self.addCleanup(self.limpar_redes)
        self.limpar_redes()
        for p in "abc":
            self.assertEqual(self.pedir("POST", "/api/referencia", {"link": "@teste_" + p})[0], 200)
        (app.DADOS / "instagram.key").write_text("E" * 70)
        self.assertTrue(ig.atualizar(app.banco, app.DADOS, True))
        self.assertTrue(ig.atualizar_musicas(app.banco, app.DADOS))
        ig.atualizar_admirados(app.banco, app.DADOS)
        estado = self.pedir("GET", "/api/estado")[1]
        tela = estado["instagram"]
        # um so destaque: comparado com o proprio perfil; quem tem poucos Reels nao entra
        self.assertEqual([(x["perfil"], x["vezes"], x["titulo"]) for x in tela["admirados"]["itens"]], [("teste_a", 7.0, "Qual o segredo desta tattoo?")])
        self.assertIn("teste_b", tela["admirados"]["fora"])
        n = len(pedidos)
        self.assertFalse(ig.atualizar_admirados(app.banco, app.DADOS))
        self.assertEqual(len(pedidos), n)   # nao pergunta de novo antes da hora
        # musicas: numero estranho fica de fora
        self.assertEqual([(m["id"], m["duracao"], m["tipo"]) for m in tela["musicas"]], [("12345678", 61, "music"), ("12345678", 61, "original_sound")])
        self.assertEqual(self.pedir("GET", "/api/musicas?q=forro")[1]["musicas"][0]["titulo"], "forro")
        self.assertEqual(self.pedir("GET", "/api/musicas?q=")[0], 400)
        # comentarios: sem os da propria conta e sem os ja respondidos
        falas = {c["id"]: c for c in tela["comentarios"]}
        self.assertEqual(set(falas), {"1", "2"})
        grupos = app.NICHO["respostas"]
        contato = app.NICHO["arte_contatos"]["direct"]
        self.assertEqual(set(falas["1"]["sugestoes"]), {t.format(contato=contato) for t in grupos[0]["textos"]})
        self.assertEqual(set(falas["2"]["sugestoes"]), set(grupos[-1]["textos"]))
        envios = lambda: sum(p[1].endswith("/replies") for p in pedidos)
        self.assertEqual(self.pedir("POST", "/api/responder", {"id": "1", "texto": " "})[0], 400)
        self.assertEqual(self.pedir("POST", "/api/responder", {"id": "../9", "texto": "oi"})[0], 400)
        self.assertEqual(envios(), 0)
        modo["resposta"] = 500   # a resposta se perdeu: so tenta de novo depois de conferir
        self.assertEqual(self.pedir("POST", "/api/responder", {"id": "1", "texto": "oi"})[0], 400)
        self.assertEqual(self.pedir("POST", "/api/responder", {"id": "1", "texto": "oi"})[0], 400)
        self.assertEqual(envios(), 1)
        modo["resposta"] = 200
        self.assertEqual(self.pedir("POST", "/api/responder", {"id": "1", "texto": "oi", "conferi": True})[0], 200)
        self.assertEqual(self.pedir("POST", "/api/responder", {"id": "1", "texto": "oi", "conferi": True})[0], 400)
        self.assertEqual(envios(), 2)
        self.assertEqual(self.pedir("POST", "/api/responder", {"id": "2", "ignorar": True})[0], 200)
        ig.atualizar(app.banco, app.DADOS, True)
        self.assertEqual(self.pedir("GET", "/api/estado")[1]["instagram"]["comentarios"], [])

    def test_reel_vai_com_a_musica_escolhida(self):
        from urllib.parse import parse_qs
        ig = app.instagram
        base, pedidos = self.falso(lambda m, rota, q, c: (200, {"success": True, "status_code": "FINISHED", "id": "9"}))
        self.trocar(ig, BASE=base, ENVIO=base, ESPERAS=(0,))
        f = app.DADOS / "cache" / "musica_teste.mp4"
        f.write_bytes(b"x" * 10)
        self.addCleanup(f.unlink)
        ig.mandar_video("E" * 70, "77", f, "oi", {"audio_id": "12345678", "audio_volume": 80})
        ig.mandar_video("E" * 70, "77", f, "oi")
        criados = [parse_qs(p[2].decode()) for p in pedidos if p[1].endswith("/77/media")]
        self.assertEqual(json.loads(criados[0]["audio_configuration"][0]), {"audio_id": "12345678", "audio_volume": 80})
        self.assertNotIn("audio_configuration", criados[1])
        self.assertFalse(any("media_publish" in p[1] for p in pedidos))

    def test_tiktok_entra_renova_e_manda_so_rascunho(self):
        from urllib.parse import parse_qs, urlparse
        tk, trocas = app.tiktok, []

        def respostas(metodo, rota, q, corpo):
            if rota == "/v2/oauth/token/":
                trocas.append({k: v[0] for k, v in parse_qs(corpo.decode()).items()})
                n = len(trocas)
                return 200, {"access_token": f"acesso{n}", "refresh_token": f"renovar{n}", "expires_in": 7200, "scope": tk.ESCOPOS}
            if rota == "/v2/user/info/":
                return 200, {"data": {"user": {"display_name": "Dono", "follower_count": 5, "video_count": 1}}, "error": {"code": "ok"}}
            if rota == "/v2/video/list/":
                return 200, {"data": {"videos": [{"id": "v1", "title": "oi", "create_time": 1766600000, "view_count": 10}]}}
            if rota.endswith("/video/init/"):
                return 200, {"data": {"publish_id": "p1", "upload_url": base + "/subir"}}
            if rota.endswith("/status/fetch/"):
                return 200, {"data": {"status": "SEND_TO_USER_INBOX"}}
            return 200, {}
        base, pedidos = self.falso(respostas)
        self.trocar(tk, BASE=base, ESPERAS=(0,))
        self.trocar(app, endereco_do_celular=lambda: "casa.teste.ts.net")
        self.addCleanup(self.limpar_redes)
        self.limpar_redes()
        segredo = "S" * 32
        self.assertEqual(self.pedir("POST", "/api/tiktok", {"client_key": "curta", "client_secret": "x y"})[0], 400)
        self.assertEqual(self.pedir("POST", "/api/tiktok", {"client_key": "chave12345", "client_secret": segredo})[0], 200)
        self.assertEqual((app.DADOS / "tiktok.json").stat().st_mode & 0o777, 0o600)
        q = {k: v[0] for k, v in parse_qs(urlparse(tk.comecar(app.DADOS, "casa.teste.ts.net")).query).items()}
        self.assertEqual(q["redirect_uri"], "https://casa.teste.ts.net/tiktok/volta")
        self.assertNotIn("video.publish", q["scope"])   # publicar direto nem e pedido
        for ruim in ({"state": "outro", "code": "c"}, {"code": "c"}):
            self.assertRaises(ValueError, tk.voltar, app.DADOS, "casa.teste.ts.net", ruim)
        self.assertEqual(trocas, [])
        tk.voltar(app.DADOS, "casa.teste.ts.net", {"state": q["state"], "code": "c"})
        self.assertRaises(ValueError, tk.voltar, app.DADOS, "casa.teste.ts.net", {"state": q["state"], "code": "c"})
        d = tk.ler(app.DADOS)   # venceu: renova uma vez e guarda a chave nova
        tk.guardar(app.DADOS, {**d, "vence": 0})
        self.assertTrue(tk.atualizar(app.banco, app.DADOS, True))
        self.assertEqual([t["grant_type"] for t in trocas], ["authorization_code", "refresh_token"])
        self.assertEqual(tk.ler(app.DADOS)["renovar"], "renovar2")
        estado = self.pedir("GET", "/api/estado")[1]
        self.assertEqual((estado["tiktok"]["conta"]["display_name"], estado["tiktok"]["posts"][0]["numeros"]["views"]), ("Dono", 10))
        self.assertEqual(estado["instagram"]["posts"], [])   # as redes nao se misturam
        for s in (segredo, "chave12345", "acesso2", "renovar2"):
            self.assertNotIn(s, json.dumps(estado))
        with app.banco() as con:
            i = con.execute("INSERT INTO sugestoes(tipo,inicio,fim,detalhe) VALUES('montagem',0,5,?)", (json.dumps(
                {"projeto": "PROJ", "modelo": "historia", "texto": "oi", "clipes": [], "estilo": "cartaz"}),)).lastrowid
        f = app.DADOS / "cache" / f"montagem_{i}.mp4"
        f.write_bytes(b"v" * 100)
        try:
            self.assertEqual(self.pedir("POST", "/api/tiktok_rascunho", {"montagem": i})[0], 400)
            self.assertFalse(any("/post/" in p[1] for p in pedidos))
            self.assertEqual(self.pedir("POST", "/api/tiktok_rascunho", {"montagem": i, "autorizado": True})[0], 200)
            fim = time.time() + 90
            while time.time() < fim and self.pedir("GET", "/api/estado")[1]["tiktok"]["envios"].get(str(i), {}).get("estado") != "rascunho":
                time.sleep(.05)
            tela = self.pedir("GET", "/api/estado")[1]
            self.assertEqual(tela["tiktok"]["envios"][str(i)]["estado"], "rascunho")
            self.assertNotIn(str(i), tela["instagram"]["publicacoes"])
            put = next(p for p in pedidos if p[0] == "PUT")
            self.assertEqual((put[2], put[3]["Content-Range"]), (b"v" * 100, "bytes 0-99/100"))
        finally:
            f.unlink(missing_ok=True)
            with app.banco() as con:
                con.execute("DELETE FROM sugestoes WHERE id=?", (i,))
        self.assertEqual(self.pedir("POST", "/api/tiktok", {"desligar": True})[0], 200)
        self.assertFalse((app.DADOS / "tiktok.json").exists())
        partes = tk.pedacos(100_000_000)
        self.assertEqual((partes[0][0], partes[-1][1], len(partes)), (0, 100_000_000, 3))
        self.assertTrue(all(a[1] == b[0] for a, b in zip(partes, partes[1:])))

    def test_propostas_usam_instagram_primeiro(self):
        from metricas import propostas
        textos = app.textos_do_projeto([])
        g = app.gosto(textos)
        prontas = app.estudio.surpresas(g["textos"], g["pontos"])
        tempos = {m: {r: {k: 20 for k in app.montagem.VELOCIDADE} for r in ("calmo", "medio", "rapido")} for m in app.estudio.OPCOES["modelo"]}
        ig = {"rede": "Instagram", "video": "i", "link": "i", "titulo": "Black and grey", "texto": "Black and grey", "assunto": "", "vistas": 10,
              "vezes": 7.0, "perfil": "teste_a", "publicado": "2026-12-25T00:00:00+0000"}
        yt = {**ig, "rede": "YouTube", "video": "y", "link": "y", "titulo": "Artista faz arte", "vistas": 999}
        p = propostas([ig, {k: v for k, v in yt.items() if k not in ("texto", "vezes", "perfil")}], prontas, g["textos"], tempos, app.NICHO)
        self.assertEqual((p[0]["base"]["perfil"], p[0]["base"]["vezes"], p[0]["clima"]), ("teste_a", 7.0, "arte"))
        from metricas import climas
        longa = {**ig, "titulo": "Guillaume's first tattoo", "texto": "Guillaume's first tattoo\nPainting all day. Want one?"}
        self.assertEqual(climas(longa, app.NICHO), ["emocao"])   # pergunta no fim da legenda nao vira misterio

    def test_propostas_partem_dos_numeros(self):
        from metricas import propostas
        self.assertEqual([app.tendencias.segundos(x) for x in ("PT1M3S", "PT45S", "P1D", None)], [63, 45, None, None])
        def v(i, titulo, vistas, assunto="Tatuagem em geral", duracao=20):
            return {"video": i, "titulo": titulo, "vistas": vistas, "assunto": assunto, "duracao": duracao,
                    "rede": "YouTube", "link": "x", "publicado": "2026-12-25T00:00:00Z"}
        textos = app.textos_do_projeto([])
        g = app.gosto(textos)
        prontas = app.estudio.surpresas(g["textos"], g["pontos"])
        tempos = {m: {r: {k: s for k in app.montagem.VELOCIDADE} for r, s in (("calmo", 30), ("medio", 21), ("rapido", 9))}
                  for m in app.estudio.OPCOES["modelo"]}
        moda = app.modas_vivas()[0]
        videos = [v("a", "A pior tatuagem kkkk", 900), v("b", "Outra pior tatuagem kkkk", 800), v("c", "Qual o segredo?", 500),
                  v("d", "Homenagem pro pai", 400), v("e", "Tatuagem de glitter kkk", 9999), v("f", "Sem clima nenhum", 9000),
                  v("g", "Tatuador faz tattoo", 300, "Moda: " + moda["nome"]), v("h", "sem numero kkk", None), v("a", "A pior tatuagem kkkk", 900)]
        p = propostas(videos, prontas, g["textos"], tempos, app.NICHO)
        self.assertEqual([x["base"]["vistas"] for x in p], [900, 500, 400, 300, 800])   # alterna os climas, do mais visto ao menos
        self.assertEqual(len({x["nome"] for x in p}), 5)
        self.assertEqual(len({x["escolha"]["texto"] for x in p}), 5)
        self.assertIn(p[3]["escolha"]["texto"], moda["textos"])
        self.assertTrue(all(x["escolha"]["ritmo"] == "medio" for x in p))   # o mais perto de 20 s
        longo = propostas([v("a", "A pior tatuagem kkkk", 900, duracao=90)], prontas, g["textos"], tempos, app.NICHO)[0]
        da_combinacao = next(s for s in prontas if s["nome"] == longo["nome"])["escolha"]["ritmo"]
        self.assertEqual((longo["escolha"]["ritmo"], longo["usou_duracao"]), (da_combinacao, False))
        tom = {t["texto"]: t["tom"] for t in textos}
        for x in p:
            self.assertEqual(app.estudio.validar(x["escolha"]), x["escolha"])
            self.assertEqual(tom[x["escolha"]["texto"]], x["clima"])
        self.assertEqual(propostas([], prontas, g["textos"], tempos, app.NICHO), [])

    def test_banco_antigo_ganha_a_duracao(self):
        import sqlite3
        con = sqlite3.connect(":memory:")
        con.row_factory = sqlite3.Row
        con.execute("CREATE TABLE em_alta(assunto TEXT)")
        for _ in range(2):
            app.tendencias.preparar(con)
        self.assertIn("duracao", [x["name"] for x in con.execute("PRAGMA table_info(em_alta)")])

    def test_nao_deixa_arquivos_abertos(self):
        def abertos():
            return sum("sm.db" in os.path.realpath(f"/proc/self/fd/{x}") for x in os.listdir("/proc/self/fd"))
        for _ in range(60):
            self.pedir("GET", "/api/estado")
        time.sleep(.3)
        self.assertLess(abertos(), 8)

    def test_em_alta_no_youtube(self):
        """Usa um YouTube de mentira; nao sai para a internet."""
        from http.server import BaseHTTPRequestHandler
        from urllib.parse import parse_qs, urlparse
        pedidos, modo = [], {"erro": 0}
        textos = {"bom": ("Tatuagem nova", "pt-BR"), "gta": ("Tatuagem no GTA 6", "pt"), "ingles": ("Best tattoo", "en"),
                  "hindi": ("माँ माँ माँ माँ tattoo", "hi"), "fora": ("Receita de bolo", "pt"), "bom2": ("Tattoo de hoje", None)}

        class Falso(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                u = urlparse(self.path)
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                pedidos.append((u.path, q, self.headers.get("X-Goog-Api-Key"), self.path))

                def video(i):
                    titulo, lingua = textos[i.split("-")[0]]
                    s = {"title": titulo, "channelTitle": "C", "publishedAt": "2026-12-25T00:00:00Z", "description": ""}
                    return {"id": i, "snippet": {**s, **({"defaultAudioLanguage": lingua} if lingua else {})},
                            "statistics": {"viewCount": "1234"}, "contentDetails": {"duration": "PT1M3S"}}
                if modo["erro"]:
                    d = {"error": {"errors": [{"reason": "quotaExceeded"}]}}
                elif u.path == "/search":
                    d = {"items": [{"id": {"videoId": f"{n}-{sum(map(ord, q['q']))}"}} for n in textos]}
                else:
                    d = {"items": [video(i) for i in reversed(q["id"].split(","))]}
                corpo = json.dumps(d).encode()
                self.send_response(modo["erro"] or 200)
                self.send_header("Content-Length", str(len(corpo)))
                self.end_headers()
                self.wfile.write(corpo)

        def buscas():
            return [q for rota, q, *_ in pedidos if rota == "/search"]

        def alta():
            return self.pedir("GET", "/api/estado")[1]["alta"]

        def nomes(assunto, janela="hoje"):
            return [x["video"].split("-")[0] for x in alta()["itens"] if (x["assunto"], x["janela"]) == (assunto, janela)]

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Falso)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        antes, app.tendencias.BASE = app.tendencias.BASE, f"http://127.0.0.1:{srv.server_port}"
        chave = app.DADOS / "youtube.key"
        prazo, app.NICHO["modas"][0]["ate"] = app.NICHO["modas"][0]["ate"], "2999-01-01"
        try:
            self.pedir("POST", "/api/perfil", {"estilos": ["Oriental"]})
            self.assertFalse(app.renovar_tendencias(True))   # sem chave, nao fala com ninguem
            self.assertEqual(pedidos, [])
            chave.write_text("A" * 39 + "\n")
            self.assertTrue(app.renovar_tendencias())
            self.assertEqual(len(buscas()), 10)              # 4 assuntos x (hoje, semana) + 2 da moda
            self.assertTrue(all(c == "A" * 39 and "AAAA" not in rota for *_, c, rota in pedidos))
            horas = {round((time.time() - app.datetime.fromisoformat(q["publishedAfter"]).timestamp()) / 3600) for q in buscas()}
            self.assertEqual(horas, {24, 168, 720})
            self.assertEqual(alta()["assuntos"][0], "Oriental")
            self.assertEqual(nomes("Oriental"), ["bom", "ingles", "bom2"])        # sem GTA, sem outro alfabeto
            self.assertEqual(nomes("Tatuagem em geral", "semana"), ["bom", "bom2"])   # assuntos gerais: so portugues
            # Trocou o estilo: some o antigo e busca SO o novo.
            n = len(buscas())
            app.ACORDAR.clear()
            self.pedir("POST", "/api/perfil", {"estilos": ["Floral"]})
            self.assertTrue(app.ACORDAR.is_set())
            self.assertEqual((nomes("Oriental"), alta()["faltam"]), ([], ["Floral"]))
            self.assertTrue(app.renovar_tendencias())
            self.assertEqual({q["q"] for q in buscas()[n:]}, {app.NICHO["busca_por_estilo"]["Floral"]})
            self.assertEqual((len(buscas()) - n, len(nomes("Floral")), alta()["faltam"]), (2, 3, []))
            n = len(buscas())
            self.assertFalse(app.renovar_tendencias())       # ja esta em dia
            self.assertEqual(self.pedir("POST", "/api/tendencias", {})[0], 400)
            self.assertEqual(len(buscas()), n)
            modo["erro"] = 403
            self.assertFalse(app.renovar_tendencias(True))
            self.assertIn("limite gratuito", alta()["erro"])
            self.assertTrue(nomes("Floral"))                 # erro nao apaga a lista boa
            modo["erro"] = 0
            with app.banco() as con:                         # perto do limite do dia, para sozinho
                s = {**app.tendencias.situacao(con), "gastas": app.tendencias.MAX_BUSCAS_DIA - 1}
                con.execute("UPDATE ajustes SET valor=? WHERE chave='em_alta'", (json.dumps(s),))
            n = len(buscas())
            self.assertFalse(app.renovar_tendencias(True))
            self.assertEqual(len(buscas()) - n, 1)
            with app.banco() as con:
                con.execute("UPDATE em_alta SET buscado=buscado-8*86400")
            self.assertEqual(alta()["itens"], [])
        finally:
            app.tendencias.BASE, app.NICHO["modas"][0]["ate"] = antes, prazo
            chave.unlink(missing_ok=True)
            srv.shutdown()
            srv.server_close()

    def test_todo_estilo_tem_busca(self):
        self.assertEqual(set(app.NICHO["busca_por_estilo"]), set(app.NICHO["estilos"]))

    def test_duelo_e_frases(self):
        s = self.sugestao("trecho")
        self.pedir("POST", "/api/decisao", {"sugestao": s["id"], "acao": "trocar", "inicio": 0.5, "fim": 3})
        l = self.pedir("GET", "/api/estudio")[1]["projetos"]["PROJ"]["surpresas"]
        corpo = {"a": l[0]["escolha"], "b": l[1]["escolha"], "venceu": "b"}
        self.assertEqual(self.pedir("POST", "/api/duelo", corpo)[0], 200)
        self.assertEqual(self.pedir("POST", "/api/duelo", {**corpo, "venceu": "x"})[0], 400)
        self.assertEqual(self.pedir("GET", "/api/estado")[1]["duelos"], 1)
        fora = app.NICHO["textos"][0]["texto"]
        self.pedir("POST", "/api/frase", {"texto": fora, "acao": "fora"})
        self.pedir("POST", "/api/frase", {"texto": "minha frase\nde verdade", "acao": "minha"})
        t = [x["texto"] for x in self.pedir("GET", "/api/estudio")[1]["projetos"]["PROJ"]["textos"]]
        self.assertNotIn(fora, t)
        self.assertEqual(t[0], "minha frase\nde verdade")
        self.assertEqual(self.pedir("POST", "/api/frase", {"texto": "", "acao": "fora"})[0], 400)
        self.assertEqual(self.pedir("GET", "/fonte/neon")[0], 200)
        self.assertEqual(self.pedir("GET", "/fonte/../app.py")[0], 404)
        self.assertEqual(self.pedir("GET", "/visual/../app.py")[0], 404)
        self.assertEqual(self.pedir("GET", "/matriz?cor=500")[0], 400)

    def test_estudio_recusa_o_que_nao_conhece(self):
        for ruim in ({"visual": "x"}, {"texto": "oi 😀"}, {"texto": "a" * 81}, {"projeto": "PAUSADO"}, {"projeto": None}):
            self.assertEqual(self.pedir("POST", "/api/montar", {**self.PEDIDO, **ruim})[0], 400, ruim)
        self.assertEqual(self.pedir("GET", "/texto?texto=oi&estilo=../x&lugar=topo")[0], 400)

    def test_letras_tem_acentos(self):
        from PIL import ImageFont
        for arquivo, *_ in app.estudio.LETRAS.values():
            f = ImageFont.truetype(str(app.estudio.FONTES / arquivo), 60)
            vazio = bytes(f.getmask("\U0010ffff"))
            for c in "ÁÂÃÀÇÉÊÍÓÔÕÚáâãàçéêíóôõú?!“”…":
                self.assertNotEqual(bytes(f.getmask(c)), vazio, f"{arquivo}: {c}")

    def test_aprende_com_os_cliques(self):
        ap, textos = app.aprendiz, app.NICHO["textos"]
        humor = next(t["texto"] for t in textos if t["tom"] == "humor")
        base = {**self.PEDIDO, "texto": humor}
        gosto = lambda montagens=(), duelos=(), marcas=(): ap.aprender(list(montagens), list(duelos), [], list(marcas), textos)
        r = gosto([{**base, "acao": "gostei"}], marcas=[["ousado"]])
        self.assertEqual(r["textos"][0]["texto"], humor)
        self.assertTrue(r["pontos"]["ritmo"]["rapido"] > 0 and r["pontos"]["estilo"]["manga"] > 0)
        r = gosto([{**base, "acao": "descartar"}], marcas=[["ousado"]])
        self.assertEqual((r["textos"][0]["tom"], r["textos"][-1]["tom"]), ("ousado", "humor"))
        self.assertEqual(len(r["textos"]), len(textos))
        # Reel automatico: sem resposta nao conta; "outro" quase nao conta; o "nao" pesa
        ponto = lambda acao: gosto([{**base, "piloto": "x", "acao": acao}])["pontos"]["ritmo"].get("rapido", 0)
        self.assertEqual(ponto(None), 0)
        self.assertTrue(ponto("descartar") < ponto("outro") < 0 < ponto("gostei"))
        # com o motivo, a culpa vai para o lugar certo
        r = gosto([{**base, "piloto": "x", "formato": "dois_tempos", "acao": "descartar", "motivo": "letra"}])["pontos"]
        self.assertTrue(r["estilo"]["manga"] < -.2 and not r["visual"] and not r["ritmo"] and not r["formato"])
        self.assertLessEqual({t for ts in ap.MOTIVOS.values() for t in ts} - {"texto"}, set(ap.CHAVES))
        # duelo: so o que muda entre as duas explica a escolha, e um "nao" depois nao apaga o que venceu varias vezes
        outra = {**base, "estilo": "cartaz"}
        r = gosto(duelos=[(outra, base, "a")] * 4)["pontos"]
        self.assertTrue(r["estilo"]["cartaz"] > .5 > -.5 > r["estilo"]["manga"] and not r["visual"])
        r = gosto([{**outra, "piloto": "x", "acao": "descartar"}], [(outra, base, "a")] * 4)["pontos"]
        self.assertGreater(r["estilo"]["cartaz"], .2)
        # ousadia: o que ja foi provado quase nao muda; o que ninguem julgou pode ser testado
        g = gosto(duelos=[(outra, base, "a")] * 12)["modelo"]
        sorteios = [g.palpite(app.np.random.default_rng(k), 1.0) for k in range(60)]
        self.assertTrue(all(w["estilo:cartaz"] > w["estilo:manga"] for w in sorteios))
        self.assertGreater(app.np.std([w["estilo:nunca vista"] for w in sorteios]), app.np.std([w["estilo:cartaz"] for w in sorteios]))
        self.assertEqual(g.palpite(app.np.random.default_rng(1), 0)["estilo:nunca vista"], 0)

    def test_clima_que_rende_nas_redes(self):
        import sqlite3
        con = sqlite3.connect(":memory:")
        con.row_factory = sqlite3.Row
        con.executescript(app.aprendizado.ESQUEMA + app.instagram.ESQUEMA)
        self.assertEqual(app.aprendizado.climas(con, app.NICHO, time.time()), {})
        sinal = {tom: ps[0] for tom, ps in app.NICHO["sinais"].items()}
        bom, fraco = list(sinal)[:2]
        dia = time.strftime("%Y-%m-%dT%H:%M:%S+0000", time.gmtime(time.time() - 5 * 86400))
        for k in range(40):
            tom = (bom, fraco)[k % 2]
            con.execute("INSERT INTO admirados(link,perfil,legenda,vezes,publicado) VALUES(?,?,?,?,?)", (f"l{k}", f"p{k % 5}", f"tattoo {sinal[tom]}", 3.0 if tom == bom else 1.0, dia))
        c = app.aprendizado.climas(con, app.NICHO, time.time())
        con.close()
        self.assertTrue(c[bom]["peso"] > .1 > -.1 > c[fraco]["peso"] or c[bom]["peso"] > c[fraco]["peso"], c)
        self.assertEqual({k for k in c[bom]["exemplos"][0]}, {"perfil", "link", "vezes"})
        self.assertEqual(c[fraco]["exemplos"], [])                       # exemplo so de quem foi bem

    def test_inspiracao_do_celular(self):
        sujo = "Olha isso! https://www.instagram.com/reel/Abc_123/?igsh=RASTREIO vale a pena"
        self.assertEqual(app.achar_link(sujo), ("Instagram", "https://www.instagram.com/reel/Abc_123/"))
        self.assertEqual(app.achar_link("https://www.youtube.com/watch?v=abcdefghijk&si=XX")[1],
                         "https://www.youtube.com/watch?v=abcdefghijk")
        for ruim in ("https://instagram.com.site.ruim/reel/x", "http://tiktok.com/a", "javascript:alert(1)", "https://x.com/a", ""):
            with self.assertRaises(ValueError):
                app.achar_link(ruim)
        self.assertEqual(self.pedir("POST", "/api/inspiracao", {"link": sujo, "marcas": ["humor"]})[0], 200)
        self.pedir("POST", "/api/inspiracao", {"link": sujo, "marcas": ["humor", "musica"]})
        i = self.pedir("GET", "/api/estado")[1]["inspiracoes"]
        self.assertEqual([x["marcas"] for x in i], [["humor", "musica"]])
        self.assertEqual(self.pedir("POST", "/api/inspiracao", {"link": sujo, "marcas": ["xx"]})[0], 400)
        self.pedir("POST", "/api/inspiracao", {"link": sujo, "tirar": True})
        self.assertEqual(self.pedir("GET", "/api/estado")[1]["inspiracoes"], [])

    def test_endereco_do_celular(self):
        self.assertEqual(self.pedir("GET", "/compartilhar?texto=oi")[0], 200)
        self.assertEqual(self.pedir("GET", "/app.webmanifest")[0], 200)
        self.assertEqual(self.pedir("GET", "/icone-192.png")[1][:4], b"\x89PNG")
        self.assertEqual(self.pedir("GET", "/", Host="sm3.teste.ts.net")[0], 403)
        (app.DADOS / "endereco.txt").write_text("sm3.teste.ts.net\n")
        self.assertEqual(self.pedir("GET", "/", Host="sm3.teste.ts.net")[0], 200)
        self.assertEqual(self.pedir("GET", "/", Host="outro.ts.net")[0], 403)
        (app.DADOS / "endereco.txt").unlink()

    def test_recusa_tempo_invalido(self):
        s = self.sugestao("trecho")
        for a, b in ((3, 1), (0, 99), (-1, 2)):
            self.assertEqual(self.pedir("POST", "/api/decisao",
                                        {"sugestao": s["id"], "acao": "trocar", "inicio": a, "fim": b})[0], 400)
        self.assertEqual(self.pedir("POST", "/api/decisao", {"sugestao": s["id"], "acao": "publicar"})[0], 400)

    def test_recusa_outros_sites(self):
        s = self.sugestao("video")
        corpo = {"sugestao": s["id"], "acao": "gostei"}
        self.assertEqual(self.pedir("POST", "/api/decisao", corpo, Origin="https://site.ruim")[0], 403)
        self.assertEqual(self.pedir("GET", "/api/estado", Host="site.ruim")[0], 403)
        self.assertEqual(self.pedir("POST", "/api/decisao", corpo, Content_Type="text/plain")[0], 403)
        self.assertEqual(self.pedir("GET", "/video/../../entrada/PROJ/a.mp4")[0], 404)

    def test_video_e_capa(self):
        self.assertEqual(self.pedir("GET", f"/video/{self.midias['PROJ']['id']}", Range="bytes=0-99")[0], 206)
        codigo, foto = self.pedir("GET", f"/capa/{self.sugestao('capa')['id']}")
        self.assertEqual((codigo, foto[:2]), (200, b"\xff\xd8"))

    def test_referencias(self):
        refs = self.pedir("GET", "/api/estado")[1]["referencias"]
        self.assertGreaterEqual(sum(r["tipo"] == "perfil" for r in refs), 23)
        self.assertGreaterEqual(sum(r["tipo"] == "publicacao" for r in refs), 3)
        self.assertEqual(app.limpar_link("https://www.instagram.com/abc?stkn=XYZ=="),
                         ("perfil", "https://www.instagram.com/abc/"))
        self.assertEqual(self.pedir("POST", "/api/referencia", {"link": "javascript:alert(1)"})[0], 400)

    def test_agenda(self):
        from datetime import date
        ver = lambda: self.pedir("GET", "/api/estado")[1]["agenda"]["cartoes"]
        novo = {"titulo": "Flash, novo; dia", "etapa": "ideia", "data": "2027-01-10", "legenda": "olá\nBEGIN:VEVENT " + "ção😀" * 40}
        self.assertEqual(self.pedir("POST", "/api/cartao", novo)[0], 200)
        c = next(x for x in ver() if x["titulo"] == novo["titulo"])
        self.assertEqual(self.pedir("POST", "/api/cartao", {**c, "etapa": "aprovar", "redes": ["tiktok"]})[0], 200)
        c = next(x for x in ver() if x["id"] == c["id"])
        self.assertEqual((c["etapa"], c["redes"], c["legenda"]), ("aprovar", ["tiktok"], novo["legenda"]))
        ics = self.pedir("GET", "/agenda.ics")[1].decode()
        self.assertTrue(all(len(x.encode()) <= 75 for x in ics.split("\r\n")))
        junto = ics.replace("\r\n ", "")
        self.assertIn("SUMMARY:Post: Flash\\, novo\\; dia\r\n", junto)
        self.assertIn("DTSTART;VALUE=DATE:20270110\r\nDTEND;VALUE=DATE:20270111", junto)
        self.assertEqual(junto.count("\r\nBEGIN:VEVENT"), 1)  # a legenda nao cria evento falso
        for ruim in ({"titulo": ""}, {"etapa": "x"}, {"data": "31/12"}, {"redes": ["orkut"]}, {"montagem": 99999}, {"legenda": "a" * 2201}):
            self.assertEqual(self.pedir("POST", "/api/cartao", {**novo, **ruim})[0], 400, ruim)
        self.assertEqual(self.pedir("POST", "/api/cartao", {"id": c["id"], "apagar": True})[0], 200)
        self.assertEqual(self.pedir("POST", "/api/cartao", c)[0], 400)
        self.assertEqual(self.pedir("POST", "/api/semana", {})[0], 200)
        self.assertEqual(len([x for x in ver() if x["etapa"] == "produzir"]), 3)
        self.assertEqual(self.pedir("POST", "/api/semana", {})[0], 400)
        d = {x["nome"]: x["data"] for x in app.agenda.datas(date(2027, 1, 1), 365)}
        self.assertEqual((d["Dia das Mães"], d["Dia dos Pais"], d["Black Friday"]), ("2027-05-09", "2027-08-08", "2027-11-26"))
        self.assertEqual(d["Sexta-feira 13"], "2027-08-13")

    def test_reel_aprovado_entra_uma_vez_na_agenda(self):
        with app.banco() as con:
            i = con.execute("INSERT INTO sugestoes(tipo,inicio,fim,detalhe) VALUES('montagem',0,2,?)", (json.dumps(
                {"projeto": "PROJ", "modelo": "historia", "ritmo": "calmo", "texto": "da\nagenda", "clipes": []}),)).lastrowid
        for _ in range(2):
            self.assertEqual(self.pedir("POST", "/api/decisao", {"sugestao": i, "acao": "gostei"})[0], 200)
        c = [x for x in self.pedir("GET", "/api/estado")[1]["agenda"]["cartoes"] if x["montagem"] == i]
        self.assertEqual([(x["titulo"], x["etapa"]) for x in c], [("da agenda", "pronto")])

    def enviar_som(self, corpo, tipo="musica", rota="/api/som?nome=meu%20som", **cab):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_port, timeout=60)
        c.request("POST", f"{rota}&tipo={tipo}", corpo, {"Content-Type": "application/octet-stream", **cab})
        r = c.getresponse()
        r.read()
        c.close()
        return r.status

    @staticmethod
    def tom(arquivo, hz, a=0, d=9):
        """Volume medio (dB) de uma faixa estreita: diz se aquele tom esta no som."""
        e = subprocess.run(["ffmpeg", "-hide_banner", "-ss", str(a), "-t", str(d), "-i", str(arquivo), "-vn", "-af",
                            f"bandpass=f={hz}:width_type=h:w=30,bandpass=f={hz}:width_type=h:w=30,volumedetect", "-f", "null", "-"],
                           capture_output=True, text=True, check=True).stderr
        return float(e.split("mean_volume:")[1].split("dB")[0])

    def test_som_enviado_pela_pessoa(self):
        onda = Path(RAIZ.name) / "tom.wav"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=f=2000:d=3", str(onda)], check=True)
        self.assertEqual(self.enviar_som(onda.read_bytes()), 200)
        s = self.pedir("GET", "/api/estado")[1]["sons"][0]
        self.assertEqual((s["nome"], s["tipo"]), ("meu som", "musica"))
        self.assertAlmostEqual(s["duracao"], 3, delta=.1)
        self.assertEqual(self.pedir("GET", f"/som/{s['id']}", Range="bytes=0-9")[0], 206)
        self.assertEqual(self.enviar_som(b"isto nao e audio"), 400)
        self.assertEqual(self.enviar_som(onda.read_bytes(), "x"), 400)
        self.assertEqual(self.enviar_som(onda.read_bytes(), Origin="https://site.ruim"), 403)
        self.assertEqual(self.pedir("POST", "/api/montar", {**self.PEDIDO, "trilha": 999})[0], 400)
        self.assertEqual(self.pedir("POST", "/api/som_apagar", {"id": s["id"]})[0], 200)
        self.assertEqual(self.pedir("GET", f"/som/{s['id']}")[0], 404)
        self.assertEqual([x for x in (app.DADOS / "sons").iterdir() if x.name.startswith(("bruto", "novo"))], [])

    def test_mistura_do_som_e_legenda_no_video(self):
        pasta = Path(RAIZ.name)
        fonte, mudo, musica, saida = (pasta / x for x in ("fonte.mp4", "mudo.mp4", "musica.m4a", "misturado.mp4"))
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=black:size=360x640:rate=24", "-f", "lavfi", "-i",
                        "sine=f=500", "-t", "4", "-pix_fmt", "yuv420p", str(fonte)], check=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(fonte), "-an", "-c", "copy", str(mudo)], check=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=f=2000:d=1.5", str(musica)], check=True)
        self.assertIsNone(app.som.medir_ganho(mudo))
        ganhos = {1: app.som.medir_ganho(fonte), 2: None}
        r = {"clipes": [[1, 0, 2], [2, 0, 2]], "vol_original": 100, "vol_trilha": 60, "legendas": [[1, 2, "olá, você"]]}
        lista = app.som.filme_das_legendas(r, pasta / "leg")
        app.ffmpeg(*app.montagem.comando(r, {1: fonte, 2: mudo}, None, None, ganhos, (musica, "musica"), lista), str(saida))
        d = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(saida)],
                                      capture_output=True, check=True).stdout)["streams"]
        self.assertEqual([x["codec_type"] for x in d], ["video", "audio"])
        self.assertTrue(all(abs(float(x["duration"]) - 4) < .15 for x in d))
        self.assertGreater(self.tom(saida, 500, .2, 1.5), self.tom(saida, 500, 2.3, 1.5) + 25)  # o segundo video e mudo
        self.assertGreater(self.tom(saida, 2000, 2.3, .6), -40)  # a musica de 1,5 s repetiu
        for t, tem in ((.5, False), (1.5, True), (2.5, False), (3.8, False)):
            q = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(saida), "-frames:v", "1", "-vf", "crop=900:140:90:1420",
                                "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True, check=True).stdout
            self.assertEqual(max(q) > 200, tem, t)
        app.ffmpeg(*app.montagem.comando({"clipes": [[1, 0, 1]]}, {1: fonte}, ganhos=ganhos), str(saida))
        self.assertIsNone(app.som.medir_ganho(saida))  # sem pedir som, continua mudo

    def test_legendas_seguem_os_cortes(self):
        falas = {1: [[0, .4, "Oi,"], [.4, .8, "tudo"], [.8, 1.2, "bem?"], [5, 5.5, "Depois"], [9, 9.5, "fora"]]}
        t = app.som.no_tempo_do_reel([[1, 4, 6], [1, 0, 2]], 2.0, falas)
        self.assertEqual([(round(a, 2), p) for a, _, p, *_ in t], [(.5, "Depois"), (1, "Oi,"), (1.2, "tudo"), (1.4, "bem?")])
        l = app.som.legendas(t, 2.0)
        self.assertEqual([x[2] for x in l], ["Depois", "Oi, tudo bem?"])
        self.assertTrue(all(a[1] <= b[0] for a, b in zip(l, l[1:])) and l[-1][1] <= 2.0)
        longas = app.som.legendas([[i * .3, i * .3 + .3, "palavra"] for i in range(20)], 6)
        self.assertTrue(all(len(x[2]) <= app.som.LETRAS_POR_LEGENDA for x in longas))
        frase = "Essa tatuagem levou 9 horas, comecei no papel, e terminei de madrugada, gostou do resultado."
        self.assertEqual([x[2] for x in app.som.legendas([[i * .5, i * .5 + .5, p] for i, p in enumerate(frase.split())], 9)],
                         ["Essa tatuagem levou 9 horas,", "comecei no papel,", "e terminei de madrugada,", "gostou do resultado."])
        ruido = [{"text": p, "offsets": {"from": 0, "to": 9}} for p in ("", " [MÚSICA", " DE", " FUNDO]", " oi")]
        self.assertEqual([x[2] for x in app.som.palavras(ruido)], ["oi"])
        for ruim in ([[0, 1]], [[0, 999, "a"]], ["x"], [[0, 1, "a"]] * 81, [[0, 1, "😀"]]):
            with self.assertRaises(ValueError):
                app.som.validar({"legendas": ruim})
        self.assertEqual(app.som.validar({})["vol_original"], 0)

    def test_artes_do_modelo_ate_o_arquivo(self):
        import io
        import zipfile
        from PIL import Image
        capa = self.sugestao("capa")["id"]
        self.pedir("POST", "/api/decisao", {"sugestao": capa, "acao": "gostei"})
        self.addCleanup(self.pedir, "POST", "/api/decisao", {"sugestao": capa, "acao": "descartar"})  # outro teste conta com ela sem aprovacao
        a = self.pedir("GET", "/api/artes")[1]
        self.assertIn(f"c{capa}", {f["id"] for f in a["fotos"]})
        paginas = a["projetos"]["PROJ"]["Como agendar"]
        arte = {"modelo": "Como agendar", "tema": "manga", "formato": "story", "paginas": paginas, "legenda": "oi"}
        from urllib.parse import urlencode
        codigo, corpo = self.pedir("GET", "/arte_previa.jpg?" + urlencode({"n": 1, "d": json.dumps(arte)}))
        self.assertEqual((codigo, Image.open(io.BytesIO(corpo)).size), (200, (1080, 1920)))
        self.assertEqual(self.pedir("GET", f"/miniatura/c{capa}")[0], 200)
        self.assertEqual(self.pedir("GET", "/miniatura/c99999")[0], 400)
        claro = [{**p, "ajustes": {"brilho": 60, "vinheta": 30}} for p in paginas]      # o ajuste muda a foto; zerado, a pagina fica igual
        def pagina(ps):
            return self.pedir("GET", "/arte_previa.jpg?" + urlencode({"n": 0, "d": json.dumps({**arte, "paginas": [{**ps[0], "tipo": "foto", "foto": f"c{capa}"}]})}))[1]
        self.assertNotEqual(pagina(claro), pagina(paginas))
        self.assertEqual(pagina([{**paginas[0], "ajustes": {"brilho": 0}}]), pagina(paginas))
        codigo, feita = self.pedir("POST", "/api/arte", arte)
        self.assertEqual(codigo, 200)
        i = self.pedir("GET", "/api/artes")[1]["salvas"][0]["id"]
        self.assertEqual(feita["id"], i)
        z = zipfile.ZipFile(io.BytesIO(self.pedir("GET", f"/arte/{i}.zip")[1]))
        self.assertEqual(len(z.namelist()), len(paginas))
        self.assertEqual(self.pedir("GET", f"/arte/{i}/0.jpg")[1][:3], b"\xff\xd8\xff")
        self.assertEqual(self.pedir("GET", f"/arte/{i}/99.jpg")[0], 404)
        ver = lambda: [x for x in self.pedir("GET", "/api/estado")[1]["agenda"]["cartoes"] if x["titulo"] == "quer uma dessas?"]
        self.assertEqual([(x["etapa"], x["arte"], x["legenda"]) for x in ver()], [("pronto", i, "oi")])
        self.assertEqual(self.pedir("POST", "/api/cartao", {**ver()[0], "arte": 9999})[0], 400)
        self.assertEqual(self.pedir("POST", "/api/arte_apagar", {"id": i})[0], 200)
        self.assertEqual((ver()[0]["arte"], list((app.DADOS / "artes").glob(f"{i}_*"))), (None, []))
        for ruim in ({"tema": "x"}, {"paginas": []}, {"paginas": paginas * 3}, {"paginas": [{"tipo": "capa", "foto": "c99999"}]},
                     {"paginas": [{"tipo": "capa"}]}, {"paginas": [{"tipo": "texto", "titulo": "😀"}]}, {"paginas": [{"tipo": "texto", "zoom": 999}]},
                     {"paginas": [{"tipo": "texto", "ajustes": {"x": 1}}]}, {"paginas": [{"tipo": "texto", "ajustes": {"brilho": 101}}]}):
            self.assertEqual(self.pedir("POST", "/api/arte", {**arte, **ruim})[0], 400, ruim)

    def test_foto_enviada_perde_a_localizacao(self):
        import io
        from PIL import Image
        im, saida, exif = Image.new("RGB", (900, 600), "red"), io.BytesIO(), Image.Exif()
        exif[0x0112] = 6                                     # foto deitada que o celular marca para virar
        exif.get_ifd(0x8825)[1] = "S"                        # GPS
        im.save(saida, "JPEG", exif=exif)
        enviar = lambda corpo: self.enviar_som(corpo, rota="/api/foto?nome=IMG_20260101_100000.jpg")
        self.assertEqual(enviar(saida.getvalue()), 200)
        f = [x for x in self.pedir("GET", "/api/artes")[1]["fotos"] if x["id"][0] == "f"][0]
        self.assertEqual(f["data"], "1 jan, 10h")
        with Image.open(app.DADOS / "fotos" / f"{f['id'][1:]}.jpg") as g:
            self.assertEqual((g.size, len(g.getexif())), ((600, 900), 0))
        self.assertEqual(enviar(b"nao e foto"), 400)
        self.assertEqual([x.name for x in (app.DADOS / "fotos").iterdir() if x.name.startswith("nova")], [])

    def test_modelos_de_arte_cabem_nos_limites(self):
        fotos = [{"id": f"c{i}", "data": d} for i, d in enumerate(["20260101100000", "20260201100000", "20260201110000", "20260301100000"])]
        for quais in (fotos, fotos[:1], [{"id": "f1", "data": ""}], []):
            for m in app.NICHO["artes"]:
                for contato in app.NICHO["arte_contatos"].values():
                    p = app.artes.sugerir(m, quais, contato)
                    app.artes.validar({"tema": "tinta", "formato": "feed", "paginas": p}, {f["id"] for f in quais})
                    self.assertNotIn("{", json.dumps(p, ensure_ascii=False).replace("[{", "").replace(", {", ""))
        papel = app.artes.sugerir(app.NICHO["artes"][0], fotos, "x")
        self.assertEqual([x["foto"] for x in papel], ["c3", "c0", "c2", "c3", "c0"])
        self.assertEqual(papel[0]["texto"], "59 dias entre uma coisa e outra")
        self.assertEqual(set(app.NICHO["arte_contatos"]), set(app.NICHO["contatos"]))

    def test_banco_antigo_ganha_a_coluna_de_arte(self):
        import sqlite3
        con = sqlite3.connect(":memory:")
        con.row_factory = sqlite3.Row
        con.executescript(app.agenda.ESQUEMA + "INSERT INTO cartoes(titulo,etapa,data,legenda,redes) VALUES('velho','ideia','','','[]');")
        app.agenda.preparar(con)
        app.agenda.preparar(con)
        self.assertEqual(app.agenda.listar(con)[0]["arte"], None)
        con.close()

    def test_identidade_do_drive_ate_a_arte(self):
        import io
        import zipfile
        from PIL import Image, ImageDraw
        pasta = app.DADOS / "identidade" / "drive"
        for nome, cor in (("02_CARIMBO/selo_8K.png", "red"), ("03_ICONES/sol.png", "blue"), ("04_NUVENS/nuvem.png", "green"),
                          ("99_OUTRA/x.png", "red"), ("05_TEXTURAS/quebrada.png", None)):
            f = pasta / nome
            f.parent.mkdir(parents=True, exist_ok=True)
            if not cor:
                f.write_bytes(b"nao e imagem")
                continue
            im = Image.new("RGBA", (400, 300), (0, 0, 0, 0))
            ImageDraw.Draw(im).ellipse((100, 50, 299, 249), fill=cor)
            im.save(f)

        def buscar():
            self.assertEqual(self.pedir("POST", "/api/marca_drive", {})[0], 200)
            fim = time.time() + 20
            while time.time() < fim and self.pedir("GET", "/api/marca")[1]["importacao"]["trabalhando"]:
                time.sleep(.1)
            return self.pedir("GET", "/api/marca")[1]
        i = {x["tipo"]: x for x in buscar()["itens"]}
        self.assertEqual(set(i), {"carimbo", "icone", "nuvem"})
        self.assertEqual(i["carimbo"]["nome"], "selo")
        with Image.open(app.ITENS_MARCA / f"{i['carimbo']['id']}.webp") as im:
            self.assertEqual(im.size, (200, 200))  # a sobra transparente saiu
        ids = {k: v["id"] for k, v in i.items()}
        m = {"nome": "Fulano", "frase": "Olá", "cores": {"fogo": "#ff0000"}, "usos": {"carimbo": ids["carimbo"], "nuvem": ids["icone"]},
             "destaques": [{"nome": "Agenda", "icone": ids["icone"]}]}
        self.assertEqual(self.pedir("POST", "/api/marca", m)[0], 200)
        v = self.pedir("GET", "/api/marca")[1]["marca"]
        self.assertEqual((v["usos"]["carimbo"], v["usos"]["nuvem"], v["cores"]["fogo"]), (ids["carimbo"], None, "#ff0000"))
        self.assertEqual(self.pedir("GET", "/api/estado")[1]["perfil"]["destaques"], ["Agenda"])
        for n in range(6):
            self.assertEqual(self.pedir("GET", f"/marca_previa/{n}.jpg")[0], 200)
        self.assertEqual(self.pedir("GET", "/marca_previa/6.jpg")[0], 404)
        self.assertEqual(len(zipfile.ZipFile(io.BytesIO(self.pedir("GET", "/marca_kit.zip")[1])).namelist()), 2)
        self.assertIn(b"--fundo", self.pedir("GET", "/marca.css")[1])
        for ruim in ({"cores": {"fogo": "red;}"}}, {"titulo": "x"}, {"forca": 101}, {"nome": "a" * 31}, {"destaques": [{"nome": "<b>😀"}]}):
            self.assertEqual(self.pedir("POST", "/api/marca", {**m, **ruim})[0], 400, ruim)
        self.assertEqual(self.pedir("POST", "/api/marca_mudar", {"id": ids["nuvem"], "tipo": "x"})[0], 400)
        self.pedir("POST", "/api/marca_mudar", {"id": ids["nuvem"], "tipo": "moldura"})
        self.assertIn("moldura", {x["tipo"] for x in self.pedir("GET", "/api/marca")[1]["itens"]})
        self.pedir("POST", "/api/marca_mudar", {"id": ids["carimbo"], "apagar": True})
        depois = buscar()
        self.assertEqual(len(depois["itens"]), 2)  # apagado aqui nao volta do Drive
        self.assertIsNone(depois["marca"]["usos"]["carimbo"])
        self.assertTrue((pasta / "02_CARIMBO/selo_8K.png").is_file())
        novo = io.BytesIO()
        Image.new("RGB", (300, 300), "gold").save(novo, "PNG")
        self.assertEqual(self.enviar_som(novo.getvalue(), "textura", "/api/marca_item?nome=ouro"), 200)
        self.assertEqual(self.enviar_som(novo.getvalue(), "x", "/api/marca_item?nome=ouro"), 400)
        self.assertEqual(self.enviar_som(b"<svg/>", "logo", "/api/marca_item?nome=a"), 400)
        self.pedir("POST", "/api/marca", {})

    def test_app_so_veste_cores_legiveis(self):
        boa = {"cores": {k: v[1] for k, v in app.marca.CORES.items()}}
        self.assertIn(b"--texto", app.marca.css(boa))
        self.assertEqual(app.marca.css({"cores": {**boa["cores"], "noite": "#eeeeee"}}), b"")

    def test_nuvem_nao_cobre_o_texto(self):
        import numpy as np
        from PIL import Image
        pasta = Path(RAIZ.name) / "nuvem"
        pasta.mkdir(exist_ok=True)
        Image.new("RGBA", (900, 600), (0, 0, 0, 255)).resize((900, 600)).save(pasta / "1.webp")
        cheia = Image.new("RGBA", (900, 600), (0, 0, 0, 255))
        cheia.paste((0, 0, 0, 0), (0, 0, 8, 600))
        cheia.paste((0, 0, 0, 0), (892, 0, 900, 600))
        cheia.save(pasta / "1.webp")
        m = {**app.marca.validar({}, []), "forca": 100, "itens": pasta, "arquivos": {"nuvem": pasta / "1.webp"}}
        for texto in ("curto", "um texto bem mais comprido " * 6):
            p = {"tipo": "texto", "foto": None, "titulo": "titulo de teste grande", "texto": texto.strip(), "zoom": 100, "x": 50, "y": 46}
            com, sem = (np.asarray(app.marca.desenhar(p, "casa_brasa", {**m, "arquivos": a}, None, 0, 1, 1350, False, "x"), int)
                        for a in (m["arquivos"], {}))
            mudou = np.where((abs(com - sem).sum(2) > 60).any(1))[0]
            texto_ate = np.where((abs(sem - np.array(app.marca.rgb(m["cores"]["fogo"]))).sum(2) > 200)[:1200].any(1))[0].max()
            self.assertTrue(not len(mudou) or mudou.min() > texto_ate, (mudou[:1], texto_ate))

    def test_original_intacto(self):
        self.assertEqual(self.video.read_bytes(), self.original)


if __name__ == "__main__":
    unittest.main()
