"""Controllo completo della qualità: misura, scena peggiore, ricodifica, avvisi.

Uso:  python -m unittest discover tests
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import core  # noqa: E402
import qualita  # noqa: E402


def ff(*args):
    subprocess.run([core.FFMPEG, "-v", "error", "-y", *map(str, args)], check=True)


class Cartella(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)
        p = mock.patch.object(qualita, "FILE", self.dir / "qualita.json")
        p.start()
        self.addCleanup(p.stop)


class Scene(unittest.TestCase):
    def test_scena_peggiore(self):  # 25 fps, un fotogramma ogni 5: 10 punteggi per scena
        s = qualita.scene([96] * 20 + [70] * 10 + [96] * 20, 25)
        self.assertEqual(min(s, key=lambda x: x[1]), (4.0, 70))

    def test_scena_a_cavallo_di_due_finestre(self):
        s = qualita.scene([96] * 15 + [70] * 10 + [96] * 25, 25)
        self.assertEqual(min(m for _, m in s), 70)

    def test_un_fotogramma_solo_non_conta(self):
        self.assertGreater(min(m for _, m in qualita.scene([96] * 9 + [20] + [96] * 10, 25)), 85)

    def test_video_cortissimo(self):
        self.assertEqual(len(qualita.scene([90, 92], 25)), 1)
        self.assertEqual(qualita.scene([], 25), [])
        self.assertEqual(qualita.peggiori([(0.0, 60)], durata=1.5), [0.0])

    def test_scene_non_sovrapposte(self):
        ini = sorted(qualita.peggiori([(100, 60), (102, 61), (104, 62), (300, 70), (500, 95)], durata=600))
        self.assertEqual(len(ini), 3)
        self.assertTrue(all(b - a >= 10 for a, b in zip(ini, ini[1:])))
        self.assertTrue(ini[0] <= 100 and ini[0] + 10 >= 102)
        self.assertEqual(qualita.peggiori([(599, 50)], durata=600), [590])

    def test_limiti(self):
        self.assertTrue(qualita.buona({"media": 94.0, "peggiore": qualita.SCENA_MIN}))
        self.assertFalse(qualita.buona({"media": 93.9, "peggiore": 90}))
        self.assertFalse(qualita.buona({"media": 96, "peggiore": qualita.SCENA_MIN - 0.1}))


class Archivio(Cartella):
    def test_avviso_accettato_vale_solo_per_quel_file(self):
        f = self.dir / "a.mkv"
        f.write_bytes(b"x" * 10)
        self.assertIsNone(qualita.voce(f))
        self.assertFalse(qualita.bloccata(f))
        qualita.salva(f, {"media": 93.0, "peggiore": 70.0, "istante": 12.0, "scene": [(12.0, 70.0)]}, "sotto il limite")
        self.assertTrue(qualita.bloccata(f))
        self.assertNotIn("scene", qualita.voce(f))
        qualita.accetta(f)
        self.assertFalse(qualita.bloccata(f))
        f.write_bytes(b"x" * 11)  # rifatto: l'accettazione non vale piu'
        self.assertIsNone(qualita.voce(f))
        qualita.salva(f, {"errore": "x"}, "non misurata")
        self.assertTrue(qualita.bloccata(f))
        qualita.togli(f)
        self.assertIsNone(qualita.voce(f))

    def test_elenco_degli_avvisi(self):
        """L'elenco da controllare vale per la cartella di destinazione, anche senza un'analisi aggiornata."""
        b, altra = self.dir / "B", self.dir / "Bis"
        for d in (b, altra):
            d.mkdir()
            (d / "Uno.mkv").write_bytes(b"x")
        cattiva = {"media": 93.0, "peggiore": 70.0, "istante": 75.0}
        for d in (b, altra):
            qualita.salva(d / "Uno.mkv", cattiva, qualita.SOTTO, origine=self.dir / "Uno.avi")
        v, = qualita.avvisi(b)
        self.assertEqual((v["file"], v["origine"]), (str(b / "Uno.mkv"), str(self.dir / "Uno.avi")))
        qualita.accetta(b / "Uno.mkv")
        self.assertEqual(qualita.avvisi(b), [])
        (altra / "Uno.mkv").unlink()  # tolto a mano: non c'e' piu' niente da controllare
        self.assertEqual(qualita.avvisi(altra), [])


class MisuraVera(Cartella):
    def clip(self, nome, *args, sorgente="testsrc2=s=640x360:r=25:d=10"):
        p = self.dir / nome
        ff("-f", "lavfi", "-i", sorgente, *args, p)
        return p

    def misura(self, out, src):
        return qualita.misura(out, src, core.probe(src), "", self.dir, "m")

    def test_misura_vera(self):
        a = self.clip("a.mkv", "-c:v", "libx264", "-crf", "12")
        self.assertGreater(self.misura(a, a)["peggiore"], 95)
        b = self.dir / "b.mkv"
        ff("-i", a, "-c:v", "libx264", "-crf", "45", b)
        m = self.misura(b, a)
        self.assertFalse(qualita.buona(m), m)
        self.assertEqual(list(self.dir.glob("*.json")), [])  # nessun residuo

    def test_conteggio_diverso(self):
        """Fotogrammi persi a metà: un confronto per numero darebbe un falso "rovinato"."""
        a = self.clip("a.mkv", "-c:v", "libx264", "-crf", "12")
        b = self.dir / "b.mkv"
        ff("-i", a, "-vf", "select='not(between(n,100,104))'", "-fps_mode", "passthrough", "-c:v", "libx264", "-crf", "12", b)
        m = self.misura(b, a)
        self.assertTrue("errore" in m or m["media"] > 90, m)

    def test_video_di_un_secondo(self):
        a = self.clip("a.mkv", "-c:v", "libx264", "-crf", "12", sorgente="testsrc2=s=320x240:r=25:d=1")
        self.assertGreater(self.misura(a, a)["media"], 90)

    def test_file_rotto(self):
        a = self.clip("a.mkv", "-c:v", "libx264")
        r = self.dir / "r.mkv"
        r.write_bytes(b"x")
        self.assertIn("errore", self.misura(r, a))


class Decisione(unittest.TestCase):
    """La decisione, con codifica e misura finte."""

    BUONA = {"media": 95.0, "peggiore": 90.0, "istante": 1.0, "scene": []}
    CATTIVA = {"media": 95.0, "peggiore": 70.0, "istante": 1.0, "scene": []}

    def prova(self, misure, scarti=(False, False), trovata=True, bloccato=False, hdr=False):
        self.codifiche, self.misurati = [], []
        misure, scarti = iter(misure), iter(scarti)

        def codifica(q):
            self.codifiche.append(q)
            return f"file{q}"

        def misura(p):
            self.misurati.append(p)
            return next(misure)
        return qualita.codifica_controllata(codifica, misura, lambda m, q: (q - 4, trovata), lambda p: next(scarti), 28, bloccato, hdr)

    def test_buona_subito(self):
        e = self.prova([self.BUONA])
        self.assertEqual((e.tenere, e.q, e.stato, e.tentativi, e.file), (True, 28, "ok", 1, "file28"))

    def test_poco_risparmio_non_si_misura(self):
        e = self.prova([], scarti=(True,))
        self.assertFalse(e.tenere)
        self.assertEqual(self.misurati, [])

    def test_rifatta_e_buona(self):
        e = self.prova([self.CATTIVA, self.BUONA])
        self.assertEqual((e.tenere, e.q, e.stato, e.tentativi, e.file), (True, 24, "ok", 2, "file24"))

    def test_ancora_cattiva_compatibile(self):
        e = self.prova([self.CATTIVA, self.CATTIVA])
        self.assertEqual((e.tenere, e.tentativi), (False, 2))

    def test_ancora_cattiva_incompatibile_tiene_la_migliore(self):
        e = self.prova([self.CATTIVA, {**self.CATTIVA, "peggiore": 75.0}], bloccato=True)
        self.assertEqual((e.tenere, e.q, e.stato, e.file), (True, 24, "sotto il limite", "file24"))
        e = self.prova([self.CATTIVA, {**self.CATTIVA, "peggiore": 60.0}], bloccato=True)
        self.assertEqual((e.q, e.file), (28, "file28"))

    def test_seconda_troppo_pesante(self):
        e = self.prova([self.CATTIVA], scarti=(False, True))
        self.assertEqual((e.tenere, len(self.misurati)), (False, 1))

    def test_nessuna_qualita_basta(self):
        e = self.prova([self.CATTIVA], trovata=False)
        self.assertEqual((e.tenere, e.tentativi), (False, 1))
        e = self.prova([self.CATTIVA, self.CATTIVA], trovata=False, bloccato=True)
        self.assertEqual((e.tenere, e.tentativi, e.stato), (True, 2, "sotto il limite"))

    def test_misura_in_errore(self):
        e = self.prova([{"errore": "x"}])
        self.assertEqual((e.tenere, e.stato, e.tentativi), (True, "non misurata", 1))

    def test_seconda_misura_in_errore(self):
        e = self.prova([self.CATTIVA, {"errore": "x"}])
        self.assertEqual((e.tenere, e.stato, e.q), (True, "non misurata", 24))

    def test_hdr_non_si_rifa(self):
        e = self.prova([self.CATTIVA], hdr=True)
        self.assertEqual((e.tenere, e.stato, e.tentativi), (True, "ok", 1))

    def test_conviene(self):
        r = {"video_kbps": 1000, "size": 1000 * 125 * 1000}  # tutto video, 1000 s
        self.assertFalse(qualita.conviene(960, r, 1000, 0.10))
        self.assertTrue(qualita.conviene(940, r, 1000, 0.10))
        self.assertTrue(qualita.conviene(960, {**r, "video_kbps": None}, 1000, 0.10))


class RicercaSulleScene(Cartella):
    def test_ricerca_con_scena_minima(self):
        prove = {q: {"q": q, "vmaf_mean": 99, "vmaf_clip_min": 99, "scena": 100 - q, "kbps": 1} for q in range(0, 40)}
        with mock.patch.object(core, "try_quality", lambda enc, q, *a, **k: prove[q]):
            self.assertEqual(core.search("nvenc", [], False, self.dir, None, {}, intervallo=(10, 27), scena_min=86), (14, True))
            self.assertEqual(core.search("nvenc", [], False, self.dir, None, {}, intervallo=(18, 27), scena_min=86), (18, False))


class CicloVero(Cartella):
    """convert.py su un video con una scena difficile fuori dagli spezzoni (che stanno al 20, 50 e 80%)."""

    BUIO = "eq=contrast=0.15:brightness=-0.3:enable='between(t,13,16)',noise=alls=8:allf=t:enable='between(t,13,16)'"  # scura con grana

    def setUp(self):
        super().setUp()
        import convert
        import registro
        self.convert = convert
        for ogg, nome, val in ((core, "STATE_DIR", self.dir / "stato"), (registro, "FILE", self.dir / "registro.csv"),
                               (core, "CLIP_SEC", 4), (core, "ENCODERS", {**core.ENCODERS, "nvenc": {"range": (6, 36), "label": "x"}}), (convert, "ENC_LABEL", {**convert.ENC_LABEL, "nvenc": "x265"})):
            p = mock.patch.object(ogg, nome, val)
            p.start()
            self.addCleanup(p.stop)
        (self.dir / "stato").mkdir()
        # la stessa logica, ma senza scheda video
        vere = core.video_args
        def veloce(enc, q, anime=False):
            args = vere("x265", q, anime)
            args[args.index("medium")] = "ultrafast"
            return args
        p = mock.patch.object(core, "video_args", veloce)
        p.start()
        self.addCleanup(p.stop)
        for nome in ("a", "b"):
            (self.dir / nome).mkdir()

    def lancia(self, *extra):
        import json
        args = ["convert.py", "--src", str(self.dir / "a"), "--dst", str(self.dir / "b"), "--parallel", "1", *extra]
        with mock.patch.object(sys, "argv", args):
            self.convert.main()
        st = json.loads((self.dir / "stato" / "convert_status.json").read_text(encoding="utf-8"))
        self.assertEqual(st["state"], "completato", st)
        return st["files"][0]

    def test_scena_difficile_ripresa_e_misura_mancante(self):
        src = self.dir / "a" / "v.avi"  # DivX: va convertito comunque
        ff("-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=40", "-vf", self.BUIO,
           "-c:v", "mpeg4", "-q:v", "2", src)
        f = self.lancia("--controllo")
        self.assertEqual(f["state"], "completato", f)
        out = self.dir / "b" / "v.mkv"
        self.assertTrue(out.exists())
        self.assertEqual([p.name for p in (self.dir / "b").iterdir()], ["v.mkv"])  # nessun candidato rimasto
        v = qualita.voce(out)
        self.assertEqual((f["vmaf"], f["scena"], f["qualita"]), (v["media"], v["peggiore"], v["stato"]))
        self.assertIn("rifatto per una scena difficile a 0:1", f["detail"])  # trovata fuori dagli spezzoni
        prima = out.stat().st_mtime_ns

        f = self.lancia("--controllo")  # ripresa: stesso punteggio, nessun lavoro
        self.assertEqual((f["state"], f["vmaf"], f["qualita"]), ("già presente", v["media"], v["stato"]))
        qualita.togli(out)
        f = self.lancia("--controllo")  # misura mancante: si misura senza rifare il file
        self.assertEqual((f["vmaf"], out.stat().st_mtime_ns), (v["media"], prima))
        self.assertIsNotNone(qualita.voce(out))

    def test_scena_impossibile(self):
        """Nessuna qualità basta: il DivX si tiene con l'avviso, un file già compatibile resta com'è (remux)."""
        ff("-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=40", "-vf", self.BUIO, "-c:v", "mpeg4", "-q:v", "2", self.dir / "a" / "v.avi")
        with mock.patch.object(core, "ENCODERS", {**core.ENCODERS, "nvenc": {"range": (22, 36), "label": "x"}}):
            f = self.lancia("--controllo")
        self.assertEqual((f["qualita"], f["q"]), ("sotto il limite", 22), f)
        self.assertTrue(qualita.bloccata(self.dir / "b" / "v.mkv"))
        self.assertIn("qualità sotto il limite a 0:1", f["detail"])
        self.assertEqual([p.name for p in (self.dir / "b").iterdir()], ["v.mkv"])

    def test_scena_impossibile_compatibile(self):
        ff("-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=40", "-vf", self.BUIO, "-c:v", "libx264", "-preset", "ultrafast", "-crf", "1",
           "-pix_fmt", "yuv420p", self.dir / "a" / "v.mp4")
        vera = self.convert.analyze_row  # il video di prova e' troppo piccolo per i 30 MB di risparmio minimo
        p = mock.patch.object(self.convert, "analyze_row", lambda *a: {**vera(*a), "action": "Ricodificare: forte risparmio"})
        p.start()
        self.addCleanup(p.stop)
        with mock.patch.object(core, "ENCODERS", {**core.ENCODERS, "nvenc": {"range": (22, 36), "label": "x"}}):
            f = self.lancia("--controllo", "--content", "live", "--min-saving", "-3")  # qui conta la qualità, non il peso
        self.assertIn("scena rovinata a 0:1", f["detail"])
        self.assertEqual((f["action"], f.get("qualita")), ("remux in MKV", None))
        self.assertTrue(core.probe(self.dir / "b" / "v.mkv")["format"]["tags"]["VIDEOOPTIMIZER"].startswith("remux"))
        f = self.lancia("--controllo", "--content", "live")  # ripresa: un remux non si misura
        self.assertEqual((f["state"], f.get("vmaf")), ("già presente", None))

    def test_un_guasto_non_ferma_la_coda(self):
        """Se il punteggio non si puo' salvare, il file va in errore e gli altri proseguono."""
        import json
        for n in "vz":
            ff("-f", "lavfi", "-i", "testsrc2=s=320x240:r=25:d=6", "-c:v", "mpeg4", "-q:v", "2", self.dir / "a" / f"{n}.avi")
        self.lancia()
        with mock.patch.object(qualita, "salva", side_effect=PermissionError("bloccato")):
            self.lancia("--controllo")
        st = json.loads((self.dir / "stato" / "convert_status.json").read_text(encoding="utf-8"))
        self.assertEqual([f["state"] for f in st["files"]], ["errore", "errore"])
        self.assertIn("errori: 2", st["message"])

    def test_senza_controllo(self):
        ff("-f", "lavfi", "-i", "testsrc2=s=320x240:r=25:d=6", "-c:v", "mpeg4", "-q:v", "2", self.dir / "a" / "v.avi")
        f = self.lancia()
        self.assertEqual((f["state"], f.get("vmaf")), ("completato", None))
        self.assertIsNone(qualita.voce(self.dir / "b" / "v.mkv"))


