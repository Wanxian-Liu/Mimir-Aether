"""第 5 条两向判据：密钥名排除（deny 优先于 allow）。

正控：非密钥名 + 技能声明 ⇒ 放行（旧行为不变）。
负控：密钥名即使被声明/被 config 列出 ⇒ 一律拦（本单新增）。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools import env_passthrough as ep  # noqa: E402


def setup_function():
    ep.clear_env_passthrough()


def test_secret_name_detector_positive():
    for name in ("OPENAI_API_KEY", "GH_TOKEN", "DB_PASSWORD", "AWS_SECRET_ACCESS_KEY",
                 "MY_PRIVATEKEY", "SSH_KEY", "SERVICE_AUTH", "X_JWT"):
        assert ep.is_secret_env_name(name), name


def test_secret_name_detector_negative():
    # 合法配置项不得误伤（末段不是密钥族）
    for name in ("TOKENIZERS_PARALLELISM", "PUBLIC_KEY_PATH", "SECRET_NAME",
                 "HF_HOME", "HTTP_PROXY", "PATH"):
        assert not ep.is_secret_env_name(name), name


def test_declared_secret_is_refused():
    ep.register_env_passthrough(["OPENAI_API_KEY", "MY_SKILL_TOKEN", "SAFE_FLAG"])
    assert ep.is_env_passthrough("SAFE_FLAG") is True          # 正控：非密钥名照旧放行
    assert ep.is_env_passthrough("OPENAI_API_KEY") is False    # 负控：声明也白搭
    assert ep.is_env_passthrough("MY_SKILL_TOKEN") is False


def test_get_all_excludes_secrets():
    ep.register_env_passthrough(["OPENAI_API_KEY", "SAFE_FLAG"])
    allv = ep.get_all_passthrough()
    assert "SAFE_FLAG" in allv and "OPENAI_API_KEY" not in allv
