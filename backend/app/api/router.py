from __future__ import annotations

from fastapi import APIRouter

from app.api import (
    accounts,
    admin,
    auth,
    checkins,
    classrooms,
    health,
    lessons,
    notifications,
    plans,
    push,
    settings,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(admin.router)
api_router.include_router(accounts.router)
api_router.include_router(lessons.router)
api_router.include_router(checkins.router)
api_router.include_router(classrooms.router)
api_router.include_router(notifications.router)
api_router.include_router(plans.router)
api_router.include_router(push.router)
api_router.include_router(settings.router)