class RegistroNuovo(Cartella):
    def setUp(self):
        super().setUp()
        import registro
        self.reg = registro
        p = mock.patch.object(registro, "FILE", self.dir / "registro_conversioni.csv")
        p.start()
        self.addCleanup(p.stop)
        self.vecchie = [["2026-12-01 10:00:00", "ricodifica", f"D:\\V\\è; {k}.avi", "", "completato", "NVENC", "28", "10,0", "5,0", "5,0", "60",
                         "1400", "nota"] for k in range(3)]
        import csv
        with open(registro.FILE, "w", newline="", encoding="utf-8-sig") as f:
            csv.writer(f, delimiter=";").writerows([registro.COLUMNS[:13], *self.vecchie])

    def controlla(self, nuove):
        import csv
        with open(self.reg.FILE, encoding="utf-8-sig", newline="") as f:
            righe = list(csv.reader(f, delimiter=";"))
        self.assertEqual(righe[0], self.reg.COLUMNS)
        self.assertEqual({len(r) for r in righe}, {15})
        self.assertEqual([r[:13] for r in righe[1:4]], self.vecchie)
        self.assertEqual(len(righe), 4 + nuove)
        return self.reg.leggi()

    def test_colonne_nuove_senza_perdere_righe(self):
        self.assertTrue(self.reg.scrivi("ricodifica", "a", "b", "completato", vmaf=95.31, scena=88.0))
        r = self.controlla(1)[-1]
        self.assertEqual((r["VMAF medio"], r["Scena peggiore"]), ("95,3", "88,0"))
        self.assertTrue((self.dir / "data" / "registro_prima_1.6.csv").exists())

    def test_registro_aperto_in_excel(self):
        import os
        with mock.patch.object(os, "replace", side_effect=PermissionError):
            self.assertTrue(self.reg.scrivi("ricodifica", "a", "b", "completato", vmaf=95))
        self.assertEqual(len(self.reg.leggi()), 4)
        self.reg.scrivi("remux", "c", "d", "completato")
        self.assertEqual(self.controlla(2)[3]["VMAF medio"], "95,0")


