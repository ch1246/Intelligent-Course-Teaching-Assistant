# 规范化课程 semester 的非法值。
#
# 现象
# ----
# `Course.semester` 声明了 `choices=SemesterType.choices`（只有 fall / spring），
# 但库里有 11/12 门课存的是别的东西：
#     ''                    —— 空串
#     '2025-2026第二学期'    —— 展示文案
#     '2026-2027第一学期'    —— 展示文案
# MySQL 不校验 choices，所以这些值能写进去；但 `CourseSerializer.semester` 是
# ChoiceField，读出来再存回去就会 400 —— 表现为**课程管理里点编辑永远保存失败**。
#
# 修复
# ----
# 按语义把历史值映射到枚举值，映射不出来的统一落到 fall（并打印出来便于核对）。
# 这个映射只做一次；之后种子数据与前端下拉都只会写合法值。

from django.db import migrations


def normalize_semester(apps, schema_editor):
    Course = apps.get_model("courses", "Course")
    valid = {"fall", "spring"}

    fixed = 0
    unmapped = []

    for course in Course.objects.all():
        raw = (course.semester or "").strip()
        if raw in valid:
            continue

        lowered = raw.lower()
        if "第二" in raw or "春" in raw or "spring" in lowered:
            target = "spring"
        elif "第一" in raw or "秋" in raw or "fall" in lowered:
            target = "fall"
        elif raw == "":
            target = "fall"
        else:
            target = "fall"
            unmapped.append((course.id, course.name, raw))

        course.semester = target
        course.save(update_fields=["semester"])
        fixed += 1

    print(f"\n  [courses] 规范化 {fixed} 门课程的 semester 字段")
    for cid, name, raw in unmapped:
        print(f"      id={cid} {name!r} 原值={raw!r} -> fall（请人工确认）")


def noop(apps, schema_editor):
    # 无法还原成原来的非法值，也不需要还原
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("courses", "0006_add_cover_icon"),
    ]

    operations = [
        migrations.RunPython(normalize_semester, noop),
    ]
