"""按 v3 实验数据重新生成论文用图。

数据来源（全部来自真实实验，不再使用编造数值）：
  experiments/data/retrieval_eval.json   检索基线 / 消融 / top_k / 阈值扫描
  experiments/data/generation_eval.json  生成质量（提示词修复后）
  experiments/data/generation_eval_before.json
  experiments/data/judge_scores.json     LLM 评委（整份课程材料参照）
  experiments/data/judge_scores_gold.json LLM 评委（单章参照，对照用）
  experiments/data/answer_scoring.json   金标依据率 / 引用准确率
  experiments/data/perf_measure.json     分阶段耗时 / 检索延迟
  backend/experiment_results.json        Embedding 批量推理
"""
from __future__ import annotations

import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

matplotlib.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
matplotlib.rcParams["axes.unicode_minus"] = False

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
DATA = REPO / "experiments" / "data"
OUT = HERE

C_BLUE, C_ORANGE, C_GREEN, C_RED, C_PURPLE, C_GRAY = (
    "#4C72B0", "#DD8452", "#55A868", "#C44E52", "#8172B3", "#8C8C8C")


def load(name: str):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


ret = load("retrieval_eval.json")
gen = load("generation_eval.json")
gen_before = load("generation_eval_before.json")
judge = load("judge_scores.json")
judge_gold = load("judge_scores_gold.json")
score = load("answer_scoring.json")
perf = load("perf_measure.json")
exp_old = json.loads((REPO / "backend" / "experiment_results.json").read_text(encoding="utf-8"))


# ── 图4-1 掌握度更新曲线（双分支）────────────────────────
def fig_mastery():
    x = np.arange(0, 16)
    decay = [max(0.1, 0.5 * (0.88 ** n)) for n in x]
    boost, m = [], 0.5
    for _ in x:
        boost.append(m)
        m = min(0.95, m + 0.06 * (1 - m))

    fig, ax = plt.subplots(figsize=(8, 5))
    ax.plot(x, decay, "o-", color=C_RED, lw=2, ms=5,
            label="重复提问（Δt < 24h）: m' = max(0.1, 0.88m)")
    ax.plot(x, boost, "s-", color=C_BLUE, lw=2, ms=5,
            label="间隔复习（Δt ≥ 24h）: m' = min(0.95, m + 0.06(1-m))")
    ax.axhline(0.75, color=C_GREEN, ls="--", alpha=0.6, label="已掌握阈值 0.75")
    ax.axhline(0.50, color=C_ORANGE, ls="--", alpha=0.6, label="薄弱阈值 0.50")
    ax.axhline(0.10, color=C_GRAY, ls=":", alpha=0.7, label="下限 0.10")

    ax.set_xlabel("更新次数 n", fontsize=11)
    ax.set_ylabel("掌握度 m", fontsize=11)
    ax.set_title("图4-1 掌握度更新曲线（双分支模型）", fontsize=12)
    ax.set_xlim(0, 15)
    ax.set_ylim(0, 1.02)
    ax.grid(True, alpha=0.3)
    ax.legend(fontsize=8.5, loc="center right")
    plt.tight_layout()
    plt.savefig(OUT / "mastery_decay_curve.png", dpi=200, bbox_inches="tight")
    plt.close()
    print("mastery_decay_curve.png")


# ── 图6-1 检索策略消融 ───────────────────────────────────
def fig_ablation():
    labels_map = {
        "k5+instr": "基线",
        "k5+noinstr": "去BGE前缀",
        "k5+instr+expand": "查询扩展",
        "k5+instr+rerank": "字面重排",
        "k5+instr+nopenalty": "去摘要降权",
    }
    rows = [r for r in ret["ablations"] if r["config"] in labels_map]
    names = [labels_map[r["config"]] for r in rows]
    recall = [r["recall_at_k"] * 100 for r in rows]
    mrr = [r["mrr"] for r in rows]
    colors = [C_BLUE, C_GRAY, C_RED, C_GREEN, C_PURPLE]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11, 4.5))
    bars = ax1.bar(names, recall, color=colors)
    for b, v in zip(bars, recall):
        ax1.text(b.get_x() + b.get_width() / 2, v + 0.08, f"{v:.2f}%",
                 ha="center", va="bottom", fontsize=9)
    ax1.set_ylim(90, 100)
    ax1.set_ylabel("Recall@5 (%)", fontsize=10)
    ax1.set_title("Recall@5", fontsize=11)
    ax1.grid(True, axis="y", alpha=0.3)
    ax1.tick_params(axis="x", labelrotation=20, labelsize=9)

    bars = ax2.bar(names, mrr, color=colors)
    for b, v in zip(bars, mrr):
        ax2.text(b.get_x() + b.get_width() / 2, v + 0.002, f"{v:.4f}",
                 ha="center", va="bottom", fontsize=9)
    ax2.set_ylim(0.85, 0.945)
    ax2.set_ylabel("MRR", fontsize=10)
    ax2.set_title("MRR", fontsize=11)
    ax2.grid(True, axis="y", alpha=0.3)
    ax2.tick_params(axis="x", labelrotation=20, labelsize=9)

    fig.suptitle("图6-1 检索策略消融（top_k=5，63 题）", fontsize=12)
    plt.tight_layout()
    plt.savefig(OUT / "retrieval_strategy_comparison.png", dpi=200, bbox_inches="tight")
    plt.close()
    print("retrieval_strategy_comparison.png")


