"""旅行计划接口 - 把 plan_trip 包成一个 HTTP 端点"""
from fastapi import APIRouter, HTTPException

from app.agents.trip_planner import TripPlannerAgent
from app.models.schemas import TripPlan, TripPlanRequest

router = APIRouter(prefix="/api/trip", tags=["trip"])

# 模块级单例：MCP 进程只起一次
_agent: TripPlannerAgent | None = None


def get_agent() -> TripPlannerAgent:
    global _agent
    if _agent is None:
        _agent = TripPlannerAgent()   # 首次请求时才启动 MCP（约 3 秒）
    return _agent


def close_agent():
    """服务关闭时杀掉 MCP 子进程，避免留下 node 进程"""
    global _agent
    if _agent is not None:
        _agent.close()
        _agent = None


@router.post("/plan", response_model=TripPlan)
def create_trip_plan(request: TripPlanRequest) -> TripPlan:
    """接收旅行需求，返回完整行程"""
    try:
        return get_agent().plan_trip(request)
    except Exception as e:
        # 不吞异常，但要转成 HTTP 500 并把类型带出去，方便前端看到原因
        raise HTTPException(status_code=500, detail=f"{type(e).__name__}: {e}")
