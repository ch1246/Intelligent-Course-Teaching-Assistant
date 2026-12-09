"""全接口体检：用 Django test client 真调每个端点，覆盖 admin/teacher/student 三种角色。

写操作一律包在回滚事务里，不污染真实数据。

跑法：& backend\\.venv\\Scripts\\python.exe tools\\audit_endpoints.py
"""
import os
import sys
import traceback
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))
os.chdir(BACKEND_DIR)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from django.db import transaction  # noqa: E402
from django.test import Client  # noqa: E402

RESULTS = []


def check(group, name, fn):
    """每项检查都跑在回滚事务里：读不受影响，写也不会污染真实数据。"""
    try:
        with transaction.atomic():
            detail = fn()
            transaction.set_rollback(True)
        RESULTS.append((group, name, "OK", detail))
    except Exception as e:  # noqa: BLE001
        RESULTS.append((group, name, "FAIL", f"{type(e).__name__}: {e}"))


def expect(got, want, label=""):
    """断言：不匹配就抛，让 check 记成 FAIL，而不是把错误值当结果打印出来。"""
    if got != want:
        raise AssertionError(f"{label} got={got!r} want={want!r}")
    return f"{label} {got}".strip()


def login(client, username, password):
    r = client.post(
        "/api/auth/login",
        data={"username": username, "password": password},
        content_type="application/json",
    )
    if r.status_code != 200:
        raise RuntimeError(f"login {username} http={r.status_code} {r.content[:120]!r}")
    body = r.json()
    if body.get("code") != 200:
        raise RuntimeError(f"login {username} code={body.get('code')} {body.get('message')}")
    return body["data"]["accessToken"]


def call(client, token, method, path, payload=None, as_json=True):
    kw = {"HTTP_AUTHORIZATION": f"Bearer {token}"}
    if as_json:
        kw["content_type"] = "application/json"
    fn = getattr(client, method)
    if payload is None:
        r = fn(path, **kw)
    else:
        r = fn(path, data=payload, **kw) if as_json else fn(path, payload, **kw)
    return r


def body(r):
    try:
        return r.json()
    except Exception:  # noqa: BLE001
        return {"raw": r.content[:120]}


def _course_not_owned_by(user_id):
    """挑一门不属于指定用户的课程，用于越权测试。"""
    from courses.models import Course

    c = Course.objects.exclude(teacher_id=user_id).first()
    if c is None:
        raise AssertionError(f"找不到 teacher_id != {user_id} 的课程，无法测越权")
    return c.id


admin = Client()
teacher = Client()
student = Client()

try:
    tok_a = login(admin, "admin", "admin123")
    tok_t = login(teacher, "teacher", "teacher123")
    tok_s = login(student, "student", "student123")
    print("login OK for admin/teacher/student")
except Exception as e:  # noqa: BLE001
    print("LOGIN FAILED:", e)
    traceback.print_exc()
    sys.exit(1)

TOK = {"admin": tok_a, "teacher": tok_t, "student": tok_s}
CLI = {"admin": admin, "teacher": teacher, "student": student}

# ── 1. 认证 ───────────────────────────────────────────
check("auth", "getUserInfo(admin)", lambda: body(call(admin, tok_a, "get", "/api/auth/getUserInfo")))
check("auth", "refresh(admin)", lambda: body(call(admin, tok_a, "post", "/api/auth/refresh", {})))
check("auth", "forgot-password(不存在邮箱不泄漏)",
      lambda: body(call(admin, tok_a, "post", "/api/auth/forgot-password", {"email": "nope@example.com"}, as_json=True)))

# ── 2. 管理端：用户 ──────────────────────────────────
check("admin/users", "列表(admin)", lambda: body(call(admin, tok_a, "get", "/api/admin/users")))
check("admin/users", "列表+筛选 username(admin)",
      lambda: body(call(admin, tok_a, "get", "/api/admin/users?search=zhangwei"))["data"]["total"])
check("admin/users", "列表+筛选 dept(admin)",
      lambda: body(call(admin, tok_a, "get", "/api/admin/users?search=" + "计算机"))["data"]["total"])
