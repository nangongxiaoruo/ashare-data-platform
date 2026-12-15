"""一键流水线：爬取 → 质量 → 特征 → 分析 → 模型，带耗时与失败中断。

用法：
    python -m src.pipeline              # 全量（已爬过的会跳过）
    python -m src.pipeline --skip-crawl # 只重算分析
"""
from __future__ import annotations

import argparse
import logging
import subprocess
import sys
import time
from pathlib import Path

from . import config as C

log = logging.getLogger("pipeline")
STEPS = [
    ("crawl", ["-m", "src.crawler"]),
    ("quality", ["-m", "src.quality"]),
    ("preprocess", ["-m", "src.preprocess"]),
    ("analysis", ["-m", "src.analysis"]),
    ("model", ["-m", "src.model"]),
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-crawl", action="store_true")
    ap.add_argument("--only", default=None, help="只跑某一步: quality/preprocess/analysis/model")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s | %(message)s", stream=sys.stdout)

    steps = STEPS
    if args.skip_crawl:
        steps = [s for s in steps if s[0] != "crawl"]
    if args.only:
        steps = [s for s in steps if s[0] == args.only]

    total = time.time()
    for name, cmd in steps:
        t0 = time.time()
        log.info("===== 步骤 %s 开始 =====", name)
        proc = subprocess.run([sys.executable, *cmd], cwd=str(C.ROOT))
        if proc.returncode != 0:
            log.error("步骤 %s 失败，退出码 %d，流水线中止", name, proc.returncode)
            sys.exit(proc.returncode)
        log.info("===== 步骤 %s 完成，用时 %.1fs =====", name, time.time() - t0)
    log.info("全流程完成，总用时 %.1fs", time.time() - total)
    _summary()


def _summary() -> None:
    import json

    for f, keys in (
        ("quality_report.json", ["raw_rows", "clean_rows", "hard_invariants_ok"]),
        ("feature_meta.json", ["rows", "stocks", "dates"]),
        ("analysis_report.json", ["overview"]),
        ("model_report.json", ["metrics"]),
    ):
        p = C.REPORTS / f
        if not p.exists():
            continue
        data = json.loads(p.read_text(encoding="utf-8"))
        print(f"\n[{f}]")
        for k in keys:
            v = data.get(k)
            if k == "overview" and isinstance(v, dict):
                v = {kk: v[kk] for kk in ("rows", "stocks", "days", "avg_corr") if kk in v}
            if k == "metrics" and isinstance(v, dict):
                v = {kk: v[kk] for kk in ("auc", "acc", "base_acc") if kk in v}
            print(f"  {k}: {v}")


if __name__ == "__main__":
    main()