class Sostituzione(Cartella):
    def test_il_file_con_avviso_resta_fuori(self):
        import ciclo
        import registro
        a, b = self.dir / "a", self.dir / "b"
        a.mkdir()
        b.mkdir()
        for n in ("buono", "brutto"):
            (a / f"{n}.avi").write_bytes(b"originale")
            (b / f"{n}.mkv").write_bytes(b"nuovo" + n.encode())
        an = {"src": str(a), "dst": str(b), "files": [
            {"rel": f"{n}.avi", "size": 9, "out_rel": f"{n}.mkv", "out_size": (b / f"{n}.mkv").stat().st_size, "out_check": "ok"} for n in ("buono", "brutto")]}
        qualita.salva(b / "brutto.mkv", {"media": 93, "peggiore": 60, "istante": 3}, qualita.SOTTO)
        qualita.salva(b / "buono.mkv", {"media": 96, "peggiore": 91, "istante": 3}, qualita.OK)
        self.assertEqual([f["rel"] for f in ciclo.da_sostituire(an)], ["buono.avi"])
        self.assertEqual([f["rel"] for f in ciclo.con_avviso(an)], ["brutto.avi"])
        with mock.patch.object(ciclo, "cestina", lambda p: Path(p).unlink()), mock.patch.object(ciclo, "FILE", self.dir / "analisi.json"), \
                mock.patch.object(registro, "FILE", self.dir / "r.csv"):
            ciclo.sostituisci(an)
            self.assertEqual(sorted(p.name for p in a.iterdir()), ["brutto.avi", "buono.mkv"])
            self.assertEqual([p.name for p in b.iterdir()], ["brutto.mkv"])
            self.assertEqual([k for k in qualita.carica() if "buono" in k], [])
            qualita.accetta(b / "brutto.mkv")
            self.assertEqual(ciclo.con_avviso(an), [])
            ciclo.sostituisci(an)
        self.assertEqual(sorted(p.name for p in a.iterdir()), ["brutto.mkv", "buono.mkv"])
        self.assertEqual(ciclo.da_sostituire({"dst": None, "files": [{"rel": "x"}]}), [])


