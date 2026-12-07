"""业务路由汇总：跨模块路由必须优先注册，避免被动态/{module}路由抢先匹配。"""
from __future__ import annotations

from app.routers import root_workflow, cross_module, resource

# main.py 逐个取 module.router 注册。root_workflow 含 /api/root-workflow/... 多段路径，
# 必须先于 resource 的 /api/{module}/{entry_id} 动态路由注册；cross_module 的固定路径同理。
ROUTERS = [root_workflow, cross_module, resource]
