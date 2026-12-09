"""
关键词搜索的统一入口。

为什么要统一
----------
原先各视图直接写 ``name__icontains=search``，散落各处、参数不校验。
这里收拢成一个入口，统一做输入清洗（去空白、压缩、截断），避免超长或畸形
关键词把 SQL 撑爆，并让「搜哪几个字段」有唯一出处。

关于搜索分组
----------
调用方只传**分组名**（``"user"`` / ``"course"`` / ``"prompt"`` / ``"collection"``），
具体字段在 ``SEARCH_GROUPS`` 里集中维护。这样改字段只改一处，也避免调用点
把分组名当成字段名传进来（这正是踩过的坑）。

为什么是 icontains 而不是 FULLTEXT
---------------------------------
曾把列表筛选改成 MySQL 的 FULLTEXT（``WITH PARSER ngram``）以消除
``LIKE '%kw%'`` 的全表扫描。实测下来**语义不一致，不能用在筛选框上**：

    搜「机器学习」  FULLTEXT 返回 5 条（把"深度学习""强化学习"都带进来）
                icontains 返回 2 条（只含"机器学习"的课程）

原因是 ngram 把词拆成二字组做模糊匹配，而**筛选框要的是子串精确命中** ——
用户输入「机器学习」就是想看名字里含「机器学习」的那几条。

而且这些表都很小（用户 20 行、课程 12 行），``icontains`` 的扫描代价可以忽略；
为一个并不存在的性能问题牺牲筛选正确性不划算。

若将来出现需要**相关度排序**的检索场景（例如问答式知识库搜索），
再引入 FULLTEXT 或向量检索——那才是模糊匹配该用的地方。
"""
from __future__ import annotations

MAX_TERM_LEN = 50

# 搜索分组 → 参与匹配的模型字段
SEARCH_GROUPS: dict[str, tuple[str, ...]] = {
    "user": ("username", "student_id", "dept", "email"),
    "course": ("name", "description"),
    "prompt": ("name", "description"),
    "collection": ("name", "description"),
}


def normalize_term(term: str | None) -> str:
    """清洗关键词：去首尾空白、压缩连续空白、截断到安全长度。"""
    if not term:
        return ""
    cleaned = " ".join(str(term).split())
    return cleaned[:MAX_TERM_LEN]


def search_filter(queryset, term: str | None, group: str):
    """按关键词过滤 queryset，``group`` 取 ``SEARCH_GROUPS`` 的键。

    - 空关键词原样返回，不做任何过滤
    - 匹配语义是**子串匹配**（``icontains``），与筛选框的直觉一致
    - 多字段之间是 OR 关系
    - 未知分组抛 ``KeyError``：拼错分组名要立刻炸出来，不能悄悄退化成不过滤
    """
    cleaned = normalize_term(term)
    if not cleaned:
        return queryset

    columns = SEARCH_GROUPS[group]

    from django.db.models import Q

    q = Q()
    for column in columns:
        q |= Q(**{f"{column}__icontains": cleaned})
    return queryset.filter(q)
