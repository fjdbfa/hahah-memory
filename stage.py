"""在空白目录初始化示例身份，不读取或复用生产密钥。"""

import json
import os
import secrets
from pathlib import Path

base = Path(__file__).resolve().parent


def configure(folder):
    roles = {
        "admin": {"role": "admin"},
        "writer-a": {"role": "writer", "projects": ["demo", "docs"]},
        "writer-b": {"role": "writer", "projects": ["demo", "private-demo"]},
        "legacy": {"role": "reader", "projects": ["demo"]},
    }
    if (folder / "roles.json").exists() or (folder / "keys").exists():
        raise FileExistsError("保留现有身份配置，请勿重复初始化")
    (folder / "keys").mkdir(mode=0o700)
    for name in roles:
        with (folder / "keys" / name).open("x", encoding="utf-8") as f:
            f.write(secrets.token_urlsafe(36))
    (folder / "roles.json").write_text(json.dumps(roles, indent=2), encoding="utf-8")


if __name__ == "__main__":
    os.umask(0o077)
    configure(base)
    print("已生成本地示例角色和独立凭据，请按需编辑 roles.json。")
