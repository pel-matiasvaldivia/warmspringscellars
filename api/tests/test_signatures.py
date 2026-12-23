"""The email signatures, and the one file they depend on being published.

A signature pasted by hand carries its logo as an attachment and needs
nothing from the website. An organisation-wide signature cannot: it is
applied by an Exchange transport rule, a rule cannot attach anything, so the
logo has to answer from a public URL. Both blocks therefore point a remote
`<img>` at https://warmspringscellar.com/images/logo-email.png.

That file was excluded from the container image by `.dockerignore` from the
day the signatures were written until December 2026, grouped with the large
source artwork that no page requests. The URL answered 404. Nothing in the
build or the test suite noticed, because a file left out of an image fails
in somebody else's inbox, weeks later, as a small broken-image box where the
winery's mark should be — and the person who sent it is the last to know,
since their own client has the picture cached.

So the rule here is narrow and worth keeping: whatever the signatures point
at on our own domain has to be a file the container actually serves.
"""

import fnmatch
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = ROOT.parent
SIGNATURES = REPO / "email-signatures"
DOCKERIGNORE = REPO / ".dockerignore"

SITE = "https://warmspringscellar.com/"


def _patterns() -> list[str]:
    return [
        line.strip()
        for line in DOCKERIGNORE.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def _excluded(path: str) -> bool:
    """Whether .dockerignore keeps this path out of the image.

    Docker matches the whole path against each pattern, and a pattern naming
    a directory excludes everything beneath it.
    """
    for pattern in _patterns():
        pattern = pattern.rstrip("/")
        if fnmatch.fnmatch(path, pattern) or path.startswith(pattern + "/"):
            return True
    return False


def _remote_sources() -> set[str]:
    """Every src= in the pasteable blocks that points at our own site."""
    import re

    found: set[str] = set()
    for block in SIGNATURES.glob("*.html"):
        if block.name.endswith(".preview.html"):
            continue            # the preview points at the disk, on purpose
        for src in re.findall(r'src="([^"]+)"', block.read_text(encoding="utf-8")):
            if src.startswith(SITE):
                found.add(src[len(SITE):])
    return found


def test_the_signatures_point_at_something() -> None:
    assert _remote_sources(), (
        "no signature carries a remote image any more — if that is deliberate "
        "this file and the .dockerignore comment should go with it"
    )


def test_every_logo_a_signature_links_to_is_in_the_repository() -> None:
    for path in sorted(_remote_sources()):
        assert (REPO / path).is_file(), f"{path} is linked but not in the repo"


def test_every_logo_a_signature_links_to_is_shipped_in_the_image() -> None:
    """The bug this file exists for: linked, present, and left out of the build."""
    for path in sorted(_remote_sources()):
        assert not _excluded(path), (
            f"{path} is what the email signatures load from the public site, "
            f"and .dockerignore keeps it out of the container — so the URL "
            f"answers 404 and the signature arrives with a broken image."
        )


def test_the_preview_blocks_stay_on_the_disk_instead() -> None:
    """A preview is for looking at before pasting, and pasting it embeds the
    image in the signature. It must not quietly become the remote one."""
    for preview in SIGNATURES.glob("*.preview.html"):
        assert SITE not in preview.read_text(encoding="utf-8"), (
            f"{preview.name} points at the live site; a preview points at the "
            f"file on disk so it can be seen before anything is published"
        )
