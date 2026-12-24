"""Genera report.html e data/inventario.csv a partire da data/inventory.db.

Uso:  python build_report.py
"""
import csv
import datetime as dt
import html
import json
from collections import Counter, defaultdict
from pathlib import Path

import settings
from analyze import TV_NAME, load_all, load_dischi

ROOT = Path(__file__).resolve().parent
GB = 1024 ** 3
TB = 1024 ** 4

FAMILIES = ["H.264", "HEVC", "MPEG-4 (DivX/Xvid)", "MPEG-2", "VC-1 / WMV", "AV1", "VP9", "Altro"]
ACTIONS = [
    ("Ricodificare: incompatibile con la TV", "critical"),
    ("Ricodificare: incompatibile con il browser", "s2"),
    ("Ricodificare: forte risparmio", "s1"),
    ("Ricodificare: risparmio medio", "s3"),
    ("Solo audio/contenitore (remux)", "s7"),
    ("Lasciare: Dolby Vision (da gestire a parte)", "s5"),
    ("Lasciare: gia' efficiente", "neutral"),
    ("Da controllare (illeggibile)", "serious"),
    ("Da controllare (nessuna traccia video)", "serious"),
]
LIB_ORDER = ["Anime e cartoni", "Film", "Serie TV", "Da ordinare"]


def e(s):
    return html.escape(str(s), quote=True)


def fmt_size(b):
    if b >= TB:
        s = f"{b / TB:.2f} TB"
    elif b >= GB:
        s = f"{b / GB:.1f} GB"
    else:
        s = f"{b / 1024**2:.0f} MB"
    return s.replace(".", ",")


def fmt_time(hours):
    if hours < 48:
        return f"~{hours:.0f} ore"
    return f"~{hours / 24:.0f} giorni"


def fmt_int(n):
    return f"{n:,}".replace(",", ".")


def pct(a, b):
    return f"{(100 * a / b):.0f}%" if b else "0%"


def stacked_rows(groups, keys, colors, value_fmt=fmt_size):
    """Barre orizzontali in pila (una riga per gruppo), larghezza relativa al massimo."""
    mx = max((sum(v.values()) for v in groups.values()), default=1) or 1
    out = []
    for name, parts in groups.items():
        tot = sum(parts.values())
        segs = []
        for k in keys:
            val = parts.get(k, 0)
            if val <= 0:
                continue
            w = 100 * val / mx
            tip = f"{name} · {k}: {value_fmt(val)} ({pct(val, tot)})"
            segs.append(f'<span class="seg" style="width:{w:.3f}%;background:var(--{colors[k]})" data-tip="{e(tip)}"></span>')
        out.append(
            f'<div class="brow"><div class="blabel">{e(name)}</div>'
            f'<div class="btrack">{"".join(segs)}</div><div class="bval">{value_fmt(tot)}</div></div>'
        )
    return "\n".join(out)


def legend(keys, colors):
    return '<div class="legend">' + "".join(
        f'<span><i style="background:var(--{colors[k]})"></i>{e(k)}</span>' for k in keys) + "</div>"


