"""Common setup for local EFX checks. Expects the Wilds PAKs and file list used by the MCP server."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from file_handlers.efx.document import EfxDocument
from tools.efx_mcp.session import FILE_LIST, Open, Session
from ui.project_manager.pak_file_lists import read_pak_list_file

VERSION = 5571972


class Stock:
    def __init__(self):
        self.session = Session()
        self.session.app()
        self.reader = self.session.context.pak_cached_reader
        self.files = list(dict.fromkeys(p for p in read_pak_list_file(FILE_LIST) if p.endswith(f".efx.{VERSION}")))

    def named(self, stem):
        paths = [p for p in self.files if p.endswith(f"/{stem}.efx.{VERSION}")]
        if len(paths) != 1:
            raise ValueError(f"{len(paths)} matches for {stem}")
        return paths[0]

    def load(self, path, name="x"):
        data = self.reader.get_file(path).read()
        self.session.close(name)
        self.session.documents[name] = Open(path, EfxDocument.read(data, VERSION))
        return data
