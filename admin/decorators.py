from functools import wraps
from flask import redirect, url_for, flash, abort, request, jsonify
from flask_login import current_user, login_required

def admin_required(f):
    """Decorator to require admin role for access"""
    @wraps(f)
    @login_required
    def decorated_function(*args, **kwargs):
        # Check if user has admin role
        if not current_user.is_authenticated or current_user.role != 'admin':
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return jsonify({'error': 'Access denied. Admin privileges required.'}), 403
            flash('Access denied. Admin privileges required.', 'error')
            return redirect(url_for('admin.dashboard'))
        
        return f(*args, **kwargs)
    return decorated_function

def role_required(*roles):
    """
    Decorator that requires specific roles for access
    
    Args:
        *roles: Variable number of roles that are allowed to access the route
    """
    def decorator(f):
        @wraps(f)
        @login_required
        def decorated_function(*args, **kwargs):
            # Check if user has one of the required roles
            if not current_user.is_authenticated or current_user.role not in roles:
                if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                    return jsonify({'error': f'Access denied. Required role: {", ".join(roles)}'}), 403
                flash(f'Access denied. Required role: {", ".join(roles)}', 'error')
                return redirect(url_for('admin.dashboard'))
            
            return f(*args, **kwargs)
        return decorated_function
    return decorator

def cashier_or_admin_required(f):
    """Decorator to require cashier or admin role for access"""
    @wraps(f)
    @login_required
    def decorated_function(*args, **kwargs):
        # Check if user has cashier or admin role
        if not current_user.is_authenticated or current_user.role not in ['admin', 'cashier']:
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return jsonify({'error': 'Access denied. Insufficient privileges.'}), 403
            flash('Access denied. Insufficient privileges.', 'error')
            return redirect(url_for('admin.dashboard'))
        
        return f(*args, **kwargs)
    return decorated_function
