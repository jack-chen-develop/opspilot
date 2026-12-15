import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import paramiko
from cryptography.fernet import Fernet

from ops_agent import api_server as api, config, providers
from ops_agent.credentials import CredentialError
from ops_agent.ssh_pool import SSHConnectionPool, verified_ssh_client


class SecurityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.hosts = self.root / "hosts.json"
        self.models = self.root / "providers.json"
        self.key = self.root / "key"
        self.key.write_bytes(Fernet.generate_key())
        self.key.chmod(0o600)
        for item in (
            patch.dict(os.environ, OPSPILOT_KEY_FILE=str(self.key), OPSPILOT_KNOWN_HOSTS=""),
            patch.object(config, "HOSTS_CONFIG_PATH", self.hosts),
            patch.object(providers, "PROVIDERS_CONFIG_PATH", self.models),
        ):
            item.start()
            self.addCleanup(item.stop)

    def test_legacy_credentials_migrate_on_save(self):
        self.hosts.write_text(json.dumps({"hosts": {"h": {"hostname": "test.invalid", "password": "fake-pass"}}}))
        self.models.write_text(json.dumps({"providers": {"p": {
            "name": "test", "base_url": "https://test.invalid", "model": "demo", "api_key": "fake-token"
        }}}))
        config.save_inventory(config.load_inventory())
        providers.save_providers_store(providers.load_providers_store())
        self.assertNotIn("fake-pass", self.hosts.read_text())
        self.assertNotIn("fake-token", self.models.read_text())
        self.assertEqual(config.load_inventory().get_host().resolve_password(), "fake-pass")
        self.assertEqual(providers.load_providers_store().get_active().resolve_api_key(), "fake-token")
        self.key.write_bytes(Fernet.generate_key())
        for loader in (config.load_inventory, providers.load_providers_store):
            with self.assertRaises(CredentialError):
                loader()

    def test_missing_key_preserves_previous_file_and_env_references(self):
        os.environ.pop("OPSPILOT_KEY_FILE")
        os.environ["TEST_PASS"] = "dummy-value"
        h = config.HostConfig(host_id="h", hostname="test.invalid", password_env="TEST_PASS")
        inv = config.HostsInventory(default_host="h", hosts={"h": h})
        config.save_inventory(inv)
        before = self.hosts.read_bytes()
        self.assertNotIn(b"dummy-value", before)
        self.assertEqual(config.load_inventory().get_host().resolve_password(), "dummy-value")
        h.password = "new-value"
        with self.assertRaises(CredentialError):
            config.save_inventory(inv)
        self.assertEqual(before, self.hosts.read_bytes())

    def test_strict_ssh_policy_and_trust_sources(self):
        os.environ["OPSPILOT_KNOWN_HOSTS"] = str(self.root / "trusted")
        with patch("paramiko.SSHClient") as factory:
            client = verified_ssh_client()
            self.assertIs(client, factory.return_value)
            self.assertEqual(client.load_system_host_keys.call_count, 2)
            client.load_system_host_keys.assert_called_with(os.environ["OPSPILOT_KNOWN_HOSTS"])
            self.assertIsInstance(client.set_missing_host_key_policy.call_args.args[0], paramiko.RejectPolicy)

    async def test_all_ssh_entry_points_stop_when_trust_setup_fails(self):
        host = config.HostConfig(host_id="h", hostname="test.invalid")
        inv = config.HostsInventory(default_host="h", hosts={"h": host})
        with patch.object(api, "load_inventory", return_value=inv), patch("paramiko.SSHClient") as factory:
            client = factory.return_value
            client.load_system_host_keys.side_effect = OSError("private-detail")
            result = SSHConnectionPool().exec_command(host, "uptime")
            self.assertFalse(result["ok"])
            result = await api.api_test_host_connection(api.HostTestRequest(hostname=host.hostname))
            self.assertFalse(result["ok"])
            self.assertNotIn("private-detail", str(result))
            ws = AsyncMock()
            await api.web_ssh_terminal(ws, "h")
            ws.close.assert_awaited()
            self.assertNotIn("private-detail", str(ws.send_text.await_args_list))
            client.connect.assert_not_called()

    async def test_model_failure_is_generic(self):
        with patch.object(api, "load_providers_store") as store, patch.object(
            api, "AsyncOpenAI", side_effect=RuntimeError("private-detail")
        ):
            store.return_value.providers.get.return_value.resolve_api_key.return_value = "placeholder"
            result = await api.api_test_provider("demo")
            self.assertFalse(result["ok"])
            self.assertNotIn("private-detail", str(result))

    async def test_spa_only_serves_entry_point(self):
        index = self.root / "index.html"
        index.write_text("SPA")
        (self.root / "unlisted.txt").write_text("test")
        with patch.object(api, "WEB_DIST_DIR", self.root):
            for route in ("", "hosts/details", "unlisted.txt", str(self.key)):
                response = await api.serve_spa(route)
                self.assertEqual(response.path, index)
