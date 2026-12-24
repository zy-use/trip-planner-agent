"""知识库问答接口 —— 检索本地卡片，让模型只做"组织语言"这件事"""
import traceback

from fastapi import APIRouter, HTTPException

from app.models.schemas import QaRequest, QaResponse
from app.rag.qa import answer as qa_answer

router = APIRouter(prefix="/api/qa", tags=["qa"])


@router.post("/ask", response_model=QaResponse)
def ask(request: QaRequest) -> QaResponse:
    """问一个问题，返回带引用的答案

    知识库里没检索到内容时**不调用模型**，直接返回固定话术
    （used_knowledge_base=false），避免模型用"它以为的常识"填空。
    """
    try:
        return QaResponse(**qa_answer(request.question, city=request.city))
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"{type(e).__name__}: {e}")
