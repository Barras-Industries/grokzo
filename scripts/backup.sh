#!/usr/bin/env bash
# Encrypted backups of the Grokzo database. Run on the Docker host (cron or a systemd timer).
#
#   scripts/backup.sh <container> <backup-dir> <age-recipients-file> [keep-days]
#   scripts/backup.sh --verify <backup-file.age> <age-identity-file>
#
# Backups are encrypted with age to a PUBLIC key (recipients file): the server can write backups but cannot read
# them. Keep the matching identity (private key) off the server. The database holds full transaction history in
# plain text and the Monzo tokens (encrypted with GROKZO_SECRET_KEY), so never store an unencrypted copy.
# GROKZO_SECRET_KEY is not in the backup; back it up separately (password manager), or reconnect Monzo after a restore.
set -euo pipefail
umask 077

if [ "${1:-}" = "--verify" ]; then
  FILE=${2:?backup file}; ID=${3:?age identity file}
  TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
  age -d -i "$ID" -o "$TMP/grokzo.sqlite3" "$FILE"
  python3 - "$TMP/grokzo.sqlite3" <<'EOF'
import sqlite3, sys
c = sqlite3.connect(sys.argv[1])
ok = c.execute("PRAGMA integrity_check").fetchone()[0]
n, oldest, newest = c.execute("SELECT COUNT(*), MIN(created), MAX(created) FROM transactions").fetchone()
print(f"integrity={ok} transactions={n} from={str(oldest)[:10]} to={str(newest)[:10]}")
sys.exit(0 if ok == "ok" else 1)
EOF
  exit 0
fi

CONTAINER=${1:?container name}; DIR=${2:?backup dir}; RCPT=${3:?age recipients file}; KEEP=${4:-30}
command -v age >/dev/null || { echo "install age (apt-get install age)" >&2; exit 1; }
mkdir -p "$DIR"
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
# Consistent online copy using SQLite's backup API inside the container (/tmp is a tmpfs there).
docker exec "$CONTAINER" python -c "import sqlite3; s=sqlite3.connect('/data/grokzo.sqlite3'); d=sqlite3.connect('/tmp/backup.sqlite3'); s.backup(d); d.close()"
docker exec "$CONTAINER" cat /tmp/backup.sqlite3 | age -R "$RCPT" -o "$DIR/grokzo-$STAMP.sqlite3.age"
docker exec "$CONTAINER" rm -f /tmp/backup.sqlite3
find "$DIR" -name 'grokzo-*.sqlite3.age' -mtime +"$KEEP" -delete
echo "wrote $DIR/grokzo-$STAMP.sqlite3.age (keeping $KEEP days)"
