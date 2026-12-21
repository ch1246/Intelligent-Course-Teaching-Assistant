"""测量当前环境的检索与组装耗时，供论文性能章节使用。

分三段测：
  1. Query 向量化（BGE 编码，单条）
  2. 向量检索（Chroma 查询，不含编码）
  3. 上下文组装（提示词渲染 + Token 计数 + 压缩）

并对比 20 个片段与 112 个片段的集合，看检索耗时是否随规模变化。
缓存已丢弃，编码前先跑一次唤醒模型，避免把冷启动算进平均值。
"""
from __future__ import annotations

import json
import os
import statistics
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BACKEND = REPO / "backend"
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(REPO / "experiments"))
os.chdir(BACKEND)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from services.context_compressor import compress_messages  # noqa: E402
from services.rag_chain import render_system_prompt  # noqa: E402
from services.rag_service import (  # noqa: E402
    collection_name_for_course,
    distance_to_similarity,
    embed_texts,
    get_chroma_client,
)

BENCH = REPO / "experiments" / "benchmark_qa.json"
COLLECTIONS = ["test_experiment", "course_2"]


def main():
    bench = json.loads(BENCH.read_text(encoding="utf-8"))
    queries = [it["question"] for it in bench["in_kb"][:12]]

    texts = ["用于唤醒嵌入模型的预热文本"]
    embed_texts(texts)  # 预热模型

    # ── 1. Query 向量化 ──────────────────────────────
    t_embed = []
    for q in queries:
        t0 = time.perf_counter()
        embed_texts([q], as_query=True)
        t_embed.append((time.perf_counter() - t0) * 1000)
    print(f"Query 向量化（BGE，单条）: 均值 {statistics.mean(t_embed):.1f}ms "
          f"中位数 {statistics.median(t_embed):.1f}ms")

    client = get_chroma_client()

    # ── 2. 向量检索（不同集合 × 不同 top_k）────────────
    print("\n向量检索（Chroma，不含编码）:")
    for col_name in COLLECTIONS:
        try:
            col = client.get_collection(col_name)
        except Exception as e:  # noqa: BLE001
            print(f"  {col_name}: 不可用（{e}）")
            continue
        size = col.count()
        row = []
        for k in (3, 5, 8, 10):
            vecs = [embed_texts([q], as_query=True)[0] for q in queries[:10]]
            times = []
            sims = []
            for q, v in zip(queries[:10], vecs):
                t0 = time.perf_counter()
                res = col.query(query_embeddings=[v], n_results=k,
                                include=["documents", "metadatas", "distances"])
                times.append((time.perf_counter() - t0) * 1000)
                sims.append(statistics.mean(
                    distance_to_similarity(d) for d in res["distances"][0]
                ))
            row.append((k, statistics.median(times), statistics.mean(sims)))
        print(f"  {col_name}（{size} 片段）: " +
              "  ".join(f"k={k}: {t:.2f}ms (avgSim={s:.3f})" for k, t, s in row))

    # ── 3. 上下文组装 ────────────────────────────────
    col = client.get_collection("course_2")
    t_assemble = []
    for q in queries[:10]:
        v = embed_texts([q], as_query=True)[0]
        res = col.query(query_embeddings=[v], n_results=5,
                        include=["documents", "metadatas", "distances"])
        docs = [{"content": d, "metadata": m, "similarity": distance_to_similarity(dist)}
                for d, m, dist in zip(res["documents"][0], res["metadatas"][0],
                                      res["distances"][0])]
        t0 = time.perf_counter()
        prompt = render_system_prompt(None, "qa", "机器学习", docs, "", q)
        messages = [{"role": "system", "content": prompt},
                    {"role": "user", "content": q}]
        compress_messages(messages, 3000, "truncate")
        t_assemble.append((time.perf_counter() - t0) * 1000)
    print(f"\n上下文组装（模板渲染+Token计数+压缩）: 均值 {statistics.mean(t_assemble):.3f}ms")

    out = {
        "queries": len(queries),
        "embed_ms_mean": round(statistics.mean(t_embed), 2),
        "embed_ms_median": round(statistics.median(t_embed), 2),
        "assemble_ms_mean": round(statistics.mean(t_assemble), 3),
    }
    (REPO / "experiments" / "data" / "perf_measure.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("\n已写入 experiments/data/perf_measure.json")


if __name__ == "__main__":
    main()
