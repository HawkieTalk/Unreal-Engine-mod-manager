from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from mod_manager.artwork import ARTWORK_SUFFIX, read_artwork, write_artwork, write_temporary_artwork


class ArtworkTests(unittest.TestCase):
    def test_private_artwork_round_trips_without_an_extension(self):
        original = b"\\x89PNG\\r\\n\\x1a\\n" + bytes(range(256)) * 4
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = write_temporary_artwork(original, prefix="image-", directory=root)
            self.assertEqual(path.suffix, ARTWORK_SUFFIX)
            self.assertFalse(path.read_bytes().startswith(original[:8]))
            self.assertEqual(read_artwork(path), original)
            payload = path.rename(root / "0")
            self.assertEqual(read_artwork(payload), original)

    def test_corrupt_private_artwork_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ("image" + ARTWORK_SUFFIX)
            write_artwork(path, b"synthetic image")
            valid = path.read_bytes()
            for content in (b"plain file", valid[:-1], valid + b"unexpected trailer"):
                with self.subTest(content=content):
                    path.write_bytes(content)
                    with self.assertRaises(ValueError):
                        read_artwork(path)