def main():
    rows = load_all()
    ok_rows = [r for r in rows if r.get("vcodec")]
    total_size = sum(r["size"] for r in rows)
    total_hours = sum(r.get("duration", 0) for r in ok_rows) / 3600
    total_saving = sum(r.get("saving_bytes", 0) for r in ok_rows)
    audio_saving = sum(r.get("audio_saving_bytes", 0) for r in ok_rows)
    to_encode = [r for r in ok_rows if r["action"].startswith("Ricodificare")]
    incompatible = [r for r in ok_rows if r["status"] == "Non compatibile"]
    enc_saving = sum(r["saving_bytes"] for r in to_encode)
    enc_nvenc_h = sum(r["nvenc_hours"] for r in to_encode)
    enc_x265_h = sum(r["x265_hours"] for r in to_encode)

    # ---- per libreria
    libs = sorted({r["library"] for r in rows}, key=lambda n: LIB_ORDER.index(n) if n in LIB_ORDER else 99)
    lib_stats = []
    for lib in libs:
        rr = [r for r in rows if r["library"] == lib]
        enc = [r for r in rr if r.get("action", "").startswith("Ricodificare")]
        lib_stats.append(dict(
            name=lib, n=len(rr), size=sum(r["size"] for r in rr),
            hours=sum(r.get("duration", 0) for r in rr) / 3600,
            saving=sum(r["saving_bytes"] for r in enc),
            n_enc=len(enc),
            incompat=sum(1 for r in rr if r.get("status") == "Non compatibile"),
        ))

    fam_colors = {k: f"s{i + 1}" for i, k in enumerate(FAMILIES[:-1])}
    fam_colors["Altro"] = "neutral"
    codec_groups = {lib: Counter() for lib in libs}
    for r in ok_rows:
        codec_groups[r["library"]][r["vfamily"]] += r["size"]
    fams_present = [f for f in FAMILIES if any(g.get(f) for g in codec_groups.values())]

    res_keys = [k for k in ["4K", "1440p", "1080p", "720p", "SD"] if any(r.get("res") == k for r in ok_rows)]
    res_colors = {"4K": "q5", "1440p": "q4", "1080p": "q3", "720p": "q2", "SD": "q1"}
    res_groups = {lib: Counter() for lib in libs}
    for r in ok_rows:
        res_groups[r["library"]][r["res"]] += r["size"]

    act_colors = dict(ACTIONS)
    act_keys = [a for a, _ in ACTIONS if any(r["action"] == a for r in rows)]
    act_groups = {lib: Counter() for lib in libs}
    for r in rows:
        act_groups[r["library"]][r["action"]] += r["size"]

    # ---- visione dal browser
    brw_states = ("pronto", "audio o contenitore", "da ricodificare", "da gestire a mano")
    brw = {lib: Counter() for lib in libs}
    for r in rows:
        brw[r["library"]][r["browser"]] += 1
    for _, lib, _ in load_dischi():
        brw.setdefault(lib, Counter())["da gestire a mano"] += 1
    browser_table = "\n".join(f"<tr><td>{e(lib)}</td>" + "".join(f"<td class=n>{fmt_int(cnt[k])}</td>" for k in brw_states) + "</tr>"
                              for lib, cnt in brw.items())

    # ---- problemi di compatibilita'
    issue_count, issue_size = Counter(), Counter()
    warn_count, warn_size = Counter(), Counter()
    for r in ok_rows:
        for i in r["issues"]:
            issue_count[i] += 1
            issue_size[i] += r["size"]
        for w in r.get("warnings", []):
            warn_count[w] += 1
            warn_size[w] += r["size"]
    status_count = Counter(r["status"] for r in rows)

    # ---- curiosita' utili
    hi10p = sum(1 for r in ok_rows if r["vcodec"] == "h264" and r["bitdepth"] > 8)
    hdr_n = sum(1 for r in ok_rows if r["hdr"])
    dv_n = sum(1 for r in ok_rows if r["hdr"].startswith("Dolby"))
    lossless_n = sum(1 for r in ok_rows if r["lossless_audio"])
    multi_audio = sum(1 for r in ok_rows if r["audio_tracks"] >= 3)
    errors = [r for r in rows if not r.get("vcodec")]

    top = sorted(to_encode, key=lambda r: r["saving_bytes"], reverse=True)[:300]

    # ---- CSV completo
    csv_path = ROOT / "data" / "inventario.csv"
    cols = ["library", "path", "size", "duration", "container", "vcodec", "profile", "width", "height", "res",
            "bitdepth", "fps", "hdr", "video_kbps", "audio_kbps", "overall_kbps", "audio", "subs", "status",
            "issues", "warnings", "action", "target_kbps", "saving_bytes", "audio_saving_bytes", "error", "browser", "browser_why"]
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        wr = csv.writer(f, delimiter=";")
        wr.writerow(cols)
        for r in sorted(rows, key=lambda r: (r["library"], r["path"])):
            wr.writerow([" | ".join(r.get(c) or []) if c in ("issues", "warnings", "browser_why") else r.get(c, "") for c in cols])

    now = dt.datetime.now().strftime("%d/%m/%Y %H:%M")
    cfg = settings.load_config()
    paths_txt = "percorsi: " + ", ".join(f"{lib['name']} ({lib['path']})" for lib in cfg["libraries"])

    lib_table = "\n".join(
        f"<tr><td>{e(s['name'])}</td><td class=n>{fmt_int(s['n'])}</td><td class=n>{fmt_size(s['size'])}</td>"
        f"<td class=n>{fmt_int(round(s['hours']))}</td><td class=n>{fmt_int(s['n_enc'])}</td>"
        f"<td class=n>{fmt_size(s['saving'])}</td><td class=n>{pct(s['saving'], s['size'])}</td>"
        f"<td class=n>{fmt_int(s['incompat'])}</td></tr>" for s in lib_stats)

    def issue_table(cnt, size):
        return "\n".join(f"<tr><td>{e(k)}</td><td class=n>{fmt_int(v)}</td><td class=n>{fmt_size(size[k])}</td></tr>"
                         for k, v in cnt.most_common())

    top_rows = "\n".join(
        f"<tr><td>{e(r['library'])}</td><td class=path title=\"{e(r['path'])}\">{e(Path(r['path']).name)}</td>"
        f"<td>{e(r['vcodec'])}{' 10bit' if r['bitdepth'] > 8 else ''}</td><td>{e(r['res'])}</td>"
        f"<td class=n data-v=\"{r['video_kbps']}\">{fmt_int(r['video_kbps'])}</td>"
        f"<td class=n data-v=\"{r['size']}\">{fmt_size(r['size'])}</td>"
        f"<td class=n data-v=\"{r['saving_bytes']}\">{fmt_size(r['saving_bytes'])}</td>"
        f"<td>{e(r['action'].replace('Ricodificare: ', ''))}</td></tr>" for r in top)

    err_rows = "\n".join(f"<tr><td>{e(r['library'])}</td><td class=path>{e(r['path'])}</td><td>{e(((r.get('issues') or [''])[0]).strip().splitlines()[-1].split(': ')[-1][:160])}</td></tr>"
                         for r in errors[:200])

    page = TEMPLATE.format(
        now=now, tv=e(TV_NAME), paths_txt=e(paths_txt),
        n_files=fmt_int(len(rows)), total_size=fmt_size(total_size), total_hours=fmt_int(round(total_hours)),
        saving=fmt_size(enc_saving), saving_pct=pct(enc_saving, total_size),
        n_enc=fmt_int(len(to_encode)), n_incompat=fmt_int(len(incompatible)),
        audio_saving=fmt_size(audio_saving), lossless_n=fmt_int(lossless_n),
        nvenc_h=fmt_int(round(enc_nvenc_h)), x265_h=fmt_int(round(enc_x265_h)),
        nvenc_d=fmt_time(enc_nvenc_h), x265_d=fmt_time(enc_x265_h),
        lib_table=lib_table, browser_table=browser_table,
        codec_legend=legend(fams_present, fam_colors), codec_bars=stacked_rows(codec_groups, fams_present, fam_colors),
        res_legend=legend(res_keys, res_colors), res_bars=stacked_rows(res_groups, res_keys, res_colors),
        act_legend=legend(act_keys, act_colors), act_bars=stacked_rows(act_groups, act_keys, act_colors),
        st_ok=fmt_int(status_count.get("Compatibile", 0)), st_warn=fmt_int(status_count.get("Con riserve", 0)),
        st_no=fmt_int(status_count.get("Non compatibile", 0)), st_err=fmt_int(status_count.get("Errore lettura", 0)),
        issue_rows=issue_table(issue_count, issue_size) or "<tr><td colspan=3>Nessuno</td></tr>",
        warn_rows=issue_table(warn_count, warn_size) or "<tr><td colspan=3>Nessuna</td></tr>",
        hi10p=fmt_int(hi10p), hdr_n=fmt_int(hdr_n), dv_n=fmt_int(dv_n), multi_audio=fmt_int(multi_audio),
        top_rows=top_rows, n_top=len(top), err_rows=err_rows or "<tr><td colspan=3>Nessuno</td></tr>",
        n_err=fmt_int(len(errors)),
    )
    (ROOT / "report.html").write_text(page, encoding="utf-8")
    print(f"Report: {ROOT / 'report.html'}  ({len(rows)} file)")
    print(f"CSV:    {csv_path}")


