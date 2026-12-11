import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml


PROJECT = Path(__file__).resolve().parents[1]


class GenerationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.config = json.loads((PROJECT / 'examples/config.example.json').read_text())
        self.config.update(capacity=3, password='test-private-password', token='b' * 43,
                           state_dir=str(self.root / 'state'))
        self.config_path = self.root / 'allocator.json'
        self.config_path.write_text(json.dumps(self.config))
        self.base_path = PROJECT / 'examples/hysteria.example.yaml'
        self.output = self.root / 'generated'

    def generate(self):
        return subprocess.run(
            [sys.executable, str(PROJECT / 'generate.py'), '--config', str(self.config_path),
             '--base', str(self.base_path), '--output-dir', str(self.output)],
            cwd=self.root, capture_output=True, text=True,
        )

    def test_cli_renders_matching_routes_in_private_files(self):
        result = self.generate()
        self.assertEqual(result.returncode, 0, result.stderr)
        server_path = self.output / 'config.yaml'
        rules_path = self.output / 'ipalloc-rules.yaml'
        server = yaml.safe_load(server_path.read_text())
        rules = yaml.safe_load(rules_path.read_text())
        self.assertEqual(len(server['outbounds']), 3)
        self.assertEqual(server['outbounds'][-1]['direct']['bindIPv6'], '2001:db8:1::1002')
        self.assertEqual(server['acl']['rulesFile'], '/etc/hysteria/ipalloc-rules.yaml')
        self.assertEqual(rules[-1], {'outbound': 'reject'})
        self.assertEqual([rule['outbound'] for rule in rules[1:-1]],
                         [outbound['name'] for outbound in server['outbounds']])
        self.assertIn(f':{self.config["port"]}/auth/{self.config["token"]}', server['auth']['http']['url'])
        self.assertEqual(server_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(rules_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.output.stat().st_mode & 0o777, 0o700)
        self.assertNotIn(self.config['password'], result.stdout + result.stderr)
        self.assertNotIn(self.config['token'], result.stdout + result.stderr)
        self.assertFalse(Path(self.config['state_dir']).exists())

    def test_cli_refuses_to_overwrite_an_existing_output_directory(self):
        self.assertEqual(self.generate().returncode, 0)
        original = (self.output / 'config.yaml').read_bytes()
        result = self.generate()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.output / 'config.yaml').read_bytes(), original)

    def test_invalid_input_fails_without_printing_secret_fragments(self):
        self.base_path = self.root / 'invalid.yaml'
        self.base_path.write_text('tls: [test-private-password\n')
        result = self.generate()
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn(self.config['password'], result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        self.assertFalse(self.output.exists())
        self.config_path.write_text('null')
        result = self.generate()
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('Traceback', result.stderr)

    def test_example_secrets_must_be_filled_before_generation(self):
        self.config_path = PROJECT / 'examples/config.example.json'
        result = self.generate()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.output.exists())

    def test_help_uses_the_simplified_chinese_catalog(self):
        result = subprocess.run(
            [sys.executable, str(PROJECT / 'generate.py'), '--help'], cwd=self.root,
            capture_output=True, text=True, env={**os.environ, 'LANGUAGE': 'zh_CN'},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('生成 HY2 IPv6 出口配置及 ACL 规则', result.stdout)


if __name__ == '__main__':
    unittest.main()