class Revisione(Cartella):
    """Problemi trovati dalla revisione finale."""

    BRUTTA = {"media": 93.0, "peggiore": 60.0, "istante": 3.0}

    def coppia(self):
        a, b = self.dir / "a", self.dir / "b"
        a.mkdir()
        b.mkdir()
        (a / "x.avi").write_bytes(b"originale")
        (b / "x.mkv").write_bytes(b"nuovo")
        return a, b, {"src": str(a), "dst": str(b), "files": [{"rel": "x.avi", "size": 9, "category": "da ricodificare", "out_rel": "x.mkv",
                                                               "out_size": 5, "out_check": "ok"}]}

    def sostituisci(self, an):
        import ciclo
        import registro
        with mock.patch.object(ciclo, "cestina", lambda p: Path(p).unlink()), mock.patch.object(ciclo, "FILE", self.dir / "analisi.json"), \
                mock.patch.object(registro, "FILE", self.dir / "r.csv"):
            return ciclo.sostituisci(an)

    def test_divx_decodificato_sulla_cpu(self):  # NVDEC rovina alcuni Xvid (GMC, certi B-frame)
        self.assertFalse(core.gpu_decodable({"codec_name": "mpeg4", "pix_fmt": "yuv420p"}))
        self.assertTrue(core.gpu_decodable({"codec_name": "h264", "pix_fmt": "yuv420p"}))

    def test_file_rifatto_dopo_la_verifica(self):
        a, b, an = self.coppia()
        (b / "x.mkv").write_bytes(b"rifatto e brutto")
        qualita.salva(b / "x.mkv", self.BRUTTA, qualita.SOTTO)
        self.sostituisci(an)
        self.assertEqual((a / "x.avi").read_bytes(), b"originale")
        self.assertIn("cambiato dopo la verifica", an["files"][0]["out_check"])

    def test_archivio_illeggibile_ferma_la_sostituzione(self):
        import ciclo
        a, b, an = self.coppia()
        qualita.FILE.write_text("{rotto", encoding="utf-8")
        with self.assertRaises(OSError):
            ciclo.da_sostituire(an)
        with self.assertRaises(OSError):
            self.sostituisci(an)
        with self.assertRaises(OSError):  # e un punteggio nuovo non cancella gli altri
            qualita.salva(b / "x.mkv", self.BRUTTA, qualita.SOTTO)
        self.assertEqual(qualita.FILE.read_text(encoding="utf-8"), "{rotto")
        self.assertTrue((a / "x.avi").exists())

    def test_errore_di_conversione_non_passa_la_verifica(self):
        import ciclo
        a, b, an = self.coppia()
        ff("-f", "lavfi", "-i", "testsrc2=s=320x240:r=25:d=1", "-c:v", "libx265", "-x265-params", "log-level=error", b / "x.mkv")
        st = {"dst": str(b), "files": [{"name": "x.avi", "state": "errore", "detail": "punteggio non salvato"}]}
        with mock.patch.object(ciclo, "FILE", self.dir / "analisi.json"):
            ciclo.verifica_destinazione(an, b, st)
        self.assertTrue(an["files"][0]["out_check"].startswith("errore"), an["files"][0])

    def test_uno_o_due_fotogrammi_persi(self):
        a = self.dir / "a.mkv"
        ff("-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=10", "-c:v", "libx264", "-crf", "12", a)
        for n in (1, 2):
            b = self.dir / f"b{n}.mkv"
            ff("-i", a, "-vf", f"select='not(between(n,20,{19 + n}))'", "-fps_mode", "passthrough", "-c:v", "libx264", "-crf", "12", b)
            m = qualita.misura(b, a, core.probe(a), "", self.dir, "m")
            self.assertTrue(qualita.buona(m), m)

    def test_media_bassa_si_riprova_al_minimo(self):
        self.assertEqual(qualita.massimo({"media": 89.0}, 28, 18), 18)
        self.assertEqual(qualita.massimo({"media": 95.0}, 28, 18), 27)

    def test_seconda_codifica_fallita(self):
        def codifica(q):
            if q != 28:
                raise RuntimeError("fallita")
            return "file28"
        for bloccato in (True, False):
            e = qualita.codifica_controllata(codifica, lambda p: Decisione.CATTIVA, lambda m, q: (24, True), lambda p: False, 28, bloccato, False)
            self.assertEqual((e.tenere, e.file, e.stato), (bloccato, "file28", qualita.SOTTO))

    def test_registro_salvato_in_ansi(self):
        import registro
        with mock.patch.object(registro, "FILE", self.dir / "r.csv"):
            registro.FILE.write_bytes((";".join(registro.COLUMNS[:13]) + "\r\n" + ";".join(["è"] * 13) + "\r\n").encode("cp1252"))
            self.assertTrue(registro.scrivi("remux", "a", "b", "completato"))
            r = registro.leggi()
        self.assertEqual((len(r), r[0]["Note"]), (2, "è"))


if __name__ == "__main__":
    unittest.main()
