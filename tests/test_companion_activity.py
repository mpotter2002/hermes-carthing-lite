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

    def test_bot_chat_uses_logical_root_not_physical_compression_tip(self):
        store = object.__new__(cc.HermesStore)
        store.profile_home = Path('/unused-fixture-home')
        db = mock.Mock()
        db.get_session_by_title.return_value = {'id': 'logical-root'}
        db.get_compression_tip.return_value = 'physical-tip'
        store._db_type = mock.Mock(return_value=db)
        self.assertEqual(store.canonical_root_id(), 'logical-root')
        db.get_compression_tip.assert_not_called()
        store._db_type.assert_called_once_with(db_path=store.profile_home / 'state.db', read_only=True)
        db.close.assert_called_once()


@unittest.skipIf(serve is None, 'Use the existing managed interpreter for WebSocket tests')
class ActivityReconnectTests(unittest.IsolatedAsyncioTestCase):
    async def test_malformed_ready_does_not_escape_reconnect_loop(self):
        async def gateway(socket):
            await socket.send(json.dumps({'method': 'event', 'params': None}))
            await socket.wait_closed()

        assert serve is not None
        async with serve(gateway, '127.0.0.1', 0, subprotocols=[cc.WS_PROTOCOL]) as server:
            port = next(iter(server.sockets)).getsockname()[1]
            client = object.__new__(ca.ActivityCompanionClient)
            client.origin = f'http://127.0.0.1:{port}'
            client.main_session_id = 'main'
            client.auth = mock.Mock()
            client.auth.ticket.return_value = 'fixture-ticket'
            snapshots = []
            client._write_snapshot = snapshots.append
            await client.run(.05)
        self.assertEqual(snapshots[-1]['activity'], 'unknown')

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

        async with serve(gateway, '127.0.0.1', 0, subprotocols=[cc.WS_PROTOCOL]) as server:
            port = next(iter(server.sockets)).getsockname()[1]
            client = object.__new__(ca.ActivityCompanionClient)
            client.origin = f'http://127.0.0.1:{port}'
            client.main_session_id = 'main'
            client.auth = mock.Mock()
            client.auth.ticket.return_value = 'fixture-ticket'
            client.store = mock.Mock()
            client.store.canonical_root_id.return_value = 'bot-chat'
            client._write_snapshot = snapshots.append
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
