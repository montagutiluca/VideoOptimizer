"""La data di creazione originale resta nei metadati del file convertito.

Uso:  python -m unittest discover tests
"""
import datetime
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import core  # noqa: E402

VECCHIA = datetime.datetime(2009, 3, 4, 5, 6, 7, tzinfo=datetime.timezone.utc)


class DataOriginale(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)

    def crea(self, nome, tag=None, mtime=None):
        p = self.dir / nome
        subprocess.run([core.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=1", "-c:v", "mpeg4",
                        *(["-metadata", f"creation_time={tag}"] if tag else []), str(p)], check=True)
        if mtime:
            os.utime(p, (mtime.timestamp(),) * 2)
        return p

    def data(self, p):
        return {k.lower(): v for k, v in core.probe(p)["format"]["tags"].items()}.get("creation_time", "")[:19]

    def converti(self, src):
        """La data nei due modi di produrre il file: ricodifica e remux."""
        info, log = core.probe(src), self.dir / "log.txt"
        a, b = self.dir / "ricodifica.mkv", self.dir / "remux.mkv"
        core.full_encode(src, a, info, 30, "", log, enc="x265")
        core.remux(src, b, info, log)
        return self.data(a), self.data(b)

    def test_data_scritta_nel_file(self):
        src = self.crea("a.mp4", "2013-05-06T07:08:09Z", VECCHIA)
        self.assertEqual(self.converti(src), ("2013-05-06T07:08:09",) * 2)

    def test_avi_senza_data(self):  # vale la piu' vecchia tra creazione e modifica: una copia cambia solo la creazione
        self.assertEqual(self.converti(self.crea("a.avi", mtime=VECCHIA)), ("2009-03-04T05:06:07",) * 2)

    def test_data_non_credibile(self):
        for tag in ("1970-01-01T00:00:00Z", "2036-02-06T06:28:16Z", "1904-01-01T00:00:00Z", "boh"):
            src = self.crea("a.avi", mtime=VECCHIA)
            info = core.probe(src)
            info["format"]["tags"] = {"creation_time": tag}
            self.assertEqual(core.data_originale(src, info), "2009-03-04T05:06:07.000000Z", tag)

    def test_nessuna_data_credibile(self):
        finto = mock.Mock(st_mtime=0, st_birthtime=time.time() + 10 * 86400, st_ctime=0)
        with mock.patch.object(core, "esteso", lambda p: mock.Mock(stat=lambda: finto)):
            self.assertIsNone(core.data_originale("x.avi", {"format": {}}))


if __name__ == "__main__":
    unittest.main()
