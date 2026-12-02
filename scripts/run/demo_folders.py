"""Build data/demo: the six folders the Datasets page analyses, from the public Loghub archives.

    python -m scripts.run.demo_folders              # download what is missing, then cut the folders
    python -m scripts.run.demo_folders --check      # only say what is present and what is missing

The archives are not in Git (they are large research data), so a fresh clone has no demo folders.
This script fetches them from Zenodo record 8196385 and the Loghub repository, checks each one against
its published MD5, and cuts exactly the slices data/demo/README.txt describes. Everything it writes is
reproducible: running it twice gives the same bytes, and files already in place are left alone.
"""

import argparse
import hashlib
from pathlib import Path
import shutil
import tarfile
import tempfile
from urllib.request import urlopen
from zipfile import ZipFile

REPO_ROOT = Path(__file__).resolve().parents[2]
RAW = REPO_ROOT / "data" / "raw"
DEMO = REPO_ROOT / "data" / "demo"
ZENODO = "https://zenodo.org/api/records/8196385/files/{0}/content"
LOGHUB = "https://raw.githubusercontent.com/logpai/loghub/master/HDFS/HDFS_2k.log"

# name: (md5 published by Zenodo, approximate size for the progress line)
ARCHIVES = {
    "BGL.zip": ("4452953c470f2d95fcb32d5f6e733f7a", "57 MB"),
    "Hadoop.zip": ("34e28a9943704fd54933e2b455829fcc", "3 MB"),
    "Apache.tar.gz": ("de9a42d12f9b60612631c67a5a9f8628", "257 KB"),
    "OpenStack.tar.gz": ("66bd42c07837a094d9b0ea2d036b5713", "5 MB"),
    "Zookeeper.tar.gz": ("11458b4f9fa0911c238f5c1189d4f2d4", "449 KB"),
}
HDFS_MD5 = "b047f441fa3506b318f9410fa4b189db"
# The BGL slice starts after the 60,000 lines the demo dataset imports, so the two never overlap.
BGL_SKIP, BGL_PART, BGL_PARTS = 60_000, 50_000, 2
HADOOP_APPLICATION = "application_1445175094696_0003"


def say(message):
    print(f"H-logsen demo folders: {message}", flush=True)


def digest(path):
    checksum = hashlib.md5()  # noqa: S324 - matching Loghub's published checksums, not security
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            checksum.update(chunk)
    return checksum.hexdigest()


def fetch(url, target, expected, label):
    """Download to a temporary file, check the MD5, then move it into place."""
    target.parent.mkdir(parents=True, exist_ok=True)
    say(f"downloading {label}")
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as temporary:
        partial = Path(temporary.name)
        try:
            with urlopen(url) as response:  # noqa: S310 - fixed https URLs defined above
                shutil.copyfileobj(response, temporary)
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
    if digest(partial) != expected:
        partial.unlink(missing_ok=True)
        raise SystemExit(f"{label} does not match its published checksum; try again.")
    partial.replace(target)


def archive(name):
    """The archive in data/raw, downloaded first when it is not there yet."""
    path = RAW / name
    checksum, size = ARCHIVES[name]
    if path.is_file() and digest(path) == checksum:
        return path
    fetch(ZENODO.format(name), path, checksum, f"{name} ({size})")
    return path


def write_lines(path, lines):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as output:
        output.writelines(lines)


def build_bgl():
    """Lines 60,001 to 160,000 of BGL.log, in two files of 50,000."""
    folder = DEMO / "BGL-supercomputer"
    wanted = [folder / f"BGL-part-{index + 1}.log" for index in range(BGL_PARTS)]
    if all(path.is_file() for path in wanted):
        return "BGL-supercomputer"
    with ZipFile(archive("BGL.zip")) as package, package.open("BGL.log") as stream:
        for _ in range(BGL_SKIP):
            stream.readline()
        for path in wanted:
            write_lines(path, (line for _, line in zip(range(BGL_PART), stream, strict=False)))
    return "BGL-supercomputer"


def build_tar(name, member, folder, filename=None):
    target = DEMO / folder / (filename or member)
    if target.is_file():
        return folder
    with tarfile.open(archive(name)) as package:
        source = package.extractfile(member)
        if source is None:
            raise SystemExit(f"{member} is missing from {name}.")
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("wb") as output:
            shutil.copyfileobj(source, output)
    return folder


def build_hadoop():
    """The 19 container logs of one WordCount run with an injected network disconnection."""
    folder = DEMO / "Hadoop-network-disconnection"
    if folder.is_dir() and any(folder.iterdir()):
        return "Hadoop-network-disconnection"
    folder.mkdir(parents=True, exist_ok=True)
    with ZipFile(archive("Hadoop.zip")) as package:
        members = sorted(n for n in package.namelist() if n.startswith(HADOOP_APPLICATION + "/"))
        for member in members:
            if member.endswith("/"):
                continue
            with package.open(member) as source, (folder / Path(member).name).open("wb") as output:
                shutil.copyfileobj(source, output)
    return "Hadoop-network-disconnection"


def build_hdfs():
    target = DEMO / "HDFS-hadoop" / "HDFS_2k.log"
    if not target.is_file():
        fetch(LOGHUB, target, HDFS_MD5, "HDFS_2k.log (284 KB)")
    return "HDFS-hadoop"


NOTES = """Demo folders for 'Analyse a data folder' (Datasets page). Not committed to Git.

Rebuild them with: python -m scripts.run.demo_folders

Source: Loghub (Zhu et al., ISSRE 2023), https://github.com/logpai/loghub and Zenodo record 8196385;
licence in data/raw/LOGHUB_LICENSE.txt. Archives checked against the Zenodo MD5 checksums.

HDFS-hadoop                   Loghub HDFS 2k sample: 2,000 lines, a few seconds.
BGL-supercomputer             BGL.log lines 60,001-160,000 (after the demo dataset), 2 files.
Zookeeper                     Zookeeper.log, complete: 74,380 lines over 27 days.
Apache-web-server             Apache error log, complete: 56,482 lines over 264 days.
Hadoop-network-disconnection  Hadoop application_1445175094696_0003 (WordCount) with an injected
                              network disconnection: 19 container logs, ~100,000 lines with stack traces.
OpenStack-cloud               openstack_abnormal.log: 18,434 lines over 2 hours with injected VM failures.
"""


def report():
    print()
    print(f"  {'Folder':<30} {'Files':>6}  {'Lines':>9}")
    for folder in sorted(p for p in DEMO.iterdir() if p.is_dir()):
        files = sorted(folder.glob("*.log"))
        lines = sum(sum(1 for _ in path.open("rb")) for path in files)
        print(f"  {folder.name:<30} {len(files):>6}  {lines:>9,}")
    print(f"\n  In {DEMO}\n")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--check", action="store_true", help="Only report what is already there.")
    options = parser.parse_args(argv)
    if options.check:
        if not DEMO.is_dir():
            raise SystemExit("No data/demo yet. Build it with: python -m scripts.run.demo_folders")
        report()
        return
    DEMO.mkdir(parents=True, exist_ok=True)
    built = [
        build_hdfs(),
        build_tar("Apache.tar.gz", "Apache.log", "Apache-web-server"),
        build_tar("OpenStack.tar.gz", "openstack_abnormal.log", "OpenStack-cloud"),
        build_tar("Zookeeper.tar.gz", "Zookeeper.log", "Zookeeper"),
        build_hadoop(),
        build_bgl(),
    ]
    (DEMO / "README.txt").write_text(NOTES, encoding="utf-8")
    say(f"ready: {', '.join(sorted(built))}")
    report()


if __name__ == "__main__":
    main()
