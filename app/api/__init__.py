"""FastAPI 适配层（M1）：对外暴露薄 HTTP 接口，业务真相仍在 engine/store/services。"""

from app.api.app import ApiError, create_app

__all__ = ["ApiError", "create_app"]
