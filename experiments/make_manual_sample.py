"""抽样导出，供人工独立评分（用于计算与 LLM 评委的一致性）。"""
import json
import os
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

DATA = REPO / "experiments" / "data"
REF_CHARS = 1100
ANS_CHARS = 850


def main():
    judge = json.loads((DATA / "judge_scores.json").read_text(encoding="utf-8"))
    gen = json.loads((DATA / "generation_eval.json").read_text(encoding="utf-8"))
    bench = json.loads((REPO / "experiments" / "benchmark_qa.json").read_text(encoding="utf-8"))
    gold_of = {it["id"]: it["gold_source"] for it in bench["in_kb"]}
    q_of = {it["id"]: it["question"] for it in bench["in_kb"]}

    col = get_chroma_client().get_collection("course_2")
    got = col.get(include=["documents", "metadatas"])
    blobs = {}
    for doc, meta in zip(got["documents"], got["metadatas"]):
        src = (meta or {}).get("source", "")
        if src:
            blobs.setdefault(src, []).append(doc or "")
    blobs = {s: "\n".join(v) for s, v in blobs.items()}

    ans_of = {r["id"]: r["answer"] for r in gen["rag"]}
    scores = {r["id"]: r for r in judge["rag_scores"] if r.get("ok")}

    # 分层抽样：每个 correctness 档位取 2 条，另加全部 severe hallucination
    pick = []
    seen = set()
    for c in (2, 3, 4, 5):
        n = 0
        for qid, r in sorted(scores.items()):
            if r["correctness"] == c and qid not in seen:
                pick.append(qid); seen.add(qid); n += 1
                if n >= 2:
                    break
    for qid, r in sorted(scores.items()):
        if r.get("hallucination") == 2 and qid not in seen:
            pick.append(qid); seen.add(qid)

    lines = []
    for i, qid in enumerate(pick, 1):
        g = gold_of.get(qid, "")
        ref = "\n".join(t for s, t in blobs.items() if s.startswith(g))[:REF_CHARS]
        lines.append("=" * 78)
        lines.append(f"[{i}] {qid}   金标章节={g}")
        lines.append(f"问题：{q_of.get(qid, '')}")
        lines.append("---- 金标讲义节选 ----")
        lines.append(ref.replace("\n\n", "\n"))
        lines.append("---- 待评回答 ----")
        lines.append((ans_of.get(qid) or "")[:ANS_CHARS])
        lines.append("")

    out = DATA / "manual_sample.txt"
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"导出 {len(pick)} 条到 {out}")
    print("题目：", pick)


if __name__ == "__main__":
    main()
