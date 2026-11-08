"""兼容 shim：实现已迁移至 services/knowledge_stack_manager.py（P2 布局重构批次A）。

sys.modules 别名透传：根模块名与实现模块为同一对象，monkeypatch/属性访问行为与迁移前一致。
"""
import sys
from services import knowledge_stack_manager as _impl
sys.modules[__name__] = _impl
