"""检索质量评测 + 消融实验。

用法（在仓库根目录）：
    backend\\.venv\\Scripts\\python.exe experiments\\run_retrieval_eval.py

做什么
------
1. 用 benchmark_qa.json 里标注的问答对，跑生产链路的检索（与 chat/views.py 一致的
   多路召回 → 去重 → 阈值 → top_k → 重排），计算：
       Recall@K / Hit@K   —— top-K 里是否有 ≥1 个片段来自金标来源
       MRR                —— 首个金标片段排名的倒数
       Precision@K        —— top-K 里金标片段占比
2. 对 8 条「超纲题」测**误检率**：知识库里根本没有答案时，系统是否仍然硬塞片段。
3. 消融：BGE query 指令前缀 / 查询扩展 / 字面重排 / 摘要块降权 各自的影响。

设计说明
--------
- 金标按讲义**章节号前缀**匹配（benchmark 里 gold_source="01"），
  这样来源文件名改字也不影响判分。
- 所有结果都写到 experiments/data/ 下，便于复现和做图。
"""
from __future__ import annotations

import json
import os
import statistics
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BACKEND = REPO / "backend"
sys.path.insert(0, str(BACKEND))
os.chdir(BACKEND)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from services.rag_service import (  # noqa: E402
    delete_collection,
    distance_to_similarity,
    expand_queries,
    get_chroma_client,
    get_embedding_fn,
    index_documents,
    lexical_rerank,
    rank_key,
)

COLLECTION = "course_2"
OUT_DIR = REPO / "experiments" / "data"


# ── 检索配置 ────────────────────────────────────────────
@dataclass(frozen=True)
class Cfg:
    """一个检索配置。默认值 = 当前生产链路的行为。"""

    top_k: int = 5
    use_instruction: bool = True   # BGE query 加指令前缀
    use_expansion: bool = False    # 规则式查询扩展（生产默认关闭，见 ContextStrategy）
    use_rerank: bool = False       # 字面重排（生产默认关闭）
    summary_penalty: bool = True   # 摘要块降权
    threshold: float = 0.0

    def name(self) -> str:
        bits = [f"k{self.top_k}"]
        bits.append("instr" if self.use_instruction else "noinstr")
        if self.use_expansion:
            bits.append("expand")
        if self.use_rerank:
            bits.append("rerank")
        if not self.summary_penalty:
            bits.append("nopenalty")
        if self.threshold:
            bits.append(f"th{self.threshold}")
        return "+".join(bits)


# ── 检索实现（对齐 chat/views.py 的链路）────────────────
_COL = None


def _col():
    global _COL
    if _COL is None:
        _COL = get_chroma_client().get_collection(COLLECTION)
    return _COL


def _embed_query(text: str, use_instruction: bool):
    """按配置决定是否加 BGE 指令前缀。"""
    from services.langchain_embeddings import BGE_QUERY_INSTRUCTION

    model = get_embedding_fn()
    if use_instruction and not text.startswith(BGE_QUERY_INSTRUCTION):
        text = BGE_QUERY_INSTRUCTION + text
    return model.encode([text], normalize_embeddings=True).tolist()


def _search_one(question: str, cfg: Cfg, limit: int) -> list[dict]:
    res = _col().query(
        query_embeddings=_embed_query(question, cfg.use_instruction),
        n_results=limit,
        include=["documents", "metadatas", "distances"],
    )
    docs = []
    for d, m, dist in zip(res["documents"][0], res["metadatas"][0], res["distances"][0]):
        docs.append({
            "content": d,
            "metadata": m or {},
            "distance": dist,
            "similarity": round(distance_to_similarity(dist), 4),
        })
    return docs


