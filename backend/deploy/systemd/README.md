# Systemd Timer Deployment

This directory contains the first VPS scheduler assets for backend jobs.

Files:

- `pe-be-chat-attachment-cleanup.service`
- `pe-be-chat-attachment-cleanup.timer`
- `pe-be-exercise-image-cleanup.service`
- `pe-be-exercise-image-cleanup.timer`
- `pe-be-close-stale-open-workouts.service`
- `pe-be-close-stale-open-workouts.timer`
- `pe-be-workout-photo-cleanup.service`
- `pe-be-workout-photo-cleanup.timer`
- `pe-be-postgres-backup.service`
- `pe-be-postgres-backup.timer`

These units are intended for a production Docker Compose deployment launched through `docker-compose.prod.yml`.

The new workout photo cleanup unit auto-detects the two known checkout roots:

- `/srv/pe-be`
- `/home/deploy/apps/pe-be/pe-be`

The older units in this directory still assume `/srv/pe-be`. On hosts that use a different checkout root, update those existing service files before enabling them.

## Install

The VPS deploy workflow installs every unit in this directory (rewriting `/srv/pe-be` to the deploy path) and enables every timer. To install manually, copy the files to `/etc/systemd/system/` on the VPS:

```bash
sudo cp backend/deploy/systemd/pe-be-chat-attachment-cleanup.service /etc/systemd/system/
sudo cp backend/deploy/systemd/pe-be-chat-attachment-cleanup.timer /etc/systemd/system/
sudo cp backend/deploy/systemd/pe-be-exercise-image-cleanup.service /etc/systemd/system/
sudo cp backend/deploy/systemd/pe-be-exercise-image-cleanup.timer /etc/systemd/system/
sudo cp backend/deploy/systemd/pe-be-close-stale-open-workouts.service /etc/systemd/system/
sudo cp backend/deploy/systemd/pe-be-close-stale-open-workouts.timer /etc/systemd/system/
sudo cp backend/deploy/systemd/pe-be-workout-photo-cleanup.service /etc/systemd/system/
sudo cp backend/deploy/systemd/pe-be-workout-photo-cleanup.timer /etc/systemd/system/
sudo cp backend/deploy/systemd/pe-be-postgres-backup.service /etc/systemd/system/
sudo cp backend/deploy/systemd/pe-be-postgres-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now pe-be-chat-attachment-cleanup.timer
sudo systemctl enable --now pe-be-exercise-image-cleanup.timer
sudo systemctl enable --now pe-be-close-stale-open-workouts.timer
sudo systemctl enable --now pe-be-workout-photo-cleanup.timer
sudo systemctl enable --now pe-be-postgres-backup.timer
```

If your checkout path is not one of those two locations, update `ExecStart=` in the workout photo cleanup service before enabling it. For the older units, continue updating their existing path-specific fields as needed.

Postgres backups also require `/root/.config/pe-be-backup.env` and an encryption passphrase file on the VPS. See `backend/deploy/backups/README.md` for the full backup and restore runbook.

## Operator Controls

The backend container receives these env vars from `backend/.env.production` via `docker-compose.prod.yml`:

```bash
JOB_CHAT_ATTACHMENT_CLEANUP_ENABLED=true
JOB_EXERCISE_IMAGE_CLEANUP_ENABLED=true
JOB_CLOSE_STALE_OPEN_WORKOUTS_ENABLED=true
JOB_WORKOUT_PHOTO_CLEANUP_ENABLED=true
```

Env flow for these jobs is:

1. `systemd` starts the oneshot service from the detected app checkout.
2. The service runs `backend/deploy/blue-green.sh run ...`, which reads the active color from `config/active-backend.env` and runs `docker compose -f docker-compose.prod.yml run --rm -T <backend-blue|backend-green> ...`.
3. Compose injects the configured job env vars into the ephemeral backend container from `backend/.env.production` via `docker-compose.prod.yml`.
4. The backend process reads those env vars through `src.core.config.Settings`.

To disable the job without masking the timer:

```bash
JOB_CHAT_ATTACHMENT_CLEANUP_ENABLED=false
JOB_EXERCISE_IMAGE_CLEANUP_ENABLED=false
JOB_CLOSE_STALE_OPEN_WORKOUTS_ENABLED=false
JOB_WORKOUT_PHOTO_CLEANUP_ENABLED=false
```

Because the service uses `docker compose run`, Compose re-reads `backend/.env.production` on each invocation. No timer restart is required for the next scheduled run to pick up the new value.

## Verify

Check the timer:

```bash
sudo systemctl status pe-be-chat-attachment-cleanup.timer
sudo systemctl status pe-be-exercise-image-cleanup.timer
sudo systemctl status pe-be-close-stale-open-workouts.timer
sudo systemctl status pe-be-workout-photo-cleanup.timer
sudo systemctl status pe-be-postgres-backup.timer
sudo systemctl list-timers --all | grep pe-be-chat-attachment-cleanup
sudo systemctl list-timers --all | grep pe-be-exercise-image-cleanup
sudo systemctl list-timers --all | grep pe-be-close-stale-open-workouts
sudo systemctl list-timers --all | grep pe-be-workout-photo-cleanup
sudo systemctl list-timers --all | grep pe-be-postgres-backup
```

Run the job manually through the same container path used by the service:

```bash
cd /srv/pe-be  # or /home/deploy/apps/pe-be/pe-be on the current VPS
bash backend/deploy/blue-green.sh run python -m src.jobs.chat_attachment_cleanup
bash backend/deploy/blue-green.sh run python -m src.jobs.exercise_image_cleanup
bash backend/deploy/blue-green.sh run python -m src.jobs.close_stale_open_workouts
bash backend/deploy/blue-green.sh run python -m src.jobs.workout_photo_cleanup
sudo systemctl start pe-be-postgres-backup.service
```

Inspect service logs:

```bash
sudo journalctl -u pe-be-chat-attachment-cleanup.service -n 50 --no-pager
sudo journalctl -u pe-be-exercise-image-cleanup.service -n 50 --no-pager
sudo journalctl -u pe-be-close-stale-open-workouts.service -n 50 --no-pager
sudo journalctl -u pe-be-workout-photo-cleanup.service -n 50 --no-pager
sudo journalctl -u pe-be-postgres-backup.service -n 50 --no-pager
```

## Overlap Check

The job uses Postgres advisory locking. A second overlapping run should log `status=skipped`.

To verify on the VPS:

1. Start one manual run.
2. Start a second manual run before the first finishes.
3. Confirm the second run logs `Job skipped ... status=skipped`.

The repo also has unit coverage for this behavior in `backend/tests/test_jobs_shared.py`.

## Schedules

- `pe-be-chat-attachment-cleanup.timer`: hourly
- `pe-be-exercise-image-cleanup.timer`: daily
- `pe-be-workout-photo-cleanup.timer`: daily
- `pe-be-postgres-backup.timer`: daily at `02:30`
- `pe-be-close-stale-open-workouts.timer`: daily at `03:00`
