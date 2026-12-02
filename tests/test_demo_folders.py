"""The demo folders are cut from the archives exactly, and a bad download is never kept."""

from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from scripts.run import demo_folders


class DemoFolderTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.raw, self.demo = self.root / "raw", self.root / "demo"
        self.raw.mkdir()
        for name, value in (("RAW", self.raw), ("DEMO", self.demo)):
            patcher = patch.object(demo_folders, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def archive(self, name, member, lines):
        path = self.raw / name
        with ZipFile(path, "w") as package:
            package.writestr(member, "".join(lines))
        # The checksum table is keyed by name; point it at what we just wrote.
        table = dict(demo_folders.ARCHIVES, **{name: (demo_folders.digest(path), "test")})
        patcher = patch.object(demo_folders, "ARCHIVES", table)
        patcher.start()
        self.addCleanup(patcher.stop)
        return path

    def test_bgl_slice_skips_the_demo_lines_and_splits_evenly(self):
        lines = [f"line {index}\n" for index in range(1, 301)]
        self.archive("BGL.zip", "BGL.log", lines)
        with (
            patch.object(demo_folders, "BGL_SKIP", 100),
            patch.object(demo_folders, "BGL_PART", 50),
        ):
            demo_folders.build_bgl()
        parts = sorted((self.demo / "BGL-supercomputer").glob("*.log"))
        self.assertEqual([path.name for path in parts], ["BGL-part-1.log", "BGL-part-2.log"])
        first, second = (path.read_text().splitlines() for path in parts)
        self.assertEqual((first[0], first[-1]), ("line 101", "line 150"))
        self.assertEqual((second[0], second[-1]), ("line 151", "line 200"))

    def test_an_existing_folder_is_left_alone(self):
        self.archive("BGL.zip", "BGL.log", [f"line {index}\n" for index in range(1, 301)])
        folder = self.demo / "BGL-supercomputer"
        folder.mkdir(parents=True)
        for index in (1, 2):
            (folder / f"BGL-part-{index}.log").write_text("kept\n")
        with (
            patch.object(demo_folders, "BGL_SKIP", 100),
            patch.object(demo_folders, "BGL_PART", 50),
        ):
            demo_folders.build_bgl()
        self.assertEqual((folder / "BGL-part-1.log").read_text(), "kept\n")

    def test_a_download_that_does_not_match_its_checksum_is_discarded(self):
        target = self.root / "out.bin"

        class Fake:
            def read(self, *_):
                return b""

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        with patch.object(demo_folders, "urlopen", lambda *a, **k: Fake()):
            with self.assertRaises(SystemExit):
                demo_folders.fetch("https://example.invalid/x", target, "0" * 32, "x")
        self.assertFalse(target.exists())
        self.assertEqual(list(self.root.glob("*")), [self.raw])  # no leftover temporary file

    def test_tar_member_is_copied_under_its_folder(self):
        path = self.raw / "Zookeeper.tar.gz"
        payload = self.root / "Zookeeper.log"
        payload.write_text("one\ntwo\n")
        with tarfile.open(path, "w:gz") as package:
            package.add(payload, arcname="Zookeeper.log")
        with patch.object(
            demo_folders,
            "ARCHIVES",
            dict(demo_folders.ARCHIVES, **{"Zookeeper.tar.gz": (demo_folders.digest(path), "test")}),
        ):
            demo_folders.build_tar("Zookeeper.tar.gz", "Zookeeper.log", "Zookeeper")
        self.assertEqual((self.demo / "Zookeeper" / "Zookeeper.log").read_text(), "one\ntwo\n")


if __name__ == "__main__":
    unittest.main()