def retrieve(question: str, cfg: Cfg) -> list[dict]:
    """完整检索链路：多路召回 → 去重 → 阈值 → 排序截断 → 可选重排。"""
    # 多路召回的每一路都取 top_k 个候选，合并后再截断
    limit = max(cfg.top_k * 2, 10)
    queries = expand_queries(question) if cfg.use_expansion else [question]

    pool: list[dict] = []
    for q in queries:
        for d in _search_one(q, cfg, limit):
            d["query"] = q
            pool.append(d)

    if len(queries) > 1:
        dedup = {}
        for d in pool:
            key = (d.get("content") or "")[:200]
            if key not in dedup or d["similarity"] > dedup[key]["similarity"]:
                dedup[key] = d
        pool = list(dedup.values())

    if cfg.threshold > 0:
        pool = [d for d in pool if d["similarity"] >= cfg.threshold]

    if cfg.summary_penalty:
        pool.sort(key=rank_key, reverse=True)
    else:
        pool.sort(key=lambda d: d.get("similarity", 0.0), reverse=True)
    pool = pool[: cfg.top_k]

    if cfg.use_rerank and len(pool) > 1:
        pool = lexical_rerank(question, pool)
    return pool


# ── 指标 ────────────────────────────────────────────────
def gold_matches(source: str, gold) -> bool:
    """来源文件名是否属于金标章节。

    ``gold`` 可以是单个章节号（"19"）或章节列表（["19","20"]）——
    有些题的内容跨两讲，用列表标注比硬选一个更诚实。
    """
    prefixes = gold if isinstance(gold, (list, tuple)) else [gold]
    src = str(source or "").strip()
    return bool(src) and any(src.startswith(str(p).strip()) for p in prefixes)


def evaluate(items: list[dict], cfg: Cfg) -> dict:
    per_q = []
    latencies = []
    for it in items:
        t0 = time.time()
        docs = retrieve(it["question"], cfg)
        latencies.append((time.time() - t0) * 1000)

        gold = it["gold_source"]
        ranks = [
            i + 1 for i, d in enumerate(docs)
            if gold_matches((d.get("metadata") or {}).get("source", ""), gold)
        ]
        first = min(ranks) if ranks else None
        hits = len(ranks)

        per_q.append({
            "id": it["id"],
            "gold_source": gold,
            "question": it["question"],
            "returned": len(docs),
            "hit": first is not None,
            "first_rank": first,
            "hit_count": hits,
            "precision": round(hits / len(docs), 4) if docs else 0.0,
            "top1_sim": round(docs[0]["similarity"], 4) if docs else 0.0,
            "sources": [(d.get("metadata") or {}).get("source", "") for d in docs],
        })

    n = len(per_q)
    hit = sum(1 for r in per_q if r["hit"])
    mrr = sum((1.0 / r["first_rank"]) for r in per_q if r["first_rank"]) / n if n else 0.0
    return {
        "config": cfg.name(),
        "n": n,
        "recall_at_k": round(hit / n, 4) if n else 0.0,
        "mrr": round(mrr, 4),
        "precision_at_k": round(statistics.mean(r["precision"] for r in per_q), 4) if n else 0.0,
        "avg_returned": round(statistics.mean(r["returned"] for r in per_q), 2) if n else 0.0,
        "avg_top1_sim": round(statistics.mean(r["top1_sim"] for r in per_q), 4) if n else 0.0,
        "avg_latency_ms": round(statistics.mean(latencies), 2) if latencies else 0.0,
        "per_question": per_q,
    }


def evaluate_abstention(items: list[dict], cfg: Cfg) -> dict:
    """超纲题：知识库里没有答案，看系统是否仍然硬塞片段。

    这里用「返回条数」和「最高相似度」衡量：理想情况是返回 0 条，
    或者最高相似度低于阈值由上层拒答。
    """
    rows = []
    for it in items:
        docs = retrieve(it["question"], cfg)
        rows.append({
            "id": it["id"],
            "question": it["question"],
            "returned": len(docs),
            "top1_sim": round(docs[0]["similarity"], 4) if docs else 0.0,
        })
    n = len(rows)
    return {
        "config": cfg.name(),
        "n": n,
        "avg_returned": round(statistics.mean(r["returned"] for r in rows), 2) if n else 0.0,
        "avg_top1_sim": round(statistics.mean(r["top1_sim"] for r in rows), 4) if n else 0.0,
        "max_top1_sim": round(max((r["top1_sim"] for r in rows), default=0.0), 4),
        "rows": rows,
    }


