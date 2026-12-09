"""Create two clean, independent work directories from the exact frozen course trial inputs."""
import argparse
import hashlib
import json
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path


def git(*args, cwd):
    return subprocess.check_output(["git", "-c", "core.longpaths=true", "-c", "core.autocrlf=false", *map(str, args)],
                                   cwd=cwd, text=True, encoding="utf-8").strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("parent", type=Path, help="放置两个新实验目录的上级目录")
    parent = parser.parse_args().parent.resolve()
    parent.mkdir(exist_ok=True, parents=True)
    materials = Path(__file__).resolve().parent
    inputs = json.loads((materials / "inputs.json").read_text(encoding="utf-8"))
    for group, meta in inputs.items():
        bundle = materials / f"input-{group}.bundle"
        if hashlib.sha256(bundle.read_bytes()).hexdigest() != meta["bundle_sha256"]:
            raise ValueError(f"{group} 输入包校验失败")
    study = Path(tempfile.mkdtemp(prefix="gpu-study-", dir=parent))
    for group, meta in inputs.items():
        target = study / group
        git("clone", "--config", "core.longpaths=true", "--config", "core.autocrlf=false",
            materials / f"input-{group}.bundle", target, cwd=parent)
        if (git("rev-parse", "HEAD", cwd=target) != meta["input_commit"]
                or git("rev-parse", "HEAD:frontend", cwd=target) != meta["frontend_tree"]
                or git("status", "--porcelain", cwd=target)):
            raise RuntimeError(f"{group} 工作目录未还原至指定起点。")
    (study / "prepared.json").write_text(json.dumps({"prepared_at": datetime.now().astimezone().isoformat(),
        "kind": "环境准备，尚未开始人工实验", "inputs": inputs}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(study)


if __name__ == "__main__":
    main()
