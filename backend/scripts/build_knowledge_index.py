"""重建 Obsidian 图谱索引。

用法：
    python scripts/build_knowledge_index.py                # 重建默认笔记库索引
    python scripts/build_knowledge_index.py --vault PATH   # 指定笔记库
    python scripts/build_knowledge_index.py --check        # 仅检查索引是否过期
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.knowledge_indexer import build_index, resolve_paths  # noqa: E402
from services.knowledge_manager import knowledge_manager  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="重建 Obsidian 图谱索引")
    parser.add_argument("--vault", help="笔记库根目录，默认读取 KNOWLEDGE_VAULT_PATH")
    parser.add_argument("--output", help="索引输出路径，默认 <vault>/14-映射库-Maps/graph-index.json")
    parser.add_argument("--check", action="store_true", help="只检查索引新鲜度，不过期时返回 0")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    args = parser.parse_args()

    vault, index = resolve_paths(args.vault, args.output)
    if args.check:
        knowledge_manager.configure(vault_path=str(vault), index_path=str(index))
        freshness = knowledge_manager.index_freshness(force=True)
        print(json.dumps(freshness, ensure_ascii=False, indent=2) if args.json else _format_freshness(freshness))
        return 0 if freshness.get("status") == "fresh" else 1

    stats = build_index(str(vault), str(index))
    print(json.dumps(stats, ensure_ascii=False, indent=2) if args.json else _format_build(stats))
    return 0


def _format_build(stats: dict) -> str:
    return (
        f"索引已重建：{stats.get('index_path')}\n"
        f"笔记 {stats.get('notes_indexed')} 篇 / 节点 {stats.get('nodes')} / 关系 {stats.get('edges')}\n"
        f"耗时 {stats.get('duration_ms')} ms，构建时间 {stats.get('build_time')}"
    )


def _format_freshness(freshness: dict) -> str:
    status = freshness.get("status")
    age = freshness.get("age_days")
    lag = freshness.get("lag_days")
    parts = [f"索引状态：{status}", f"索引年龄：{age} 天"]
    if lag is not None:
        parts.append(f"落后最新笔记：{lag} 天")
    if freshness.get("reason"):
        parts.append(f"原因：{freshness.get('reason')}")
    if status != "fresh":
        parts.append("建议执行：python scripts/build_knowledge_index.py")
    return " | ".join(parts)


if __name__ == "__main__":
    raise SystemExit(main())
