"""Windows file system pieces: known folders, the Windows Search index and
the assembled ``LocalFileSystem``."""

from __future__ import annotations

import ctypes
import logging
import os
import uuid
from typing import Optional

from kairo.hands.localfs import LocalFileSystem
from kairo.hands.recyclebin import WindowsRecycleBin
from kairo.hands.search_sql import CONNECTION_STRING, build_search_sql

logger = logging.getLogger(__name__)

KNOWN_FOLDER_IDS = {
    "home": "5E6C858F-0E22-4760-9AFE-EA3317B67173",
    "desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
    "documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
    "downloads": "374DE290-123F-4565-9164-39C4925E467B",
    "pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
    "music": "4BD8D571-6D19-48D3-BE97-422220080E43",
    "videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
    "screenshots": "B7BEDE81-DF94-4682-A7D8-57A52620B86F",
}


class GUID(ctypes.Structure):
    _fields_ = [("data", ctypes.c_byte * 16)]

    @classmethod
    def parse(cls, text: str) -> GUID:
        g = cls()
        ctypes.memmove(g.data, uuid.UUID(text).bytes_le, 16)
        return g


def known_folder_path(name: str) -> Optional[str]:
    """``SHGetKnownFolderPath`` (follows OneDrive/relocated folders)."""
    shell32 = ctypes.windll.shell32  # type: ignore[attr-defined]
    ole32 = ctypes.windll.ole32  # type: ignore[attr-defined]
    out = ctypes.c_wchar_p()
    guid = GUID.parse(KNOWN_FOLDER_IDS[name])
    if shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out)):
        return None
    try:
        return out.value
    finally:
        ole32.CoTaskMemFree(out)


def known_folders() -> dict[str, str]:
    found = {}
    for name in KNOWN_FOLDER_IDS:
        try:
            path = known_folder_path(name)
        except OSError:
            path = None
        if path:
            found[name] = path
    home = found.get("home") or os.path.expanduser("~")
    found.setdefault("screenshots", os.path.join(home, "Pictures", "Screenshots"))
    return found


def windows_index_search(
    query: str, folder: str, content: bool, limit: int
) -> Optional[list[str]]:
    """Query ``SystemIndex`` through ADODB. None when the index is unavailable
    (service stopped, folder not indexed, pywin32 missing)."""
    try:
        import pythoncom
        import win32com.client
    except ImportError:
        return None
    pythoncom.CoInitialize()
    conn = None
    try:
        conn = win32com.client.Dispatch("ADODB.Connection")
        conn.Open(CONNECTION_STRING)
        rs, _ = conn.Execute(
            build_search_sql(query, folder, content=content, limit=limit)
        )
        hits: list[str] = []
        while not rs.EOF and len(hits) < limit:
            value = rs.Fields.Item(0).Value
            if value:
                hits.append(str(value))
            rs.MoveNext()
        return hits
    except Exception:
        logger.info("Windows Search unavailable; falling back to a scan", exc_info=True)
        return None
    finally:
        if conn is not None:
            try:
                conn.Close()
            except Exception:
                pass


def windows_file_system() -> LocalFileSystem:
    folders = known_folders()
    return LocalFileSystem(
        recycle_bin=WindowsRecycleBin(),
        index_search=windows_index_search,
        home=folders.get("home"),
        known_folders={k: v for k, v in folders.items() if k != "home"},
    )


__all__ = [
    "KNOWN_FOLDER_IDS",
    "known_folder_path",
    "known_folders",
    "windows_file_system",
    "windows_index_search",
]
