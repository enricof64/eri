# SPDX-License-Identifier: AGPL-3.0-only
"""Cluster-order reader for ZIM files (SPEC 781 phase 0 finding).

Why this exists: a ZIM keeps its entries sorted by path but its CLUSTERS (the compressed blocks) in the order of
the original crawl. Reading entry after entry in path order makes libzim decompress a different ~2 MB cluster for
almost every page: measured on the 115 GB Stack Overflow ZIM, 20 000 consecutive entries read 848 MB from disk and
took 61 s (330 entries/s), i.e. a full pass would read terabytes. Reading cluster after cluster reads the file once.

For the Stack Exchange ZIMs the path is not needed: a question page carries its own id, title, tags and dates.

Format (openzim spec): header (80 bytes), cluster pointer list (8 bytes each), each cluster = 1 info byte (low 4
bits: compression, 1 none / 5 zstd; bit 4: 64-bit offsets) + a stream; decompressed, it starts with a table of
offsets and then the blobs.
"""
from __future__ import annotations

import struct
from typing import Iterator, Optional

import zstandard

_MAGIC = 0x044D495A


class ZimClusters:
    def __init__(self, path: str):
        self.path = path
        self.f = open(path, "rb")
        h = self.f.read(80)
        magic, major = struct.unpack_from("<IH", h, 0)
        if magic != _MAGIC:
            raise ValueError("not a ZIM file")
        self.entry_count, self.cluster_count = struct.unpack_from("<II", h, 24)
        (self.url_ptr, self.title_ptr, self.cluster_ptr, self.mime_ptr) = struct.unpack_from("<QQQQ", h, 32)
        (self.checksum_pos,) = struct.unpack_from("<Q", h, 72)
        self.f.seek(self.cluster_ptr)
        ptrs = struct.unpack(f"<{self.cluster_count}Q", self.f.read(8 * self.cluster_count))
        # the end of the last cluster is the start of whatever follows (checksum or pointer lists)
        self.ptrs = list(ptrs) + [min(x for x in (self.checksum_pos, self.url_ptr, self.title_ptr, self.cluster_ptr)
                                      if x > ptrs[-1])]
        self._d = zstandard.ZstdDecompressor()

    def close(self) -> None:
        self.f.close()

    def read_cluster(self, i: int) -> list[bytes]:
        """The blobs of cluster i ([] for a cluster type we do not read)."""
        self.f.seek(self.ptrs[i])
        raw = self.f.read(self.ptrs[i + 1] - self.ptrs[i])
        info, body = raw[0], raw[1:]
        comp, ext = info & 0x0F, bool(info & 0x10)
        if comp == 1:
            data = body
        elif comp == 5:
            data = self._d.decompressobj().decompress(body)
        else:
            return []
        w = 8 if ext else 4
        first = int.from_bytes(data[:w], "little")
        n = first // w - 1                                   # offsets table has n+1 entries
        offs = struct.unpack_from(f"<{n + 1}{'Q' if ext else 'I'}", data, 0)
        return [data[offs[k]:offs[k + 1]] for k in range(n)]

    def blobs(self, lo: int, hi: int) -> Iterator[tuple[int, int, bytes]]:
        for i in range(lo, min(hi, self.cluster_count)):
            for k, b in enumerate(self.read_cluster(i)):
                yield i, k, b


def is_html(blob: bytes) -> bool:
    head = blob[:64].lstrip().lower()
    return head.startswith(b"<!doctype html") or head.startswith(b"<html")


def cluster_ranges(path: str, step: int = 40) -> list[tuple[int, int]]:
    z = ZimClusters(path)
    try:
        n = z.cluster_count
    finally:
        z.close()
    return [(i, min(i + step, n)) for i in range(0, n, step)]
