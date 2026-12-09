"""编辑页往返测试：GET 详情 → 用读到的值原样 PUT 回去，验证每个编辑页能否保存。

这正是前端「点编辑 → 表单回填 → 保存」的实际路径，能抓出
「能打开但存不进去」这类问题（历史数据字段非法、序列化器校验过严等）。
写操作包在回滚事务里。

跑法：& backend\\.venv\\Scripts\\python.exe tools\\audit_edit_pages.py
"""
import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))
os.chdir(BACKEND_DIR)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from django.db import transaction  # noqa: E402
from django.test import Client  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", data={"username": u, "password": p}, content_type="application/json")
    return r.json()["data"]["accessToken"]


admin = Client()
tok = login(admin, "admin", "admin123")
H = {"HTTP_AUTHORIZATION": f"Bearer {tok}"}

RESULTS = []

# 每个资源：(名称, 详情 URL 模板, 只读字段集合)
RESOURCES = [
    ("用户", "/api/admin/users/{id}", {"id", "date_joined", "last_login", "approved_at", "course_count", "password"}),
    ("课程", "/api/admin/courses/{id}", {"id", "created_at", "updated_at", "enrolled_count", "files_count",
                                        "total_messages", "teacher_name", "schedule_slots"}),
    ("提示词模板", "/api/admin/prompts/{id}", {"id", "created_at", "updated_at", "created_by_name",
                                            "created_by", "version", "versions"}),
    ("上下文策略", "/api/admin/context-strategies/{id}", {"id", "created_at", "updated_at", "created_by",
                                                     "created_by_name"}),
    ("管道", "/api/admin/pipelines/{id}", {"id", "created_at", "updated_at", "created_by", "created_by_name",
                                          "prompt_template_name", "context_strategy_name", "agent_config_name"}),
    ("向量集合", "/api/admin/vector-db/collections/{id}", {"id", "created_at", "course_name", "collection_name",
                                                        "document_count", "chunk_count", "vector_count",
                                                        "last_indexed_at"}),
    ("Agent配置", "/api/admin/agent-api-configs/{id}", {"id", "created_at", "updated_at", "created_by",
                                                       "created_by_name", "api_key"}),
]

LIST_URLS = {
    "用户": "/api/admin/users",
    "课程": "/api/admin/courses",
    "提示词模板": "/api/admin/prompts",
    "上下文策略": "/api/admin/context-strategies",
    "管道": "/api/admin/pipelines",
    "向量集合": "/api/admin/vector-db/collections",
    "Agent配置": "/api/admin/agent-api-configs",
}


def ids_from(payload):
    """列表接口的 data 可能是 {list:[...]} 或直接数组。"""
    d = payload.get("data")
    if isinstance(d, dict):
        return [x["id"] for x in d.get("list", [])]
    if isinstance(d, list):
        return [x["id"] for x in d]
    return []


for name, url_tpl, ro in RESOURCES:
    r = admin.get(LIST_URLS[name], **H)
    ids = ids_from(r.json())[:3]
    for rid in ids:
        detail_url = url_tpl.format(id=rid)
        g = admin.get(detail_url, **H)
        if g.status_code != 200:
            RESULTS.append((name, rid, "GET失败", f"http={g.status_code} {g.content[:90]}"))
            continue
        obj = g.json()["data"]
        payload = {k: v for k, v in obj.items() if k not in ro}
        with transaction.atomic():
            p = admin.put(detail_url, data=payload, content_type="application/json", **H)
            transaction.set_rollback(True)
        if p.status_code == 200:
            RESULTS.append((name, rid, "OK", f"{len(payload)} 个字段"))
        else:
            body = p.json() if p.content[:1] == b"{" else {}
            RESULTS.append((name, rid, "FAIL", f"http={p.status_code} {str(body.get('message'))[:150]}"))

print("=" * 96)
fails = 0
for name, rid, status, detail in RESULTS:
    if status != "OK":
        fails += 1
    print(f"  [{status:<8}] {name:<12} id={rid:<4} {detail}")
print("=" * 96)
print(f"TOTAL={len(RESULTS)}  FAIL={fails}")
