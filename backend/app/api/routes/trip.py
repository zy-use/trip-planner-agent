"""旅行计划接口 - 把 plan_trip 包成一个 HTTP 端点"""
import traceback

from fastapi import APIRouter, HTTPException

from app.agents.trip_planner import TripPlannerAgent
from app.models.schemas import ReviseRequest, ReviseResponse, TripPlan, TripPlanRequest
from app.tools.demo_plan import build_demo_plan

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
        # 同时把堆栈打到服务端日志：前端只拿得到一行 "KeyError: xxx"，没有堆栈根本没法定位
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"{type(e).__name__}: {e}")


@router.get("/demo", response_model=TripPlan)
def demo_trip_plan(real: bool = True) -> TripPlan:
    """离线示例行程：不联网、不调模型，用来验证前端渲染与排程

    数据是写死的样例，但走的是和 /plan 同一条排程、预算代码路径，
    所以看到的时间轴形态与真实输出一致。开发自检用，不参与线上推荐。

    real=True 时额外调高德路径规划，让地图上画的是真实道路（不消耗模型额度）；
    取不到路径会自动退回直线估算，不影响渲染验证。
    """
    try:
        return build_demo_plan(use_route=real)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"{type(e).__name__}: {e}")


@router.post("/revise", response_model=ReviseResponse)
def revise_trip_plan(request: ReviseRequest) -> ReviseResponse:
    """基于当前方案改一天：前端把整份 plan 传回来，后端只重算这一天

    为什么让前端回传整份 plan 而不是在后端存会话：
      现在没有会话存储，回传的好处是"用户看到的就是被改的那份"，
      不会出现服务重启/多实例导致的串号。代价是请求体大一点（几十 KB）。
    """
    # 先做能离线判断的校验：不为一个明显非法的请求去启动 MCP（要 3 秒起）
    if not (0 <= request.day_index < len(request.plan.days)):
        raise HTTPException(
            status_code=400,
            detail=f"day_index 越界：{request.day_index}，这份行程只有 "
                   f"{len(request.plan.days)} 天")
    if not request.instruction.strip():
        raise HTTPException(status_code=400, detail="意见不能为空")

    try:
        return get_agent().revise_day(request.plan, request.day_index, request.instruction)
    except ValueError as e:          # 越界、模型输出不合规
        traceback.print_exc()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"{type(e).__name__}: {e}")
