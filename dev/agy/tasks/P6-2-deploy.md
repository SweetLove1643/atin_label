# P6-2: deployment

Read `docs/08-chuyen-du-lieu-va-phat-hanh.md` section 8.2 and `docs/02-tach-app-va-tinh-gon.md` section 2.2. The server is shared with other production services, which must not be affected.

`deploy.sh`, `deploy.sh --rollback`, `backup.sh`, and `docs/van-hanh.md` (Vietnamese operations guide: install, update, backup, restore, uninstall).

- Works only inside its own directory and only on the compose project `atinlabel`. Refuses to run when: another compose project has that name in a different directory, the port is taken, the data directory is inside another application's directory, or free disk is under 30 GB.
- Never: `prune`, `down -v`, `--remove-orphans`, restarting Docker, changing networks or containers of others, `sudo`.
- Resource limits for every service in `docker-compose.yml` (`mem_limit`, `cpus`), low build parallelism, log rotation, `restart: unless-stopped`.
- Secrets are generated once into `.env` with mode 600 and are never printed.
- `--check` prints what would happen and changes nothing.

Acceptance: `bash -n` on every script, `docker compose config -q`, and shellcheck in a container.
