import json
from contextvars import ContextVar
from uuid import uuid4
from app.models import AuditLog

# Set per request by the HTTP middleware in app.main from the X-Device-ID header.
current_device_id: ContextVar[str | None] = ContextVar("current_device_id", default=None)


def log_action(db, user_id, action, entity_type, entity_id, old_value=None, new_value=None, device_id=None):
    def encode(value):
        if value is None:
            return None
        if isinstance(value, str):
            return value
        return json.dumps(value, ensure_ascii=False, default=str, sort_keys=True)
    db.add(AuditLog(id=str(uuid4()), user_id=user_id, action=action, entity_type=entity_type,
                    entity_id=str(entity_id), old_value=encode(old_value), new_value=encode(new_value),
                    device_id=device_id or current_device_id.get()))
