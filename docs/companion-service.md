# Persistent companion service

`src/companion_service.py` keeps the Car Thing face mirroring **activity only** for
the default canonical Bot Chat and, after explicit opt-in, one main desktop chat.
It polls the passive `session.active_list` feed on either a canonical gateway or
a standalone `hermes serve` backend. It never resumes,
adopts, activates, creates, submits to, or leases a session, and never reads a
transcript or reply. The separate legacy content/preview client remains available
unchanged, but the persistent service no longer depends on legacy runtime-ID
`session.status`, which current canonical gateways do not serve.

## Pieces

- Pi: systemd user unit `deploy/hermes-carthing-companion.service`. Linger keeps it
  running without a login session. It restarts on failure (15 s delay) and stops
  restarting with exit status 78 when the saved login is missing or rejected.
  Limits: `MemoryMax=256M`, `CPUQuota=40%`, `Nice=10`. Logs go to the user journal
  and record state changes only.
- Car Thing: the existing supervisord `program:chromium` boots
  `file:///var/hermes-face-v1-preview/device.html?companion=1&transport=push`.
  Without a feed the page shows the face with Unknown status.
- Device link: each snapshot is pushed through the existing exact-page CDP bridge.
  When USB is absent, the device reboots, or the page is not the face page, the
  service retries with backoff from 2 s up to 30 s. It never navigates the device.

## Activity identity, restart recovery and main-chat opt-in

Set `HERMES_COMPANION_MAIN_SESSION` in the existing private environment file to
an explicitly approved **durable default-profile chat ID**, then use the
updated unit's `--main-session-id` argument. Blank disables main-chat mirroring;
there is no latest-chat or arbitrary-desktop fallback. The repository does not
contain the owner's real chat ID, gateway or token. Updating live configuration
and restarting/installing the service remain separate owner-approved operations.

The Bot Chat target is its exact-title logical root, not its compression tip or
an eight-character legacy runtime ID. On an authority-backed gateway, each poll
rediscovers that root and matches the fresh listing directly. On standalone
`hermes serve`, readiness does not advertise `session_authority`, and listing IDs
are runtime IDs instead. The companion maps them only through the configured
default profile's existing `runtime/active_sessions.json` ownership records.
The existing owner validator checks the exact durable ID, desktop surface,
runtime ID, lease, live PID/start time and configured Hermes application. That
owner must remain identical before and after the listing request; missing,
changed or ambiguous ownership produces Unknown. The row's `session_key` must
also match the selected durable root or its read-only verified compression tip.
Titles and previews cannot select a chat.
Work in either selected chat wins over idle in the other. Main wins a tie. Other
profiles and unselected chats cannot become the displayed target.

`working` maps to the Working animation, including streamed responses;
`starting` maps to Thinking; `idle` maps to Idle. The feed does not distinguish
reasoning from streaming within `working`, so the client does not invent those
subphases. Waiting-for-input, missing/invalid status and no matching row report
Unknown rather than falsely claiming computation or idle. All snapshots have
null reply, image and tool; only the existing fixed Status card is projected.
Titles, previews, model names, message counts and any other returned text are
never forwarded to the device.

After a disconnect the client clears inferred work and reconnects with capped
backoff. A missing row remains Unknown and is polled again, so an already-owned
session restored after restart is observed without waiting for a new session or
turn. **A truly dormant legacy chat absent from the authority cannot be made
live by this passive client.** No targeted read is issued to force adoption;
that would require separately approved backend recovery.

Offline tests cover an empty listing, an existing main chat appearing, a gateway
socket restart, reacquisition of that same canonical ID without any resume or
new-turn request, and transition back to Idle. They are not physical-device
acceptance. Confirm real Working/Idle on the Car Thing after an approved rollout
and ordinary owner activity. Do not inject fake production activity as proof.
Watchtower alert suppression is outside this change.

## Current Hermes storage regression

Activity-only root and compression lookups use `open_persistence_reader`,
`sessions.get_by_title(...).session_id` and `lineage.tip(...)`. They do not call
the retired `SessionDB.get_session_by_title` or `get_compression_tip` facade
methods. The separate legacy content client is outside this activity repair.

Run the complete suite with the current Hermes source available:

```sh
HERMES_COMPANION_TEST_SOURCE="$HOME/.hermes/hermes-agent" python3 -m unittest discover -s tests -v
```

Use an existing interpreter with that checkout's dependencies. The integration
regression runs in a subprocess with a temporary home, creates only fixture
session metadata, exercises the real current facade's removed-method behavior,
and verifies root/tip reads leave all database file bytes unchanged. Without
`HERMES_COMPANION_TEST_SOURCE`, that regression explicitly skips; a skipped
integration regression is not current-backend acceptance.

## Login session at rest

`companion_service.py login` runs the existing native PKCE sign-in once. Only the
rotating refresh token, provider and user id are saved, in
`~/.local/state/hermes-carthing-companion/session.json` (file 0600, directory 0700,
no symlinks). Access tokens stay in memory. Every rotation rewrites the file
atomically. A rejected refresh (HTTP 400/401/403) deletes the file and exits 78.
Network failures and 5xx keep the session and retry.

## Monitoring

`~/.local/state/hermes-carthing-companion/status.json` is rewritten at most once a
minute with device connects, delivery failures, applied snapshots, last delivery
time, current activity and peak RSS. The `feed` object records only the fixed
`stage`, `mode` and `listings_received` counter. `mode` distinguishes `authority`
from `standalone`; `stage: polling` and an increasing listing count establish
that listing responses passed projection. An Unknown snapshot with a different
stage identifies the failed boundary without logging credentials or RPC bodies.

```
systemctl --user status hermes-carthing-companion
journalctl _SYSTEMD_USER_UNIT=hermes-carthing-companion.service --since today
```

## Install

```
cp deploy/hermes-carthing-companion.env.example ~/.config/hermes-carthing-companion.env
chmod 600 ~/.config/hermes-carthing-companion.env   # then set origin and serial
python3 src/companion_service.py login --hermes-source ~/.hermes/hermes-agent \
  --profile-home ~/.hermes --origin "$ORIGIN" --output ~/projects/carthing-companion-staging/companion.json
cp deploy/hermes-carthing-companion.service ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now hermes-carthing-companion
```

## Rollback

```
systemctl --user disable --now hermes-carthing-companion
rm ~/.config/systemd/user/hermes-carthing-companion.service ~/.local/state/hermes-carthing-companion/session.json
systemctl --user daemon-reload
```

On the Car Thing, restore the saved `supervisord.conf` backup (root is mounted
read-only, so remount rw, copy, remount ro), then run
`supervisorctl reread && supervisorctl update chromium`.