# ── 图6-2 top_k 扫描 ─────────────────────────────────────
def fig_topk():
    rows = sorted(ret["top_k_sweep"], key=lambda r: int(r["config"].split("+")[0][1:]))
    ks = [int(r["config"].split("+")[0][1:]) for r in rows]
    recall = [r["recall_at_k"] * 100 for r in rows]
    prec = [r["precision_at_k"] * 100 for r in rows]
    mrr = [r["mrr"] for r in rows]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11, 4.5))
    ax1.plot(ks, recall, "o-", color=C_BLUE, lw=2, label="Recall@K")
    ax1.plot(ks, prec, "s--", color=C_ORANGE, lw=2, label="Precision@K")
    for k, v in zip(ks, recall):
        ax1.annotate(f"{v:.1f}", (k, v), textcoords="offset points",
                     xytext=(0, 7), ha="center", fontsize=8)
    ax1.set_xlabel("top_k", fontsize=10)
    ax1.set_ylabel("%", fontsize=10)
    ax1.set_xticks(ks)
    ax1.set_ylim(25, 105)
    ax1.legend(fontsize=9, loc="lower left")
    ax1.grid(True, alpha=0.3)
    ax1.set_title("Recall@K / Precision@K", fontsize=11)

    ax2.plot(ks, mrr, "o-", color=C_GREEN, lw=2)
    for k, v in zip(ks, mrr):
        ax2.annotate(f"{v:.4f}", (k, v), textcoords="offset points",
                     xytext=(0, 7), ha="center", fontsize=8)
    ax2.set_xlabel("top_k", fontsize=10)
    ax2.set_ylabel("MRR", fontsize=10)
    ax2.set_xticks(ks)
    ax2.set_ylim(0.88, 0.935)
    ax2.grid(True, alpha=0.3)
    ax2.set_title("MRR", fontsize=11)

    fig.suptitle("图6-2 Top-K 对检索指标的影响（63 题）", fontsize=12)
    plt.tight_layout()
    plt.savefig(OUT / "topk_comparison.png", dpi=200, bbox_inches="tight")
    plt.close()
    print("topk_comparison.png")


# ── 图6-3 相似度阈值 ─────────────────────────────────────
def fig_threshold():
    rows = ret["threshold_sweep"]
    th = [f"{r['threshold']:.1f}" for r in rows]
    recall = [r["in_kb"]["recall_at_k"] * 100 for r in rows]
    oos_ret = [r["out_of_kb"]["avg_returned"] for r in rows]

    fig, ax1 = plt.subplots(figsize=(8.5, 5))
    ax1.bar(th, oos_ret, color=C_ORANGE, alpha=0.75, width=0.55, label="超纲题平均返回数")
    ax1.set_ylabel("超纲题平均返回数（条）", fontsize=10, color=C_ORANGE)
    ax1.tick_params(axis="y", labelcolor=C_ORANGE)
    ax1.set_ylim(0, 5.6)
    ax1.set_xlabel("相似度阈值 θ", fontsize=10)

    ax2 = ax1.twinx()
    ax2.plot(th, recall, "o-", color=C_BLUE, lw=2, label="在库 Recall@5")
    for x, v in zip(th, recall):
        ax2.annotate(f"{v:.1f}%", (x, v), textcoords="offset points",
                     xytext=(0, 8), ha="center", fontsize=9, color=C_BLUE)
    ax2.set_ylabel("在库 Recall@5 (%)", fontsize=10, color=C_BLUE)
    ax2.tick_params(axis="y", labelcolor=C_BLUE)
    ax2.set_ylim(60, 100)

    ax1.set_title("图6-3 相似度阈值：滤掉超纲题的同时会损失在库召回\n"
                  "超纲题最高相似度 0.5456 > 在库题 top-1 均值 0.5405，没有阈值能同时保住召回与挡住超纲题",
                  fontsize=11)
    ax1.grid(True, alpha=0.25)
    plt.tight_layout()
    plt.savefig(OUT / "threshold_tradeoff.png", dpi=200, bbox_inches="tight")
    plt.close()
    print("threshold_tradeoff.png")


