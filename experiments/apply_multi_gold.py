"""手工设定确实跨章节的金标（只改有确凿证据的题）。

不自动扩展的理由
----------------
试过用字符二元组覆盖率自动选章节，结果几乎每题都扩成 3 章，且明显误配：
  q16a「目标检测和图像分类的区别」 -> 提议加 ch01（概述/线性代数）
  q13a「什么是批量归一化」       -> 提议加 ch24（注意力机制）
  q10c「Gluon 是什么」           -> 提议加 ch24
字符二元组在碎片化的 PPT 文本上区分度不足，只能用来"发现并列"，
不能用来"判定相关"。所以这里只写**逐条用特征词核对过**的那几题。
"""
import json
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BENCH = REPO / "experiments" / "benchmark_qa.json"

# 题号 -> (多章节金标, 依据)
MANUAL = {
    "q20a": (["19", "08"], "LSTM/GRU 门控在 ch19；梯度消失/爆炸的定义与后果在 ch08"),
    "q19b": (["19", "08"], "RNN 困惑度在 ch19；梯度爆炸与数值稳定性在 ch08"),
    "q23a": (["23", "24"], "编码器/解码器/Seq2seq 在 ch23；注意力机制在 ch24，属同一条演进线"),
    "q23b": (["23", "24"], "问题问的就是「编码器-解码器为何需要注意力」，横跨两讲"),
}


def main():
    bench = json.loads(BENCH.read_text(encoding="utf-8"))
    changed = []
    for it in bench["in_kb"]:
        if it["id"] in MANUAL:
            new, why = MANUAL[it["id"]]
            old = it["gold_source"]
            if old != new:
                it["gold_source"] = new
                changed.append((it["id"], old, new, why))
    BENCH.write_text(json.dumps(bench, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"多章节金标：修改 {len(changed)} 题")
    for qid, old, new, why in changed:
        print(f"  {qid}: {old} -> {new}")
        print(f"        依据：{why}")
    multi = [it["id"] for it in bench["in_kb"] if isinstance(it["gold_source"], list)]
    print(f"\n当前多章节标注的题：{multi}")


if __name__ == "__main__":
    main()
