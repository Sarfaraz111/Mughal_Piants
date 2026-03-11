from flask import Blueprint, render_template, redirect, url_for, flash, request, jsonify, abort
from flask_login import login_required, current_user
from sqlalchemy import desc
from models import db, RawMaterial, RawMaterialStockMovement, User
from .decorators import admin_required
from forms import RawMaterialForm, StockMovementForm
from datetime import datetime, timezone, timedelta
from sqlalchemy import and_

raw_materials_bp = Blueprint('raw_materials', __name__, url_prefix='/raw-materials')

@raw_materials_bp.route('/')
@admin_required
def index():
    """List all raw materials"""
    raw_materials = RawMaterial.query.order_by(RawMaterial.name).all()
    return render_template('raw_materials/index.html', raw_materials=raw_materials)

@raw_materials_bp.route('/new', methods=['GET', 'POST'])
@admin_required
def new():
    """Add a new raw material"""
    form = RawMaterialForm()
    
    if form.validate_on_submit():
        try:
            raw_material = RawMaterial(
                name=form.name.data,
                description=form.description.data,
                unit=form.unit.data,
                current_stock=0,  # Start with 0 stock, will be updated via stock movements
                min_stock_level=form.min_stock_level.data or 0,
                cost_per_unit=form.cost_per_unit.data,
                is_active=form.is_active.data
            )
            
            db.session.add(raw_material)
            db.session.commit()
            
            # Initial stock will be added via stock movement after creation
            
            flash('Raw material added successfully!', 'success')
            return redirect(url_for('raw_materials.index'))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error adding raw material: {str(e)}', 'error')
    
    return render_template('raw_materials/new.html', form=form)

@raw_materials_bp.route('/<int:id>/edit', methods=['GET', 'POST'])
@admin_required
def edit(id):
    """Edit an existing raw material"""
    raw_material = RawMaterial.query.get_or_404(id)
    form = RawMaterialForm(obj=raw_material)
    
    if form.validate_on_submit():
        try:
            raw_material.name = form.name.data
            raw_material.description = form.description.data
            raw_material.unit = form.unit.data
            raw_material.min_stock_level = form.min_stock_level.data
            raw_material.cost_per_unit = form.cost_per_unit.data
            raw_material.is_active = form.is_active.data
            
            db.session.commit()
            flash('Raw material updated successfully!', 'success')
            return redirect(url_for('raw_materials.index'))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error updating raw material: {str(e)}', 'error')
    
    return render_template('raw_materials/edit.html', form=form, raw_material=raw_material)

@raw_materials_bp.route('/<int:id>')
@admin_required
def view(id):
    """View raw material details"""
    raw_material = RawMaterial.query.get_or_404(id)
    return render_template('raw_materials/view.html', raw_material=raw_material)

@raw_materials_bp.route('/<int:id>/stock-history')
@admin_required
def stock_history(id):
    """View stock movement history for a raw material"""
    raw_material = RawMaterial.query.get_or_404(id)
    page = request.args.get('page', 1, type=int)
    per_page = 20
    
    # Get date range from query parameters
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    
    # Build the base query
    query = RawMaterialStockMovement.query.filter_by(raw_material_id=id)
    
    # Apply date filters if provided
    if start_date:
        try:
            start_date = datetime.strptime(start_date, '%Y-%m-%d')
            query = query.filter(RawMaterialStockMovement.movement_date >= start_date)
        except ValueError:
            flash('Invalid start date format. Please use YYYY-MM-DD.', 'error')
    
    if end_date:
        try:
            end_date = datetime.strptime(end_date, '%Y-%m-%d') + timedelta(days=1)  # Include the entire end day
            query = query.filter(RawMaterialStockMovement.movement_date <= end_date)
        except ValueError:
            flash('Invalid end date format. Please use YYYY-MM-DD.', 'error')
    
    # Order by date descending
    movements = query.order_by(desc(RawMaterialStockMovement.movement_date))\
                    .paginate(page=page, per_page=per_page, error_out=False)
    
    return render_template('raw_materials/stock_history.html', 
                         raw_material=raw_material, 
                         movements=movements,
                         start_date=start_date,
                         end_date=end_date)

@raw_materials_bp.route('/<int:id>/delete', methods=['POST'])
@admin_required
def delete(id):
    """Delete a raw material"""
    raw_material = RawMaterial.query.get_or_404(id)
    
    try:
        # Check if the raw material is used in any formulas
        if hasattr(raw_material, 'formula_items') and raw_material.formula_items:
            flash('Cannot delete raw material: It is being used in one or more formulas.', 'error')
            return redirect(url_for('raw_materials.index'))
            
        # Delete associated stock movements first
        RawMaterialStockMovement.query.filter_by(raw_material_id=id).delete()
        
        # Now delete the raw material
        db.session.delete(raw_material)
        db.session.commit()
        
        flash('Raw material and its stock history deleted successfully!', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error deleting raw material: {str(e)}', 'error')
    
    return redirect(url_for('raw_materials.index'))

@raw_materials_bp.route('/api/stock-levels')
@admin_required
def api_stock_levels():
    """API endpoint to get raw material stock levels"""
    materials = RawMaterial.query.filter_by(is_active=True).all()
    data = [{
        'id': m.id,
        'name': m.name,
        'current_stock': float(m.current_stock or 0),
        'min_stock_level': float(m.min_stock_level or 0),
        'unit': m.unit,
        'status': 'low' if m.current_stock <= m.min_stock_level else 'ok'
    } for m in materials]
    
    return jsonify(data)
