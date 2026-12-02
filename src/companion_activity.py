"""Passive activity projection for existing authority-owned default-profile chats."""
from __future__ import annotations

import asyncio
import json
import time

import companion_client as cc


class ActivityRpcClient:
    """One passive method, no targeted reads that could restore/adopt a session."""

    def __init__(self, websocket):
        self.websocket = websocket
        self.next_id = 1

    async def call(self) -> dict:
        request_id = self.next_id
        self.next_id += 1
        request = {'jsonrpc': '2.0', 'id': request_id, 'method': 'session.active_list',
                   'params': {'profile': 'default'}}
        await asyncio.wait_for(self.websocket.send(json.dumps(request)), cc.REQUEST_TIMEOUT)
        while True:
            raw = await asyncio.wait_for(self.websocket.recv(), cc.REQUEST_TIMEOUT)
            if not isinstance(raw, str) or len(raw.encode('utf-8')) > cc.MAX_WS_MESSAGE:
                raise cc.ProtocolError('invalid activity response')
            response = json.loads(raw)
            if not isinstance(response, dict):
                raise cc.ProtocolError('invalid activity response')
            if response.get('id') != request_id:
                if response.get('method') == 'event':
                    continue
                raise cc.ProtocolError('unexpected activity response')
            if 'error' in response or not isinstance(response.get('result'), dict):
                raise cc.ProtocolError('activity listing unavailable')
            return response['result']


class ActivityCompanionClient(cc.CompanionClient):
    """Observe Bot Chat and an explicitly configured main chat, without adopting either."""

    def __init__(self, *args, main_session_id: str = '', **kwargs):
        if not isinstance(main_session_id, str) or len(main_session_id) > 256 \
                or main_session_id != main_session_id.strip():
            raise cc.CompanionError('invalid explicit main session identity')
        self.main_session_id = main_session_id
        super().__init__(*args, **kwargs)

    def _session_ids(self) -> list[str]:
        canonical = self.store.canonical_root_id()
        return list(dict.fromkeys(sid for sid in (self.main_session_id, canonical) if sid))

    async def _observe_activity(self, deadline: float) -> None:
        import websockets
        from websockets.typing import Subprotocol
        async with websockets.connect(
            self._ws_url(), subprotocols=[Subprotocol(cc.WS_PROTOCOL),
                                         Subprotocol(cc.WS_TICKET_PREFIX + self.auth.ticket())],
            open_timeout=cc.REQUEST_TIMEOUT, close_timeout=cc.REQUEST_TIMEOUT,
            max_size=cc.MAX_WS_MESSAGE, ping_interval=20, ping_timeout=cc.REQUEST_TIMEOUT,
        ) as websocket:
            if websocket.subprotocol != cc.WS_PROTOCOL:
                raise cc.ProtocolError('gateway did not select the public protocol')
            ready = json.loads(await asyncio.wait_for(websocket.recv(), cc.REQUEST_TIMEOUT))
            params = ready.get('params') if isinstance(ready, dict) else None
            payload = params.get('payload') if isinstance(params, dict) else None
            if not (isinstance(ready, dict) and ready.get('method') == 'event'
                    and isinstance(params, dict) and params.get('type') == 'gateway.ready' and isinstance(payload, dict)
                    and payload.get('session_authority') is True):
                raise cc.ProtocolError('canonical activity feed unavailable')
            rpc = ActivityRpcClient(websocket)
            while time.monotonic() < deadline:
                # Re-read logical identities on every poll. A reconnect or missing row
                # never gates rediscovery on a local registry entry or a new turn.
                targets = self._session_ids()
                self._write_snapshot(project_activity(await rpc.call(), targets))
                await asyncio.sleep(min(cc.POLL_SECONDS, max(0.0, deadline - time.monotonic())))

    async def run(self, duration: float) -> None:
        from websockets.exceptions import ConnectionClosed
        deadline = time.monotonic() + duration
        backoff = .5
        self._write_snapshot(cc.unknown_snapshot())
        while time.monotonic() < deadline:
            try:
                await self._observe_activity(deadline)
                backoff = .5
            except cc.AuthRequired:
                raise
            except (cc.CompanionError, OSError, asyncio.TimeoutError, ConnectionClosed, ValueError):
                # Never retain stale work, reply text or a guessed idle state.
                self._write_snapshot(cc.unknown_snapshot(self.main_session_id or cc.SENTINEL_SESSION_ID))
            delay = min(backoff, max(0.0, deadline - time.monotonic()))
            if delay:
                await asyncio.sleep(delay)
            backoff = min(backoff * 2, 8.0)


def project_activity(result: dict, session_ids: list[str]) -> dict:
    snapshot = cc.unknown_snapshot(session_ids[0] if session_ids else cc.SENTINEL_SESSION_ID)
    rows = result.get('sessions')
    if not isinstance(rows, list) or len(rows) > 1000:
        raise cc.ProtocolError('invalid activity listing')
    selected = {}
    for row in rows:
        if not isinstance(row, dict):
            raise cc.ProtocolError('invalid activity row')
        sid = row.get('id')
        if sid not in session_ids:
            continue
        if sid in selected:
            raise cc.ProtocolError('ambiguous activity identity')
        selected[sid] = row.get('status')
    # Prefer real work over idle rows, and the explicit main chat on a tie.
    phases = {'working': 'running', 'starting': 'thinking', 'idle': 'idle'}
    for status in ('working', 'starting', 'waiting', 'idle'):
        for sid in session_ids:
            if selected.get(sid) == status:
                snapshot['session_id'] = sid
                snapshot['activity'] = phases.get(status, 'unknown')
                return snapshot
    return snapshot
