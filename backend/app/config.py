"""统一配置入口
所有密钥只在这里读一次，其他文件一律 from app.config import settings
"""
import os
from functools import lru_cache

from dotenv import load_dotenv

# backend/ 目录（本文件在 backend/app/ 下，往上两级）
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 不依赖"当前工作目录"，从脚本位置推 .env，避免在别的目录启动时读不到
load_dotenv(os.path.join(BASE_DIR, ".env"))


class Settings:
    def __init__(self):
        # LLM
        self.llm_api_key = os.getenv("LLM_API_KEY", "")
        self.llm_base_url = os.getenv(
            "LLM_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"
        )
        self.llm_model = os.getenv("LLM_MODEL", "qwen-plus")

        # 高德：两个 Key+ 前端安全密钥
        self.amap_api_key = os.getenv("AMAP_API_KEY", "")   # 后端 MCP
        self.amap_js_key = os.getenv("AMAP_JS_KEY", "")     # 前端地图
        self.amap_js_security_code = os.getenv("AMAP_JS_SECURITY_CODE", "")  # 前端地图安全密钥


        # 图片
        self.unsplash_access_key = os.getenv("UNSPLASH_ACCESS_KEY", "")

        # MCP 启动方式
        self.amap_mcp_command = os.getenv("AMAP_MCP_COMMAND", "npx")
        self.amap_mcp_args = os.getenv(
            "AMAP_MCP_ARGS", "-y @sugarforever/amap-mcp-server"
        ).split()

    def missing(self) -> list:
        """返回还没填的必填项，供自检用"""
        required = {
            "LLM_API_KEY": self.llm_api_key,
            "AMAP_API_KEY": self.amap_api_key,
            "AMAP_JS_KEY": self.amap_js_key,
            "UNSPLASH_ACCESS_KEY": self.unsplash_access_key,
        }
        return [k for k, v in required.items() if not v]


@lru_cache
def get_settings() -> Settings:
    """全局单例，重复调用只解析一次"""
    return Settings()


settings = get_settings()