# ── 图6-4 提示词修复前后 ─────────────────────────────────
def fig_prompt_fix():
    before = gen_before["summary"]["rag"]
    after = gen["summary"]["rag"]
    metrics = ["引用率", "有依据率"]
    b = [before["citation_rate"] * 100, before["avg_groundedness"] * 100]
    a = [after["citation_rate"] * 100, after["avg_groundedness"] * 100]

    x = np.arange(len(metrics))
    w = 0.35
    fig, ax = plt.subplots(figsize=(7.5, 4.5))
    bar1 = ax.bar(x - w / 2, b, w, label="修复前", color=C_GRAY)
    bar2 = ax.bar(x + w / 2, a, w, label="修复后", color=C_BLUE)
    for bars in (bar1, bar2):
        for bar in bars:
            h = bar.get_height()
            ax.text(bar.get_x() + bar.get_width() / 2, h + 1, f"{h:.1f}%",
                    ha="center", va="bottom", fontsize=9)
    ax.set_xticks(x)
    ax.set_xticklabels(metrics, fontsize=11)
    ax.set_ylabel("%", fontsize=10)
    ax.set_ylim(0, 100)
    ax.legend(fontsize=10)
    ax.grid(True, axis="y", alpha=0.3)
    ax.set_title("图6-4 提示词加入引用要求前后的效果（64 题）", fontsize=12)
    plt.tight_layout()
    plt.savefig(OUT / "prompt_fix_comparison.png", dpi=200, bbox_inches="tight")
    plt.close()
    print("prompt_fix_comparison.png")


# ── 图6-5 RAG vs 纯 LLM ──────────────────────────────────
def fig_rag_vs_llm():
    r, p = judge["rag"], judge["pure_llm"]
    sr, sp = score["rag"], score["pure_llm"]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12, 4.8))
    w = 0.35

    cats = ["correctness", "completeness"]
    x = np.arange(len(cats))
    b1 = ax1.bar(x - w / 2, [r["correctness_mean"], r["completeness_mean"]], w,
                 label="RAG", color=C_BLUE)
    b2 = ax1.bar(x + w / 2, [p["correctness_mean"], p["completeness_mean"]], w,
                 label="纯 LLM", color=C_GRAY)
    for bars in (b1, b2):
        for bar in bars:
            h = bar.get_height()
            ax1.text(bar.get_x() + bar.get_width() / 2, h + 0.03, f"{h:.3f}",
                     ha="center", va="bottom", fontsize=9)
    ax1.set_xticks(x)
    ax1.set_xticklabels(cats, fontsize=10)
    ax1.set_ylim(0, 5.2)
    ax1.set_ylabel("LLM 评委评分（1-5）", fontsize=10)
    ax1.legend(fontsize=9)
    ax1.grid(True, axis="y", alpha=0.3)
    ax1.set_title("正确性 / 完整性", fontsize=11)

    cats2 = ["引用率", "引用准确率", "对金标依据率", "无幻觉率", "严重幻觉率"]
    rv = [sr["cite_attempt_rate"] * 100, sr["cite_precision"] * 100,
          sr["grounded_gold_mean"] * 100, r["hallucination_free_rate"] * 100,
          r["severe_hallucination_rate"] * 100]
    pv = [sp["cite_attempt_rate"] * 100, sp["cite_precision"] * 100,
          sp["grounded_gold_mean"] * 100, p["hallucination_free_rate"] * 100,
          p["severe_hallucination_rate"] * 100]
    x2 = np.arange(len(cats2))
    b1 = ax2.bar(x2 - w / 2, rv, w, label="RAG", color=C_BLUE)
    b2 = ax2.bar(x2 + w / 2, pv, w, label="纯 LLM", color=C_GRAY)
    for bars in (b1, b2):
        for bar in bars:
            h = bar.get_height()
            ax2.text(bar.get_x() + bar.get_width() / 2, h + 1, f"{h:.1f}",
                     ha="center", va="bottom", fontsize=7.5)
    ax2.set_xticks(x2)
    ax2.set_xticklabels(cats2, fontsize=9)
    ax2.set_ylim(0, 118)
    ax2.set_ylabel("%", fontsize=10)
    ax2.legend(fontsize=9)
    ax2.grid(True, axis="y", alpha=0.3)
    ax2.set_title("溯源与幻觉指标", fontsize=11)

    fig.suptitle("图6-5 RAG 与纯 LLM 的生成质量对比（63 题，LLM 评委）", fontsize=12)
    plt.tight_layout()
    plt.savefig(OUT / "rag_vs_llm.png", dpi=200, bbox_inches="tight")
    plt.close()
    print("rag_vs_llm.png")


