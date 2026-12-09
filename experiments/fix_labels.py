"""修正 benchmark 里标错的金标章节。

依据（已用特征词逐章核对）：
- q20a LSTM/GRU：LSTM/GRU/遗忘门/重置门/更新门 **只在章节 19**，章节 20 一个都没有
  → 20 改为 19
- q25a Adam：Adam 只在章节 10 → 25 改为 10
- q10b 符号式/命令式：符号式 3 块、命令式编程 2 块都在章节 14 → 10 改为 14
- q22b 词向量类比：章节 22 只有 2 个分块且全是标题，类比/king 相关内容在 01/02 各一处，
  不足以支撑该题 → 移出 in_kb，作为"知识库无法回答"的样本放进 out_of_kb

同时把 gold_source 的匹配逻辑扩展为支持列表（"19" 或 ["19","20"]），
以便将来标注"主题跨章节"的题。
"""
import json
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
p = REPO / "experiments" / "benchmark_qa.json"
bench = json.loads(p.read_text(encoding="utf-8"))

FIX = {"q20a": "19", "q25a": "10", "q10b": "14"}
changes = []
for it in bench["in_kb"]:
    if it["id"] in FIX and it["gold_source"] != FIX[it["id"]]:
        changes.append((it["id"], it["gold_source"], FIX[it["id"]]))
        it["gold_source"] = FIX[it["id"]]

# q22b → out_of_kb
moved = [it for it in bench["in_kb"] if it["id"] == "q22b"]
bench["in_kb"] = [it for it in bench["in_kb"] if it["id"] != "q22b"]
for it in moved:
    bench["out_of_kb"].append({
        "id": it["id"],
        "question": it["question"],
        "reason": "知识库该章仅有幻灯片标题，缺少词向量类比的具体内容",
        "from_in_kb": True,
    })

p.write_text(json.dumps(bench, ensure_ascii=False, indent=2), encoding="utf-8")

print("金标修正：")
for qid, old, new in changes:
    print(f"   {qid}: {old} -> {new}")
for it in moved:
    print(f"   {it['id']}: in_kb -> out_of_kb（知识库无该内容）")
print(f"\n修正后：in_kb={len(bench['in_kb'])}  out_of_kb={len(bench['out_of_kb'])}")
