"""回归：capsulize_and_dormant 不得把已 dormant 的技能再套一层。

根因（2026-12-22 10:02 实证四件）：`capsulize_and_dormant` 的去重判据是
`skill_dir.parent.name == ".dormant"`——只看直接父目录名。对已嵌套形态
`.dormant/<cat>/<name>/<name>` 拦不住（parent.name == name != ".dormant"），
于是再调一次就再套一层。修法：判据改为 `".dormant" in skill_dir.parts`。
"""
import inspect

from agent import skill_curator


def test_dormant_guard_uses_parts_not_parent_name():
    src = inspect.getsource(skill_curator.capsulize_and_dormant)
    assert "DORMANT_DIR in skill_dir.parts" in src, (
        "去重判据必须看路径全段（parts），只看 parent.name 拦不住嵌套形态"
    )
    assert "skill_dir.parent.name == DORMANT_DIR" not in src, (
        "旧判据（只看直接父目录名）对 .dormant/<cat>/<name>/<name> 无效"
    )
