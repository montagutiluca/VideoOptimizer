# VideoOptimizer

**English** · [Italiano](README.it.md)

Converts a mixed video archive into a single format, **HEVC Main 10 in MKV**, using an NVIDIA GPU (NVENC) and Intel integrated graphics (Quick Sync), **with no visible quality loss**: for each file it looks for the strongest compression that keeps a **VMAF score ≥ 95**.

Built for people who keep their videos on a NAS and watch them on a TV through direct play: the output plays without transcoding, and originals are replaced only after a check, going to the Recycle Bin.

> The user interface is in English and Italian (flag switch at the top right). The technical documentation is in Italian.

![Light and dark theme](docs/screenshots/tema-chiaro-scuro.gif)

## Features

- **Analysis** of a folder or of the whole archive: TV compatibility, estimated saving and a recommended action for every file.
- **Conversion from A to B** with parallel encodes (up to 4 NVENC + 1 Quick Sync) and GPU decoding. The source folder is only read.
- **Measured quality**: 3 clips per file and a binary search on the quality parameter with VMAF. If encoding doesn't save at least 10%, the file is only remuxed to MKV.
- **Full quality check**: every re-encoded file is measured from start to finish. If a scene drops below the limit, the file is encoded once more at higher quality; if that is still not enough, its original is not replaced until you have compared the two and accepted it.
- **Original creation date** kept in the metadata of the converted file.
- **Browser-friendly audio for anime**: in anime and cartoon folders AC-3, E-AC-3 and DTS become stereo AAC, because browsers play them silently.
- **Compatibility first, size second**: every file must suit both the TV and the browser. Videos that either cannot read (DivX, MPEG-2, WMV, 10-bit H.264) are always re-encoded, even when the file does not get smaller; movies and TV series with AC-3 or DTS audio get a stereo AAC track in front of the original one. If a file has several languages, each one gets its own, so you can choose in the browser. The **Browser** column and `data/browser.csv` list what is missing.
- **Subtitle language**: the scan reports subtitle tracks that don't declare one, and **Subtitle language…** lets you set it after reading the first lines. The file itself is left alone: the language is written to the MKV when it is converted.
- **Verification** of the output (readable, same duration) and **replacement of the originals**, which go to the Recycle Bin.
- **Archive**: incremental library scan, HTML report, Excel list of low-resolution videos worth replacing.
- **Conversion log** (space saved, time, results) that opens in Excel.
- **One table for the whole cycle**: analysis, conversion result and verification of every file side by side. Click a column header to sort, right-click it to filter by value, as in Excel.
- **English and Italian interface**: switch with the flags at the top right.
- **Light and dark theme**: the sun/moon button at the top right (or Ctrl+Shift+L). It follows the Windows app theme until you pick one.

## Requirements

- Windows 10 or 11.
- Python 3.11 or later (`winget install Python.Python.3.13`), plus `pip install -r requirements.txt`.
- FFmpeg built with libvmaf, NVENC and Quick Sync, for example Gyan's "full" build (`winget install Gyan.FFmpeg`). ffmpeg and ffprobe must be on PATH, or set the ffprobe path in `config.json`.
- An NVIDIA GPU with 10-bit HEVC NVENC (GeForce 10 series or later; 4 parallel encodes were measured on a 50 series). Quick Sync is optional.

## Getting started

```powershell
git clone https://github.com/montagutiluca/VideoOptimizer.git
cd VideoOptimizer
pip install -r requirements.txt
pythonw VideoOptimizer.pyw
```

On first launch `config.json` is created from `config.example.json`. Add your archive folders from the **Archive** tab: `config.json` stays on your PC and is ignored by git.

If you use [Anime List Manager](https://github.com/montagutiluca/AnimeListManager), set `cartella_app` in `config.json` to its data folder: every archive update hands it browser issues and track languages (`elenco_app.py`).

## Workflow

The **Convert** tab shows four steps at the top; the blue button always offers the next one.

1. **Analyze source**: reads every video with ffprobe and lists it in the table below, with its category and estimated saving.
2. **Convert**: from A to B, one progress column per encoder queue. You can close the window; the conversion keeps running.
3. **Verify destination**: every output must be readable and as long as its original.
4. **Replace originals…** (red, asks first): each converted file takes its original's place; the original goes to the Recycle Bin (on a QNAP NAS, the `@Recycle` network bin if enabled).

Converted files carry a `VIDEOOPTIMIZER` MKV tag, so they are never processed twice.

| Conversion in progress | Column filter |
|---|---|
| ![Conversion in progress](docs/screenshots/converti-in-corso.png) | ![Column filter](docs/screenshots/filtro-colonna.png) |

| Ready to replace (light) | Ready to replace (dark) |
|---|---|
| ![Light theme](docs/screenshots/tema-chiaro.png) | ![Dark theme](docs/screenshots/tema-scuro.png) |

| Log | Archive |
|---|---|
| ![Log](docs/screenshots/registro.png) | ![Archive](docs/screenshots/archivio.png) |

![Archive report](docs/screenshots/report.png)

## Measured performance

With 4 parallel NVENC p5 encodes and GPU decoding: about 1,300 fps at 720p, 660 fps at 1080p and 175 fps at 4K. On a sample of 30 real files, files that needed re-encoding shrank by about 50%, with a mean full-file VMAF of 95.0.

How it works in detail (quality search, analysis rules, estimate model, safety rules): [docs/PROGETTO.md](docs/PROGETTO.md) (Italian).

## License

[MIT](LICENSE)
