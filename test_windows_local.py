"""Windows 本机部署回归，只使用临时身份，不访问现有数据。"""

import json
import tempfile
import unittest
from pathlib import Path

from windows_local import initialize


class WindowsInstallTests(unittest.TestCase):
    def test_repeat_setup_preserves_roles_and_keys(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder) / "本地 验收" / "data"
            initialize(data)
            roles = json.loads((data / "roles.json").read_bytes())
            self.assertEqual(roles["codex"]["role"], "writer")
            self.assertTrue(roles["codex"]["desktop_projects"])
            keys = {name: (data / "keys" / name).read_bytes() for name in roles}
            self.assertEqual(len(set(keys.values())), 2)
            initialize(data)
            self.assertTrue(all((data / "keys" / k).read_bytes() == v for k, v in keys.items()))

    def test_partial_install_fails_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            (data / "roles.json").write_text("{}", encoding="ascii")
            with self.assertRaises(SystemExit):
                initialize(data)
            self.assertFalse((data / "keys").exists())
