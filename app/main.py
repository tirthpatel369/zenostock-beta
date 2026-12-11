"""FastAPI application entrypoint, security middleware, and exception handlers."""

from pathlib import Path
import time

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session
from starlette.middleware.base import BaseHTTPMiddleware

from app.api.v1 import admin, auth, dashboard, enterprise, orders, products, suppliers
from app.core.config import get_settings
from app.core.exceptions import IMSException
from app.core.logging_config import configure_logging, get_logger
from app.db.session import get_db
from app.models.product import Product
from app.models.user import User
from app.web import routes as web_routes

settings = get_settings()
configure_logging(settings.LOG_LEVEL)
logger = get_logger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Attach baseline HTTP security headers (XSS/clickjacking/MIME protections)."""

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
        return response


def create_app() -> FastAPI:
    application = FastAPI(
        title=settings.APP_NAME,
        version="1.0.0",
        description="Production Inventory Management System with RBAC, Stock Ledger, Orders, and Analytics",
    )

    application.add_middleware(SecurityHeadersMiddleware)
    application.add_middleware(GZipMiddleware, minimum_size=500)
    application.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @application.exception_handler(IMSException)
    async def handle_ims_exception(request: Request, exc: IMSException) -> JSONResponse:
        logger.warning(
            "Domain exception raised",
            extra={
                "error_code": exc.error_code,
                "status_code": exc.status_code,
                "path": request.url.path,
                "detail": exc.message,
            },
        )
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.message, "error_code": exc.error_code},
        )

    @application.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            {"field": ".".join(str(loc) for loc in err["loc"]), "message": err["msg"]}
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={
                "detail": errors[0]["message"] if errors else "Validation failed.",
                "error_code": "validation_error",
                "errors": errors,
            },
        )

    @application.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled server exception", extra={"path": request.url.path})
        return JSONResponse(
            status_code=500,
            content={"detail": "An unexpected internal error occurred.", "error_code": "internal_error"},
        )

    @application.get("/health", tags=["Health"])
    def health_check() -> dict:
        return {"status": "ok", "app": settings.APP_NAME, "env": settings.APP_ENV}

    @application.get("/health/details", tags=["Health"])
    def health_details(db: Session = Depends(get_db)) -> dict:
        t0 = time.perf_counter()
        db.execute(text("SELECT 1"))
        latency_ms = round((time.perf_counter() - t0) * 1000, 2)
        users_count = db.scalar(select(func.count(User.id))) or 0
        products_count = db.scalar(select(func.count(Product.id))) or 0
        return {
            "status": "ok",
            "app": settings.APP_NAME,
            "env": settings.APP_ENV,
            "database": "connected",
            "db_latency_ms": latency_ms,
            "counts": {"users": int(users_count), "products": int(products_count)},
        }

    api_prefix = "/api/v1"
    application.include_router(auth.router, prefix=api_prefix)
    application.include_router(enterprise.router, prefix=api_prefix)
    application.include_router(products.router, prefix=api_prefix)
    application.include_router(suppliers.router, prefix=api_prefix)
    application.include_router(orders.router, prefix=api_prefix)
    application.include_router(dashboard.router, prefix=api_prefix)
    application.include_router(admin.router, prefix=api_prefix)
    application.include_router(web_routes.router)

    return application


app = create_app()