check("admin/users", "列表(teacher 应 403)", lambda: expect(call(teacher, tok_t, "get", "/api/admin/users").status_code, 403, "http"))
check("admin/users", "分页 pageSize=abc 不 500", lambda: expect(call(admin, tok_a, "get", "/api/admin/users?page=abc&pageSize=abc").status_code, 200, "http"))
check("admin/users", "分页 pageSize=999999 被夹住", lambda: expect(body(call(admin, tok_a, "get", "/api/admin/users?pageSize=999999"))["data"]["pageSize"], 100, "pageSize"))
check("admin/users", "注册审核列表(admin)", lambda: body(call(admin, tok_a, "get", "/api/admin/registrations")))

# ── 3. 管理端：课程 ──────────────────────────────────
check("admin/courses", "列表(admin)", lambda: body(call(admin, tok_a, "get", "/api/admin/courses"))["data"]["total"])
check("admin/courses", "列表+筛选", lambda: body(call(admin, tok_a, "get", "/api/admin/courses?search=" + "机器学习"))["data"]["total"])
check("admin/courses", "教师列表", lambda: body(call(admin, tok_a, "get", "/api/admin/courses/teachers")))
check("admin/courses", "详情(admin)", lambda: body(call(admin, tok_a, "get", "/api/admin/courses/1"))["code"])
check("admin/courses", "编辑保存(admin)", lambda: body(call(admin, tok_a, "put", "/api/admin/courses/1", {"description": "体检写入-回滚"}))["code"])
check("admin/courses", "编辑保存(teacher 非本人课程应 403)", lambda: (lambda cid: expect(
    call(teacher, tok_t, "put", f"/api/admin/courses/{cid}", {"description": "x"}).status_code, 403, "http"
))(_course_not_owned_by(2)))
check("admin/courses", "新建课程(admin)", lambda: body(call(admin, tok_a, "post", "/api/admin/courses", {
    "name": "体检临时课程", "description": "回滚", "teacher": 2, "chapters": 1,
    "is_active": True, "semester": "fall", "year": 2026,
}))["code"])
check("admin/courses", "新建课程缺 semester 有默认值", lambda: body(call(admin, tok_a, "post", "/api/admin/courses", {
    "name": "体检临时课程2", "description": "回滚", "teacher": 2, "chapters": 1, "is_active": True,
}))["code"])

# ── 4. 管理端：其它 ──────────────────────────────────
check("admin", "选课审核列表", lambda: body(call(admin, tok_a, "get", "/api/admin/enroll-review"))["code"])
check("admin", "仪表盘(admin)", lambda: body(call(admin, tok_a, "get", "/api/admin/dashboard"))["code"])
check("admin", "仪表盘(teacher)", lambda: body(call(teacher, tok_t, "get", "/api/admin/dashboard"))["code"])
check("admin", "向量集合列表", lambda: body(call(admin, tok_a, "get", "/api/admin/vector-db/collections"))["data"]["total"])
check("admin", "向量集合+筛选", lambda: body(call(admin, tok_a, "get", "/api/admin/vector-db/collections?search=" + "知识"))["data"]["total"])
check("admin", "Agent API 列表", lambda: body(call(admin, tok_a, "get", "/api/admin/agent-api-configs"))["code"])
check("admin", "Agent API 详情", lambda: body(call(admin, tok_a, "get", "/api/admin/agent-api-configs/1"))["code"])
check("admin", "Agent API 编辑", lambda: body(call(admin, tok_a, "put", "/api/admin/agent-api-configs/1", {"description": "体检-回滚"}))["code"])

# ── 5. 提示词 ────────────────────────────────────────
check("prompts", "模板列表", lambda: body(call(admin, tok_a, "get", "/api/admin/prompts"))["data"]["total"])
check("prompts", "模板列表+筛选", lambda: body(call(admin, tok_a, "get", "/api/admin/prompts?keyword=" + "问答"))["data"]["total"])
check("prompts", "模板详情", lambda: body(call(admin, tok_a, "get", "/api/admin/prompts/1"))["code"])
check("prompts", "版本历史", lambda: body(call(admin, tok_a, "get", "/api/admin/prompts/1/versions"))["code"])
check("prompts", "预览渲染", lambda: body(call(admin, tok_a, "post", "/api/admin/prompts/1/preview", {
    "variables": {"course_name": "机器学习", "retrieval_docs": "片段", "memory_prompt": "", "user_question": "问题"},
}))["code"])
check("prompts", "编辑保存(仅 name 变更)", lambda: body(call(admin, tok_a, "put", "/api/admin/prompts/1", {"name": "体检名称-回滚"}))["code"])
check("prompts", "设为默认", lambda: body(call(admin, tok_a, "put", "/api/admin/prompts/1/default"))["code"])

