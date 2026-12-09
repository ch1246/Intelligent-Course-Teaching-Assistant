"""生成质量评估：有依据率、引用率、拒答率、首字延迟。

用法（仓库根目录）：
    backend\\.venv\\Scripts\\python.exe experiments\\run_generation_eval.py

评测什么
--------
1. **在库题（64 道）**——走完整 RAG 链路（检索 → 组装 prompt → LLM 流式生成），测：
   - 有依据率：回答里 ≥4 字的中文词组，在检索到的上下文里出现的比例
   - 引用率：回答是否带「[来源: xxx]」标注
   - 首字延迟 TTFT / 总耗时
2. **对照：纯 LLM（不给资料）**——同样的问题，不注入检索结果，
   看有依据率会不会掉下来。这是"RAG 到底有没有用"的直接证据。
3. **超纲题（8 道）**——知识库里没有答案，测**拒答率**：
   模型是老老实实说"资料里没有"，还是硬编一个。

指标口径说明
------------
「有依据率」是**字面重合**代理指标（项目原有定义），不是语义一致性判断：
如果模型用同义改写的方式回答了正确内容，会被低估。
反过来说，它也不能证明"回答正确"，只能说明"回答贴着资料说"。
这个局限必须写进论文。
"""
from __future__ import annotations

import asyncio
import json
import os
import re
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
from settings_app.models import AgentAPIConfig  # noqa: E402

from run_retrieval_eval import Cfg, retrieve  # noqa: E402

OUT_DIR = REPO / "experiments" / "data"
CONCURRENCY = 4
MAX_TOKENS = 500
COURSE_NAME = "机器学习"

# 拒答判定关键词（出现任一即认为模型选择了"不编"）
ABSTAIN_MARKERS = [
    "没有找到", "未找到", "资料中没有", "资料里没有", "没有相关", "未提及",
    "不在课程资料", "无法回答", "无法从", "不知道", "没有提到", "未涉及",
    "没有提供", "超出", "无从", "建议你", "请咨询", "无法得知",
]


def build_cfg() -> AgentAPIConfig:
    cfg = AgentAPIConfig.objects.filter(is_active=True, is_default=True).first() \
        or AgentAPIConfig.objects.filter(is_active=True).first()
    if cfg is None or not cfg.get_api_key():
        raise SystemExit("没有可用的 AgentAPIConfig（缺 base_url/api_key）")
    return cfg


def groundedness(answer: str, docs: list[dict]) -> float:
    """回答里 ≥4 字的中文词组，在上下文中出现的比例。"""
    if not answer:
        return 0.0
    context = " ".join((d.get("content") or "") for d in docs)
    phrases = re.findall(r"[\u4e00-\u9fff]{4,}", answer)
    if not phrases:
        return 0.0
    hit = sum(1 for p in phrases if p in context)
    return round(hit / len(phrases), 4)


def has_citation(answer: str) -> bool:
    return bool(re.search(r"\[?来源\s*[:：]", answer or ""))


def is_abstained(answer: str) -> bool:
    a = answer or ""
    return any(m in a for m in ABSTAIN_MARKERS)


async def stream_answer(client, model: str, messages: list[dict]) -> tuple[str, float | None, float]:
    """返回 (完整回答, TTFT毫秒, 总耗时毫秒)。"""
    t0 = time.time()
    ttft = None
    chunks: list[str] = []
    resp = await client.chat.completions.create(
        model=model, messages=messages, max_tokens=MAX_TOKENS, stream=True, temperature=0.3
    )
    async for ev in resp:
        delta = ev.choices[0].delta.content if ev.choices else None
        if delta:
            if ttft is None:
                ttft = (time.time() - t0) * 1000
            chunks.append(delta)
    return "".join(chunks), ttft, (time.time() - t0) * 1000


async def run_one(sem, client, model, item, cfg, with_rag: bool, template: str | None):
    async with sem:
        docs = retrieve(item["question"], cfg) if with_rag else []
        system = render_system_prompt(
            template, "qa", COURSE_NAME, docs, "", item["question"]
        )
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": item["question"]},
        ]
        messages = compress_messages(messages, 3000, "truncate")
        try:
            answer, ttft, total = await stream_answer(client, model, messages)
            err = None
        except Exception as e:  # noqa: BLE001
            answer, ttft, total, err = "", None, 0.0, f"{type(e).__name__}: {str(e)[:120]}"
        return {
            "id": item["id"],
            "question": item["question"],
            "with_rag": with_rag,
            "docs": len(docs),
            "answer_len": len(answer),
            "groundedness": groundedness(answer, docs) if with_rag else None,
            "has_citation": has_citation(answer),
            "abstained": is_abstained(answer),
            "ttft_ms": round(ttft, 1) if ttft else None,
            "total_ms": round(total, 1),
            "error": err,
            "answer": answer,
        }


def load_sync_context():
    """同步阶段一次性取好 DB 配置与提示词模板。

    Django 禁止在 async 上下文里调用同步 ORM（会抛 SynchronousOnlyOperation），
    所以所有 queryset 必须在 asyncio.run 之前取完，异步阶段只用取到的值。
    """
    from prompt_engine.models import PromptTemplate

    cfg_obj = build_cfg()
    tpl = PromptTemplate.objects.filter(skill="qa", is_active=True, is_default=True).first()
    return cfg_obj, (tpl.content if tpl else None), (tpl.id if tpl else None)


