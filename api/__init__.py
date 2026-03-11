from flask import Blueprint

# Create API blueprint
api_bp = Blueprint('api', __name__)

def init_app(app):
    """Initialize API with the Flask app"""
    from . import color_variants
    
    # Register blueprints
    app.register_blueprint(color_variants.bp)
    
    # Register API blueprint with URL prefix
    app.register_blueprint(api_bp, url_prefix='/api')
