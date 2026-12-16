"""Merkle trees over event hashes, as in RFC 6962 (Certificate Transparency) section 2.1.

A leaf is sha256(0x00 || event sha256 bytes), an inner node sha256(0x01 || left || right). The tree splits at the
largest power of two below its size, so a proof for one event in a segment of n events has about log2(n) hashes and
can be checked without the rest of the segment.
"""
from __future__ import annotations

import hashlib
from typing import Sequence

__all__ = ["leaf", "root", "proof", "verify_proof", "EMPTY_ROOT"]

EMPTY_ROOT = hashlib.sha256(b"").hexdigest()


def _h(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def leaf(event_sha256: str) -> bytes:
    return _h(b"\x00" + bytes.fromhex(event_sha256))


def _split(n: int) -> int:
    k = 1
    while k * 2 < n:
        k *= 2
    return k


def _root(leaves: Sequence[bytes]) -> bytes:
    if len(leaves) == 1:
        return leaves[0]
    k = _split(len(leaves))
    return _h(b"\x01" + _root(leaves[:k]) + _root(leaves[k:]))


def root(event_hashes: Sequence[str]) -> str:
    """The Merkle root (hex) of a list of event sha256 values in their order."""
    if not event_hashes:
        return EMPTY_ROOT
    return _root([leaf(h) for h in event_hashes]).hex()


def _path(index: int, leaves: Sequence[bytes]) -> list[bytes]:
    if len(leaves) <= 1:
        return []
    k = _split(len(leaves))
    if index < k:
        return _path(index, leaves[:k]) + [_root(leaves[k:])]
    return _path(index - k, leaves[k:]) + [_root(leaves[:k])]


def proof(event_hashes: Sequence[str], index: int) -> list[str]:
    """The audit path (hex hashes, leaf upwards) that proves event `index` is in the tree."""
    if not 0 <= index < len(event_hashes):
        raise IndexError(f"no event {index} in a tree of {len(event_hashes)}")
    return [h.hex() for h in _path(index, [leaf(h) for h in event_hashes])]


def verify_proof(event_sha256: str, index: int, size: int, path: Sequence[str], expected_root: str) -> bool:
    """True when `path` proves that the event with this sha256 is leaf `index` of a tree of `size` with that root."""
    if not 0 <= index < size:
        return False
    node = leaf(event_sha256)
    fn, sn = index, size - 1
    nodes = [bytes.fromhex(p) for p in path]
    for p in nodes:
        if sn == 0:
            return False
        if fn % 2 == 1 or fn == sn:
            node = _h(b"\x01" + p + node)
            while fn % 2 == 0 and fn != 0:
                fn >>= 1
                sn >>= 1
        else:
            node = _h(b"\x01" + node + p)
        fn >>= 1
        sn >>= 1
    return sn == 0 and node.hex() == expected_root
