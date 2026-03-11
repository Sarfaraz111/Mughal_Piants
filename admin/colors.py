from flask import Blueprint, render_template, redirect, url_for, flash, request, jsonify, abort
from flask_login import login_required, current_user
from models import db, ColorVariant, Product
from forms import ColorForm
from datetime import datetime, timezone

colors_bp = Blueprint('colors', __name__, url_prefix='/colors')

@colors_bp.route('/')
@login_required
def index():
    """List all color variants"""
    colors = ColorVariant.query.order_by(ColorVariant.name).all()
    return render_template('colors/index.html', colors=colors)

@colors_bp.route('/new', methods=['GET', 'POST'])
@login_required
def new():
    """Create a new color variant"""
    form = ColorForm()
    if form.validate_on_submit():
        try:
            color = ColorVariant(
                name=form.name.data,
                color_code=form.color_code.data or None,  # Make it optional
                color_code_manual=form.color_code_manual.data or None,  # New field
                description=form.description.data,
                is_active=form.is_active.data
            )
            db.session.add(color)
            db.session.commit()
            flash('Color variant created successfully!', 'success')
            return redirect(url_for('colors.index'))
        except Exception as e:
            db.session.rollback()
            flash(f'Error creating color variant: {str(e)}', 'danger')
    return render_template('colors/new.html', form=form)

@colors_bp.route('/<int:id>')
@login_required
def view(id):
    """View color variant details"""
    color = ColorVariant.query.get_or_404(id)
    return render_template('colors/view.html', color=color)

@colors_bp.route('/<int:id>/edit', methods=['GET', 'POST'])
@login_required
def edit(id):
    """Edit a color variant"""
    color = ColorVariant.query.get_or_404(id)
    form = ColorForm(obj=color)
    
    if form.validate_on_submit():
        try:
            color.name = form.name.data
            color.color_code = form.color_code.data or None  # Make it optional
            color.color_code_manual = form.color_code_manual.data or None  # New field
            color.description = form.description.data
            color.is_active = form.is_active.data
            color.updated_at = datetime.now(timezone.utc)
            
            db.session.commit()
            flash('Color variant updated successfully!', 'success')
            return redirect(url_for('colors.view', id=color.id))
        except Exception as e:
            db.session.rollback()
            flash(f'Error updating color variant: {str(e)}', 'danger')
    
    return render_template('colors/edit.html', form=form, color=color)

@colors_bp.route('/<int:id>/delete', methods=['POST'])
@login_required
def delete(id):
    """Delete a color variant"""
    color = ColorVariant.query.get_or_404(id)
    try:
        # Check if color is being used by any products
        if color.products:
            flash('Cannot delete color: It is being used by one or more products.', 'error')
            return redirect(url_for('colors.index'))
            
        db.session.delete(color)
        db.session.commit()
        flash('Color variant deleted successfully!', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error deleting color variant: {str(e)}', 'error')
    
    return redirect(url_for('colors.index'))

@colors_bp.route('/api/colors')
def api_colors():
    """API endpoint to get all active colors"""
    colors = ColorVariant.query.filter_by(is_active=True).order_by(ColorVariant.name).all()
    return jsonify([{
        'id': color.id,
        'name': color.name,
        'code': color.color_code_manual or color.color_code or '#cccccc',
        'color_code': color.color_code or '#cccccc',
        'color_code_manual': color.color_code_manual or '',
        'text_color': '#ffffff' if color.color_code and len(color.color_code) > 4 and int(color.color_code[1:], 16) < 0x333333 else '#000000'
    } for color in colors])
