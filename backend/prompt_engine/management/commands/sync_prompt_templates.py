"""把 docs/prompts/templates/*.md 同步进数据库。

为什么需要这个命令
------------------
`docs/prompts/` 是提示词的**唯一出处**，但 `seed_data` 遇到库里已有模板就整体跳过
（`PromptTemplate.objects.exists()` → return），所以改了文档却不会生效——
数据库里还是老内容。这会造成"文档写着有引用要求、实际跑起来没有"的漂移。

本命令把文档当作权威源，逐个 skill 对比并更新：

- 内容有差异 → 更新 content，**版本号 +1 并写一条 PromptVersion 快照**（与后台
  编辑走同一套版本逻辑，可回滚）
- 内容一致 → 跳过

用法：
    python manage.py sync_prompt_templates            # 同步
    python manage.py sync_prompt_templates --dry-run  # 只看差异不写入
"""
from django.core.management.base import BaseCommand

from accounts.models import User
from prompt_engine.models import PromptTemplate, PromptVersion
from services.prompt_files import load_db_templates


class Command(BaseCommand):
    help = "把 docs/prompts/templates/*.md 同步进 PromptTemplate 表（版本号 +1，可回滚）"

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run", action="store_true", help="只打印差异，不写数据库"
        )

    def handle(self, *args, **options):
        dry = options["dry_run"]
        docs = load_db_templates()
        self.stdout.write(f"文档模板 {len(docs)} 个：{[t['skill'] for t in docs]}\n")

        # PromptVersion.created_by 非空，取一个管理员作为操作人
        operator = (
            User.objects.filter(role=User.Role.ADMIN).order_by("id").first()
            or User.objects.order_by("id").first()
        )
        if operator is None and not dry:
            raise SystemExit("库里没有任何用户，无法记录版本创建者；请先执行 seed_data")

        created_n = updated_n = same_n = 0

        for item in docs:
            skill, name, content = item["skill"], item["name"], item["content"]
            tmpl = (
                PromptTemplate.objects.filter(skill=skill, is_default=True).first()
                or PromptTemplate.objects.filter(skill=skill).first()
            )

            if tmpl is None:
                if dry:
                    self.stdout.write(f"  [WOULD CREATE] skill={skill} name={name}")
                else:
                    tmpl = PromptTemplate.objects.create(
                        name=name, skill=skill, content=content,
                        variables={"course_name": "课程名称", "retrieval_docs": "检索到的参考资料",
                                   "memory_prompt": "学生画像", "user_question": "学生问题"},
                        is_default=True, is_active=True,
                    )
                    PromptVersion.objects.create(
                        template=tmpl, version=1, content=content,
                        variables=tmpl.variables, change_note="来自 docs/prompts 初始同步",
                        created_by=operator,
                    )
                    self.stdout.write(f"  [CREATE] skill={skill} name={name}")
                created_n += 1
                continue

            if (tmpl.content or "").strip() == content.strip():
                self.stdout.write(f"  [SAME]   skill={skill} name={tmpl.name!r} v{tmpl.version}")
                same_n += 1
                continue

            if dry:
                self.stdout.write(
                    f"  [WOULD UPDATE] skill={skill} name={tmpl.name!r} "
                    f"v{tmpl.version} ({len(tmpl.content)} 字 -> {len(content)} 字)"
                )
            else:
                tmpl.content = content
                tmpl.version += 1
                tmpl.save(update_fields=["content", "version", "updated_at"])
                PromptVersion.objects.create(
                    template=tmpl, version=tmpl.version, content=content,
                    variables=tmpl.variables,
                    change_note=f"由 docs/prompts/templates/{item['file'].split(chr(92))[-1]} 同步",
                    created_by=operator,
                )
                self.stdout.write(
                    f"  [UPDATE] skill={skill} name={tmpl.name!r} -> v{tmpl.version}"
                )
            updated_n += 1

        self.stdout.write("")
        self.stdout.write(
            f"完成：新建 {created_n}  更新 {updated_n}  未变 {same_n}"
            + ("（dry-run，未写入）" if dry else "")
        )