# ── 主流程 ──────────────────────────────────────────────
def main():
    bench = json.loads((REPO / "experiments" / "benchmark_qa.json").read_text(encoding="utf-8"))
    in_kb = bench["in_kb"]
    out_kb = bench["out_of_kb"]

    # 自检：每个金标章节都要能对上真实来源
    sources = [m.get("source", "") for m in _col().get(include=["metadatas"])["metadatas"]]
    all_src = sorted({s for s in sources if s})
    missing = sorted({
        it["gold_source"] for it in in_kb
        if not any(gold_matches(s, it["gold_source"]) for s in all_src)
    })
    print(f"知识库来源文档数：{len(all_src)}")
    print(f"基准题数：in_kb={len(in_kb)}  out_of_kb={len(out_kb)}")
    if missing:
        print(f"!! 这些金标章节在知识库里找不到对应来源：{missing}")
        print("   请先确认知识库已索引，或修正 benchmark 的 gold_source")
        sys.exit(1)
    print("金标映射自检通过\n")

    OUT_DIR.mkdir(parents=True, exist_ok=True)

    base = Cfg(top_k=5)
    print("=" * 78)
    print("1) 基线（生产配置）")
    print("=" * 78)
    base_res = evaluate(in_kb, base)
    base_abs = evaluate_abstention(out_kb, base)
    print(f"   Recall@5 = {base_res['recall_at_k']:.4f}   MRR = {base_res['mrr']:.4f}   "
          f"P@5 = {base_res['precision_at_k']:.4f}")
    print(f"   平均返回 {base_res['avg_returned']} 条 / 平均耗时 {base_res['avg_latency_ms']} ms / "
          f"top1 相似度 {base_res['avg_top1_sim']}")
    print(f"   超纲题：平均返回 {base_abs['avg_returned']} 条，最高相似度 {base_abs['max_top1_sim']}")

    print()
    print("=" * 78)
    print("2) 消融实验")
    print("=" * 78)
    ablations = [
        base,
        replace(base, use_instruction=False),
        replace(base, use_expansion=True),
        replace(base, use_rerank=True),
        replace(base, summary_penalty=False),
    ]
    rows = []
    for cfg in ablations:
        r = evaluate(in_kb, cfg)
        rows.append(r)
        print(f"   {r['config']:<28} Recall={r['recall_at_k']:.4f}  MRR={r['mrr']:.4f}  "
              f"P@5={r['precision_at_k']:.4f}  avg_sim={r['avg_top1_sim']:.4f}")

    print()
    print("=" * 78)
    print("3) top_k 扫描")
    print("=" * 78)
    k_rows = []
    for k in (1, 3, 5, 8, 10):
        r = evaluate(in_kb, replace(base, top_k=k))
        k_rows.append(r)
        print(f"   top_k={k:<3} Recall@{k}={r['recall_at_k']:.4f}  MRR={r['mrr']:.4f}  "
              f"P@{k}={r['precision_at_k']:.4f}  latency={r['avg_latency_ms']}ms")

    print()
    print("=" * 78)
    print("4) 相似度阈值扫描（对超纲题的过滤效果）")
    print("=" * 78)
    th_rows = []
    for th in (0.0, 0.2, 0.3, 0.4, 0.5):
        cfg = replace(base, threshold=th)
        r = evaluate(in_kb, cfg)
        a = evaluate_abstention(out_kb, cfg)
        th_rows.append({"threshold": th, "in_kb": r, "out_of_kb": a})
        print(f"   阈值 {th:<4} 正常题 Recall={r['recall_at_k']:.4f} 平均返回 {r['avg_returned']:.2f}  "
              f"| 超纲题 平均返回 {a['avg_returned']:.2f} 最高相似度 {a['max_top1_sim']:.4f}")

    payload = {
        "collection": COLLECTION,
        "kb_sources": len(all_src),
        "benchmark": {"in_kb": len(in_kb), "out_of_kb": len(out_kb)},
        "baseline": base_res,
        "abstention": base_abs,
        "ablations": rows,
        "top_k_sweep": k_rows,
        "threshold_sweep": th_rows,
    }
    out = OUT_DIR / "retrieval_eval.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print()
    print(f"结果已写入 {out}")


if __name__ == "__main__":
    main()
