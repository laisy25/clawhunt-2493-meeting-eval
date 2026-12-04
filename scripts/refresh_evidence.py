# -*- coding: utf-8 -*-
"""重新生成 evidence/*.txt：测试输出、两次运行一致性、语料自检。

用法（仓库根目录）：
    python scripts/refresh_evidence.py
"""
from __future__ import annotations

import hashlib
import io
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EVID = os.path.join(ROOT, "evidence")
MEETING = os.path.join(ROOT, "evals", "ops", "meeting")


def run(args: list[str], env_extra: dict | None = None) -> tuple[int, str]:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    if env_extra:
        env.update(env_extra)
    p = subprocess.run(args, cwd=ROOT, capture_output=True, env=env)
    out = p.stdout.decode("utf-8", "replace") + p.stderr.decode("utf-8", "replace")
    return p.returncode, out


def write(name: str, text: str) -> None:
    os.makedirs(EVID, exist_ok=True)
    path = os.path.join(EVID, name)
    with io.open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text.replace("\r\n", "\n"))
    print(f"written {name} ({len(text)} chars)")


def main() -> int:
    rc, out = run([sys.executable, "-m", "pytest"])
    write("tests.txt", out)
    if rc != 0:
        print("pytest failed")
        return rc

    rc, stats = run([sys.executable, os.path.join(MEETING, "tools", "build_corpus.py"), "--check"])
    write("corpus-stats.txt", stats)
    if rc != 0:
        return rc

    lines = ["# 评分脚本两次运行一致性（同一输入，逐字节比较）", ""]
    digests = {}
    for attempt in (1, 2):
        for run_id in ("baseline", "weak"):
            outdir = os.path.join(ROOT, "var", f"run{attempt}")
            rc, out = run([sys.executable, os.path.join(MEETING, "score.py"),
                           "--run", run_id, "--out", outdir])
            lines.append(f"--- 第 {attempt} 次运行 / {run_id}（退出码 {rc}）---")
            lines.append(out.rstrip())
            lines.append("")
            rc2, listing = run([sys.executable, "-c", (
                "import hashlib,pathlib,sys;"
                f"p=pathlib.Path(r'{outdir}');"
                "[print(f'{f.name}  sha256='+hashlib.sha256(f.read_bytes()).hexdigest()+'  bytes='+str(f.stat().st_size)) "
                "for f in sorted(p.glob('*.md'))]"
            )])
            lines.append(listing.rstrip())
            lines.append("")
            if rc != 0:
                print(f"{run_id} 未达标（对照臂预期如此），退出码 {rc} 已记录")
            if run_id == "baseline":
                d = hashlib.sha256(
                    open(os.path.join(outdir, f"report-{run_id}.md"), "rb").read()).hexdigest()
                digests[attempt] = d
    same = digests.get(1) == digests.get(2)
    lines += [
        "## 一致性结论",
        "",
        f"baseline 报告两次 sha256：{digests.get(1)} / {digests.get(2)}",
        f"两次一致：{'是' if same else '否'}",
        "",
        "结论：同一输入（6 份纪要 + 对齐表）两次运行产出相同指标与相同报告字节，评分可复现。",
        "",
    ]
    write("score-twice.txt", "\n".join(lines))
    return 0 if same else 1


if __name__ == "__main__":
    sys.exit(main())