async def main(cfg_obj: AgentAPIConfig, template: str | None, tpl_id: int | None):
    from openai import AsyncOpenAI

    model = cfg_obj.default_model or (cfg_obj.model_list[0] if cfg_obj.model_list else "deepseek-chat")
    client = AsyncOpenAI(base_url=cfg_obj.base_url, api_key=cfg_obj.get_api_key(), timeout=90)
    print(f"LLM: base_url={cfg_obj.base_url}  model={model}")

    bench = json.loads((REPO / "experiments" / "benchmark_qa.json").read_text(encoding="utf-8"))
    in_kb, out_kb = bench["in_kb"], bench["out_of_kb"]

    print(f"提示词模板: {'DB 模板 #' + str(tpl_id) if template else 'legacy 兜底'}")

    retrieval_cfg = Cfg(top_k=5)
    sem = asyncio.Semaphore(CONCURRENCY)

    print(f"\n=== 1) 在库题 RAG（{len(in_kb)} 道）===")
    rag_tasks = [run_one(sem, client, model, it, retrieval_cfg, True, template) for it in in_kb]
    rag = []
    for i, coro in enumerate(asyncio.as_completed(rag_tasks), 1):
        rag.append(await coro)
        if i % 8 == 0 or i == len(rag_tasks):
            print(f"   进度 {i}/{len(rag_tasks)}")

    print(f"\n=== 2) 对照：纯 LLM 无资料（{len(in_kb)} 道）===")
    pure_tasks = [run_one(sem, client, model, it, retrieval_cfg, False, None) for it in in_kb]
    pure = []
    for i, coro in enumerate(asyncio.as_completed(pure_tasks), 1):
        pure.append(await coro)
        if i % 8 == 0 or i == len(pure_tasks):
            print(f"   进度 {i}/{len(pure_tasks)}")

    print(f"\n=== 3) 超纲题拒答（{len(out_kb)} 道）===")
    oos_tasks = [run_one(sem, client, model, it, retrieval_cfg, True, template) for it in out_kb]
    oos = []
    for i, coro in enumerate(asyncio.as_completed(oos_tasks), 1):
        oos.append(await coro)
        print(f"   进度 {i}/{len(oos_tasks)}")

    def agg(rows, key):
        vals = [r[key] for r in rows if r.get(key) is not None]
        return round(statistics.mean(vals), 4) if vals else None

    summary = {
        "llm": {"base_url": cfg_obj.base_url, "model": model},
        "template": "db" if template else "legacy",
        "rag": {
            "n": len(rag),
            "avg_groundedness": agg(rag, "groundedness"),
            "avg_answer_len": agg(rag, "answer_len"),
            "citation_rate": round(sum(1 for r in rag if r["has_citation"]) / len(rag), 4) if rag else None,
            "avg_ttft_ms": agg(rag, "ttft_ms"),
            "avg_total_ms": agg(rag, "total_ms"),
            "errors": sum(1 for r in rag if r["error"]),
        },
        "pure_llm": {
            "n": len(pure),
            "avg_answer_len": agg(pure, "answer_len"),
            "citation_rate": round(sum(1 for r in pure if r["has_citation"]) / len(pure), 4) if pure else None,
            "avg_ttft_ms": agg(pure, "ttft_ms"),
            "avg_total_ms": agg(pure, "total_ms"),
            "errors": sum(1 for r in pure if r["error"]),
        },
        "out_of_kb": {
            "n": len(oos),
            "abstain_rate": round(sum(1 for r in oos if r["abstained"]) / len(oos), 4) if oos else None,
            "avg_answer_len": agg(oos, "answer_len"),
            "errors": sum(1 for r in oos if r["error"]),
        },
    }

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "generation_eval.json").write_text(
        json.dumps({"summary": summary, "rag": rag, "pure_llm": pure, "out_of_kb": oos},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print("\n" + "=" * 72)
    print("汇总")
    print("=" * 72)
    print(f"  RAG      有依据率={summary['rag']['avg_groundedness']}  "
          f"引用率={summary['rag']['citation_rate']}  长度={summary['rag']['avg_answer_len']}  "
          f"TTFT={summary['rag']['avg_ttft_ms']}ms")
    print(f"  纯LLM    引用率={summary['pure_llm']['citation_rate']}  "
          f"长度={summary['pure_llm']['avg_answer_len']}  "
          f"TTFT={summary['pure_llm']['avg_ttft_ms']}ms")
    print(f"  超纲题   拒答率={summary['out_of_kb']['abstain_rate']}")
    errs = summary["rag"]["errors"] + summary["pure_llm"]["errors"] + summary["out_of_kb"]["errors"]
    print(f"  错误数   {errs}")
    print(f"\n结果已写入 {OUT_DIR / 'generation_eval.json'}")


if __name__ == "__main__":
    _cfg, _template, _tpl_id = load_sync_context()
    asyncio.run(main(_cfg, _template, _tpl_id))
