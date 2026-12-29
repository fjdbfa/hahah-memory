"""Windows 单用户本地部署。仅操作独立数据目录，不接管现有云端服务或客户端。"""

import argparse
import http.client
import json
import os
import secrets
import shutil
import socket
import sys
import tempfile
from pathlib import Path

SOURCE = Path(__file__).resolve().parent
HOST = "127.0.0.1"


def initialize(data):
    """在空目录旁完成初始化后一次性发布，重装不重新生成密钥。"""
    if data.exists():
        if not (data / "roles.json").is_file() or not (data / "keys" / "admin").is_file():
            raise SystemExit("数据目录不完整，请先检查备份，未覆盖任何身份文件。")
        return
    roles = {
        "admin": {"role": "admin"},
        "codex": {"role": "writer", "projects": ["shared-memory", "codex-local-personal"],
                  "desktop_projects": True},
    }
    data.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=data.parent) as temp:
        folder = Path(temp) / "data"
        (folder / "keys").mkdir(parents=True)
        for name in roles:
            (folder / "keys" / name).write_text(secrets.token_urlsafe(36), encoding="ascii")
        (folder / "roles.json").write_text(json.dumps(roles, indent=2), encoding="utf8")
        folder.rename(data)


def check(port):
    """只请求回环地址，检查服务标识和管理页，不发送密钥或跟随重定向。"""
    for path in ("/memory/health", "/memory/admin"):
        conn = http.client.HTTPConnection(HOST, port, timeout=5)
        try:
            conn.request("GET", path)
            response = conn.getresponse()
            body = response.read()
            if response.status != 200:
                raise SystemExit(f"{path} HTTP {response.status}")
            if path.endswith("health"):
                health = json.loads(body)
                if health.get("service") != "shared-memory" or not health.get("ok"):
                    raise SystemExit("目标端口不是就绪的 Hahah 服务。")
                print(json.dumps(health, ensure_ascii=False))
            elif b"Hahah" not in body:
                raise SystemExit("管理页面校验失败。")
        finally:
            conn.close()
    print("管理页面正常。")


class HookBge:
    """复用当前用户的钩子模型；推理会话仅初始化一次，输出归一化的 512 维 CLS。"""

    def __init__(self):
        folder = Path.home() / ".codex" / "shared-memory-v52" / "turn-model"
        if not all((folder / name).is_file() for name in ("tokenizer.json", "model_optimized.onnx")):
            raise SystemExit("尚未安装本机钩子模型，请取消 --hook-model 或使用完整安装。")
        # 仅在主动指定复用时才加载钩子目录中的依赖。
        sys.path.append(str(folder / "lib"))
        import onnxruntime as ort
        from tokenizers import Tokenizer

        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(folder / "model_optimized.onnx"), options,
                                            providers=["CPUExecutionProvider"])
        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tokenizer.enable_padding()
        self.tokenizer.enable_truncation(max_length=512)

    def embed(self, texts, batch_size=16):
        import numpy as np

        fields = {"input_ids": "ids", "attention_mask": "attention_mask", "token_type_ids": "type_ids"}
        for offset in range(0, len(texts), batch_size):
            tokens = self.tokenizer.encode_batch(texts[offset:offset + batch_size])
            feed = {i.name: np.asarray([getattr(t, fields[i.name]) for t in tokens], dtype=np.int64)
                    for i in self.session.get_inputs()}
            try:
                output = self.session.run(None, feed)[0]
            except Exception as exc:
                raise RuntimeError("本地模型推理失败") from exc
            rows = output[:, 0] if output.ndim == 3 else output
            if rows.shape != (len(tokens), 512):
                raise ValueError("本地模型输出维度不正确")
            yield from rows / np.maximum(np.linalg.norm(rows, axis=1, keepdims=True), 1e-9)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["setup", "start", "check", "model"], nargs="?", default="start")
    parser.add_argument("--port", type=int, default=18765)
    parser.add_argument("--hook-model", action="store_true", help="复用已安装的本机 BGE 钩子模型")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("无效端口")
    if args.action == "check":
        check(args.port)
        return
    home = Path(os.environ.get("HAHAH_HOME") or Path(os.environ["LOCALAPPDATA"]) / "HahahMemory")
    if not home.is_absolute() or home.resolve().is_relative_to(SOURCE):
        parser.error("请使用源码目录以外的本机绝对路径。")
    data = home.resolve() / "data"
    if args.action == "setup":
        from memory_server.storage import connect
        from contextlib import closing

        # 在独立临时文件验证扩展可加载，避免初始化到现有用户库。
        home.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=home) as tmp, closing(connect(Path(tmp) / "check.db")) as db:
            print("sqlite-vec", db.execute("SELECT vec_version()").fetchone()[0])
        initialize(data)
        print("数据目录", data)
        print("管理员密钥文件", data / "keys" / "admin")
        return
    if not (data / "roles.json").is_file() or not (data / "keys" / "admin").is_file():
        parser.error("请先运行 windows.cmd setup")
    if args.action == "model":
        from fastembed import TextEmbedding

        model = TextEmbedding(model_name="BAAI/bge-small-zh-v1.5", cache_dir=str(data / "models"), threads=2)
        if len(next(iter(model.embed(["本机语义测试"])))) != 512:
            raise SystemExit("模型向量维度错误。")
        print("离线模型已就绪，请重启本地服务。")
        return
    with socket.socket() as probe:
        probe.bind((HOST, args.port))
    os.environ["HAHAH_DATA_DIR"] = str(data)
    os.environ["MEMORY_PORT"] = str(args.port)
    os.environ["HF_HUB_OFFLINE"] = "1"
    import memory_service

    if args.hook_model:
        class WindowsEncoder(memory_service.LocalEncoder):
            def open_model(self, base):
                return HookBge()

        memory_service.encoder = WindowsEncoder()

    shutil.copyfile(SOURCE / "admin.html", data / "admin.html")
    print(f"管理页 http://{HOST}:{args.port}/memory/admin\n按 Ctrl+C 停止。", flush=True)
    memory_service.main()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except OSError as exc:
        sys.exit(f"本地服务操作失败，请检查端口和目录权限。{exc}")
