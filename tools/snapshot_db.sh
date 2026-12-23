#!/usr/bin/env bash
#
# A consistent copy of the club's database, for a backup agent to pick up.
#
# WHY THIS EXISTS. The database runs in WAL mode, which means that at any
# moment the truth is spread across club.sqlite3 and club.sqlite3-wal, and a
# backup agent reads the two of them seconds apart. Kopia, restic, rsync, a
# volume snapshot — all of them will copy a live SQLite database without
# complaining and hand you a file that is torn: it opens, it looks fine, and
# it is either missing the last transactions or corrupt in a way that only
# shows up under the one query you needed. There is no warning at backup time
# and no warning at restore time. You find out when you are already in
# trouble.
#
# VACUUM INTO is SQLite's own answer: it writes a complete, consistent copy
# of the database to a new file while the service keeps serving, holding a
# read transaction for the duration so nothing moves underneath it. The copy
# is also compacted, with no WAL of its own, so it is a single self-contained
# file that any backup agent can treat as an ordinary blob.
#
# USE IT LIKE THIS. Point the backup agent at OUT_DIR, never at the Docker
# volume, and have the agent run this script before each snapshot. In Kopia:
#
#   kopia policy set /var/backups/warmspringscellar \
#     --before-snapshot-action '/opt/warmspringscellars/tools/snapshot_db.sh'
#
# Exit status is what the agent reads: non-zero here must abort the snapshot,
# because a snapshot that silently keeps yesterday's dump is a backup you
# think you have and do not.

set -euo pipefail

# The deployment directory: where docker-compose.yml lives.
STACK_DIR="${STACK_DIR:-/home/webmaster/services/warmspringscellar}"

# What the backup agent watches. Nothing else should write here.
OUT_DIR="${OUT_DIR:-/var/backups/warmspringscellar}"

SERVICE="${SERVICE:-api}"
CONTAINER="${CONTAINER:-warmspringscellars-api}"

# Written inside the data volume, then moved out and deleted. The name is
# fixed so a run that dies midway leaves nothing to accumulate.
TMP_IN_VOLUME="/srv/var/.snapshot.sqlite3"

say() { printf '%s %s\n' "$(date -Is)" "$*" >&2; }
die() { say "FAILED: $*"; exit 1; }

cd "$STACK_DIR" || die "no such directory: $STACK_DIR"
mkdir -p "$OUT_DIR"

# A stopped container means no snapshot, not an old one passed off as new.
docker compose ps --status running --services 2>/dev/null \
  | grep -qx "$SERVICE" || die "the '$SERVICE' service is not running"

say "writing a consistent copy inside the container"

# VACUUM INTO refuses to overwrite, so clear any leftover first. Both run in
# the container because the volume belongs to uid 10001 and the live database
# must be opened read-write — WAL needs to create its -shm even to be read.
docker compose exec -T "$SERVICE" python - "$TMP_IN_VOLUME" <<'PY' \
  || die "the database copy did not complete"
import os, sqlite3, sys

dst = sys.argv[1]
src = os.path.join(os.environ.get("DATA_DIR", "/srv/var"), "club.sqlite3")

for leftover in (dst, dst + "-wal", dst + "-shm"):
    try:
        os.unlink(leftover)
    except FileNotFoundError:
        pass

con = sqlite3.connect(src)
try:
    con.execute("VACUUM INTO ?", (dst,))
finally:
    con.close()

# Read the copy back and make it prove itself. A dump that cannot answer
# this is worse than no dump, because it will sit in the repository looking
# like a backup until the day somebody restores it.
check = sqlite3.connect(f"file:{dst}?mode=ro", uri=True)
try:
    verdict = check.execute("PRAGMA integrity_check").fetchone()[0]
    if verdict != "ok":
        raise SystemExit(f"integrity_check says: {verdict}")
    rows = check.execute(
        "select count(*) from sqlite_master where type='table'").fetchone()[0]
    if rows == 0:
        raise SystemExit("the copy has no tables in it")
finally:
    check.close()

print(f"{os.path.getsize(dst)} bytes, {rows} tables", file=sys.stderr)
PY

say "moving it out of the volume"

# Into place under a temporary name, then renamed. The rename is atomic, so
# the agent never reads a half-written file even if it fires mid-copy.
docker cp "${CONTAINER}:${TMP_IN_VOLUME}" "${OUT_DIR}/.club.sqlite3.part" \
  || die "could not copy the file out of the container"

mv -f "${OUT_DIR}/.club.sqlite3.part" "${OUT_DIR}/club.sqlite3"

docker compose exec -T "$SERVICE" rm -f "$TMP_IN_VOLUME" || true

# The environment file is NOT in the repository and nothing else backs it up.
# Without SECRET_KEY a restored club cannot open a single invitation link
# that is already in somebody's inbox, and the links cannot be reissued
# because the signature is the only thing that identifies them. Copy it only
# if the backup repository is encrypted — Kopia's are.
if [ "${INCLUDE_ENV:-yes}" = "yes" ] && [ -f "${STACK_DIR}/.env" ]; then
  install -m 600 "${STACK_DIR}/.env" "${OUT_DIR}/env.backup"
  say "included .env (set INCLUDE_ENV=no to leave it out)"
fi

say "done: ${OUT_DIR}/club.sqlite3 ($(stat -c%s "${OUT_DIR}/club.sqlite3") bytes)"
