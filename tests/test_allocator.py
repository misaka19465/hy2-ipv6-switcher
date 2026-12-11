import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from aiohttp.test_utils import TestClient, TestServer
import yaml

from config import Config, source_ip
from generate import generate
from server import create_app
from store import PoolFull, Store


def configuration(directory, capacity=64):
    return Config(network='2001:db8:1::/64', first_address='2001:db8:1::1000',
                  capacity=capacity, password='test-shared-password', token='a' * 43,
                  state_dir=Path(directory))


class MappingTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.config = configuration(self.directory.name)
        self.store = Store(self.config)
        self.store.initialize()

    def test_identity_ignores_ports_and_address_spelling(self):
        pairs = [('[2001:db8::1]:1234', '[2001:0db8:0000::1]:65535'),
                 ('192.0.2.1:1000', '[::ffff:192.0.2.1]:2000')]
        for first, second in pairs:
            self.assertEqual(self.store.allocate(source_ip(first)), self.store.allocate(source_ip(second)))
        self.assertEqual(len(self.store.rows()), 2)
        for invalid in ['2001:db8::1:1234', '192.0.2.1:0', '192.0.2.1:65536',
                        '[fe80::1%eth0]:1234', 'example.com:1234', None]:
            with self.assertRaises(ValueError):
                source_ip(invalid)

    def test_concurrent_sources_never_share_a_slot(self):
        sources = ['2001:db8::1'] * 30 + [f'2001:db8::{number:x}' for number in range(2, 32)]
        with ThreadPoolExecutor(max_workers=12) as executor:
            slots = list(executor.map(self.store.allocate, sources))
        self.assertEqual(len(set(slots[:30])), 1)
        self.assertEqual(len(set(slots)), 31)
        self.assertEqual(len(self.store.rows()), 31)

    def test_pool_full_preserves_existing_mappings(self):
        small = replace(self.config, capacity=2)
        store = Store(small)
        store.initialize()
        first = store.allocate('192.0.2.1')
        second = store.allocate('192.0.2.2')
        self.assertNotEqual(first, second)
        with self.assertRaises(PoolFull):
            store.allocate('192.0.2.3')
        self.assertEqual(store.allocate('192.0.2.1'), first)
        self.assertEqual(len(store.rows()), 2)

    def test_random_high_slot_does_not_exhaust_lower_free_slots(self):
        with patch('store.secrets.choice', side_effect=lambda available: available[-1]):
            first = self.store.allocate('192.0.2.10')
            second = self.store.allocate('192.0.2.11')
        self.assertEqual(first, self.config.capacity)
        self.assertEqual(second, self.config.capacity - 1)
        self.assertEqual(self.store.allocate('192.0.2.10'), first)

    def test_restart_and_live_backup_preserve_identity(self):
        slot = self.store.allocate('192.0.2.12')
        restarted = Store(self.config)
        restarted.initialize()
        self.assertEqual(restarted.allocate('192.0.2.12'), slot)
        destination = Path(self.directory.name) / 'backup.sqlite3'
        self.store.backup(destination)
        with sqlite3.connect(destination) as backup:
            self.assertEqual(backup.execute('SELECT slot FROM mappings WHERE source_ip=?',
                                           ('192.0.2.12',)).fetchone()[0], slot)

    def test_pool_retarget_and_incompatible_database_are_rejected(self):
        with self.assertRaises(ValueError):
            Store(replace(self.config, first_address='2001:db8:1::2000')).initialize()
        with sqlite3.connect(self.config.database) as connection:
            connection.execute('PRAGMA user_version=99')
        with self.assertRaises(ValueError):
            Store(self.config).initialize()

    def test_generator_preserves_site_configuration_and_rejects_routing_overwrite(self):
        original = {'listen': ':443', 'acme': {'domains': ['example.com'], 'type': 'http'},
                    'auth': {'type': 'password', 'password': self.config.password},
                    'masquerade': {'type': 'proxy', 'proxy': {'url': 'https://github.com'},
                                   'listenHTTPS': ':443'}}
        text, rules = generate(self.config, original)
        generated = yaml.safe_load(text)
        self.assertEqual(generated['masquerade'], original['masquerade'])
        self.assertEqual(generated['acme'], original['acme'])
        self.assertEqual(original['auth']['type'], 'password')
        self.assertEqual(yaml.safe_load(rules)[-1], {'outbound': 'reject'})
        with self.assertRaises(ValueError):
            generate(self.config, {**original, 'acl': {'rules': [{'outbound': 'direct'}]}})


class AuthenticationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.config = configuration(self.directory.name, capacity=2)
        self.client = TestClient(TestServer(create_app(self.config)))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        self.directory.cleanup()

    async def request(self, source, password=None, path=None):
        response = await self.client.post(path or self.config.auth_path,
                                          json={'addr': source, 'auth': password or self.config.password, 'tx': 0})
        return response

    async def test_wrong_password_and_unknown_path_cannot_allocate(self):
        response = await self.request('192.0.2.1:1000', password='wrong')
        self.assertEqual(await response.json(), {'ok': False, 'id': ''})
        response = await self.request('192.0.2.1:1000', path='/auth/unknown')
        self.assertEqual(response.status, 404)
        self.assertEqual(Store(self.config).rows(), [])

    async def test_distinct_source_ips_and_pool_exhaustion(self):
        first = await (await self.request('[2001:db8::1]:1000')).json()
        repeat = await (await self.request('[2001:0db8::1]:2000')).json()
        second = await (await self.request('[2001:db8::2]:1000')).json()
        full = await (await self.request('[2001:db8::3]:1000')).json()
        self.assertEqual(first, repeat)
        self.assertTrue(first['ok'])
        self.assertNotEqual(first['id'], second['id'])
        self.assertFalse(full['ok'])

    async def test_malformed_and_oversized_requests_cannot_allocate(self):
        for value in [None, [], {'auth': self.config.password, 'addr': 'broken'}]:
            response = await self.client.post(self.config.auth_path, data=json.dumps(value),
                                              headers={'Content-Type': 'application/json'})
            self.assertEqual(response.status, 400)
        response = await self.client.post(self.config.auth_path, data='x' * 9000)
        self.assertEqual(response.status, 413)
        self.assertEqual(Store(self.config).rows(), [])


if __name__ == '__main__':
    unittest.main()
