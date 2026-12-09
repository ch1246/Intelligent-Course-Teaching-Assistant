from rest_framework import serializers
from .models import User


class UserSerializer(serializers.ModelSerializer):
    course_count = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            "id", "username", "email", "phone", "avatar", "signature",
            "sex", "age", "dept", "major", "grade", "role", "student_id",
            "is_approved", "approved_at", "is_active", "course_count",
            "date_joined", "last_login",
        ]
        read_only_fields = ["id", "date_joined", "last_login", "approved_at", "course_count"]

    def get_course_count(self, obj):
        return getattr(obj, "course_count", 0)

    def validate(self, attrs):
        """学生角色在**创建时**必须填写专业和年级。

        早期版本对「编辑」也做这项校验，判据是「请求里是否带了 major/grade」。
        但前端编辑对话框每次都会把整个表单提交上来（哪怕这两项是空的），
        于是只要某个学生历史数据里没有专业，**连改个用户名/切换启用都会 400** ——
        实测 20 个种子用户里有 13 个编辑不了。

        所以改成：只在创建时强制；编辑时放宽，让管理员至少能把其他字段改对。
        专业/年级的补全交给管理员按需填写，不阻塞其他编辑操作。
        """
        role = attrs.get("role", getattr(self.instance, "role", None))
        if role != User.Role.STUDENT:
            return attrs

        if self.instance is not None:
            # 编辑已有用户：不强制，避免因历史数据缺专业而整条保存失败
            return attrs

        errors = {}
        if not attrs.get("major"):
            errors["major"] = "学生必须填写专业"
        if not attrs.get("grade"):
            errors["grade"] = "学生必须填写年级"
        if errors:
            raise serializers.ValidationError(errors)
        return attrs


class LoginSerializer(serializers.Serializer):
    username = serializers.CharField()
    password = serializers.CharField()
    verify_code = serializers.CharField(required=False, allow_blank=True)


class RegisterSerializer(serializers.Serializer):
    username = serializers.CharField(min_length=3, max_length=30)
    password = serializers.CharField(min_length=6)
    student_id = serializers.CharField(required=True, max_length=30, help_text="学号")
    name = serializers.CharField(required=False, max_length=30, help_text="姓名（默认同学号）")
    sex = serializers.ChoiceField(choices=[("男", "男"), ("女", "女")], required=True, help_text="性别")
    dept = serializers.CharField(required=True, max_length=100, help_text="学院")
    major = serializers.CharField(required=True, max_length=100, help_text="专业")
    grade = serializers.CharField(required=True, max_length=50, help_text="年级，如 2024级")
    phone = serializers.CharField(required=False, allow_blank=True, max_length=20)
    email = serializers.EmailField(required=False, allow_blank=True)
    # 安全：这里刻意不声明 role 字段（DRF 会忽略未声明的入参）。
    # 自助注册一律是学生，服务端在 register 视图里强制 role=STUDENT；
    # 教师/管理员账号只能由管理员通过 /api/admin/users 创建，或由 seed_data 生成。


class ChangePasswordSerializer(serializers.Serializer):
    old_password = serializers.CharField()
    new_password = serializers.CharField(min_length=6)


class ForgotPasswordSerializer(serializers.Serializer):
    email = serializers.EmailField()


class UserUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["username", "email", "phone", "avatar", "signature",
                  "sex", "age", "dept", "major", "grade", "student_id"]