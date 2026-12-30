"""保留第 3 周验收路由的兼容入口。"""

from fastapi import APIRouter

from member4.backend.routes.review import router as review_router

router = APIRouter(prefix="/api/week3")
router.include_router(review_router)
