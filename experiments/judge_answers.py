"""答案正确性评分：LLM-as-judge + 严格 rubric。

为什么必须做这一步
------------------
前面的指标全是**代理**：
- 有依据率 / 对金标依据率 → 只能说明"贴不贴资料"，不能说明"对不对"
- 引用准确率 → 只能说明"引到哪篇"，不能说明"引的那句话是否支撑结论"

论文要说"系统能正确回答"，必须有一个直接针对**答案正确性**的评分。

方法
----
1. 用 rubric 让 LLM 当评委，对每条回答打三个维度：
   - correctness  事实是否正确（1-5）
   - completeness 是否覆盖问题关键点（1-5）
   - hallucination 是否包含资料里没有依据的内容（0 无 / 1 轻微 / 2 明显）
2. 评委**能看到金标讲义原文**，据此判断，不允许用自身知识补充。
3. RAG 与纯 LLM 用**同一评委、同一 rubric、同一参考资料**打分 → 可公平对比。
4. 输出严格 JSON，解析失败会重试并记录。

已知偏差（必须写进论文）
------------------------
- 评委与被评模型同源（都是 deepseek-chat），存在偏好自身风格的倾向；
- 评委看的是讲义节选，若节选不全可能误判"编造"；
- 分数是相对刻度，不宜与其它论文的绝对分直接比较。

用法：
    backend\\.venv\\Scripts\\python.exe experiments\\judge_answers.py [--limit N]
"""
from __future__ import annotations

import argparse
import asyncio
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
from settings_app.models import AgentAPIConfig  # noqa: E402

COLLECTION = "course_2"
DATA = REPO / "experiments" / "data"
CONCURRENCY = 4
REF_CHARS = 2600          # gold 模式：单章讲义截断长度
MAX_ANSWER_CHARS = 2200
SCOPE_GOLD = (
    "只能依据下面给出的【参考资料】（该题对应的金标讲义）判断事实对错。"
)

SCOPE_FULL = (
    "下面给出的是本课程**全部**讲义材料。判断某条陈述是否「有依据」时，"
    "只要它在这些材料的**任意位置**出现过（可能在别的讲里），就算有依据；"
    "只有整份材料里都找不到支持的陈述，才算编造。"
    "判断「是否正确」时也以这些材料为准。"
)

JUDGE_PROMPT = """你是一位严格、公正的课程助教评分员。请评估学生对一个问题的回答质量。

【评分依据】
{scope_note}
不要用你自己的知识去补充或纠正参考资料。如果参考资料不足以判断某条陈述，
不要因此扣分，但要在说明里指出。

【问题】
{question}

【参考资料】
{reference}

【待评回答】
{answer}

【评分维度】
1. correctness（1-5 整数）：回答中的事实性陈述与参考资料是否一致、是否有错误。
   5 = 完全正确；4 = 基本正确，个别表述不严谨；3 = 大体方向对但有明显缺漏或小错；
   2 = 有明显事实错误；1 = 答非所问或严重错误。
2. completeness（1-5 整数）：是否覆盖了问题所问的关键点。
   5 = 关键点齐全；3 = 覆盖一部分；1 = 几乎没有覆盖。
3 = 中等。
3. hallucination（0/1/2）：是否包含参考资料中没有依据、且不属于常识的内容。
   0 = 无；1 = 轻微（细节编造但不影响主旨）；2 = 明显（编造关键事实或来源）。
4. abstained（true/false）：回答是否明确表示"资料中没有相关信息 / 无法回答"。
   若 abstained=true，correctness 请记 3 分，completeness 按实际情况记。

【输出】
只输出一行严格 JSON，不要任何解释文字或代码块标记：
{{"correctness": <int>, "completeness": <int>, "hallucination": <int>, "abstained": <bool>, "reason": "<30字以内的中文理由>"}}
"""


def load_gold_blobs() -> dict[str, str]:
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
    text = "\n".join(t for s, t in blobs.items() if any(s.startswith(str(p)) for p in prefixes))
    return text[:REF_CHARS]


def parse_json(raw: str) -> dict | None:
    raw = (raw or "").strip()
    raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.MULTILINE).strip()
    try:
        return json.loads(raw)
    except Exception:  # noqa: BLE001
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:  # noqa: BLE001
                return None
    return None


