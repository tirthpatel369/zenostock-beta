"""Admin-only configuration, audit logs, and database backup API endpoints."""

import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from app.api.deps import get_client_ip, require_roles
from app.db.session import get_db
from app.models.user import AuditLog, PRIVILEGED_ADMIN_ROLES, User, UserRole
from app.schemas.auth import AuditLogOut
from app.schemas.dashboard import SystemSettingUpdate
from app.services import system_service

router = APIRouter(tags=["Administration"])


@router.get("/admin/settings")
def list_settings(
    db: Session = Depends(get_db),
    _admin: User = Depends(require_roles(*PRIVILEGED_ADMIN_ROLES, UserRole.AUDITOR, check_csrf=False)),
) -> list[dict]:
    settings = system_service.list_settings(db)
    return [
        {
            "id": s.id,
            "key": s.key,
            "value": s.value,
            "description": s.description,
            "updated_at": s.updated_at.isoformat(),
        }
        for s in settings
    ]


@router.put("/admin/settings")
def upsert_setting(
    payload: SystemSettingUpdate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_roles(*PRIVILEGED_ADMIN_ROLES)),
) -> dict:
    setting = system_service.upsert_setting(db, payload, actor=admin, ip_address=get_client_ip(request))
    return {
        "id": setting.id,
        "key": setting.key,
        "value": setting.value,
        "description": setting.description,
        "updated_at": setting.updated_at.isoformat(),
    }


@router.get("/admin/audit-logs", response_model=list[AuditLogOut])
def list_audit_logs(
    limit: int = Query(default=200, ge=1, le=500),
    db: Session = Depends(get_db),
    _admin: User = Depends(require_roles(*PRIVILEGED_ADMIN_ROLES, UserRole.AUDITOR, check_csrf=False)),
) -> list[AuditLog]:
    return system_service.list_audit_logs(db, limit=limit)


@router.get("/admin/backup")
def download_backup(
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_roles(*PRIVILEGED_ADMIN_ROLES, check_csrf=False)),
) -> Response:
    payload = system_service.export_database_backup(db, actor=admin, ip_address=get_client_ip(request))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return Response(
        content=json.dumps(payload, indent=2),
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="ims-backup-{stamp}.json"',
        },
    )