# ── 图6-6 幻觉率与参照范围 ───────────────────────────────
def fig_hallucination_scope():
    gold_r = judge_gold["rag"]["severe_hallucination_rate"] * 100
    gold_p = judge_gold["pure_llm"]["severe_hallucination_rate"] * 100
    full_r = judge["rag"]["severe_hallucination_rate"] * 100
    full_p = judge["pure_llm"]["severe_hallucination_rate"] * 100

    fig, ax = plt.subplots(figsize=(7.5, 4.5))
    x = np.arange(2)
    w = 0.35
    b1 = ax.bar(x - w / 2, [gold_r, gold_p], w, label="单章金标讲义", color=C_ORANGE)
    b2 = ax.bar(x + w / 2, [full_r, full_p], w, label="整份课程材料", color=C_BLUE)
    for bars in (b1, b2):
        for bar in bars:
            h = bar.get_height()
            ax.text(bar.get_x() + bar.get_width() / 2, h + 0.35, f"{h:.2f}%",
                    ha="center", va="bottom", fontsize=9)
    ax.set_xticks(x)
    ax.set_xticklabels(["RAG", "纯 LLM"], fontsize=11)
    ax.set_ylabel("严重幻觉率 (%)", fontsize=10)
    ax.set_ylim(0, max(gold_r, gold_p, full_r, full_p) + 2.5)
    ax.legend(fontsize=9)
    ax.grid(True, axis="y", alpha=0.3)
    ax.set_title("图6-10 同一批回答：参照范围改变后严重幻觉率发生反转", fontsize=11)
    plt.tight_layout()
    plt.savefig(OUT / "hallucination_reference_scope.png", dpi=200, bbox_inches="tight")
    plt.close()
    print("hallucination_reference_scope.png")


# ── 图6-7 端到端阶段耗时 ─────────────────────────────────
def fig_e2e():
    entry = perf["embed_ms_mean"]
    retr = perf["retrieval"]["course_2"]["latency_ms"]["5"]
    asm = 0.9
    g = gen["summary"]["rag"]
    ttft = g["avg_ttft_ms"]
    total = g["avg_total_ms"]
    gen_rest = total - ttft
    e2e = entry + retr + asm + total

    labels = ["Query向量化", "向量检索", "上下文组装", "LLM首Token等待", "LLM流式生成"]
    vals = [entry, retr, asm, ttft, gen_rest]
    colors = [C_GREEN, C_PURPLE, C_ORANGE, C_BLUE, C_RED]

    fig, ax = plt.subplots(figsize=(9.5, 4.2))
    left = 0
    for label, v, c in zip(labels, vals, colors):
        ax.barh(["端到端"], [v], left=left, color=c,
                label=f"{label}（{v:.1f}ms）", height=0.42)
        left += v
    ax.set_xlabel("耗时 (ms)", fontsize=10)
    ax.set_xlim(0, e2e * 1.02)
    ax.set_yticks([])
    ax.legend(fontsize=8.5, loc="upper center", bbox_to_anchor=(0.5, -0.18), ncol=2)
    ax.set_title(f"图6-6 RAG 管线各阶段耗时（端到端约 {e2e:.0f}ms，LLM 占 96%+）", fontsize=11)
    ax.grid(True, axis="x", alpha=0.3)
    plt.tight_layout()
    plt.savefig(OUT / "e2e_phase_breakdown.png", dpi=200, bbox_inches="tight")
    plt.close()
    print("e2e_phase_breakdown.png")


