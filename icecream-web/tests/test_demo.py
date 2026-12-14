"""Regression checks for the isolated rehearsal mode and alert timing."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import Freezer


class DemoScenarioTests(unittest.TestCase):
    def test_temperature_alarm_waits_then_resolves(self):
        with tempfile.TemporaryDirectory() as directory:
            now = [10000.0]
            with patch('app.time.time', side_effect=lambda: now[0]):
                freezer = Freezer(Path(directory) / 'demo.db', presentation=True)
                self.assertEqual((freezer.settings['min_temp'], freezer.settings['max_temp']), (15, 20))
                self.assertEqual(freezer.status()['events'], [])
                freezer.update('/api/scenario', {'scenario': 'hot'})
                self.assertGreaterEqual(freezer.status()['temperature'], 20)
                now[0] += 4
                freezer.sample()
                self.assertEqual(freezer.status()['events'], [])
                now[0] += 2
                freezer.sample()
                events = freezer.status()['events']
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0]['kind'], 'temperature')
                self.assertIsNone(events[0]['resolved'])
                freezer.update('/api/scenario', {'scenario': 'normal'})
                self.assertIsNotNone(freezer.status()['events'][0]['resolved'])

    def test_existing_settings_survive_reopening(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / 'demo.db'
            freezer = Freezer(database, presentation=True)
            with freezer.db() as db:
                changed = dict(freezer.settings, min_temp=16)
                db.execute('UPDATE settings SET body=? WHERE id=1', (json.dumps(changed),))
            reopened = Freezer(database, presentation=True)
            self.assertEqual(reopened.settings['min_temp'], 16)

    def test_actual_mode_uses_sensor_and_rejects_demo_control(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sensor = root / 'sensors' / '28-test'
            sensor.mkdir(parents=True)
            (sensor / 'w1_slave').write_text('aa YES\naa t=18500\n')
            freezer = Freezer(root / 'live.db', live=True, sensor_root=sensor.parent)
            self.assertEqual(freezer.status()['temperature'], 18.5)
            self.assertEqual((freezer.settings['min_temp'], freezer.settings['max_temp']), (-22, -15))
            with self.assertRaises(ValueError):
                freezer.update('/api/scenario', {'scenario': 'hot'})


if __name__ == '__main__':
    unittest.main()
