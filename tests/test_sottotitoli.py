"""Lingua dei sottotitoli indicata a mano, quando il file non la dice."""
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
import scan_library  # noqa: E402
import sottotitoli  # noqa: E402

SRT = "1\n00:00:00,100 --> 00:00:01,000\nBuongiorno a tutti\n\n2\n00:00:01,000 --> 00:00:01,900\n<i>Ciao</i>\n"


class Sottotitoli(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.lib = self.dir / "Film"
        self.lib.mkdir()
        for m, k, v in ((scan_library, "DATA", self.dir), (scan_library, "DB_PATH", self.dir / "inventory.db"),
                        (analyze, "DB_PATH", self.dir / "inventory.db"), (ciclo, "FILE", self.dir / "analisi.json"),
                        (sottotitoli, "FILE", self.dir / "lingue_sottotitoli.json")):
            p = mock.patch.object(m, k, v)
            p.start()
            self.addCleanup(p.stop)
        srt = self.dir / "s.srt"
        srt.write_text(SRT, encoding="utf-8")
        self.file = self.lib / "Prova.mkv"
        subprocess.run([core.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x240:d=2", "-f", "lavfi", "-i", "sine=d=2",
                        "-i", str(srt), "-map", "0:v", "-map", "1:a", "-map", "2:s", "-map", "2:s", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-c:a", "ac3", "-c:s", "srt", "-metadata:s:s:0", "language=eng", str(self.file)], check=True)

    def scansiona(self):
        cfg = {"libraries": [{"name": "Film", "path": str(self.lib), "content": "live"}], "video_extensions": [".mkv"],
               "skip_dirs": [], "ffprobe": core.FFPROBE, "workers": 2}
        with mock.patch.object(scan_library, "load_config", lambda: cfg), mock.patch.object(sys, "argv", ["x"]), mock.patch("builtins.print"):
            scan_library.main()

    def riga_app(self):
        app = self.dir / "app"
        app.mkdir(exist_ok=True)
        with mock.patch("builtins.print"):
            elenco_app.main({"cartella_app": str(app)})
        with open(app / "videooptimizer.csv", encoding="utf-8-sig", newline="") as f:
            r = next(csv.DictReader(f, delimiter=";"))
        return r["Sottotitoli"], r["Lingue indicate"]

    def test_dalla_scansione_all_app_e_alla_conversione(self):
        self.scansiona()
        t = sottotitoli.da_inventario()
        self.assertEqual([(Path(x["percorso"]).name, x["indice"], x["codec"], x["lingua"]) for x in t], [("Prova.mkv", 1, "subrip", "")])
        self.assertEqual(self.riga_app(), ("eng,und", ""))
        sottotitoli.indica(t, "ita")
        self.assertEqual(sottotitoli.da_inventario()[0]["lingua"], "ita")  # resta nell'elenco, per poterla cambiare
        self.assertEqual(self.riga_app(), ("eng,ita", "1:ita"))
        # Se il file cambia nome o cartella la scelta resta.
        self.file = self.file.rename(self.lib / "Altro nome.mkv")
        self.scansiona()
        self.assertEqual(self.riga_app(), ("eng,ita", "1:ita"))
        # Con la conversione la lingua finisce nel file nuovo; l'originale non si tocca.
        info = sottotitoli.completa(core.probe(self.file))
        out = self.dir / "out.mkv"
        core.remux(self.file, out, info, self.dir / "log")
        lingue = [(s.get("tags") or {}).get("language") for s in core.probe(out)["streams"] if s["codec_type"] == "subtitle"]
        self.assertEqual(lingue, ["eng", "ita"])
        self.assertEqual(sottotitoli.senza_lingua(core.probe(out)), [])
        # Si può tornare indietro.
        sottotitoli.indica(sottotitoli.da_inventario(), "")
        self.assertEqual(self.riga_app(), ("eng,und", ""))

    def test_analisi_di_una_cartella(self):
        an = ciclo.analizza_origine(self.lib)
        t = sottotitoli.da_analisi(an)
        self.assertEqual([(Path(x["percorso"]).name, x["indice"]) for x in t], [("Prova.mkv", 1)])
        self.assertEqual(sottotitoli.da_analisi({}), [])

    def test_prime_righe(self):
        self.assertEqual(sottotitoli.prime_righe(self.file, 1), ["Buongiorno a tutti", "Ciao"])

    def test_un_elenco_rovinato_non_ferma_nulla(self):
        sottotitoli.FILE.write_text("{rotto", encoding="utf-8")
        self.assertEqual(len(sottotitoli.senza_lingua(core.probe(self.file))), 1)


if __name__ == "__main__":
    unittest.main()
