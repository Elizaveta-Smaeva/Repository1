"""Run within discovery container using unittest discovery."""
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
from state_store import fingerprint, durable_write
import discovery


class RecoveryTests(unittest.TestCase):
    def test_hash_order(self):
        self.assertEqual(fingerprint({'a': 1, 'b': 2}), fingerprint({'b': 2, 'a': 1}))

    def test_durable_write(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / 'registry.json'
            durable_write(p, 'old')
            durable_write(p, 'new')
            self.assertEqual(p.read_text(), 'new')
            self.assertEqual(list(p.parent.iterdir()), [p])

    def test_apply_and_rollback(self):
        for fail in (False, True):
            with self.subTest(fail=fail), tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
                path = Path(directory) / 'litellm.yaml'
                stack.enter_context(patch.object(discovery, 'LITELLM_CONFIG_FILE', str(path)))
                stack.enter_context(patch.object(discovery, 'build_litellm_config', return_value={'mcp_servers': {}}))
                stack.enter_context(patch.object(discovery, 'litellm_alive', return_value=True))
                stack.enter_context(patch.object(discovery, 'gateway_ready', return_value=True))
                restart = stack.enter_context(patch.object(discovery, 'restart_litellm'))
                for name in ('sync_models', 'sync_opencode_config', 'save_registry'):
                    stack.enter_context(patch.object(discovery, name))
                stack.enter_context(patch.object(discovery, 'verify_gateway', side_effect=RuntimeError('MCP') if fail else None))
                for name in ('begin','failure'):
                    stack.enter_context(patch.object(discovery.STORE, name))
                mark = stack.enter_context(patch.object(discovery.STORE, 'mark_applied'))
                args = ({'models': {}, 'mcp': {}}, 2, {'gateway_hash': 'old', 'litellm_yaml': 'old: true\n'}, None)
                if fail:
                    with self.assertRaises(RuntimeError):
                        discovery.apply_configuration(*args)
                    self.assertEqual(path.read_text(), 'old: true\n')
                    self.assertEqual(restart.call_count, 2)
                    mark.assert_not_called()
                else:
                    discovery.apply_configuration(*args)
                    restart.assert_called_once()
                    mark.assert_called_once()


if __name__ == '__main__':
    unittest.main()
