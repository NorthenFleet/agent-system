"""兼容 shim：实现已迁移至 core/rss_config_manager.py（P2 布局重构批次B）。

sys.modules 别名透传：根模块名与实现模块为同一对象，monkeypatch/属性访问行为与迁移前一致。
"""
import sys
from core import rss_config_manager as _impl
sys.modules[__name__] = _impl
