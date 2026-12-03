"""Activity-only authority listing fixtures. No live gateway or device calls."""
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'src'))
import companion_activity as ca
import companion_client as cc

try:
    from websockets.asyncio.server import serve
except ImportError:
    serve = None


def _subprotocol(value: str):
    from websockets.typing import Subprotocol
    return Subprotocol(value)


class ActivityProjectionTests(unittest.TestCase):
    def test_main_opt_in_is_exact_and_disabled_by_default(self):
        client = object.__new__(ca.ActivityCompanionClient)
        client.store = mock.Mock()
        client.store.canonical_root_id.return_value = 'bot-chat'
        client.main_session_id = ''
        self.assertEqual(client._session_ids(), ['bot-chat'])
        client.main_session_id = 'main'
        self.assertEqual(client._session_ids(), ['main', 'bot-chat'])
        client.store.canonical_root_id.return_value = 'main'
        self.assertEqual(client._session_ids(), ['main'])
        for invalid in (None, 7, ' main', 'main ', 'x' * 257):
            with self.subTest(invalid=invalid), self.assertRaises(cc.CompanionError):
                ca.ActivityCompanionClient(main_session_id=invalid)

    def test_main_activity_without_a_bot_chat_registry_owner(self):
        snapshot = ca.project_activity({'sessions': [
            {'id': 'main', 'status': 'working', 'title': 'PRIVATE TITLE', 'preview': 'PRIVATE MESSAGE'},
            {'id': 'unrelated', 'status': 'working'},
        ]}, ['main', 'bot-chat'])
        self.assertEqual(snapshot['session_id'], 'main')
        self.assertEqual(snapshot['activity'], 'running')
        self.assertIsNone(snapshot['reply'])
        self.assertIsNone(snapshot['image'])
        self.assertIsNone(snapshot['tool'])
        self.assertNotIn('PRIVATE', str(snapshot))

    def test_bot_chat_activity_is_not_hidden_by_an_idle_main_chat(self):
        snapshot = ca.project_activity({'sessions': [
            {'id': 'main', 'status': 'idle'}, {'id': 'bot-chat', 'status': 'working'},
        ]}, ['main', 'bot-chat'])
        self.assertEqual((snapshot['session_id'], snapshot['activity']), ('bot-chat', 'running'))
        self.assertEqual(ca.project_activity({'sessions': []}, ['main'])['activity'], 'unknown')
        self.assertEqual(ca.project_activity({'sessions': [
            {'id': 'foreign', 'status': 'working'}]}, ['main'])['activity'], 'unknown')

    def test_phase_mapping_and_ambiguity_fail_closed(self):
        for status, expected in [('starting', 'thinking'), ('working', 'running'),
                                 ('idle', 'idle'), ('waiting', 'unknown'), ('invented', 'unknown')]:
            with self.subTest(status=status):
                self.assertEqual(ca.project_activity({'sessions': [
                    {'id': 'main', 'status': status}]}, ['main'])['activity'], expected)
        for result in ({}, {'sessions': None}, {'sessions': [None]},
                       {'sessions': [{'id': 'main'}, {'id': 'main'}]}):
            with self.subTest(result=result), self.assertRaises(cc.ProtocolError):
                ca.project_activity(result, ['main'])

    def test_standalone_rows_require_verified_runtime_identity(self):
        rows = {'sessions': [
            {'id': 'main', 'session_key': 'main', 'status': 'working'},
            {'id': 'other-runtime', 'session_key': 'main', 'status': 'working'},
        ]}
        self.assertEqual(ca.project_activity(rows, ['main'], {})['activity'], 'unknown')
        self.assertEqual(ca.project_activity(rows, ['main'], {'verified-runtime': ('main', 'main')})['activity'], 'unknown')
        with self.assertRaises(cc.ProtocolError):
            ca.project_activity({'sessions': [{'id': [], 'status': 'working'}]}, ['main'], {})

    def test_standalone_runtime_cannot_claim_an_unrelated_durable_key(self):
        result = {'sessions': [{'id': 'runtime', 'session_key': 'foreign', 'status': 'working'}]}
        snapshot = ca.project_activity(result, ['main'], {'runtime': ('main', 'tip')})
        self.assertEqual(snapshot['activity'], 'unknown')
        for key in ['main', 'tip']:
            result['sessions'][0]['session_key'] = key
            self.assertEqual(ca.project_activity(result, ['main'], {'runtime': ('main', 'tip')})['activity'], 'running')

    def test_bot_chat_uses_logical_root_not_physical_compression_tip(self):
        from types import SimpleNamespace
        store = object.__new__(cc.HermesStore)
        store.profile_home = Path('/unused-fixture-home')
        reader = mock.MagicMock()
        metadata = reader.__enter__.return_value
        metadata.sessions.get_by_title.return_value = SimpleNamespace(session_id='logical-root')
        metadata.lineage.tip.return_value = 'physical-tip'
        store._reader = mock.Mock(return_value=reader)
        self.assertEqual(store.canonical_root_id(), 'logical-root')
        metadata.lineage.tip.assert_not_called()
        store._reader.assert_called_once_with(store.profile_home)
        self.assertEqual(store.compression_tip('logical-root'), 'physical-tip')
        metadata.lineage.tip.assert_called_once_with('logical-root')
        self.assertEqual(reader.__exit__.call_count, 2)


