"""业务路由汇总：所有模块共用一套资源路由，流水线与过秤联单路由独立注册。"""
from __future__ import annotations

from app.routers import resource, pipeline_routes, weigh_slip_routes

# 过秤联单含 /api/baskets、/api/weigh-slips 等专用路径，须在通用资源路由之前注册，
# 否则会被动态 /api/{module} 抢先匹配。
ROUTERS = [weigh_slip_routes, resource, pipeline_routes]
