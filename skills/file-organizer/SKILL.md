---
name: file-organizer
description: Tidy messy folders like Downloads or Desktop - sort files into Images, Videos, Documents, Installers and other folders by type or by month, find duplicate files, rename in bulk, and undo the whole clean-up if the user changes their mind. Never deletes anything. Use when the user says "organize my downloads", "clean up my desktop", "sort these files", "find duplicates", "my downloads folder is a mess", or "put my photos in folders by month".
license: Apache-2.0
allowed-tools: files.search files.open_folder files.move files.delete shell.run
metadata:
  author: kairo
  version: "1.0"
  kairo-triggers: organize my downloads; organise my downloads; clean up my desktop; sort these files; sort my files; find duplicates; duplicate files; downloads folder is a mess; folders by month; tidy my folder; clean up this folder
  kairo-summary: Run skills/file-organizer/scripts/organize.py plan <folder> --by type|date|type-date, show the summary, apply with --journal after a yes, undo <journal> to revert. duplicates <folder> only reports. Never delete; removing duplicates is files.delete (Recycle Bin) per file after a yes.
---

# File organizer

Helper: `scripts/organize.py`. It plans first, moves only after confirmation,
writes a journal, and can undo everything. It never deletes.

1. **Plan:** `python scripts/organize.py plan ~/Downloads --by type`
   (`--by date` for photos by month, `--by type-date` for both). Read the
   `summary` back: "42 files: 18 to Images, 9 to Documents, 6 installers...".
   Hidden files, shortcuts and partial downloads are skipped.
2. **Confirm**, then apply:
   `python scripts/organize.py apply ~/Downloads --by type --journal ~/Documents/Kairo/organize-<date>.json`.
   For a handful of files, `files.move` per file is fine (each is undoable).
3. **Undo** on request: `python scripts/organize.py undo <journal>` restores
   every file and removes the folders it emptied.
4. **Duplicates:** `python scripts/organize.py duplicates ~/Downloads` lists
   byte-identical groups. Suggest keeping the oldest or best-named copy; send
   the others to the Recycle Bin with `files.delete` only after a yes.

Installers in Downloads are often safe to remove after the app is installed;
ask, never assume. Do not reorganise system folders, program folders or cloud
sync roots (OneDrive) without explicit instruction.
