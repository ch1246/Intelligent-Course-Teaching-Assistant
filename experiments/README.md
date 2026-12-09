# experiments — RAG 评估实验

面向毕业论文的检索质量评估。**结论见 [REPORT.md](REPORT.md)**。

## 目录

```
experiments/
├── REPORT.md                 论文用实验报告（方法 / 数据 / 结论 / 局限）
├── benchmark_qa.json         标注基准集（64 在库题 + 8 超纲题）
├── run_retrieval_eval.py     检索评测 + 消融 + 参数扫描
├── run_generation_eval.py    生成质量（有依据率 / 引用率 / 拒答率 / TTFT）
├── score_answers.py          离线复评：换成金标参照 + RAG vs 纯 LLM 对照
├── judge_answers.py          LLM-as-judge 正确性评分（默认用整份课程材料作参照）
├── audit_labels.py           金标标注自检（找 gold_source 标错的题）
├── fix_labels.py             修正已确认标错的金标
├── build_multi_gold.py       多章节金标的自动**建议**（仅供参考，不自动应用）
├── apply_multi_gold.py       手工设定确实跨章节的金标（已核对过依据）
├── make_manual_sample.py     导出分层抽样，供人工独立评分
└── data/
    ├── retrieval_eval.json          检索全部指标 + 逐题明细
    ├── generation_eval.json         生成结果 + 完整回答原文
    ├── generation_eval_before.json  提示词修复前的对照快照
    ├── answer_scoring.json          金标依据率 + 引用准确率 + 配对比较
    ├── judge_scores.json            LLM 评委三维打分（全量材料参照，现行口径）
    ├── judge_scores_gold.json       同上，但用单章金标参照（对照用）
    ├── label_audit.json             标注自检结果
    ├── manual_sample.txt            人工评分抽样（10 条）
    └── *.log                        运行日志
```

## 跑法

```powershell
# 在仓库根目录执行

# 1) 检索评测 + 消融 + 参数扫描（约 3 分钟，CPU）
.\backend\.venv\Scripts\python.exe experiments\run_retrieval_eval.py

# 2) 生成质量（会真实调用 LLM，136 次请求，约 3-5 分钟）
.\backend\.venv\Scripts\python.exe experiments\run_generation_eval.py

# 3) 离线复评（不调 LLM，秒级）：金标依据率 + 引用准确率 + RAG vs 纯 LLM
.\backend\.venv\Scripts\python.exe experiments\score_answers.py

# 4) 正确性评分（LLM-as-judge，126 次请求，约 4 分钟）
#    默认 --scope full，用整份课程材料（23 讲 / 5 万字）作参照；
#    加 --scope gold 可复现旧的"单章参照"口径做对照。
.\backend\.venv\Scripts\python.exe experiments\judge_answers.py

# 5) 标注自检：先跑这个，再看其它结果
.\backend\.venv\Scripts\python.exe experiments\audit_labels.py
```

> **为什么幻觉指标要用全量材料参照**：单章参照会把"引用了别的讲里真实存在的
> 正确内容"判成编造。同一批回答，单章口径下 RAG 严重幻觉 6.35%、纯 LLM 0%；
> 换成全量材料后变成 **RAG 0%、纯 LLM 3.17%**——结论直接反转。
> 详见 REPORT §12.4。

首次运行会把 BGE 模型加载进内存（约 15 秒；已缓存则完全离线，不联网）。

改完提示词模板后，记得把它同步进数据库，否则 DB 里的旧版本会继续生效：

```powershell
cd backend
.venv\Scripts\python.exe manage.py sync_prompt_templates --dry-run   # 先看差异
.venv\Scripts\python.exe manage.py sync_prompt_templates             # 再写入
```

## 基准集怎么维护

`benchmark_qa.json` 的结构：

```jsonc
{
  "in_kb": [
    {
      "id": "q13b",
      "gold_source": "13",          // 应当命中的讲义章节号前缀
      "question": "残差网络为什么能训练很深的网络？",
      "note": "ResNet"
    }
  ],
  "out_of_kb": [
    { "id": "o01", "question": "食堂今天中午几点开门？", "reason": "与课程无关" }
  ]
}
```

- **`gold_source` 用章节号前缀匹配**，不写完整文件名——文件名改字不影响判分。
- 脚本启动时会做**金标映射自检**：某个 `gold_source` 在知识库里找不到对应来源
  就直接报错退出，避免在错数据上算出漂亮指标。
- 新增讲义时：在 `in_kb` 里补 2–4 道题，`gold_source` 填新讲义的章节号。

## 已知局限

见 [REPORT.md §6](REPORT.md) 与 [§12.5](REPORT.md)。最要紧的四条：

1. 金标是**讲义级**而非 chunk 级，会高估召回；
2. 题目由作者自拟，存在"按资料写题"的倾向，真实学生提问的
   口语化/错别字/跨章节综合提问未覆盖；
3. **金标用单章节标注**，而答案常跨章节 → 评委容易把正确内容判成编造，
   故 hallucination 的绝对值只能当**上界**读（详见 §12.5）；
4. 知识库由 PPT 幻灯片正文构成、内容碎片化，是标注错误的主要来源。

## 还没做的

- **多章节金标**：把 `gold_source` 改成列表（代码已支持 `["19","20"]`），
  可显著减少"跨章节正确却被判编造"的误判。
- **用完整教材原文作评委参照**：现在给评委的是碎片化 PPT 文本，
  换成教材全文能让 hallucination 判定可靠得多。
