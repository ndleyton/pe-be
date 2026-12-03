# Postgres Backup Runbook

This backup flow is intentionally small:

1. The VPS creates an encrypted `pg_dump --format=custom` file every night.
2. A personal computer periodically pulls any missing dump files with `rsync`.
3. The personal computer prunes old files with daily, weekly, and monthly retention.

The personal computer is the off-VPS disaster recovery copy. It does not need to be highly available; it only needs to pull often enough for the recovery point you can tolerate.

This runbook covers PostgreSQL dumps only. Production media stored in Docker volumes is not included in the nightly `pg_dump`, so disaster recovery must also cover the backend media volumes:

- `exercise_images_data`
- `chat_attachments_data`
- `workout_photos_data`

Back those up with host-level volume snapshots, volume exports, or by switching those paths to host bind mounts that are included in your normal filesystem backups.

## VPS Setup

Install host dependencies:

```bash
sudo apt-get update
sudo apt-get install -y gnupg rsync
```

Create the backup secret files:

```bash
sudo install -d -m 700 /root/.config
sudo sh -c 'openssl rand -base64 48 > /root/.config/pe-be-backup-passphrase'
sudo chmod 600 /root/.config/pe-be-backup-passphrase
sudo tee /root/.config/pe-be-backup.env >/dev/null <<'EOF'
COMPOSE_FILE=docker-compose.prod.yml
BACKUP_DIR=/var/backups/pe-be/postgres
ENCRYPTION_MODE=gpg-passphrase
PASSPHRASE_FILE=/root/.config/pe-be-backup-passphrase
LOCAL_RETENTION_DAYS=3
EOF
sudo chmod 600 /root/.config/pe-be-backup.env
```

The VPS deploy workflow installs and enables the systemd timer. To install it manually:

```bash
cd /srv/pe-be
sudo cp backend/deploy/systemd/pe-be-postgres-backup.service /etc/systemd/system/
sudo cp backend/deploy/systemd/pe-be-postgres-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now pe-be-postgres-backup.timer
```

Run one backup manually:

```bash
sudo systemctl start pe-be-postgres-backup.service
sudo journalctl -u pe-be-postgres-backup.service -n 50 --no-pager
sudo ls -lh /var/backups/pe-be/postgres
```

Keep `/root/.config/pe-be-backup-passphrase` somewhere recoverable outside the VPS, such as a password manager. Without it, the `.gpg` dump files cannot be decrypted.

## Personal Computer Pull

From this repo checkout on the personal computer:

```bash
REMOTE=root@origin-api.example.com \
LOCAL_BACKUP_DIR="$HOME/backups/pe-be/postgres" \
backend/deploy/backups/pull-postgres-backups.sh
```

`REMOTE` can be any SSH user that can read `/var/backups/pe-be/postgres/`. If root SSH is disabled, create a dedicated pull user and grant that user read-only access to the backup directory with ACLs or a restricted sudo/rsync setup.

The pull script keeps:

- 14 daily restore points
- 8 weekly restore points
- 12 monthly restore points

Override those with `RETENTION_DAILY`, `RETENTION_WEEKLY`, and `RETENTION_MONTHLY`.

Schedule the pull with launchd, cron, or any local scheduler. Pulling is preferred over pushing because the personal computer can be offline; the next run catches up by syncing missing files.

## Restore Check

**Note:** Ensure your local `pg_restore` client is at least Postgres 17 (matching the production `postgres:17-alpine` image) to avoid "unsupported version" errors when reading the custom-format dump.

Decrypt a backup:

```bash
gpg \
  --batch \
  --pinentry-mode loopback \
  --passphrase-file /path/to/pe-be-backup-passphrase \
  --decrypt \
  "$HOME/backups/pe-be/postgres/pe-be-postgres-YYYYMMDDTHHMMSSZ.dump.gpg" \
  > /tmp/pe-be-postgres.dump
```

Restore into a temporary local database:

```bash
createdb pe_be_restore_check
pg_restore --dbname pe_be_restore_check --no-owner --clean --if-exists /tmp/pe-be-postgres.dump
psql pe_be_restore_check -c 'select count(*) from users;'
dropdb pe_be_restore_check
rm -f /tmp/pe-be-postgres.dump
```

Run this monthly. If the restore command fails, the backup process is not healthy even if files are being copied.

## Pre-migration recovery checkpoints

The manual VPS deployment writes a private custom-format dump to
`$DEPLOY_PATH/backups/` before migrations. It checks the archive catalog and only
then renames the temporary file to `pre-migrate-*.dump`. Failed backups stop the
deployment. The five newest completed dumps are retained separately from the
encrypted nightly backups. Catalog inspection is not a substitute for the restore
drill above, and these VPS-local files do not protect against loss of the host.

If migration or readiness verification fails, inspect the workflow and service
logs before retrying. The workflow does not automatically restore the database.
Prefer a compatible forward fix. Before restoring a checkpoint, stop application
writes and scheduled jobs, preserve the current database, and explicitly account
for writes made since the checkpoint: restoring it would discard those writes.
Restore into a separate test database first using the procedure above, then plan
the production restore and matching application version during maintenance.
