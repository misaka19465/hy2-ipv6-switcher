import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.error import URLError
from urllib.request import Request, urlopen


PROJECT = Path(__file__).resolve().parents[1]


class InstallationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.stage = self.root / 'stage'
        self.runtime = self.stage / 'usr/local/lib/hy2-ipalloc'

    def stage_files(self):
        return subprocess.run(
            [sys.executable, str(PROJECT / 'scripts/install_openrc.py'), '--destdir', str(self.stage)],
            cwd=self.root, capture_output=True, text=True,
        )

    def test_installed_runtime_is_self_contained_and_contains_no_instance_data(self):
        result = self.stage_files()
        self.assertEqual(result.returncode, 0, result.stderr)
        for module in ('admin.py', 'server.py', 'pool.py', 'generate.py'):
            result = subprocess.run([sys.executable, str(self.runtime / module), '--help'],
                                    cwd=self.root, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.stage / 'etc/init.d/hysteria-ipalloc').stat().st_mode & 0o777, 0o755)
        self.assertEqual((self.stage / 'usr/local/sbin/hy2-ipalloc-admin').stat().st_mode & 0o777, 0o755)
        for name in ('config.json', 'config.yaml', 'mappings.sqlite3', 'verification.json'):
            self.assertFalse(list(self.stage.rglob(name)))
        self.assertTrue((self.runtime / 'locales/zh_CN/LC_MESSAGES/hy2-ipalloc.mo').is_file())

    def test_staging_rejects_an_existing_nonempty_directory(self):
        self.stage.mkdir()
        sentinel = self.stage / 'keep.txt'
        sentinel.write_text('keep this file')
        result = self.stage_files()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(sentinel.read_text(), 'keep this file')
        self.assertFalse(self.runtime.exists())

    def test_staged_server_and_admin_work_from_an_unrelated_directory(self):
        result = self.stage_files()
        self.assertEqual(result.returncode, 0, result.stderr)
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            port = listener.getsockname()[1]
        state = self.root / 'state'
        state.mkdir(mode=0o700)
        config = json.loads((PROJECT / 'examples/config.example.json').read_text())
        config.update(capacity=2, password='test-staged-password', token='c' * 43,
                      state_dir=str(state), port=port)
        config_path = self.root / 'config.json'
        config_path.write_text(json.dumps(config))
        with tempfile.TemporaryFile(mode='w+') as logs:
            process = subprocess.Popen(
                [sys.executable, str(self.runtime / 'server.py'), '--config', str(config_path)],
                cwd=self.root, stdout=logs, stderr=logs,
            )
            try:
                url = f'http://127.0.0.1:{port}'
                deadline = time.monotonic() + 5
                while True:
                    try:
                        with urlopen(url + '/health', timeout=0.2) as response:
                            self.assertEqual(json.load(response), {'ok': True})
                        break
                    except (URLError, TimeoutError):
                        if process.poll() is not None or time.monotonic() > deadline:
                            self.fail('staged authentication service did not become ready')
                        time.sleep(0.05)
                payload = json.dumps({'addr': '192.0.2.1:1234', 'auth': config['password']}).encode()
                request = Request(url + '/auth/' + config['token'], data=payload,
                                  headers={'Content-Type': 'application/json'})
                with urlopen(request, timeout=2) as response:
                    self.assertTrue(json.load(response)['ok'])
                result = subprocess.run(
                    [sys.executable, str(self.runtime / 'admin.py'), '--config', str(config_path), 'status'],
                    cwd=self.root, capture_output=True, text=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)['allocated'], 1)
            finally:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=3)
            logs.seek(0)
            content = logs.read()
            self.assertNotIn(config['password'], content)
            self.assertNotIn(config['token'], content)


if __name__ == '__main__':
    unittest.main()
