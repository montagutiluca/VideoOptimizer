"""Elenco dei file non adatti al browser, immagini di dischi, analisi e verifica."""
import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import analyze  # noqa: E402
import ciclo  # noqa: E402
import core  # noqa: E402
import elenco_app  # noqa: E402
import i18n  # noqa: E402
import lista_browser  # noqa: E402
import scan_library  # noqa: E402


def clip(path, vcodec, acodec, *extra):
    subprocess.run([core.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=25:d=2", "-f", "lavfi",
                    "-i", "sine=d=2", "-c:v", vcodec, "-pix_fmt", "yuv420p", "-c:a", acodec, *extra, str(path)], check=True)


class Elenco(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.lib = self.dir / "Film"
        self.lib.mkdir()
        for m, k, v in ((scan_library, "DATA", self.dir), (scan_library, "DB_PATH", self.dir / "inventory.db"),
                        (analyze, "DB_PATH", self.dir / "inventory.db"), (lista_browser, "FILE", self.dir / "browser.csv"),
                        (ciclo, "FILE", self.dir / "analisi.json")):
            p = mock.patch.object(m, k, v)
            p.start()
            self.addCleanup(p.stop)

    def scansiona(self):
        cfg = {"libraries": [{"name": "Film", "path": str(self.lib), "content": "live"}], "video_extensions": [".mkv", ".avi"],
               "skip_dirs": [], "ffprobe": core.FFPROBE, "workers": 2}
        with mock.patch.object(scan_library, "load_config", lambda: cfg), mock.patch.object(sys, "argv", ["x"]), mock.patch("builtins.print"):
            scan_library.main()
            lista_browser.main()
        with open(self.dir / "browser.csv", encoding="utf-8-sig", newline="") as f:
            return {Path(r["Percorso"]).name: r for r in csv.DictReader(f, delimiter=";")}

    def test_elenco_e_dischi(self):
        clip(self.lib / "Buono.mkv", "libx264", "aac")
        clip(self.lib / "Muto.mkv", "libx264", "ac3")
        clip(self.lib / "Vecchio.avi", "mpeg4", "libmp3lame")
        (self.lib / "Disco.iso").write_bytes(b"x" * 10)
        r = self.scansiona()
        self.assertEqual({k: (v["Browser"], v["Motivo"]) for k, v in r.items()}, {
            "Muto.mkv": ("audio o contenitore", "audio ac3"),
            "Vecchio.avi": ("da ricodificare", "video MPEG-4 (DivX/Xvid), contenitore .avi"),
            "Disco.iso": ("da gestire a mano", "immagine di un disco")})
        self.assertEqual(len(analyze.load_all()), 3)  # i dischi non entrano nelle statistiche dei video
        (self.lib / "Disco.iso").unlink()
        self.assertNotIn("Disco.iso", self.scansiona())

    def test_elenco_per_l_app(self):
        clip(self.lib / "Buono.mkv", "libx264", "aac", "-map", "0:v", "-map", "1:a", "-map", "1:a",
             "-metadata:s:a:0", "language=ita", "-metadata:s:a:1", "language=eng")
        clip(self.lib / "Muto.mkv", "libx264", "ac3")
        (self.lib / "Disco.iso").write_bytes(b"x" * 10)
        self.scansiona()
        app = self.dir / "app"
        with mock.patch("builtins.print") as detto:
            elenco_app.main({"cartella_app": ""})        # non richiesto: non fa nulla
            elenco_app.main({"cartella_app": str(app)})  # cartella non raggiungibile: lo dice, senza errori
            self.assertIn("non raggiungibile", detto.call_args.args[0])
            app.mkdir()
            elenco_app.main({"cartella_app": str(app)})
        self.assertEqual([p.name for p in app.iterdir()], ["videooptimizer.csv"])
        with open(app / "videooptimizer.csv", encoding="utf-8-sig", newline="") as f:
            r = {Path(x["Percorso"]).name: (x["Motivo"], x["Audio"], x["Sottotitoli"]) for x in csv.DictReader(f, delimiter=";")}
        self.assertEqual(r, {"Buono.mkv": ("", "ita,eng", ""), "Muto.mkv": ("audio ac3", "und", ""),
                             "Disco.iso": ("immagine di un disco", "", "")})

    def test_analisi_e_verifica(self):
        clip(self.lib / "Muto.mkv", "libx264", "ac3")
        an = ciclo.analizza_origine(self.lib)
        f = an["files"][0]
        self.assertEqual((f["browser"], f["category"]), ("audio o contenitore", "remux in MKV"))
        dst = self.dir / "B"
        dst.mkdir()
        # Un risultato di una conversione precedente, ancora muto, non deve sostituire l'originale.
        clip(dst / "Muto.mkv", "libx264", "ac3")
        an = ciclo.verifica_destinazione(an, dst)
        self.assertFalse(an["verify_ok"])
        self.assertIn("browser", an["files"][0]["out_check"])
        clip(dst / "Muto.mkv", "libx264", "aac")
        self.assertTrue(ciclo.verifica_destinazione(an, dst)["verify_ok"])
        self.assertTrue(ciclo.attuale(an))
        self.assertFalse(ciclo.attuale({"src": "x", "files": []}))  # analisi di una versione precedente: si rifà


class Testi(unittest.TestCase):
    def test_tutti_i_testi_nuovi_sono_tradotti(self):
        for s in ("✓ Pronto", "→ Audio o contenitore", "✕ Da ricodificare", "? A mano", "Apri elenco browser (Excel)", "Lingua dei sottotitoli", "Leggi le prime battute"):
            self.assertIn(s, i18n.EN)

    def test_ogni_testo_dell_interfaccia_e_tradotto(self):
        import ast
        codice = (Path(i18n.__file__).parent / "VideoOptimizer.pyw").read_text(encoding="utf-8")
        testi = {n.args[0].value for n in ast.walk(ast.parse(codice)) if isinstance(n, ast.Call)
                 and getattr(n.func, "id", "") == "tr" and n.args and isinstance(n.args[0], ast.Constant)}
        self.assertEqual(sorted(t for t in testi if t and t not in i18n.EN), [])

    def test_le_note_sulla_qualita_sono_tradotte(self):
        prima = i18n.LANG
        self.addCleanup(i18n.set_lang, prima)
        i18n.set_lang("en")
        for it, en in (("controllo qualità", "quality check"),
                       ("ricodifica: scena difficile a 12:45 · NVENC q 24", "re-encoding: difficult scene at 12:45 · NVENC q 24"),
                       ("h264 SD · rifatto per una scena difficile a 1:05", "h264 SD · redone for a difficult scene at 1:05"),
                       ("qualità sotto il limite a 1:05", "quality below the limit at 1:05"),
                       ("scena rovinata a 1:05: codifica scartata", "damaged scene at 1:05: encode discarded"),
                       ("risparmio stimato sotto la soglia: non codificato", "estimated saving below the threshold: not encoded"),
                       ("qualità non misurata (misura non riuscita)", "quality not measured (measurement failed)"),
                       ("qualità non misurata (fotogrammi diversi dall'originale)", "quality not measured (frames differ from the original)")):
            self.assertEqual(i18n.tx(it), en)


if __name__ == "__main__":
    unittest.main()
