import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import admin, attendance, auth, holidays, leaves, notifications, reports
from app.core.config import dev_fallback_secrets_in_use, get_settings
from app.jobs.scheduler import start_scheduler, stop_scheduler

logger = logging.getLogger("app.startup")

settings = get_settings()


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Setting names only - never the values.
    fallbacks = dev_fallback_secrets_in_use(settings)
    if fallbacks:
        logger.warning(
            "Development fallback credentials are in use for: %s. "
            "These must not be used in a production deployment.",
            ", ".join(fallbacks),
        )
    start_scheduler()
    try:
        yield
    finally:
        stop_scheduler()


app = FastAPI(
    title=settings.APP_NAME,
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.FRONTEND_ORIGIN],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router, prefix=settings.API_V1_PREFIX)
app.include_router(admin.router, prefix=settings.API_V1_PREFIX)
app.include_router(holidays.router, prefix=settings.API_V1_PREFIX)
app.include_router(attendance.router, prefix=settings.API_V1_PREFIX)
app.include_router(leaves.router, prefix=settings.API_V1_PREFIX)
app.include_router(notifications.router, prefix=settings.API_V1_PREFIX)
app.include_router(reports.router, prefix=settings.API_V1_PREFIX)


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}
