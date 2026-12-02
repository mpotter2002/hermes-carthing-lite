"""Current Hermes API integration fixture. All writes stay in its temporary home."""
import hashlib
import json
import sys
import warnings
from pathlib import Path

source, companion, home = map(Path, sys.argv[1:])
sys.path.insert(0, str(source))
with warnings.catch_warnings():
    warnings.simplefilter('ignore', DeprecationWarning)
    from hermes_state import SessionDB
from persistence_assembly import open_persistence, profile_scope, open_persistence_reader
from persistence.conversation.sessions import NewSession
from persistence.core.identity import SessionId

with open_persistence(profile_scope(home=home)) as store:
    store.sessions.create(NewSession(session_id=SessionId('bot-root'), source='desktop'))
    store.sessions.set_title('bot-root', 'Bot Chat')
    store.sessions.end('bot-root', 'compression')
    store.sessions.create(NewSession(session_id=SessionId('bot-tip'), source='desktop', parent_session_id=SessionId('bot-root')))
    store.sessions.create(NewSession(session_id=SessionId('main'), source='desktop'))

# Exercise the actual removed facade methods, not a mock that accepts any name.
with SessionDB(db_path=home / 'state.db', read_only=True) as facade:
    for name in ['get_session_by_title', 'get_compression_tip']:
        assert not hasattr(facade, name), name

before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in home.glob('state.db*')}
sys.path.insert(0, str(companion / 'src'))
from companion_client import HermesStore
observer = HermesStore(source, home)
assert observer.canonical_root_id() == 'bot-root'
assert observer.compression_tip('bot-root') == 'bot-tip'
assert observer.compression_tip('main') == 'main'
after = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in home.glob('state.db*')}
assert after == before, 'read-only metadata lookup changed database files'
with open_persistence_reader(home) as store:
    assert store.read_only
    assert store.sessions.get_by_title('Bot Chat').session_id == 'bot-root'
print(json.dumps({'current_facade_exercised': True, 'root': 'bot-root', 'tip': 'bot-tip',
                  'database_files_unchanged': True}))
