"""离线复评：用**金标资料**而非检索结果来打分，并做 RAG vs 纯 LLM 的公平对比。

为什么需要这个
--------------
现有「有依据率」算的是「回答 vs **检索到的**上下文」。它有个盲区：
如果检索本身就取错了章节，模型老老实实照着错的资料答，这个指标反而很高。
它衡量的是"贴不贴检索结果"，不是"贴不贴该答的资料"。

本脚本改用**金标讲义**作为参照：

1. **对金标依据率**：回答里 ≥4 字的中文词组，在金标讲义原文里出现的比例。
   这是比现有指标更严格的"是否说到点子上"的代理。
   而且它对 RAG 与纯 LLM **都成立** —— 于是终于能做公平对比。
2. **引用准确率**：回答里标注的 `[来源: X]` 是否指向金标讲义。
   引用错来源比不引用更糟（误导读者），必须单独量。
3. **RAG vs 纯 LLM**：同一批题、同一模型，唯一差别是给不给资料。

全部离线计算，不调用 LLM，可随时重跑。

用法：
    backend\\.venv\\Scripts\\python.exe experiments\\score_answers.py
"""
from __future__ import annotations

import json
import os
import re
import statistics
import sys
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
DATA = REPO / "experiments" / "data"

# 引用标注：兼容「[来源: x]」「「[来源: x]」」「来源: x」
CITE_RE = re.compile(r"来源\s*[:：]\s*([^\]」】\n]+)")


def load_gold_blobs() -> dict[str, str]:
    """把知识库按来源文件名聚合成整篇文本，用于金标比对。"""
    col = get_chroma_client().get_collection(COLLECTION)
    got = col.get(include=["documents", "metadatas"])
    blobs: dict[str, list[str]] = {}
    for doc, meta in zip(got["documents"], got["metadatas"]):
        src = (meta or {}).get("source", "")
        if src:
            blobs.setdefault(src, []).append(doc or "")
    return {src: "\n".join(parts) for src, parts in blobs.items()}


def gold_text(blobs: dict[str, str], gold) -> str:
    """金标章节的原文；gold 可以是单章节号或列表。"""
    prefixes = gold if isinstance(gold, (list, tuple)) else [gold]
    return "\n".join(text for src, text in blobs.items()
                     if any(src.startswith(str(p)) for p in prefixes))


def cite_in_gold(cite: str, gold) -> bool:
    prefixes = gold if isinstance(gold, (list, tuple)) else [gold]
    return any(cite.startswith(str(p)) for p in prefixes)


def groundedness_against(answer: str, reference: str) -> float:
    """回答里 ≥4 字中文词组，在参照文本里出现的比例。"""
    if not answer:
        return 0.0
    phrases = re.findall(r"[\u4e00-\u9fff]{4,}", answer)
    if not phrases:
        return 0.0
    return round(sum(1 for p in phrases if p in reference) / len(phrases), 4)


def cited_sources(answer: str) -> list[str]:
    return [m.strip().strip("\"'") for m in CITE_RE.findall(answer or "")]


def main():
    gen = json.loads((DATA / "generation_eval.json").read_text(encoding="utf-8"))
    bench = json.loads((REPO / "experiments" / "benchmark_qa.json").read_text(encoding="utf-8"))
    gold_of = {it["id"]: it["gold_source"] for it in bench["in_kb"]}

    blobs = load_gold_blobs()
    print(f"知识库来源 {len(blobs)} 篇")

    def score_group(rows, tag):
        out = []
        for r in rows:
            gid = r["id"]
            if gid not in gold_of:
                continue
            g = gold_of[gid]
            ref = gold_text(blobs, g)
            cites = cited_sources(r["answer"])
            cite_ok = None
            if cites:
                cite_ok = any(cite_in_gold(c, g) for c in cites)
            out.append({
                "id": gid,
                "gold": g,
                "grounded_gold": groundedness_against(r["answer"], ref),
                "n_cites": len(cites),
                "cite_correct": cite_ok,
                "answer_len": r["answer_len"],
            })
        gvals = [x["grounded_gold"] for x in out]
        cited = [x for x in out if x["n_cites"] > 0]
        correct = [x for x in cited if x["cite_correct"]]
        summary = {
            "n": len(out),
            "grounded_gold_mean": round(statistics.mean(gvals), 4) if gvals else None,
            "grounded_gold_median": round(statistics.median(gvals), 4) if gvals else None,
            "cited_count": len(cited),
            "cite_precision": round(len(correct) / len(cited), 4) if cited else None,
            "cite_attempt_rate": round(len(cited) / len(out), 4) if out else None,
        }
        print(f"\n=== {tag} ===")
        print(f"  对金标依据率  mean={summary['grounded_gold_mean']}  median={summary['grounded_gold_median']}")
        print(f"  有引用标注    {summary['cited_count']}/{summary['n']} ({summary['cite_attempt_rate']})")
        print(f"  引用准确率    {summary['cite_precision']}")
        return summary, out

    rag_sum, rag_rows = score_group(gen["rag"], "RAG（给了检索资料）")
    pure_sum, pure_rows = score_group(gen["pure_llm"], "纯 LLM（不给资料）")

    # 逐题配对比较
    pure_by_id = {r["id"]: r for r in pure_rows}
    diffs = []
    for r in rag_rows:
        p = pure_by_id.get(r["id"])
        if p:
            diffs.append(r["grounded_gold"] - p["grounded_gold"])
    wins = sum(1 for d in diffs if d > 0.01)
    losses = sum(1 for d in diffs if d < -0.01)
    ties = len(diffs) - wins - losses

    print("\n" + "=" * 70)
    print("RAG vs 纯 LLM（对金标依据率，逐题配对）")
    print("=" * 70)
    print(f"  RAG  mean={rag_sum['grounded_gold_mean']}  纯 LLM mean={pure_sum['grounded_gold_mean']}")
    if rag_sum["grounded_gold_mean"] is not None and pure_sum["grounded_gold_mean"] is not None:
        delta = round(rag_sum["grounded_gold_mean"] - pure_sum["grounded_gold_mean"], 4)
        print(f"  差值 {delta:+.4f}  ({delta*100:+.2f}pp)")
    print(f"  RAG 更好 {wins} 题 / 更差 {losses} 题 / 持平 {ties} 题")

    # 引用错误的样例
    wrong = [r for r in rag_rows if r["n_cites"] > 0 and not r["cite_correct"]]
    right = [r for r in rag_rows if r["cite_correct"]]
    if wrong:
        print(f"\n=== 引用指错来源的题目（{len(wrong)} 道）===")
        for r in wrong[:6]:
            print(f"   {r['id']:<6} 金标={r['gold']}  引用={r['n_cites']} 处")
    if right:
        print(f"\n引用正确的题数：{len(right)}")

    payload = {
        "rag": rag_sum,
        "pure_llm": pure_sum,
        "paired": {"wins": wins, "losses": losses, "ties": ties},
        "rag_rows": rag_rows,
        "pure_rows": pure_rows,
    }
    (DATA / "answer_scoring.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"\n结果已写入 {DATA / 'answer_scoring.json'}")


if __name__ == "__main__":
    main()