TEMPLATE = """<!DOCTYPE html>
<html lang="it"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Report archivio video</title>
<style>
:root {{
  color-scheme: light;
  --page:#f9f9f9; --surface:#ffffff; --ink:#191919; --ink2:#666666; --grid:#e7e7e7; --axis:#c2c2c2;
  --border:rgba(11,11,11,0.10);
  --s1:#257de0; --s2:#f47230; --s3:#00b894; --s4:#f2a600; --s5:#ee7fac; --s6:#008a17; --s7:#6a4ce2; --s8:#ec4647;
  --neutral:#b5b5b5; --critical:#dc3c3d; --serious:#f18a59; --good:#0aac23; --warning:#fbb315;
  --q1:#84b9f3; --q2:#519ced; --q3:#2370cd; --q4:#1757ac; --q5:#0e3d7e;
}}
@media (prefers-color-scheme: dark) {{
  :root {{
    color-scheme: dark;
    --page:#0b0b0b; --surface:#191919; --ink:#efefef; --ink2:#9c9c9c; --grid:#303030; --axis:#474747;
    --border:rgba(255,255,255,0.10);
    --s1:#338ced; --s2:#e76624; --s3:#00a888; --s4:#d28e05; --s5:#e24d8b; --s6:#0aac23; --s7:#9887ef; --s8:#eb6263;
    --neutral:#5e5e5e; --q1:#1757ac; --q2:#338ced; --q3:#84b9f3; --q4:#b6d5f8; --q5:#e3effd;
  }}
}}
* {{ box-sizing:border-box; }}
body {{ margin:0; background:var(--page); color:var(--ink); font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif; }}
main {{ max-width:1180px; margin:0 auto; padding:32px 24px 64px; }}
h1 {{ font-size:28px; margin:0 0 4px; }}
h2 {{ font-size:20px; margin:40px 0 12px; }}
h3 {{ font-size:16px; margin:20px 0 8px; }}
.sub {{ color:var(--ink2); margin:0 0 24px; }}
.card {{ background:var(--surface); border:1px solid var(--border); border-radius:12px; padding:20px; margin:12px 0; }}
.tiles {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(200px,1fr)); gap:12px; }}
.tile {{ background:var(--surface); border:1px solid var(--border); border-radius:12px; padding:16px 18px; }}
.tile .k {{ color:var(--ink2); font-size:13px; }}
.tile .v {{ font-size:30px; font-weight:650; margin:2px 0; }}
.tile .d {{ color:var(--ink2); font-size:13px; }}
table {{ width:100%; border-collapse:collapse; font-size:14px; }}
th, td {{ text-align:left; padding:7px 8px; border-bottom:1px solid var(--grid); vertical-align:top; }}
th {{ color:var(--ink2); font-weight:600; font-size:13px; }}
td.n, th.n {{ text-align:right; font-variant-numeric:tabular-nums; white-space:nowrap; }}
td.path {{ max-width:420px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
th.sort {{ cursor:pointer; }} th.sort:hover {{ color:var(--ink); }}
.legend {{ display:flex; flex-wrap:wrap; gap:6px 16px; color:var(--ink2); font-size:13px; margin:0 0 12px; }}
.legend i {{ display:inline-block; width:10px; height:10px; border-radius:3px; margin-right:6px; vertical-align:-1px; }}
.brow {{ display:grid; grid-template-columns:150px 1fr 90px; align-items:center; gap:12px; margin:8px 0; }}
.blabel {{ font-size:14px; }}
.bval {{ text-align:right; font-variant-numeric:tabular-nums; color:var(--ink2); font-size:13px; }}
.btrack {{ display:flex; gap:2px; height:22px; }}
.seg {{ display:block; height:100%; min-width:2px; }}
.seg:first-child {{ border-radius:4px 0 0 4px; }} .seg:last-child {{ border-radius:0 4px 4px 0; }}
.seg:only-child {{ border-radius:4px; }}
.seg:hover {{ filter:brightness(1.12); outline:2px solid var(--ink); outline-offset:1px; }}
#tip {{ position:fixed; pointer-events:none; background:var(--ink); color:var(--surface); padding:6px 10px; border-radius:6px;
        font-size:13px; display:none; z-index:10; max-width:360px; }}
.cols {{ display:grid; grid-template-columns:1fr 1fr; gap:16px; }}
@media (max-width:820px) {{ .cols {{ grid-template-columns:1fr; }} .brow {{ grid-template-columns:100px 1fr 70px; }} }}
.badge {{ display:inline-flex; align-items:center; gap:6px; font-weight:600; }}
.dot {{ width:9px; height:9px; border-radius:50%; display:inline-block; }}
.yes {{ color:var(--ink); }} .note {{ color:var(--ink2); font-size:13px; }}
ul {{ padding-left:20px; }} li {{ margin:4px 0; }}
code {{ background:var(--grid); padding:1px 5px; border-radius:4px; font-size:13px; }}
.scroll {{ max-height:620px; overflow:auto; }}
</style></head>
<body><main>
<h1>Report archivio video</h1>
<p class="sub">Scansione del {now} · {paths_txt} · stime indicative, da confermare con prove VMAF</p>

<div class="tiles">
  <div class="tile"><div class="k">Archivio analizzato</div><div class="v">{total_size}</div><div class="d">{n_files} file · {total_hours} ore di video</div></div>
  <div class="tile"><div class="k">Risparmio stimato (video → HEVC 10 bit)</div><div class="v">{saving}</div><div class="d">{saving_pct} dell'archivio, ricodificando {n_enc} file</div></div>
  <div class="tile"><div class="k">File non riproducibili dalla TV</div><div class="v">{n_incompat}</div><div class="d">senza transcodifica, che il NAS non sa fare</div></div>
  <div class="tile"><div class="k">Tempo di ricodifica stimato</div><div class="v">{nvenc_d}</div><div class="d">con NVENC · {x265_d} con la sola CPU (x265)</div></div>
</div>

<h2>Per libreria</h2>
<div class="card"><table>
<tr><th>Libreria</th><th class=n>File</th><th class=n>Spazio</th><th class=n>Ore</th><th class=n>Da ricodificare</th><th class=n>Risparmio stimato</th><th class=n>%</th><th class=n>Non compatibili</th></tr>
{lib_table}
</table></div>

<h2>Come è occupato lo spazio</h2>
<div class="card"><h3>Per codec video</h3>{codec_legend}{codec_bars}</div>
<div class="card"><h3>Per risoluzione</h3>{res_legend}{res_bars}</div>
<div class="card"><h3>Per azione consigliata</h3>{act_legend}{act_bars}
<p class="note">"Lasciare: già efficiente" vuol dire che ricodificare farebbe risparmiare meno del 10% (o meno di 30 MB): non vale la perdita di qualità.</p></div>

<h2>La TV e il NAS: cosa vuol dire per il formato di destinazione</h2>
<div class="cols">
<div class="card"><h3>{tv}</h3>
<ul>
<li><b>AV1: non supportato.</b> La decodifica AV1 sui TV Samsung arriva con i modelli 2020.</li>
<li><b>HEVC (H.265) Main e Main 10: sì</b>, fino al 4K (livello 5.1), ma <b>solo in MKV, MP4 o TS</b>.</li>
<li><b>H.264: sì</b> fino al 4K a 30 fps, <b>ma solo 8 bit</b>. L'H.264 10 bit (Hi10P), comune negli anime "fansub", non è supportato.</li>
<li>VP9 sì (in WebM). DivX/Xvid, MPEG-2 e VC-1 sì, ma sono codec inefficienti.</li>
<li>HDR10: sì. Dolby Vision: no (Samsung non lo supporta). HLG: non documentato per il 2016.</li>
<li>Audio: AC-3, E-AC-3 (5.1), AAC, MP3, DTS (core) sì. <b>Dolby TrueHD no</b>; FLAC e Opus non sono elencati.</li>
</ul>
<p class="note">Fonte: <a href="https://developer.samsung.com/smarttv/develop/specifications/media-specifications/2016-tv-video-specifications.html">Samsung Developers, 2016 TV Video Specifications</a> (gruppo 16TV_PREMIUM).</p>
</div>
<div class="card"><h3>NAS senza transcodifica (CPU ARM)</h3>
<ul>
<li><b>Niente transcodifica hardware</b>: la CPU ARM non ha un motore video utilizzabile da Plex/Jellyfin.</li>
<li>La transcodifica software regge al massimo qualche flusso SD; <b>1080p e 4K non sono realisticamente transcodificabili</b>.</li>
<li>Va benissimo per servire i file in <b>riproduzione diretta</b> (Direct Play / DLNA / SMB): lì il lavoro lo fa la TV.</li>
<li>Conviene usarlo solo come archivio e server leggero: la conversione va fatta sul PC.</li>
</ul></div>
</div>
<div class="card">
<h3>Conclusione: formato di destinazione consigliato</h3>
<p>Dato che la TV non decodifica AV1 e il NAS non può transcodificare, ogni file deve essere <b>già riproducibile così com'è</b>. Il formato migliore oggi è:</p>
<ul>
<li><b>Video: HEVC Main 10 (10 bit)</b>, qualità calibrata con VMAF; per gli anime le impostazioni "animazione".</li>
<li><b>Contenitore: MKV.</b></li>
<li><b>Audio: tenere AC-3 / E-AC-3 / AAC / DTS così come sono</b>; le tracce TrueHD vanno convertite (E-AC-3 640 kbps) o affiancate da una traccia compatibile.</li>
<li><b>Sottotitoli</b>: tenere gli SRT; per PGS/VobSub e ASS aggiungere una versione SRT se servono sulla TV.</li>
</ul>
<p class="note">Se in futuro aggiungi un lettore recente (es. Google TV Streamer, Fire TV 4K Max, Apple TV 4K del 2022 in poi), AV1 diventerebbe un'opzione e farebbe risparmiare un altro 20-30%. Rimanere su HEVC adesso non preclude nulla.</p>
</div>

<h2>Visione dal browser</h2>
<div class="card"><p class="note">Numero di file. Il browser non transcodifica: apre H.264 a 8 bit e HEVC in MKV o MP4 e sente AAC e MP3.
"Audio o contenitore" si sistema senza ricodificare le immagini. L'elenco completo è in <code>data/browser.csv</code>.</p>
<table><tr><th>Libreria</th><th class=n>Pronti</th><th class=n>Audio o contenitore</th><th class=n>Da ricodificare</th><th class=n>A mano</th></tr>
{browser_table}</table></div>

<h2>Compatibilità con la TV</h2>
<div class="tiles">
  <div class="tile"><div class="k"><span class="dot" style="background:var(--good)"></span> Compatibili</div><div class="v">{st_ok}</div></div>
  <div class="tile"><div class="k"><span class="dot" style="background:var(--warning)"></span> Con riserve</div><div class="v">{st_warn}</div><div class="d">partono, ma con un limite (audio, sottotitoli…)</div></div>
  <div class="tile"><div class="k"><span class="dot" style="background:var(--critical)"></span> Non compatibili</div><div class="v">{st_no}</div></div>
  <div class="tile"><div class="k"><span class="dot" style="background:var(--serious)"></span> Illeggibili</div><div class="v">{st_err}</div></div>
</div>
<div class="cols">
<div class="card"><h3>Problemi bloccanti</h3><table><tr><th>Problema</th><th class=n>File</th><th class=n>Spazio</th></tr>{issue_rows}</table></div>
<div class="card"><h3>Riserve</h3><table><tr><th>Riserva</th><th class=n>File</th><th class=n>Spazio</th></tr>{warn_rows}</table></div>
</div>
<div class="card"><h3>Altri numeri utili</h3><ul>
<li>File H.264 10 bit (Hi10P): <b>{hi10p}</b></li>
<li>File HDR: <b>{hdr_n}</b>, di cui Dolby Vision: <b>{dv_n}</b> (vanno gestiti a parte per non perdere i metadati)</li>
<li>File con audio lossless (TrueHD, DTS-HD MA, FLAC, PCM): <b>{lossless_n}</b>. Convertirlo in E-AC-3 640 kbps libererebbe altri <b>{audio_saving}</b> (non incluso nel risparmio stimato sopra).</li>
<li>File con 3 o più tracce audio: <b>{multi_audio}</b> (togliere le lingue inutili è un risparmio facile).</li>
</ul></div>

<h2>I {n_top} file con il maggior risparmio</h2>
<div class="card scroll"><table id="top">
<thead><tr><th class=sort>Libreria</th><th class=sort>File</th><th class=sort>Codec</th><th class=sort>Ris.</th><th class="n sort">Video kbps</th><th class="n sort">Dimensione</th><th class="n sort">Risparmio</th><th class=sort>Motivo</th></tr></thead>
<tbody>{top_rows}</tbody></table></div>
<p class="note">L'elenco completo di tutti i file è in <code>data\\inventario.csv</code> (apribile con Excel).</p>

<h2>File illeggibili ({n_err})</h2>
<div class="card scroll"><table><tr><th>Libreria</th><th>Percorso</th><th>Errore</th></tr>{err_rows}</table></div>

<h2>Come sono calcolate le stime</h2>
<div class="card note">
<p><b>Modello calibrato sui test di dicembre 2026</b> (30 file, NVENC HEVC 10 bit, VMAF ≥ 95). Il bitrate necessario dipende soprattutto dal tipo di contenuto e dalla risoluzione, poco da quello di partenza. Si esprime in bit per pixel: animazione ~0,027 in 720p/1080p e ~0,054 in SD; live action ~0,045 in 720p, ~0,038 in 1080p, ~0,080 in SD, ~0,024 in 4K; +15% per l'HDR.</p>
<p>Il risparmio è limitato dal codec di origine. Da H.264 il bitrate scende al massimo al 78% se la sorgente è già leggera; da Xvid/WMV al 60%; da MPEG-2 al 25%. Da HEVC con NVENC non si guadagna nulla: nel test, un film 1080p HDR è passato da 8,9 a 8,7 Mbps. Per questo i file HEVC sono indicati come "già efficienti".</p>
<p>Sul campione il modello stima 10,2 GB risparmiati contro 10,1 GB reali, con un errore medio di circa il 7% della dimensione per singolo file. L'audio resta invariato.</p>
<p>I tempi usano le velocità misurate sui file interi: con NVENC ~880 fps in SD, ~310 in 720p, ~145 in 1080p e ~35–45 in 4K.</p>
</div>
</main>
<div id="tip"></div>
<script>
const tip = document.getElementById('tip');
document.addEventListener('mousemove', ev => {{
  const t = ev.target.closest('[data-tip]');
  if (!t) {{ tip.style.display = 'none'; return; }}
  tip.textContent = t.dataset.tip; tip.style.display = 'block';
  const x = Math.min(ev.clientX + 14, window.innerWidth - tip.offsetWidth - 8);
  tip.style.left = x + 'px'; tip.style.top = (ev.clientY + 16) + 'px';
}});
document.querySelectorAll('#top th.sort').forEach((th, idx) => {{
  let asc = false;
  th.addEventListener('click', () => {{
    const tb = th.closest('table').tBodies[0];
    const rows = [...tb.rows];
    asc = !asc;
    rows.sort((a, b) => {{
      const A = a.cells[idx], B = b.cells[idx];
      const va = A.dataset.v !== undefined ? +A.dataset.v : A.textContent.toLowerCase();
      const vb = B.dataset.v !== undefined ? +B.dataset.v : B.textContent.toLowerCase();
      return (va > vb ? 1 : va < vb ? -1 : 0) * (asc ? 1 : -1);
    }});
    rows.forEach(r => tb.appendChild(r));
  }});
}});
</script>
</body></html>
"""

if __name__ == "__main__":
    main()
