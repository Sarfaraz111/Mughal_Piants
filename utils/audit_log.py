from flask import request
from flask_login import current_user
from models import AuditLog, db
import json

def log_action(action, module, target_id=None, target_type=None, details=None):
    """
    Logs a user action to the audit_logs table.
    """
    try:
        user_id = current_user.id if current_user.is_authenticated else None
        ip_address = request.remote_addr
        
        # If details is a dict, convert to JSON string
        if isinstance(details, dict):
            details = json.dumps(details)
            
        entry = AuditLog(
            user_id=user_id,
            action=action,
            module=module,
            target_id=target_id,
            target_type=target_type,
            details=details,
            ip_address=ip_address
        )
        db.session.add(entry)
        db.session.commit()
    except Exception as e:
        # Don't let logging failures break the main application flow
        print(f"Failed to log audit entry: {str(e)}")
        db.session.rollback()
