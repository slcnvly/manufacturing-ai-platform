"""FastAPI 애플리케이션 진입점."""

import logging

from fastapi import FastAPI

from app.health import router as health_router

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

app = FastAPI(title="Manufacturing Internal System API")
app.include_router(health_router)
