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
└── data/
    ├── retrieval_eval.json          检索全部指标 + 逐题明细
    ├── generation_eval.json         生成结果 + 完整回答原文
    ├── generation_eval_before.json  提示词修复前的对照快照
    ├── answer_scoring.json          金标依据率 + 引用准确率 + 配对比较
    ├── eval_run.log                 检索运行日志
    └── generation_run.log           生成运行日志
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
```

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

见 [REPORT.md §6](REPORT.md)。最要紧的两条：

1. 金标是**讲义级**而非 chunk 级，会高估召回；
2. 题目由作者自拟，存在"按资料写题"的倾向，真实学生提问的
   口语化/错别字/跨章节综合提问未覆盖。

## 还没做的

- **答案正确性的人工评分**：现有指标只能衡量"贴不贴资料"和"拒没拒答"，
  不能判断"答得对不对"。这是论文里最该补的一项。
- **RAG vs 纯 LLM 的公平对比**：需要有对双方都成立的指标
  （如"金标讲义关键术语覆盖率"），见 REPORT §9.5。