@unittest.skipIf(serve is None, 'Use the existing managed interpreter for WebSocket tests')
class ActivityReconnectTests(unittest.IsolatedAsyncioTestCase):
    async def test_malformed_ready_does_not_escape_reconnect_loop(self):
        async def gateway(socket):
            await socket.send(json.dumps({'method': 'event', 'params': None}))
            await socket.wait_closed()

        assert serve is not None
        async with serve(gateway, '127.0.0.1', 0, subprotocols=[_subprotocol(cc.WS_PROTOCOL)]) as server:
            port = next(iter(server.sockets)).getsockname()[1]
            client = object.__new__(ca.ActivityCompanionClient)
            client.origin = f'http://127.0.0.1:{port}'
            client.main_session_id = 'main'
            client.auth = mock.Mock()
            client.auth.ticket.return_value = 'fixture-ticket'
            snapshots = []
            client._write_snapshot = lambda snapshot: snapshots.append(snapshot)
            await client.run(.05)
        self.assertEqual(snapshots[-1]['activity'], 'unknown')

    async def test_standalone_feed_maps_verified_runtime_owner_to_bot_chat(self):
        calls, snapshots = [], []

        async def gateway(socket):
            await socket.send(json.dumps({'method': 'event', 'params': {
                'type': 'gateway.ready', 'payload': {'replay_epoch': 'standalone'}}}))
            async for raw in socket:
                request = json.loads(raw)
                calls.append(request)
                state = 'working' if len(calls) == 1 else 'idle'
                await socket.send(json.dumps({'id': request['id'], 'result': {'sessions': [
                    {'id': 'runtime-bot', 'session_key': 'compressed-tip', 'status': state,
                     'preview': 'PRIVATE BODY'},
                    {'id': 'foreign-runtime', 'status': 'working'},
                ]}}))

        assert serve is not None
        async with serve(gateway, '127.0.0.1', 0, subprotocols=[_subprotocol(cc.WS_PROTOCOL)]) as server:
            port = next(iter(server.sockets)).getsockname()[1]
            client = object.__new__(ca.ActivityCompanionClient)
            client.origin = f'http://127.0.0.1:{port}'
            client.source = Path('/fixture-source')
            client.registry = Path('/fixture-registry')
            client.main_session_id = 'main'
            client.auth = mock.Mock()
            client.auth.ticket.return_value = 'fixture-ticket'
            client.store = mock.Mock()
            client.store.canonical_root_id.return_value = 'bot-chat'
            client.store.compression_tip.return_value = 'compressed-tip'
            client._write_snapshot = lambda snapshot: snapshots.append(snapshot)
            pin = cc.OwnerPin('bot-chat', 'runtime-bot', 'lease', 123, 1.0)
            with mock.patch.object(cc, 'POLL_SECONDS', .005), \
                 mock.patch.object(cc, 'read_registry', return_value=[]), \
                 mock.patch.object(cc, 'resolve_owner', side_effect=lambda entries, sid, source: pin if sid == 'bot-chat' else None):
                await client.run(.05)
        self.assertTrue(calls, 'standalone readiness must reach the passive listing')
        self.assertEqual(client.feed_status['mode'], 'standalone')
        self.assertEqual(client.feed_status['stage'], 'polling')
        self.assertGreaterEqual(client.feed_status['listings_received'], 1)
        self.assertIn('running', [s['activity'] for s in snapshots])
        self.assertEqual((snapshots[-1]['session_id'], snapshots[-1]['activity']), ('bot-chat', 'idle'))
        self.assertTrue(all(c['method'] == 'session.active_list' for c in calls))
        self.assertNotIn('PRIVATE', str(snapshots))

    async def test_standalone_lease_change_during_listing_drops_activity(self):
        calls, snapshots = [], []

        async def gateway(socket):
            await socket.send(json.dumps({'method': 'event', 'params': {
                'type': 'gateway.ready', 'payload': {}}}))
            request = json.loads(await socket.recv())
            calls.append(request)
            await socket.send(json.dumps({'id': request['id'], 'result': {
                'sessions': [{'id': 'runtime', 'session_key': 'main', 'status': 'working'}]}}))
            await socket.wait_closed()

        assert serve is not None
        async with serve(gateway, '127.0.0.1', 0, subprotocols=[_subprotocol(cc.WS_PROTOCOL)]) as server:
            port = next(iter(server.sockets)).getsockname()[1]
            client = object.__new__(ca.ActivityCompanionClient)
            client.origin = f'http://127.0.0.1:{port}'
            client.main_session_id = 'main'
            client.auth = mock.Mock()
            client.auth.ticket.return_value = 'fixture-ticket'
            client.store = mock.Mock()
            client.store.canonical_root_id.return_value = 'bot-chat'
            client.store.compression_tip.return_value = 'compressed-tip'
            client._write_snapshot = lambda snapshot: snapshots.append(snapshot)
            before = cc.OwnerPin('main', 'runtime', 'old-lease', 123, 1.0)
            after = cc.OwnerPin('main', 'runtime', 'new-lease', 123, 1.0)
            with mock.patch.object(client, '_legacy_owners', side_effect=[{'main': before}, {'main': after}]):
                await client.run(.05)
        self.assertEqual(len(calls), 1)
        self.assertEqual(client.feed_status['listings_received'], 1)
        self.assertTrue(all(s['activity'] == 'unknown' for s in snapshots))

    async def test_reacquires_existing_main_after_restart_and_then_returns_idle(self):
        connections, polls = 0, 0
        calls, snapshots = [], []

        async def gateway(socket):
            nonlocal connections, polls
            connections += 1
            connection = connections
            await socket.send(json.dumps({'method': 'event', 'params': {
                'type': 'gateway.ready', 'payload': {'session_authority': True, 'replay_epoch': str(connection)}}}))
            async for raw in socket:
                request = json.loads(raw)
                calls.append(request)
                self.assertEqual(request['method'], 'session.active_list')
                self.assertEqual(request['params'], {'profile': 'default'})
                polls += 1
                rows = [] if polls == 1 else [{'id': 'main', 'status': 'working' if polls < 5 else 'idle',
                                               'preview': 'PRIVATE BODY', 'title': 'PRIVATE TITLE'}]
                await socket.send(json.dumps({'id': request['id'], 'result': {'sessions': rows}}))
                if connection == 1 and polls == 2:
                    await socket.close(code=1001, reason='fixture gateway restart')
                    return

        assert serve is not None
        async with serve(gateway, '127.0.0.1', 0, subprotocols=[_subprotocol(cc.WS_PROTOCOL)]) as server:
            port = next(iter(server.sockets)).getsockname()[1]
            client = object.__new__(ca.ActivityCompanionClient)
            client.origin = f'http://127.0.0.1:{port}'
            client.main_session_id = 'main'
            client.auth = mock.Mock()
            client.auth.ticket.return_value = 'fixture-ticket'
            client.store = mock.Mock()
            client.store.canonical_root_id.return_value = 'bot-chat'
            client.store.compression_tip.return_value = 'compressed-tip'
            client._write_snapshot = lambda snapshot: snapshots.append(snapshot)
            with mock.patch.object(cc, 'POLL_SECONDS', .01):
                await client.run(.8)
        self.assertGreaterEqual(connections, 2)
        self.assertGreaterEqual(polls, 5)
        activities = [snapshot['activity'] for snapshot in snapshots]
        self.assertIn('running', activities)
        self.assertEqual(activities[-1], 'idle')
        self.assertIn('unknown', activities[activities.index('running') + 1:])
        self.assertTrue(all(snapshot['reply'] is None and snapshot['image'] is None for snapshot in snapshots))
        self.assertNotIn('PRIVATE', str(snapshots))
        client.store.latest_reply.assert_not_called()
        client.store.canonical_id.assert_not_called()
        self.assertTrue(all(call['method'] == 'session.active_list' for call in calls))


if __name__ == '__main__':
    unittest.main()
