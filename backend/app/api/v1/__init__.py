from fastapi import APIRouter

from app.api.v1 import catalogue, curator, health, media

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(catalogue.router)
api_router.include_router(media.router)
api_router.include_router(curator.router)
