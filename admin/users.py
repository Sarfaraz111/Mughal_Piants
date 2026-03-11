from flask import Blueprint, render_template, request, redirect, url_for, session, flash, jsonify
from flask_login import login_required, current_user
from admin.decorators import admin_required
from models import User
from extensions import db, csrf
from datetime import datetime, timezone

from utils.audit_log import log_action

users_bp = Blueprint('users', __name__)

@users_bp.route('/')
@admin_required
def index():
    users = User.query.all()
    return render_template('users.html', users=users)

@users_bp.route('/api/users')
@admin_required
def get_users():
    
    users = User.query.all()
    results = []
    for user in users:
        results.append({
            'id': user.id,
            'username': user.username,
            'email': user.email,
            'role': user.role,
            'is_active': user.is_active,
            'created_at': user.created_at.isoformat()
        })
    
    return jsonify(results)

@users_bp.route('/api/user/<int:user_id>')
@admin_required
def get_user(user_id):
    user = User.query.get_or_404(user_id)
    return jsonify({
        'id': user.id,
        'username': user.username,
        'email': user.email,
        'role': user.role,
        'is_active': user.is_active,
        'created_at': user.created_at.isoformat()
    })

@users_bp.route('/api/save-user', methods=['POST'])
@admin_required
def save_user():
    
    try:
        # Get JSON data from request
        if not request.is_json:
            return jsonify({'success': False, 'error': 'Missing JSON in request'}), 400
            
        data = request.get_json()
        
        # Validate required fields
        required_fields = ['username', 'email', 'role']
        for field in required_fields:
            if field not in data or not data[field]:
                return jsonify({'success': False, 'error': f'Missing required field: {field}'}), 400
        
        # Check if user exists (for updates)
        if 'id' in data and data['id']:
            user = User.query.get(data['id'])
            if not user:
                return jsonify({'success': False, 'error': 'User not found'}), 404
        else:
            # Check if username or email already exists (for new users)
            if User.query.filter_by(username=data['username']).first():
                return jsonify({'success': False, 'error': 'Username already exists'}), 400
            if User.query.filter_by(email=data['email']).first():
                return jsonify({'success': False, 'error': 'Email already in use'}), 400
            
            # Create new user
            user = User()
            db.session.add(user)
        
        # Update user data
        user.username = data['username']
        user.email = data['email']
        user.role = data['role']
        user.is_active = data.get('is_active', True)
        
        # Set password if provided
        if data.get('password'):
            if len(data['password']) < 6:
                return jsonify({'success': False, 'error': 'Password must be at least 6 characters'}), 400
            user.set_password(data['password'])
        
        # Validate email format
        if '@' not in user.email or '.' not in user.email:
            return jsonify({'success': False, 'error': 'Invalid email format'}), 400
        
        db.session.commit()
        
        log_action(
            action='update' if 'id' in data and data['id'] else 'create',
            module='users',
            target_id=user.id,
            target_type='User',
            details=f"User {user.username} (ID: {user.id}) saved"
        )
        
        return jsonify({
            'success': True,
            'user_id': user.id,
            'message': 'User saved successfully'
        })
        
    except Exception as e:
        db.session.rollback()
        import traceback
        traceback.print_exc()  # Print full traceback for debugging
        return jsonify({'success': False, 'error': str(e)}), 500

@users_bp.route('/api/change-password', methods=['POST'])
@login_required
def change_password():
    try:
        data = request.get_json()
        user_id = data.get('user_id', current_user.id)
        
        # Only admin can change other users' passwords
        if user_id != current_user.id and current_user.role != 'admin':
            return jsonify({'error': 'Unauthorized'}), 401
        
        user = User.query.get_or_404(user_id)
        
        # Verify current password if changing own password
        if user_id == current_user.id:
            if not user.check_password(data['current_password']):
                return jsonify({'error': 'Current password is incorrect'}), 400
        
        user.set_password(data['new_password'])
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Password changed successfully'
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 400

@users_bp.route('/api/toggle-user-status', methods=['POST'])
@admin_required
def toggle_user_status():
    try:
        data = request.get_json()
        user = User.query.get_or_404(data['user_id'])
        
        # Prevent admin from disabling themselves
        if user.id == current_user.id:
            return jsonify({'error': 'Cannot disable your own account'}), 400
        
        user.is_active = not user.is_active
        db.session.commit()
        
        log_action(
            action='toggle_status',
            module='users',
            target_id=user.id,
            target_type='User',
            details=f"User {user.username} {'activated' if user.is_active else 'deactivated'}"
        )
        
        return jsonify({
            'success': True,
            'is_active': user.is_active,
            'message': f"User {'activated' if user.is_active else 'deactivated'} successfully"
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 400
