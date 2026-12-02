"""The persistent service must use the passive activity path, not legacy status/replay."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'src'))
import companion_activity as ca
import companion_service as service


class ActivityServiceTests(unittest.TestCase):
    def test_service_wires_explicit_main_to_activity_only_client(self):
        source, profile, output = Path('/source'), Path('/profile'), Path('/output/snapshot.json')
        args = SimpleNamespace(hermes_source=str(source), profile_home=str(profile), output=str(output),
                               state_dir='/unused-state', origin='https://fixture.example', serial='fixture',
                               main_session_id='main')
        client = mock.Mock()
        client.run = mock.AsyncMock()
        with mock.patch.object(service.cc, 'validate_locations', return_value=(source, profile, output)), \
                mock.patch.object(service.TokenStore, 'load', return_value=mock.Mock()), \
                mock.patch.object(service.cc, 'AuthSession') as auth, \
                mock.patch.object(service.cc, 'CompanionClient') as legacy, \
                mock.patch.object(ca, 'ActivityCompanionClient', return_value=client) as factory, \
                mock.patch.object(service, 'DeviceLink') as link, \
                mock.patch.object(service, 'StatusFile'), mock.patch.object(service, 'log'):
            link.return_value.bridge = None
            legacy.return_value.run = mock.AsyncMock()
            self.assertEqual(service.run(args), 0)
        factory.assert_called_once_with(source, profile, args.origin, output, auth.return_value,
                                        main_session_id='main')
        legacy.assert_not_called()
        client.run.assert_awaited_once()


if __name__ == '__main__':
    unittest.main()
