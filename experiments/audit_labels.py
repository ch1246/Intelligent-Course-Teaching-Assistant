"""金标标注自检：找出 benchmark 里 gold_source 标错的题。

背景
----
做人工复核时发现 q20a（"LSTM 和 GRU 怎么缓解梯度消失"）标的是章节 20，
但 LSTM/GRU/遗忘门/重置门/更新门这些词**只出现在章节 19**，章节 20 一个都没有。
模型引用 19 是对的，却因为参照给错被判成"编造"。

这类标注错误会同时污染三个结论：Recall（把对的算成没召回）、
以及评委给出的 correctness 与 hallucination。

做法
----
对每题算「问题 ↔ 各章讲义」的字符二元组重合度，看金标章节排第几。
金标不在前三名、且与第一名的重合度差距明显 → 标为可疑，列出来人工确认。
"""
from __future__ import annotations

import json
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


def bigrams(text: str) -> Counter:
    t = "".join(ch for ch in (text or "") if ch.isalnum())
    return Counter(t[i:i + 2] for i in range(len(t) - 1))


def main():
    bench = json.loads((REPO / "experiments" / "benchmark_qa.json").read_text(encoding="utf-8"))
    col = get_chroma_client().get_collection(COLLECTION)
    got = col.get(include=["documents", "metadatas"])

    blobs: dict[str, list[str]] = {}
    for doc, meta in zip(got["documents"], got["metadatas"]):
        src = (meta or {}).get("source", "")
        if src:
            blobs.setdefault(src, []).append(doc or "")
    chapter_text = {s.split(".")[0]: "\n".join(v) for s, v in blobs.items()}
    chapters = sorted(chapter_text)
    ch_bg = {c: bigrams(chapter_text[c]) for c in chapters}
    print(f"知识库章节 {len(chapters)} 个：{chapters}\n")

    flagged = []
    for it in bench["in_kb"]:
        gold = str(it["gold_source"])
        qb = bigrams(it["question"])
        if not qb:
            continue
        # 问题二元组在各章的覆盖率（按问题去重后的二元组计）
        uniq = set(qb)
        scores = {
            c: sum(1 for g in uniq if g in ch_bg[c]) / len(uniq)
            for c in chapters
        }
        ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
        gold_rank = next((i + 1 for i, (c, _) in enumerate(ranked) if c == gold), 999)
        top_c, top_s = ranked[0]
        gold_s = scores.get(gold, 0.0)

        if gold_rank > 3 and (top_s - gold_s) > 0.10:
            flagged.append({
                "id": it["id"],
                "question": it["question"],
                "gold": gold,
                "gold_score": round(gold_s, 3),
                "gold_rank": gold_rank,
                "top": top_c,
                "top_score": round(top_s, 3),
                "runner_up": [(c, round(s, 3)) for c, s in ranked[1:4]],
            })

    print("=" * 90)
    print(f"可疑标注：{len(flagged)} 题")
    print("=" * 90)
    for f in flagged:
        print(f"  {f['id']:<6} gold={f['gold']:<3}(rank {f['gold_rank']}, 覆盖 {f['gold_score']})"
              f" 更像是 {f['top']:<3}(覆盖 {f['top_score']})")
        print(f"         问题：{f['question']}")
        print(f"         次优：{f['runner_up']}")

    out = REPO / "experiments" / "data" / "label_audit.json"
    out.write_text(json.dumps({"flagged": flagged}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n结果已写入 {out}")


if __name__ == "__main__":
    main()
