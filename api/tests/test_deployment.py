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

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
COMPOSE = ROOT / "docker-compose.yml"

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