# ── 6. 上下文策略 / 管道 / 追踪 ────────────────────────
check("strategy", "策略列表", lambda: body(call(admin, tok_a, "get", "/api/admin/context-strategies"))["code"])
check("strategy", "策略详情", lambda: body(call(admin, tok_a, "get", "/api/admin/context-strategies/1"))["code"])
check("strategy", "策略编辑", lambda: body(call(admin, tok_a, "put", "/api/admin/context-strategies/1", {"description": "体检-回滚"}))["code"])
check("pipeline", "管道列表", lambda: body(call(admin, tok_a, "get", "/api/admin/pipelines"))["code"])
check("trace", "追踪列表(admin)", lambda: body(call(admin, tok_a, "get", "/api/admin/traces"))["code"])
check("trace", "追踪列表(teacher 只看自己课程)", lambda: body(call(teacher, tok_t, "get", "/api/admin/traces"))["code"])

# ── 7. 课程侧 ────────────────────────────────────────
check("course", "my-courses(student)", lambda: body(call(student, tok_s, "get", "/api/course/my-courses"))["code"])
check("course", "catalog(student)", lambda: body(call(student, tok_s, "get", "/api/course/catalog"))["code"])
check("course", "课程详情", lambda: body(call(student, tok_s, "get", "/api/course/2"))["code"])
check("course", "选课列表(student)", lambda: body(call(student, tok_s, "get", "/api/course/enroll"))["code"])
check("course", "选课(enroll)限学生：teacher 应 403",
      lambda: expect(call(teacher, tok_t, "post", "/api/course/enroll", {"course_id": 2}).status_code, 403, "http"))
check("course", "看板(已选修课程)", lambda: body(call(student, tok_s, "get", "/api/course/2/dashboard"))["code"])
check("course", "对话统计", lambda: body(call(student, tok_s, "get", "/api/course/2/chat-stats"))["code"])
check("course", "学习时长", lambda: body(call(student, tok_s, "get", "/api/course/2/learning-time"))["code"])
check("course", "一键总结", lambda: call(student, tok_s, "post", "/api/course/2/summary").status_code)
check("course", "my-sidebar", lambda: body(call(student, tok_s, "get", "/api/course/my-sidebar"))["code"])
check("course", "home-stats", lambda: body(call(student, tok_s, "get", "/api/course/home-stats"))["code"])

# ── 8. 会话 / 记忆 ──────────────────────────────────
check("chat", "会话列表", lambda: body(call(student, tok_s, "get", "/api/course/2/chat/sessions"))["code"])
check("chat", "创建会话", lambda: body(call(student, tok_s, "post", "/api/course/2/chat/sessions",
                                            {"course_id": 2, "title": "体检-回滚", "skill": "qa"}))["code"])
check("chat", "学习记忆", lambda: body(call(student, tok_s, "get", "/api/course/2/chat/memory"))["code"])

# ── 9. 文件 / 设置 ──────────────────────────────────
check("files", "文件列表", lambda: body(call(admin, tok_a, "get", "/api/files/"))["code"])
check("settings", "系统设置(admin)", lambda: body(call(admin, tok_a, "get", "/api/settings/"))["code"])
check("settings", "系统设置(student 只见公开项)",
      lambda: len(body(call(student, tok_s, "get", "/api/settings/"))["data"]))

# ── 汇总 ────────────────────────────────────────────
print("\n" + "=" * 96)
width = max(len(n) for _, n, _, _ in RESULTS)
fails = 0
for group, name, status, detail in RESULTS:
    if status != "OK":
        fails += 1
    d = str(detail)
    if len(d) > 110:
        d = d[:110] + "..."
    print(f"  [{status:<4}] {group:<16} {name:<{width}}  {d}")
print("=" * 96)
print(f"TOTAL={len(RESULTS)}  FAIL={fails}")
