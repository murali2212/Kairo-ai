---
name: resource-gathering
description: Find and download free images, stock video, music and sound effects, fonts and datasets from the internet with license checks and automatic attribution records - Openverse, Wikimedia Commons, Pexels, Pixabay, Unsplash, plus guidance for Free Music Archive, Google Fonts and open datasets. Use when the user says "find me images of", "get stock footage", "download royalty-free music", "I need a background track", "find a font", "get a dataset about", "free b-roll", or "pull resources for my video".
license: Apache-2.0
allowed-tools: web.search web.open files.open_folder files.search shell.run keys.request
metadata:
  author: kairo
  version: "1.0"
  kairo-triggers: find me images; find images of; stock photos; stock footage; b-roll; download royalty-free music; background music; background track; sound effects; free music; find a font; dataset about; download dataset; pull resources; get pictures for; copyright free; creative commons
  kairo-summary: Run skills/resource-gathering/scripts/gather.py search|get <provider> "<query>" <dest> --kind image|video|audio. It refuses unknown/NC/ND licenses for commercial or edited use and writes <file>.attribution.json plus CREDITS.md. Keys for pexels/pixabay/unsplash via keys.request (never in chat). Tell the user what credit line to include.
---

# Resource gathering

Helper: `scripts/gather.py` (needs `httpx`). Every download is license-checked
and gets `<file>.attribution.json` plus a line in `CREDITS.md` in the same folder.

## 1. Ask the use (decides which licenses are allowed)

- **Commercial?** (monetised channel, client, ads) - default yes.
- **Edited?** (cropped, captioned, put in a video) - default yes.
Pass `--personal` for non-commercial personal use (allows NC licenses) and
`--no-modify` when used unchanged (allows ND licenses).

## 2. Pick the provider

| Need | Provider | Key |
|---|---|---|
| Photos, illustrations (CC, broad) | `openverse` `--kind image` | none |
| Encyclopedic / historical / places | `wikimedia` | none |
| High-quality stock photos | `unsplash`, `pexels`, `pixabay` | free API key |
| Stock video / b-roll | `pexels --kind video`, `pixabay --kind video` | free API key |
| Music and sound effects | `openverse --kind audio` (Jamendo, Freesound, ccMixter, Wikimedia audio) | none |

Keys: if a provider says it needs a key, call `keys.request` with the provider
name (the dashboard opens a secure box); never ask for the key in chat.

## 3. Search, then download

```
python scripts/gather.py search openverse "sunrise over mountains" --kind image --count 8
python scripts/gather.py get pexels "city timelapse night" Videos/broll --kind video --count 3
```
`search` lists results with `usable` and `license_check`; show the best 3-5
(title, creator, license) and download what the user picks. `get` downloads
the top results that pass the license check and reports what it skipped.

## 4. Tell the user the obligations

Read back the credit line from `CREDITS.md` and where to put it (video
description, end card, post caption). CC BY-SA: derivatives must be shared
under BY-SA. Pexels/Pixabay/Unsplash: no credit required but appreciated;
never resell the files unaltered or imply endorsement.

## Not covered by the script

- **Free Music Archive:** its public API is closed; search
  freemusicarchive.org in the browser and check each track's license
  (many are NC). Prefer Openverse audio or the YouTube Audio Library.
- **Fonts:** Google Fonts (all OFL/Apache, free for commercial use):
  open fonts.google.com, download the family, install with the user's OK
  (L2). Check the license file for other foundries.
- **Datasets:** data.gov, data.europa.eu, Kaggle, Hugging Face Datasets, World
  Bank, Our World in Data. Read the license and the data card; record source
  and date next to the file.
- Never download from piracy sites or rip copyrighted music, films or stock
  previews with watermarks. "Royalty-free" does not mean "free"; check.
