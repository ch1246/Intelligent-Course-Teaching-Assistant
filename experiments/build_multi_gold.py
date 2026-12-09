"""把金标从单章节扩展为多章节，并给出修改建议供人工确认。

为什么要多章节
--------------
知识库由 PPT 正文构成，内容碎片化，同一个知识点的内容经常分散在多讲里。
单章节金标会把"取到了另一讲里真正有答案的那段"判成没召回。

做法
----
1. 用问题与各章讲义的**加权字符二元组覆盖率**给每章打分（IDF 加权，
   降低"的""是"这类高频二元组的影响）。
2. 提议：覆盖率 >= max(0.55 * 最高分, 0.12) 的章节，最多取 3 个；
   同时保留原标注（只要它在知识库里有内容）。
3. 打印前后对照，人工确认后再写回 benchmark。

用法：
    python experiments/build_multi_gold.py            # 只看建议
    python experiments/build_multi_gold.py --apply    # 写入 benchmark
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BACKEND = REPO / "backend"
sys.path.insert(0, str(BACKEND))
os.chdir(BACKEND)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from services.rag_service import get_chroma_client  # noqa: E402

COLLECTION = "course_2"
BENCH = REPO / "experiments" / "benchmark_qa.json"


def bigrams(text: str) -> set[str]:
    t = "".join(ch for ch in (text or "") if ch.isalnum())
    return {t[i:i + 2] for i in range(len(t) - 1)}


def load_chapters() -> dict[str, str]:
    col = get_chroma_client().get_collection(COLLECTION)
    got = col.get(include=["documents", "metadatas"])
    blobs: dict[str, list[str]] = {}
    for doc, meta in zip(got["documents"], got["metadatas"]):
        src = (meta or {}).get("source", "")
        if src:
            blobs.setdefault(src.split(".")[0], []).append(doc or "")
    return {c: "\n".join(v) for c, v in blobs.items()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="把建议写回 benchmark")
    args = ap.parse_args()

    chapters = load_chapters()
    ch_bg = {c: bigrams(t) for c, t in chapters.items()}
    all_c = sorted(ch_bg)
    n_doc = len(all_c)

    # 二元组的文档频率（出现在多少个章节里）
    df: Counter = Counter()
    for c in all_c:
        for g in ch_bg[c]:
            df[g] += 1

    bench = json.loads(BENCH.read_text(encoding="utf-8"))
    proposals = []

    for it in bench["in_kb"]:
        qb = bigrams(it["question"])
        if not qb:
            continue
        weights = {g: math.log(1 + n_doc / (1 + df.get(g, 1))) for g in qb}
        total_w = sum(weights.values()) or 1.0
        scores = {
            c: sum(weights[g] for g in qb if g in ch_bg[c]) / total_w
            for c in all_c
        }
        ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
        best = ranked[0][1]

        # 保守规则：只加入「与最高分几乎并列」的章节。
        # 早期版本用 0.55*best + 0.12 下限，结果几乎每题都扩成 3 章
        # （连"目标检测 vs 图像分类"都会加进 ch01/ch02），
        # 那会把 Recall 变成无意义的指标。字符二元组在碎片化幻灯片上
        # 区分度有限，只能用来发现"确实并列"的情况，不能用来判定相关性。
        cut = max(0.85 * best, 0.22)

        old = it["gold_source"]
        old_list = old if isinstance(old, list) else [old]

        picked = [c for c, s in ranked if s >= cut][:2]
        for c in old_list:
            if c in scores and c not in picked:
                picked.append(str(c))
        picked = sorted(set(picked))

        if picked != sorted(str(x) for x in old_list):
            proposals.append({
                "id": it["id"],
                "question": it["question"],
                "old": old_list,
                "new": picked,
                "scores": [(c, round(s, 3)) for c, s in ranked[:4]],
            })

    print("=" * 96)
    print(f"建议修改 {len(proposals)} / {len(bench['in_kb'])} 题")
    print("=" * 96)
    for p in proposals:
        print(f"  {p['id']:<6} {p['old']} -> {p['new']}   分数={p['scores']}")
        print(f"         {p['question'][:56]}")

    if args.apply:
        by_id = {p["id"]: p["new"] for p in proposals}
        for it in bench["in_kb"]:
            if it["id"] in by_id:
                new = by_id[it["id"]]
                it["gold_source"] = new[0] if len(new) == 1 else new
        BENCH.write_text(json.dumps(bench, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n已写入 {BENCH}")
    else:
        print("\n（未写入，加 --apply 生效）")


if __name__ == "__main__":
    main()
