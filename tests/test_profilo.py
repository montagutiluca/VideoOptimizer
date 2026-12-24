"""Compatibilità TV e browser: regole di analisi, tracce audio e scelta tra codifica e originale.

Uso:  python -m unittest discover tests
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import analyze  # noqa: E402
import convert  # noqa: E402
import core  # noqa: E402

FILM = r"\\nas\Film\Azione\Prova.mkv"
ANIME = r"\\nas\Cartoni\Prova\Prova - 01.mkv"
LEGGERO, PESANTE = 100 * 2 ** 20, 2 ** 30   # dieci minuti: sotto e sopra la soglia di 30 MB e 10%


def video(codec="h264", **kw):
    return {"codec_type": "video", "codec_name": codec, "profile": "High", "pix_fmt": "yuv420p", "width": 1920,
            "height": 1080, "avg_frame_rate": "24/1", "level": 40, **kw}


def audio(codec="aac", lang="ita", default=0, title=None, ch=6):
    return {"codec_type": "audio", "codec_name": codec, "channels": ch, "bit_rate": "192000",
            "disposition": {"default": default}, "tags": {"language": lang, **({"title": title} if title else {})}}


def analizza(path=FILM, streams=(), size=LEGGERO, tag="", content="live", durata=600):
    info = {"format": {"duration": str(durata), "format_name": "x", "tags": {"VIDEOOPTIMIZER": tag} if tag else {}},
            "streams": list(streams)}
    return analyze.analyze_row(path, "", content, size, json.dumps(info), None)


class Decisioni(unittest.TestCase):
    """Tabella delle decisioni: prima la compatibilità, poi il peso."""

    def azione(self, *streams, **kw):
        return analizza(streams=streams, **kw)["action"]

    def test_video_incompatibile_si_ricodifica_anche_senza_risparmio(self):
        for a in ("aac", "ac3"):
            r = analizza(streams=[video("mpeg4"), audio(a)])
            self.assertLess(r["saving_bytes"], 30 * 2 ** 20)
            self.assertEqual(r["action"], "Ricodificare: incompatibile con il browser")
            self.assertTrue(r["video_blocked"])

    def test_solo_audio(self):
        self.assertEqual(self.azione(video(), audio("ac3")), "Solo audio/contenitore (remux)")

    def test_audio_e_risparmio_in_un_solo_passaggio(self):
        r = analizza(streams=[video(), audio("ac3")], size=PESANTE)
        self.assertTrue(r["action"].startswith("Ricodificare: forte risparmio"))
        self.assertFalse(r["video_blocked"])

    def test_solo_risparmio(self):
        self.assertTrue(self.azione(video(), audio(), size=PESANTE).startswith("Ricodificare"))

    def test_niente_da_fare(self):
        self.assertEqual(self.azione(video(), audio()), "Lasciare: gia' efficiente")

    def test_codec_datati_e_formati_che_il_browser_non_apre(self):
        for v in (video("msmpeg4v3"), video("mpeg2video"), video("wmv3"), video("vp6f"), video("vc1"),
                  video(profile="High 10", pix_fmt="yuv420p10le"), video(profile="High 4:4:4 Predictive", pix_fmt="yuv444p"),
                  video("hevc", profile="Rext", pix_fmt="yuv420p12le")):
            r = analizza(streams=[v, audio()])
            self.assertEqual((r["browser"], r["video_blocked"]), ("da ricodificare", True), v)
            self.assertTrue(r["action"].startswith("Ricodificare"), v)

    def test_hevc_main_e_main10_vanno_bene(self):
        for v in (video("hevc", profile="Main"), video("hevc", profile="Main 10", pix_fmt="yuv420p10le")):
            self.assertEqual(analizza(streams=[v, audio()])["browser"], "pronto")

    def test_gia_ottimizzati(self):
        tag = "nvenc q28 2026-12-20"
        hevc = video("hevc", profile="Main 10", pix_fmt="yuv420p10le")
        self.assertEqual(self.azione(hevc, audio(), tag=tag, size=PESANTE), "Lasciare: gia' ottimizzato")
        self.assertEqual(self.azione(hevc, audio("ac3"), tag=tag, size=PESANTE), "Solo audio/contenitore (remux)")
        # Un DivX solo messo in MKV ha l'etichetta, ma il browser non lo apre.
        self.assertTrue(self.azione(video("mpeg4"), audio(), tag="remux 2026-12-20").startswith("Ricodificare"))

    def test_contenitore(self):
        for ext, atteso in ((".mp4", "pronto"), (".mkv", "pronto"), (".avi", "audio o contenitore"), (".ts", "audio o contenitore")):
            r = analizza(FILM.replace(".mkv", ext), [video(), audio()])
            self.assertEqual(r["browser"], atteso, ext)
            self.assertEqual(r["action"].startswith("Solo audio"), atteso != "pronto", ext)

    def test_illeggibile_e_disco(self):
        r = analyze.analyze_row(FILM, "", "live", 1, None, "errore")
        self.assertEqual(r["browser"], "da gestire a mano")

    def test_anime_tutto_in_aac(self):
        self.assertEqual(self.azione(video(), audio("aac", "ita", 1), audio("ac3", "jpn"), path=ANIME, content="animation"), "Solo audio/contenitore (remux)")


class TracciaAscoltata(unittest.TestCase):
    """Il browser suona la prima traccia che conosce: deve essere nella lingua di quella predefinita."""

    def stato(self, *tracce, path=FILM):
        return analizza(path, [video(), *tracce])["browser"]

    def test_lingua(self):
        self.assertEqual(self.stato(audio("ac3", "ita", 1), audio("aac", "jpn")), "audio o contenitore")
        self.assertEqual(self.stato(audio("ac3", "ita", 1), audio("aac", "ita")), "pronto")
        self.assertEqual(self.stato(audio("ac3", "und", 1), audio("aac", "und")), "audio o contenitore")
        self.assertEqual(self.stato(audio("aac", "eng"), audio("aac", "ita", 1)), "audio o contenitore")
        self.assertEqual(self.stato(audio("aac", "ita", 1), audio("ac3", "eng")), "pronto")

    def test_commento_non_vale(self):
        self.assertEqual(self.stato(audio("ac3", "ita", 1), audio("aac", "ita", title="Commento del regista")), "audio o contenitore")

    def test_traccia_aggiunta_da_noi(self):
        self.assertEqual(self.stato(audio("aac", "und", title=analyze.TITOLO_BROWSER), audio("ac3", "und", 1)), "pronto")

    def test_senza_audio(self):
        self.assertEqual(self.stato(), "pronto")


class OgniLingua(unittest.TestCase):
    """Nel browser si sceglie la lingua: ognuna deve avere una traccia che si sente."""

    def test_lingue_mute(self):
        def mute(*t):
            return analyze.lingue_mute(list(t))
        self.assertEqual(mute(audio("ac3", "ita", 1), audio("dts", "eng"), audio("ac3", "eng")), ["ita", "eng"])
        self.assertEqual(mute(audio("aac", "ita", 1), audio("ac3", "ita"), audio("ac3", "eng")), ["eng"])
        self.assertEqual(mute(audio("aac", "ita", 1), audio("mp3", "eng")), [])
        # Il commento non è una lingua da ascoltare, e non rende sentibile la sua.
        self.assertEqual(mute(audio("aac", "ita", 1), audio("ac3", "eng", title="Commentary")), [])
        self.assertEqual(mute(audio("ac3", "ita", 1), audio("aac", "ita", title="Commento")), ["ita"])

    def test_la_seconda_lingua_muta_si_sistema_ma_il_file_si_vede_gia(self):
        r = analizza(streams=[video(), audio("aac", "ita", 1), audio("ac3", "eng")])
        self.assertEqual((r["browser"], r["action"], r["lingue_mute"]), ("pronto", "Solo audio/contenitore (remux)", ["eng"]))
        # Anche in un file già convertito con le regole di prima.
        self.assertEqual(analizza(streams=[video("hevc", profile="Main 10"), audio("aac", "ita", 0, analyze.TITOLO_BROWSER),
                                           audio("ac3", "ita", 1), audio("ac3", "eng")], tag="nvenc q28")["action"], "Solo audio/contenitore (remux)")

    def test_risultato_senza_una_lingua_non_e_valido(self):
        info = {"format": {"duration": "600"}, "streams": [video(), audio("aac", "ita", 1), audio("ac3", "eng")]}
        self.assertIn("eng", analyze.non_pronto(FILM, "live", info))


class ModoAudio(unittest.TestCase):
    def test_modo(self):
        self.assertEqual(analyze.audio_mode(ANIME, "animation"), "aac")
        self.assertEqual(analyze.audio_mode(FILM, "live"), "doppio")


class Tenere(unittest.TestCase):
    def test_soglia(self):
        self.assertTrue(convert.da_tenere(80, 100, 0.10, False))
        self.assertFalse(convert.da_tenere(95, 100, 0.10, False))
        # Incompatibile: il peso non conta, nemmeno se il file cresce.
        self.assertTrue(convert.da_tenere(95, 100, 0.10, True))
        self.assertTrue(convert.da_tenere(130, 100, 0.10, True))


class FileVeri(unittest.TestCase):
    """Remux e codifica con ffmpeg su clip generate."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def crea(self, nome, vcodec, *tracce):
        """tracce: (codec, lingua, predefinita)"""
        out = self.dir / nome
        cmd = [core.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=25:d=3"]
        for k in range(len(tracce)):
            cmd += ["-f", "lavfi", "-i", f"sine=f={440 * (k + 1)}:d=3"]
        cmd += ["-map", "0:v"] + [x for k in range(len(tracce)) for x in ("-map", f"{k + 1}:a")] + ["-c:v", vcodec, "-pix_fmt", "yuv420p"]
        for k, (codec, lang, default) in enumerate(tracce):
            cmd += [f"-c:a:{k}", codec, f"-ac:a:{k}", "6" if codec == "ac3" else "2", f"-metadata:s:a:{k}", f"language={lang}",
                    f"-metadata:s:a:{k}", "BPS=999000", f"-disposition:a:{k}", "default" if default else "0"]
        subprocess.run(cmd + [str(out)], check=True)
        return out, core.probe(out)

    def tracce(self, p):
        return [(s["codec_name"], s["channels"], s["tags"].get("language"), s["disposition"]["default"], s["tags"].get("title"))
                for s in core.probe(p)["streams"] if s["codec_type"] == "audio"]

    def stato(self, p):
        return analyze.analyze_row(FILM, "", "live", p.stat().st_size, json.dumps(core.probe(p)), None)

    def test_doppia_traccia(self):
        src, info = self.crea("doppia.mkv", "libx264", ("ac3", "ita", True), ("ac3", "eng", False))
        out = self.dir / "doppia_out.mkv"
        core.remux(src, out, info, self.dir / "log", audio="doppio")
        # Prima l'AAC per il browser; la predefinita resta l'originale, per la TV.
        # Un AAC per ogni lingua, così nel browser si può scegliere.
        self.assertEqual(self.tracce(out), [("aac", 2, "ita", 0, analyze.TITOLO_BROWSER), ("aac", 2, "eng", 0, analyze.TITOLO_BROWSER),
                                            ("ac3", 6, "ita", 1, None), ("ac3", 6, "eng", 0, None)])
        r = self.stato(out)
        self.assertEqual((r["browser"], r["action"]), ("pronto", "Lasciare: gia' ottimizzato"))
        self.assertLess(r["audio_kbps"], 2500)

    def test_la_lingua_giusta_anche_se_non_e_la_prima(self):
        src, info = self.crea("lingua.mkv", "libx264", ("aac", "eng", False), ("ac3", "ita", True))
        out = self.dir / "lingua_out.mkv"
        core.remux(src, out, info, self.dir / "log", audio="doppio")
        self.assertEqual([t[:4] for t in self.tracce(out)], [("aac", 2, "ita", 0), ("aac", 2, "eng", 0), ("ac3", 6, "ita", 1)])

    def test_manca_solo_la_seconda_lingua(self):
        src, info = self.crea("seconda.mkv", "libx264", ("aac", "ita", True), ("ac3", "eng", False))
        out = self.dir / "seconda_out.mkv"
        core.remux(src, out, info, self.dir / "log", audio="doppio")
        self.assertEqual([t[:4] for t in self.tracce(out)], [("aac", 2, "ita", 1), ("aac", 2, "eng", 0), ("ac3", 6, "eng", 0)])
        self.assertEqual(self.stato(out)["action"], "Lasciare: gia' ottimizzato")

    def test_gia_a_posto_non_si_raddoppia(self):
        src, info = self.crea("ok.mkv", "libx264", ("aac", "ita", True), ("ac3", "ita", False))
        out = self.dir / "ok_out.mkv"
        core.remux(src, out, info, self.dir / "log", audio="doppio")
        self.assertEqual([t[0] for t in self.tracce(out)], ["aac", "ac3"])

    def test_niente_doppione_se_l_originale_non_si_puo_copiare(self):
        # WMA stereo diventerebbe AAC comunque: ne basta una.
        src, info = self.crea("wma.mkv", "libx264", ("wmav2", "eng", True))
        out = self.dir / "wma_out.mkv"
        core.remux(src, out, info, self.dir / "log", audio="doppio")
        self.assertEqual([t[:4] for t in self.tracce(out)], [("aac", 2, "eng", 1)])
        self.assertEqual(self.stato(out)["browser"], "pronto")

    def test_solo_aac(self):
        src, info = self.crea("solo.mkv", "libx264", ("ac3", "ita", True), ("aac", "jpn", False))
        out = self.dir / "solo_out.mkv"
        core.remux(src, out, info, self.dir / "log", audio="aac")
        self.assertEqual([t[:4] for t in self.tracce(out)], [("aac", 2, "ita", 1), ("aac", 2, "jpn", 0)])
        self.assertEqual(self.stato(out)["browser"], "pronto")

    def test_codifica_di_un_divx(self):
        src, info = self.crea("divx.avi", "mpeg4", ("ac3", "ita", False))
        out = self.dir / "divx_out.mkv"
        core.full_encode(src, out, info, 24, "", self.dir / "log", enc="x265", audio="doppio")
        self.assertEqual([t[0] for t in self.tracce(out)], ["aac", "ac3"])
        self.assertEqual(self.stato(out)["browser"], "pronto")
        self.assertIsNone(analyze.non_pronto(out, "live", core.probe(out)))
        self.assertIsNotNone(analyze.non_pronto(src, "live", info))


class GiaPresente(unittest.TestCase):
    """Un file rimasto in destinazione vale solo se è leggibile e compatibile, altrimenti si rifà."""

    def test_si_salta_solo_se_va_bene(self):
        with tempfile.TemporaryDirectory() as d:
            def clip(nome, acodec):
                p = Path(d) / nome
                subprocess.run([core.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x240:d=1", "-f", "lavfi", "-i", "sine=d=1",
                                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", acodec, str(p)], check=True)
                return p
            self.assertTrue(convert.gia_valido(clip("a.mkv", "aac"), "live"))
            self.assertFalse(convert.gia_valido(clip("b.mkv", "ac3"), "live"))
            rotto = Path(d) / "c.mkv"
            rotto.write_bytes(b"x")
            self.assertFalse(convert.gia_valido(rotto, "live"))


if __name__ == "__main__":
    unittest.main()
