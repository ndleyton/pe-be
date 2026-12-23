#!/usr/bin/env bash
set -euo pipefail

BACKUP_CONFIG_FILE="${BACKUP_CONFIG_FILE:-/root/.config/pe-be-backup.env}"
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"

if [[ -f "$BACKUP_CONFIG_FILE" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "$BACKUP_CONFIG_FILE"
  set +a
fi

BACKUP_DIR="${BACKUP_DIR:-/var/backups/pe-be/postgres}"
LOCAL_RETENTION_DAYS="${LOCAL_RETENTION_DAYS:-3}"
ENCRYPTION_MODE="${ENCRYPTION_MODE:-gpg-passphrase}"
PASSPHRASE_FILE="${PASSPHRASE_FILE:-/root/.config/pe-be-backup-passphrase}"
GPG_RECIPIENT="${GPG_RECIPIENT:-}"

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"

timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
base_name="pe-be-postgres-${timestamp}.dump"
tmp_dir="$(mktemp -d)"
plain_dump="$tmp_dir/$base_name"
partial=""

cleanup() {
  rm -rf "$tmp_dir"
  [[ -z "$partial" ]] || rm -f -- "$partial"
}
trap cleanup EXIT

cd "$(dirname "${BASH_SOURCE[0]}")/../../.."

# Use the container's own POSTGRES_*: .env.production values are not shell-safe to source.
# shellcheck disable=SC2016
docker compose -f "$COMPOSE_FILE" exec -T db \
  sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom --no-owner' \
  > "$plain_dump"

if [[ ! -s "$plain_dump" ]]; then
  echo "pg_dump produced an empty backup payload" >&2
  exit 1
fi

# A killed run must not leave a truncated file under a name the pull script accepts.
partial="$(mktemp "$BACKUP_DIR/.partial-XXXXXX")"

case "$ENCRYPTION_MODE" in
  gpg-passphrase)
    if [[ ! -f "$PASSPHRASE_FILE" ]]; then
      echo "Missing passphrase file: $PASSPHRASE_FILE" >&2
      exit 1
    fi

    output_file="$BACKUP_DIR/${base_name}.gpg"
    gpg \
      --batch \
      --yes \
      --pinentry-mode loopback \
      --passphrase-file "$PASSPHRASE_FILE" \
      --symmetric \
      --cipher-algo AES256 \
      --output "$partial" \
      "$plain_dump"
    ;;
  gpg-recipient)
    if [[ -z "$GPG_RECIPIENT" ]]; then
      echo "GPG_RECIPIENT is required when ENCRYPTION_MODE=gpg-recipient" >&2
      exit 1
    fi

    output_file="$BACKUP_DIR/${base_name}.gpg"
    gpg \
      --batch \
      --yes \
      --trust-model always \
      --recipient "$GPG_RECIPIENT" \
      --encrypt \
      --output "$partial" \
      "$plain_dump"
    ;;
  none)
    output_file="$BACKUP_DIR/$base_name"
    mv -- "$plain_dump" "$partial"
    ;;
  *)
    echo "Unsupported ENCRYPTION_MODE: $ENCRYPTION_MODE" >&2
    exit 1
    ;;
esac

chmod 600 "$partial"
sync "$partial"
mv -- "$partial" "$output_file"

if [[ "$LOCAL_RETENTION_DAYS" =~ ^[0-9]+$ ]] && (( LOCAL_RETENTION_DAYS > 0 )); then
  find "$BACKUP_DIR" \
    -type f \
    \( -name 'pe-be-postgres-*.dump*' -o -name '.partial-*' \) \
    -mtime +"$LOCAL_RETENTION_DAYS" \
    -delete
fi

echo "Created backup: $output_file"