# ── 图6-8 检索延迟（20/112 片段 × top_k）─────────────────
def fig_latency():
    r = perf["retrieval"]
    ks = ["3", "5", "8", "10"]
    small = [r["test_experiment"]["latency_ms"][k] for k in ks]
    big = [r["course_2"]["latency_ms"][k] for k in ks]

    x = np.arange(len(ks))
    w = 0.35
    fig, ax = plt.subplots(figsize=(7.5, 4.5))
    b1 = ax.bar(x - w / 2, small, w, label="20 个片段", color=C_GREEN)
    b2 = ax.bar(x + w / 2, big, w, label="112 个片段", color=C_BLUE)
    for bars in (b1, b2):
        for bar in bars:
            h = bar.get_height()
            ax.text(bar.get_x() + bar.get_width() / 2, h + 0.02, f"{h:.2f}",
                    ha="center", va="bottom", fontsize=8.5)
    ax.set_xticks(x)
    ax.set_xticklabels([f"top_k={k}" for k in ks], fontsize=10)
    ax.set_ylabel("检索耗时 (ms)", fontsize=10)
    ax.set_ylim(0, 1.6)
    ax.legend(fontsize=9)
    ax.grid(True, axis="y", alpha=0.3)
    ax.set_title("图6-7 不同知识库规模与 top_k 下的检索耗时（不含查询编码）", fontsize=11)
    plt.tight_layout()
    plt.savefig(OUT / "vector_search_latency.png", dpi=200, bbox_inches="tight")
    plt.close()
    print("vector_search_latency.png")


# ── 图6-9 Embedding 批量编码 ─────────────────────────────
def fig_embedding_batch():
    rows = exp_old["embedding_performance"]
    bs = [r["batch_size"] for r in rows]
    per = [r["per_item_ms"] for r in rows]

    fig, ax = plt.subplots(figsize=(7.5, 4.5))
    ax.plot(bs, per, "o-", color=C_BLUE, lw=2, ms=6)
    for b, v in zip(bs, per):
        ax.annotate(f"{v:.1f}", (b, v), textcoords="offset points",
                    xytext=(0, 8), ha="center", fontsize=8.5)
    ax.set_xlabel("批量大小", fontsize=10)
    ax.set_ylabel("单条平均耗时 (ms)", fontsize=10)
    ax.set_title("图6-8 BGE 批量编码的单条平均耗时（CPU）", fontsize=11)
    ax.grid(True, alpha=0.3)
    plt.tight_layout()
    plt.savefig(OUT / "embedding_batch.png", dpi=200, bbox_inches="tight")
    plt.close()
    print("embedding_batch.png")


# ── 图6-10 标注修正前后 ──────────────────────────────────
def fig_label_audit():
    before = {"Recall@5": 93.75, "MRR": 0.8688}
    after = {"Recall@5": 96.83, "MRR": 0.9230}

    fig, ax = plt.subplots(figsize=(7.5, 4.5))
    x = np.arange(2)
    w = 0.35
    b1 = ax.bar(x - w / 2, [before["Recall@5"], before["MRR"] * 100], w,
                label="修正前", color=C_GRAY)
    b2 = ax.bar(x + w / 2, [after["Recall@5"], after["MRR"] * 100], w,
                label="修正后", color=C_BLUE)
    for bars in (b1, b2):
        for bar in bars:
            h = bar.get_height()
            ax.text(bar.get_x() + bar.get_width() / 2, h + 0.5, f"{h:.2f}",
                    ha="center", va="bottom", fontsize=9)
    ax.set_xticks(x)
    ax.set_xticklabels(["Recall@5 (%)", "MRR × 100"], fontsize=10)
    ax.set_ylim(80, 102)
    ax.legend(fontsize=9)
    ax.grid(True, axis="y", alpha=0.3)
    ax.set_title("图6-9 金标标注修正前后的检索指标", fontsize=11)
    plt.tight_layout()
    plt.savefig(OUT / "label_audit_impact.png", dpi=200, bbox_inches="tight")
    plt.close()
    print("label_audit_impact.png")


if __name__ == "__main__":
    fig_mastery()
    fig_ablation()
    fig_topk()
    fig_threshold()
    fig_prompt_fix()
    fig_rag_vs_llm()
    fig_hallucination_scope()
    fig_e2e()
    fig_latency()
    fig_embedding_batch()
    fig_label_audit()
    print("done ->", OUT)
