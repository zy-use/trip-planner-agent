"""FastAPI 应用入口"""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes.trip import close_agent
from app.api.routes.trip import router as trip_router
from app.api.routes.qa import router as qa_router

app = FastAPI(title="智能旅行助手 API", version="0.1.0")

# Vue 开发服务器默认 5173，放行它
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(trip_router)
app.include_router(qa_router)


@app.get("/health")
def health():
    """健康检查：先确认服务活着，再调 /plan（那个要 30 秒）"""
    return {"status": "ok"}


@app.on_event("shutdown")
def _shutdown():
    close_agent()