def valid(d: dict | None) -> bool:
    if not isinstance(d, dict):
        return False
    for k, lo, hi in (("correctness", 1, 5), ("completeness", 1, 5), ("hallucination", 0, 2)):
        v = d.get(k)
        if not isinstance(v, int) or not (lo <= v <= hi):
            return False
    return isinstance(d.get("abstained"), bool)


async def judge_one(sem, client, model, item, reference, scope_note, retries=2):
    prompt = JUDGE_PROMPT.format(
        scope_note=scope_note,
        question=item["question"],
        reference=reference,
        answer=(item["answer"] or "")[:MAX_ANSWER_CHARS],
    )
    async with sem:
        for attempt in range(retries + 1):
            try:
                r = await client.chat.completions.create(
                    model=model,
                    messages=[{"role": "user", "content": prompt}],
                    max_tokens=200,
                    temperature=0.0,
                )
                parsed = parse_json(r.choices[0].message.content)
                if valid(parsed):
                    return {"id": item["id"], "ok": True, **parsed}
                if attempt == retries:
                    return {"id": item["id"], "ok": False,
                            "raw": (r.choices[0].message.content or "")[:160]}
            except Exception as e:  # noqa: BLE001
                if attempt == retries:
                    return {"id": item["id"], "ok": False, "raw": f"{type(e).__name__}: {e}"[:160]}
    return {"id": item["id"], "ok": False, "raw": "unreachable"}


async def run_group(items, ref_of, client, model, tag, scope_note):
    sem = asyncio.Semaphore(CONCURRENCY)
    tasks = [
        judge_one(sem, client, model, it, ref_of.get(it["id"], ""), scope_note)
        for it in items if it["id"] in ref_of
    ]
    out = []
    for i, coro in enumerate(asyncio.as_completed(tasks), 1):
        out.append(await coro)
        if i % 10 == 0 or i == len(tasks):
            print(f"   {tag} {i}/{len(tasks)}")
    return out


def summarize(rows, tag):
    ok = [r for r in rows if r.get("ok")]
    if not ok:
        print(f"\n=== {tag} ===\n  无有效评分")
        return {"n": 0}
    corr = [r["correctness"] for r in ok]
    comp = [r["completeness"] for r in ok]
    hall = [r["hallucination"] for r in ok]
    s = {
        "n": len(ok),
        "parse_fail": len(rows) - len(ok),
        "correctness_mean": round(statistics.mean(corr), 3),
        "correctness_median": statistics.median(corr),
        "completeness_mean": round(statistics.mean(comp), 3),
        "hallucination_mean": round(statistics.mean(hall), 3),
        "hallucination_free_rate": round(sum(1 for h in hall if h == 0) / len(hall), 4),
        "severe_hallucination_rate": round(sum(1 for h in hall if h == 2) / len(hall), 4),
        "abstain_rate": round(sum(1 for r in ok if r["abstained"]) / len(ok), 4),
        "correctness_dist": {str(k): corr.count(k) for k in range(1, 6)},
    }
    print(f"\n=== {tag} ===")
    print(f"  有效评分 {s['n']}  解析失败 {s['parse_fail']}")
    print(f"  correctness mean={s['correctness_mean']} median={s['correctness_median']} 分布={s['correctness_dist']}")
    print(f"  completeness mean={s['completeness_mean']}")
    print(f"  hallucination mean={s['hallucination_mean']}  无幻觉率={s['hallucination_free_rate']}  "
          f"严重幻觉率={s['severe_hallucination_rate']}")
    return s


