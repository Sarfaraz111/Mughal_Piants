from flask import Blueprint, jsonify
from models import ColorVariant
from extensions import db
from flask_login import login_required

bp = Blueprint('color_variants', __name__)

@bp.route('/api/color-variants', methods=['GET'])
@login_required
def get_color_variants():
    """Get all active color variants"""
    try:
        colors = ColorVariant.query.filter_by(is_active=True).all()
        return jsonify([{
            'id': color.id,
            'name': color.name,
            'color_code': color.color_code,
            'description': color.description
        } for color in colors])
    except Exception as e:
        return jsonify({'error': str(e)}), 500
