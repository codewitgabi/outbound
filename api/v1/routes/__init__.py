from fastapi import APIRouter

from api.v1.routes.auth import auth_router
from api.v1.routes.trip import trip_router
from api.v1.routes.trip_chat import ai_chat_router

v1_router = APIRouter(prefix="/api/v1")
v1_router.include_router(auth_router)
v1_router.include_router(trip_router)
v1_router.include_router(ai_chat_router)
