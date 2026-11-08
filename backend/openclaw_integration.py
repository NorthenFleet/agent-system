"""兼容 shim：实现已迁移至 core/openclaw_integration.py（P2 布局重构批次B）。

sys.modules 别名透传：根模块名与实现模块为同一对象，monkeypatch/属性访问行为与迁移前一致。
直接执行本文件时转发至实现的 __main__ 入口。
"""
import runpy
import sys
from core import openclaw_integration as _impl
sys.modules[__name__] = _impl
if __name__ == "__main__":
    runpy.run_path(_impl.__file__, run_name="__main__")
