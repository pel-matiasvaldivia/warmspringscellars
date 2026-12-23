"""What the deployment is named, and why that is not a cosmetic question.

Docker Compose derives the project name from the directory the compose file
sits in, and derives the volume names from the project name. So
`club-data` — the SQLite database, the invoice PDFs, the outbox and the
Intuit refresh token, which is to say everything the club knows — is reached
through a name that depends on what somebody called a folder.

On 19 December 2026 the deployment folder on the VPS was moved and ended up
named `warmspringscellar`, singular, beside the real `warmspringscellars`.
Compose created `warmspringscellar_club-data`, empty, mounted it, ran the
migrations into it, and the club came up looking perfectly healthy with no
members in it. Nothing failed. Nothing warned. The real database sat
untouched in the other volume for three days while the service wrote new
rows into the new one, so the history ended up split across two files that
then had to be merged by hand.

Pinning `name:` in the compose file is the whole fix: the volume is called
the same thing wherever the folder lives. This test is here so that a tidy-up
that removes the line has to argue with a failing suite first.
"""

import os
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
COMPOSE = ROOT / "docker-compose.yml"
SNAPSHOT = ROOT / "tools" / "snapshot_db.sh"

# The volume that already holds the club's history. Changing the project name
# renames the volume, which is the same as losing it.
PROJECT = "warmspringscellars"


def test_the_compose_file_pins_the_project_name() -> None:
    """Without this line the volume is named after the folder."""
    lines = [
        line.strip()
        for line in COMPOSE.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("#")
    ]
    assert f"name: {PROJECT}" in lines, (
        "docker-compose.yml must pin `name: warmspringscellars`. Without it "
        "Compose names the project after the deployment directory, and a "
        "renamed or moved folder silently starts the club on a new, empty "
        "club-data volume."
    )


def test_the_pinned_name_is_the_one_the_volume_already_has() -> None:
    """Singular is a different volume, and an empty one.

    The winery's domain is `warmspringscellar.com`, singular; the repository
    and the volume are `warmspringscellars`, plural. Reading one for the
    other is exactly how this went wrong, so assert the plural explicitly
    rather than trusting the eye.
    """
    assert PROJECT.endswith("cellars"), (
        "The volume is warmspringscellars_club-data, plural — the singular "
        "spelling belongs to the domain, not to the data."
    )


def test_the_line_is_not_buried_under_the_services() -> None:
    """`name:` is a top-level key; indented, it would be part of a service."""
    for line in COMPOSE.read_text(encoding="utf-8").splitlines():
        if line.rstrip().endswith(f"name: {PROJECT}") and "container_name" not in line:
            assert not line.startswith((" ", "\t")), (
                "`name:` has to sit at the top level of docker-compose.yml. "
                "Indented, Compose reads it as a key of whichever service it "
                "has fallen under and the project name goes back to being the "
                "directory's."
            )
            return
    raise AssertionError("no `name: warmspringscellars` line found at all")


# ── Backups ──────────────────────────────────────────────────────────────
#
# The database runs in WAL mode, so at any moment part of the truth is in
# club.sqlite3-wal and not yet in club.sqlite3. A backup agent that copies
# the file — Kopia, restic, rsync, a volume snapshot — reads the two seconds
# apart and can store a file that is missing the most recent transactions.
#
# It does this quietly. In a run of the case below with a writer connection
# open, the live database held 2000 rows, the plain file copy held 1975, and
# `PRAGMA integrity_check` on that copy answered "ok". A backup that reports
# success, restores without error and has lost the last hour is worse than no
# backup, because nobody goes looking for the other copy.
#
# tools/snapshot_db.sh exists so the agent never reads the live file. These
# tests hold the shape of it.


def test_the_snapshot_script_is_there_and_runnable() -> None:
    assert SNAPSHOT.exists(), "tools/snapshot_db.sh is missing"
    assert os.access(SNAPSHOT, os.X_OK), (
        "tools/snapshot_db.sh must be executable: a backup agent runs it as a "
        "before-snapshot action, and a non-executable hook fails the snapshot."
    )


def test_the_snapshot_script_uses_vacuum_into_rather_than_copying_the_file() -> None:
    """A `cp` of the live database is the whole bug this script avoids."""
    body = SNAPSHOT.read_text(encoding="utf-8")
    assert "VACUUM INTO" in body, (
        "snapshot_db.sh has to take its copy with VACUUM INTO. Copying "
        "club.sqlite3 with cp, rsync or docker cp reads the file without its "
        "WAL and silently drops the most recent writes."
    )
    assert "integrity_check" in body, (
        "the copy has to be read back and checked before it is handed to the "
        "backup agent — an unverified dump looks like a backup until the day "
        "it is restored."
    )


def test_vacuum_into_captures_writes_that_are_still_only_in_the_wal(tmp_path) -> None:
    """The reason the script cannot be simplified into a file copy.

    A writer connection is left open, which is how uvicorn holds it, so the
    WAL is never checkpointed. VACUUM INTO must still produce every row.
    """
    live = tmp_path / "club.sqlite3"
    writer = sqlite3.connect(live, isolation_level=None)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("create table member(id integer primary key, email text)")
    writer.executemany(
        "insert into member(email) values (?)",
        [(f"s{i}@example.com",) for i in range(2000)],
    )

    wal = live.with_name(live.name + "-wal")
    assert wal.exists() and wal.stat().st_size > 0, (
        "this case is only meaningful while the WAL still holds writes"
    )

    dump = tmp_path / "snapshot.sqlite3"
    sqlite3.connect(live).execute("VACUUM INTO ?", (str(dump),))

    copy = sqlite3.connect(f"file:{dump}?mode=ro", uri=True)
    assert copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert copy.execute("select count(*) from member").fetchone()[0] == 2000, (
        "VACUUM INTO lost rows that were still in the WAL"
    )

    # Self-contained: the agent has one file to store, not three.
    assert not dump.with_name(dump.name + "-wal").exists()
    assert not dump.with_name(dump.name + "-shm").exists()

    writer.close()