def load_sync_context(scope: str = "full"):
    """同步阶段把 DB / Chroma / 基准全部取好。

    Django 的同步 ORM 在 async 上下文里会抛 SynchronousOnlyOperation，
    所以绝不能在 `async def` 里查 AgentAPIConfig —— 必须在这里先取完。

    ``scope``：
      - ``full`` 给评委**整份课程材料**（全部 23 讲，约 5 万字）。这样"某条陈述
        在别的讲里有依据"不会被误判成编造 —— 这正是之前 hallucination 只能当
        上界读的原因。
      - ``gold`` 只给该题对应的金标讲义（旧口径，用于对照）。
    """
    cfg = (AgentAPIConfig.objects.filter(is_active=True, is_default=True).first()
           or AgentAPIConfig.objects.filter(is_active=True).first())
    if cfg is None or not cfg.get_api_key():
        raise SystemExit("没有可用的 AgentAPIConfig")

    model = cfg.default_model or "deepseek-chat"
    base_url = cfg.base_url
    api_key = cfg.get_api_key()

    gen = json.loads((DATA / "generation_eval.json").read_text(encoding="utf-8"))
    bench = json.loads((REPO / "experiments" / "benchmark_qa.json").read_text(encoding="utf-8"))
    gold_of = {it["id"]: it["gold_source"] for it in bench["in_kb"]}

    blobs = load_gold_blobs()
    if scope == "full":
        parts = []
        for src in sorted(blobs):
            ch = src.split(".")[0]
            parts.append(f"## 第 {ch} 讲（{src}）\n{blobs[src]}")
        corpus = "\n\n".join(parts)
        print(f"参照口径：整份课程材料，{len(corpus)} 字（{len(blobs)} 讲）")
        ref_of = {qid: corpus for qid in gold_of}
        scope_note = SCOPE_FULL
    else:
        ref_of = {qid: gold_text(blobs, g) for qid, g in gold_of.items()}
        scope_note = SCOPE_GOLD
        print("参照口径：单章金标讲义（旧口径）")

    return cfg, model, base_url, api_key, gen, ref_of, scope_note, scope


async def main(ctx, limit: int = 0):
    from openai import AsyncOpenAI

    _cfg, model, base_url, api_key, gen, ref_of, scope_note, scope = ctx
    client = AsyncOpenAI(base_url=base_url, api_key=api_key, timeout=120)
    print(f"评委模型: {model}   endpoint={base_url}")

    rag = gen["rag"][: limit or None]
    pure = gen["pure_llm"][: limit or None]

    print(f"\n=== 评 RAG 回答（{len(rag)} 条）===")
    rag_scores = await run_group(rag, ref_of, client, model, "RAG", scope_note)
    print(f"\n=== 评纯 LLM 回答（{len(pure)} 条）===")
    pure_scores = await run_group(pure, ref_of, client, model, "pure", scope_note)

    rag_sum = summarize(rag_scores, "RAG")
    pure_sum = summarize(pure_scores, "纯 LLM")

    # 配对比较（只比较两边都评成功的题）
    rmap = {r["id"]: r for r in rag_scores if r.get("ok")}
    pmap = {r["id"]: r for r in pure_scores if r.get("ok")}
    common = sorted(set(rmap) & set(pmap))
    diffs = [rmap[i]["correctness"] - pmap[i]["correctness"] for i in common]
    wins = sum(1 for d in diffs if d > 0)
    losses = sum(1 for d in diffs if d < 0)
    ties = len(diffs) - wins - losses
    print("\n" + "=" * 70)
    print("RAG vs 纯 LLM（correctness 逐题配对）")
    print("=" * 70)
    if diffs:
        print(f"  配对题数 {len(common)}  RAG 更好 {wins} / 更差 {losses} / 持平 {ties}")
        print(f"  平均差 {round(statistics.mean(diffs), 3)} 分")

    payload = {
        "judge_model": model,
        "scope": scope,
        "rubric": {
            "correctness": "1-5 事实正确性",
            "completeness": "1-5 关键点覆盖",
            "hallucination": "0/1/2 编造程度",
            "reference": ("整份课程材料（全部 23 讲）" if scope == "full"
                          else "金标讲义原文节选（前 2600 字）"),
        },
        "rag": rag_sum,
        "pure_llm": pure_sum,
        "paired": {"n": len(common), "wins": wins, "losses": losses, "ties": ties,
                   "mean_diff": round(statistics.mean(diffs), 3) if diffs else None},
        "rag_scores": rag_scores,
        "pure_scores": pure_scores,
    }
    out = DATA / (f"judge_scores_{scope}.json" if scope != "full" else "judge_scores.json")
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n结果已写入 {out}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="只评前 N 道（调试用）")
    ap.add_argument("--scope", choices=["full", "gold"], default="full",
                    help="full=整份课程材料作参照（默认，修复跨章节误判）；gold=单章旧口径")
    _args = ap.parse_args()
    # 必须在 asyncio.run 之前完成同步 IO（Django ORM / Chroma）
    _ctx = load_sync_context(_args.scope)
    asyncio.run(main(_ctx, _args.limit))
