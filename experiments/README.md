# experiments — RAG 评估实验

面向毕业论文的检索质量评估。**结论见 [REPORT.md](REPORT.md)**。

## 目录

```
experiments/
├── REPORT.md                 论文用实验报告（方法 / 数据 / 结论 / 局限）
├── benchmark_qa.json         标注基准集（64 在库题 + 8 超纲题）
├── run_retrieval_eval.py     检索评测 + 消融 + 参数扫描
└── data/
    ├── retrieval_eval.json   全部指标 + 逐题明细（可画图 / case study）
    └── eval_run.log          运行日志
```

## 跑法

```powershell
# 在仓库根目录执行
.\backend\.venv\Scripts\python.exe experiments\run_retrieval_eval.py
```

约 3 分钟（CPU）。首次运行会把 BGE 模型加载进内存（约 15 秒）。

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

见 [REPORT.md §6](REPORT.md)。最要紧的两条：

1. 金标是**讲义级**而非 chunk 级，会高估召回；
2. 题目由作者自拟，存在"按资料写题"的倾向，真实学生提问的
   口语化/错别字/跨章节综合提问未覆盖。

## 还没做的

- 生成侧评估（有依据率 / 拒答率）——需要调 LLM，脚本未写
- 分阶段性能（TTFT、各阶段耗时）——项目里已有 `run_experiments.py`，
  但数据是在相似度公式修复前采集的，需要重跑
