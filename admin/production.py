from flask import Blueprint, render_template, redirect, url_for, flash, request, jsonify, current_app
from flask_login import login_required, current_user
from models import db, Production, Product, Formula, ProductionItem, StockMovement, RawMaterial, FormulaItem, RawMaterialStockMovement
from forms import ProductionForm
from .decorators import admin_required
from datetime import datetime, timezone
from sqlalchemy import func
from sqlalchemy.orm import joinedload
from decimal import Decimal
import random
import string

production_bp = Blueprint('production', __name__)

def generate_production_number():
    """Generate a unique production number"""
    prefix = 'PROD-'
    timestamp = datetime.now().strftime('%Y%m%d%H%M')
    random_str = ''.join(random.choices(string.digits, k=4))
    return f"{prefix}{timestamp}-{random_str}"

@production_bp.route('/')
@admin_required
def index():
    """Show production dashboard"""
    # Get recent productions
    recent_productions = Production.query.order_by(Production.production_date.desc()).limit(10).all()
    
    # Get low stock products that might need production
    low_stock_products = Product.query.filter(
        Product.in_stock <= Product._min_stock_level,
        Product.is_active == True
    ).all()
    
    return render_template('production/index.html',
                         recent_productions=recent_productions,
                         low_stock_products=low_stock_products)

# DISABLED - PROBLEMATIC FUNCTION
# @production_bp.route('/new', methods=['GET', 'POST'])
@admin_required
def new_production():
    """Create a new production record"""
    form = ProductionForm()
    
    # Get active products and formulas for form choices
    products = Product.query.filter(Product.is_active == True).all()
    formulas = Formula.query.filter_by(is_active=True).all()
    
    # Set form choices
    form.product_id.choices = [(0, 'Select a product...')] + [(p.id, f"{p.name} ({p.sku})") for p in products]
    form.formula_id.choices = [(0, 'Select a formula...')] + [(f.id, f"{f.name} (v{f.version})") for f in formulas]
    
    if form.validate_on_submit():
        try:
            # Get product and formula
            product = Product.query.get_or_404(form.product_id.data)
            formula = Formula.query.get_or_404(form.formula_id.data)
            
            # Validate batch size against available raw materials
            formula_items = FormulaItem.query.filter_by(formula_id=formula.id).all()
            if not formula_items:
                flash('No formula items found for the selected formula', 'error')
                return render_template('production/new.html', form=form, products=products, formulas=formulas)
            
            # Check raw material availability
            batch_size = form.batch_size.data
            for item in formula_items:
                required_quantity = item.quantity * batch_size
                if item.raw_material.current_stock < required_quantity:
                    flash(f'Insufficient stock for {item.raw_material.name}. Required: {required_quantity} {item.unit}, Available: {item.raw_material.current_stock} {item.unit}', 'error')
                    return render_template('production/new.html', form=form, products=products, formulas=formulas)
            
            # Create new production
            production = Production(
                production_number=generate_production_number(),
                product_id=product.id,
                formula_id=formula.id,
                batch_size=batch_size,
                unit=form.unit.data or product.unit,
                production_date=datetime.now(timezone.utc),
                status='draft',
                notes=form.notes.data,
                user_id=current_user.id,
                production_price=0,  # Will be calculated
                total_price=0        # Will be calculated
            )
            
            # Add to database
            db.session.add(production)
            db.session.flush()  # Get the production ID
            
            total_cost = Decimal('0')
            
            for item in formula_items:
                # Calculate quantities based on batch size
                planned_quantity = item.quantity * batch_size
                unit_cost = item.raw_material.cost_per_unit or Decimal('0')
                item_total_cost = planned_quantity * unit_cost
                total_cost += item_total_cost
                
                production_item = ProductionItem(
                    production_id=production.id,
                    formula_item_id=item.id,
                    raw_material_id=item.raw_material_id,
                    planned_quantity=planned_quantity,
                    actual_quantity=planned_quantity,  # Initially same as planned
                    unit=item.unit,
                    unit_cost=unit_cost,
                    total_cost=item_total_cost
                )
                db.session.add(production_item)
            
            # Update production with total cost
            production.production_price = total_cost
            production.total_price = total_cost  # Initially same as production cost
            
            # Commit all changes
            db.session.commit()
            
            flash('Production created successfully!', 'success')
            return redirect(url_for('production.view_production', production_id=production.id))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error creating production: {str(e)}', 'error')
    
    # GET request - show form
    return render_template('production/new.html', form=form, products=products, formulas=formulas)

@production_bp.route('/get_product_details/<int:product_id>')
@admin_required
def get_product_details(product_id):
    """Get details for a specific product"""
    try:
        product = Product.query.get_or_404(product_id)
        return jsonify({
            'success': True,
            'product': {
                'id': product.id,
                'name': product.name,
                'unit': product.unit or 'units' # Default to 'units' if not set
            }
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})


@production_bp.route('/get_formulas/<int:product_id>')
@admin_required
def get_formulas(product_id):
    """Get formulas for a specific product"""
    try:
        # Validate product exists (even if we return all formulas)
        # _ = Product.query.get_or_404(product_id)
        
        # Return all active formulas (no direct product mapping exists in Formula/FormulaItem)
        formulas = Formula.query.filter_by(is_active=True).all()
        return jsonify({
            'success': True,
            'formulas': [{
                'id': f.id,
                'name': f.name,
                'description': f.description,
                'version': f.version,
                'total_cost': str(f.total_cost) if f.total_cost else '0.00'
            } for f in formulas]
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

@production_bp.route('/test')
def test_page():
    """Test page to verify route is working"""
    return render_template('production/test.html')

# Fixed production function to replace the problematic one

@production_bp.route('/new-simple', methods=['GET', 'POST'])
@production_bp.route('/new-simple/<int:product_id>', methods=['GET', 'POST'])
@admin_required
def new_production_simple(product_id=None):
    """Simple version of new production page"""
    if request.method == 'POST':
        try:
            # Get form data
            product_id = request.form.get('product_id')
            formula_id = request.form.get('formula_id')
            batch_size_str = request.form.get('batch_size', '0')
            notes = request.form.get('notes', '')
            
            # Convert batch_size to integer with error handling
            try:
                batch_size = int(float(batch_size_str))
            except (ValueError, TypeError):
                flash('Invalid batch size format. Please enter a whole number.', 'error')
                return redirect(url_for('production.new_production_simple'))
            
            # Validate form data individually (NOT using all() function)
            if not product_id or product_id == '0':
                flash('Please select a product', 'error')
                return redirect(url_for('production.new_production_simple'))
                
            if not formula_id or formula_id == '0':
                flash('Please select a formula', 'error')
                return redirect(url_for('production.new_production_simple'))
                
            if batch_size <= 0:
                flash('Please enter a valid batch size greater than 0', 'error')
                return redirect(url_for('production.new_production_simple'))
                
            # Get product and formula
            product = Product.query.get_or_404(product_id)
            formula = Formula.query.get_or_404(formula_id)
            
            # Validate batch size against available raw materials
            formula_items = FormulaItem.query.filter_by(formula_id=formula.id).all()
            if not formula_items:
                flash('No formula items found for the selected formula', 'error')
                return redirect(url_for('production.new_production_simple'))
            
            # Check raw material availability
            for item in formula_items:
                required_quantity = item.quantity * batch_size
                if item.raw_material.current_stock < Decimal(str(required_quantity)):
                    flash(f'Insufficient stock for {item.raw_material.name}. Required: {required_quantity} {item.unit}, Available: {item.raw_material.current_stock} {item.unit}', 'error')
                    return redirect(url_for('production.new_production_simple'))
            
            # Create new production
            production = Production(
                production_number=generate_production_number(),
                product_id=product.id,
                formula_id=formula.id,
                batch_size=batch_size,
                unit=product.unit,
                production_date=datetime.now(timezone.utc),
                status='completed',  # Mark as completed immediately
                notes=notes,
                user_id=current_user.id,
                production_price=0,  # Will be calculated
                total_price=0        # Will be calculated
            )
            
            # Add to database
            db.session.add(production)
            db.session.flush()  # Get the production ID
            
            total_cost = Decimal('0')
            
            for item in formula_items:
                # Calculate quantities based on batch size
                planned_quantity = item.quantity * batch_size
                unit_cost = item.raw_material.cost_per_unit or Decimal('0')
                item_total_cost = planned_quantity * unit_cost
                total_cost += item_total_cost
                
                production_item = ProductionItem(
                    production_id=production.id,
                    formula_item_id=item.id,
                    raw_material_id=item.raw_material_id,
                    planned_quantity=planned_quantity,
                    actual_quantity=planned_quantity,  # Initially same as planned
                    unit=item.unit,
                    unit_cost=unit_cost,
                    total_cost=item_total_cost
                )
                db.session.add(production_item)
                
                # DEDUCT RAW MATERIALS FROM STOCK
                item.raw_material.current_stock -= Decimal(str(planned_quantity))  # Convert to Decimal for proper subtraction
                
                # Create raw material stock movement record
                raw_material_movement = RawMaterialStockMovement(
                    raw_material_id=item.raw_material.id,
                    movement_type='production_consumption',
                    quantity=-int(float(planned_quantity)),  # Convert Decimal to int and make negative
                    unit_price=float(item.raw_material.cost_per_unit or Decimal('0')),  # Convert Decimal to float
                    reference_type='production',
                    reference_id=production.id,
                    notes=f'Consumed for production {production.production_number}',
                    user_id=current_user.id
                )
                db.session.add(raw_material_movement)
            
            # Update product stock
            if product:
                product.in_stock += batch_size  # No need for Decimal conversion since batch_size is now int
                
                # Calculate average cost per unit
                cost_per_unit = total_cost / batch_size if batch_size > 0 else 0
                
                # Record stock movement for product
                product_movement = StockMovement(
                    product_id=product.id,
                    movement_type='production',
                    quantity=batch_size,  # batch_size is now int, no conversion needed
                    unit_price=float(cost_per_unit) if cost_per_unit else 0.0,  # Convert Decimal to float or use 0.0
                    reference_type='production',
                    reference_id=production.id,
                    notes=f'Produced in batch {production.production_number}',
                    user_id=current_user.id
                )
                db.session.add(product_movement)
            
            # Update production with total cost
            production.production_price = total_cost
            production.total_price = total_cost  # Initially same as production cost
            
            try:
                # Commit all changes
                db.session.commit()
                flash('Production created and completed successfully! Stock has been updated.', 'success')
                return redirect(url_for('production.view_production', production_id=production.id))
                
            except Exception as commit_error:
                db.session.rollback()
                current_app.logger.error(f'Error committing production: {str(commit_error)}', exc_info=True)
                flash(f'Database error: {str(commit_error)}. Please check your inputs and try again.', 'error')
                return redirect(url_for('production.new_production_simple'))
                
        except Exception as e:
            # Rollback any changes if an error occurs
            if db.session.is_active:
                db.session.rollback()
            current_app.logger.error(f'Error creating production: {str(e)}', exc_info=True)
            flash(f'Error creating production: {str(e)}', 'error')
            return redirect(url_for('production.new_production_simple'))
    
    # GET request - show form
    products = Product.query.filter(Product.is_active == True).all()
    formulas = Formula.query.filter_by(is_active=True).all()
    return render_template('production/new-simple.html', products=products, formulas=formulas, selected_product_id=product_id)
@production_bp.route('/test_ajax')
@admin_required
def test_ajax():
    """Simple test endpoint"""
    return jsonify({'success': True, 'message': 'AJAX is working!'})

@production_bp.route('/validate_batch_size/<int:formula_id>/<batch_size>')
@admin_required
def validate_batch_size(formula_id, batch_size):
    """Validate if batch size is feasible with current stock"""
    try:
        batch_size = float(batch_size)
        formula_items = FormulaItem.query.filter_by(formula_id=formula_id).all()
        
        validation_results = []
        can_produce = True
        
        for item in formula_items:
            required_quantity = item.quantity * batch_size
            available_stock = item.raw_material.current_stock
            is_sufficient = available_stock >= required_quantity
            
            if not is_sufficient:
                can_produce = False
            
            validation_results.append({
                'material_name': item.raw_material.name,
                'required': float(required_quantity),
                'available': float(available_stock),
                'sufficient': is_sufficient,
                'unit': item.unit
            })
        
        return jsonify({
            'success': True,
            'can_produce': can_produce,
            'batch_size': batch_size,
            'materials': validation_results
        })
        
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

@production_bp.route('/get_formula_items/<int:formula_id>')
@admin_required
def get_formula_items(formula_id):
    """Get formula items with stock information for a formula"""
    try:
        current_app.logger.info(f"=== Starting get_formula_items for formula_id: {formula_id} ===")
        
        # Get the formula with its items and related raw materials
        formula = db.session.query(Formula).options(
            db.joinedload(Formula.formula_items).joinedload(FormulaItem.raw_material)
        ).get(formula_id)
        
        if not formula:
            current_app.logger.error(f"Formula with ID {formula_id} not found")
            return jsonify({
                'success': False, 
                'error': 'Formula not found.'
            })
        
        # Get all active formula items with their raw materials
        items_query = db.session.query(
            FormulaItem,
            RawMaterial,
            func.coalesce(RawMaterial.current_stock, 0).label('current_stock')
        ).join(
            RawMaterial, FormulaItem.raw_material_id == RawMaterial.id
        ).filter(
            FormulaItem.formula_id == formula_id,
            RawMaterial.is_active == True
        )
        
        # Execute the query
        items = items_query.all()
        
        current_app.logger.info(f"Found {len(items)} active raw materials for formula {formula_id}")
        
        if not items:
            return jsonify({
                'success': False, 
                'error': 'No active raw materials found for this formula.'
            })
        
        result = []
        total_consumption_price = Decimal('0')
        max_batch_ratios = []  # To calculate maximum batch size
        
        for item in items:
            formula_item, raw_material, current_stock = item
            
            # Calculate item cost
            unit_cost = raw_material.cost_per_unit or Decimal('0')
            item_quantity = formula_item.quantity or Decimal('0')
            item_cost = item_quantity * unit_cost
            total_consumption_price += item_cost
            
            # Calculate maximum batch ratio based on available stock
            if item_quantity > 0:
                max_ratio = float(current_stock) / float(item_quantity)
                max_batch_ratios.append(max_ratio)
            
            # Check stock status
            min_stock_level = raw_material.min_stock_level or Decimal('0')
            is_low_stock = current_stock < min_stock_level
            
            result.append({
                'id': formula_item.id,
                'formula_item_id': formula_item.id,
                'raw_material_id': raw_material.id,
                'raw_material_name': raw_material.name,
                'quantity': float(item_quantity),
                'unit': formula_item.unit or 'kg',
                'current_stock': float(current_stock or 0),
                'unit_cost': float(unit_cost),
                'min_stock_level': float(min_stock_level),
                'is_low_stock': is_low_stock,
                'item_cost': float(item_cost)
            })
        
        # Calculate maximum batch size based on available materials
        max_batch_size = min(max_batch_ratios) if max_batch_ratios else 0
        max_batch_size = max(0, int(max_batch_size))  # Ensure positive integer
        
        # Always use calculated total_consumption_price for formula_total
        formula_total = total_consumption_price
        
        # Prepare response
        response_data = {
            'success': True,
            'items': result,
            'formula': {
                'id': formula.id,
                'name': formula.name,
                'description': formula.description or '',
                'version': formula.version or '1.0',
                'total_cost': float(formula_total),
                'created_at': formula.created_at.strftime('%Y-%m-%d') if formula.created_at else '',
                'is_active': formula.is_active
            },
            'total_consumption_price': float(total_consumption_price),
            'formula_base_cost': float(formula.total_cost) if formula.total_cost else 0.0,
            'calculated_cost': float(total_consumption_price),
            'formula_total_cost': float(total_consumption_price),
            'max_batch_size': max_batch_size,
            'production_price_per_unit': float(total_consumption_price) if total_consumption_price > 0 else 0.0,
            'materials_count': len(result),
            'low_stock_materials': [item for item in result if item['is_low_stock']]
        }
        
        current_app.logger.info(f"Formula: {formula.name}, Max Batch Size: {max_batch_size}, Total Cost: {formula_total}")
        
        return jsonify(response_data)
    except Exception as e:
        current_app.logger.error(f'Error getting formula items: {str(e)}', exc_info=True)
        return jsonify({
            'success': False, 
            'error': f'Failed to load formula details: {str(e)}'
        })
@production_bp.route('/view/<int:production_id>')
@admin_required
def view_production(production_id):
    """View production details"""
    production = Production.query.options(
        joinedload(Production.product),
        joinedload(Production.formula),
        joinedload(Production.production_items).joinedload(ProductionItem.raw_material)
    ).get_or_404(production_id)
    
    # Calculate cost per unit
    cost_per_unit = 0
    if production.batch_size and production.batch_size > 0:
        cost_per_unit = production.production_price / production.batch_size
    cost_per_unit = float(cost_per_unit)  # Convert to float for template
    
    # Get production items with additional info
    production_items = []
    for item in production.production_items:
        production_items.append({
            'id': item.id,
            'raw_material_name': item.raw_material.name if item.raw_material else 'N/A',
            'planned_quantity': float(item.planned_quantity),  # Convert to float for template
            'actual_quantity': float(item.actual_quantity),    # Convert to float for template
            'unit': item.unit,
            'unit_cost': float(item.unit_cost),                 # Convert to float for template
            'total_cost': float(item.total_cost),              # Convert to float for template
            'status': (
                'Overused' if item.actual_quantity > item.planned_quantity else
                'Underused' if item.actual_quantity < item.planned_quantity else
                'As Planned'
            )
        })
    
    return render_template('production/view.html',
                         production=production,
                         production_items=production_items,
                         cost_per_unit=cost_per_unit)

@production_bp.route('/complete/<int:production_id>', methods=['POST'])
@admin_required
def complete_production(production_id):
    """Mark production as completed and update stock"""
    production = Production.query.options(
        joinedload(Production.production_items).joinedload(ProductionItem.raw_material),
        joinedload(Production.product)
    ).get_or_404(production_id)
    
    if production.status == 'completed':
        flash('This production is already completed', 'warning')
        return redirect(url_for('production.view_production', production_id=production.id))
    
    # Check raw material availability
    try:
        # Calculate total cost and check stock status
        total_consumed = Decimal('0')
        has_low_stock = False
        
        # First pass: Check availability and calculate total cost
        for item in production.production_items:
            if not item.raw_material:
                flash(f'Error: Raw material not found for item {item.id}', 'error')
                return redirect(url_for('production.view_production', production_id=production.id))
                
            # Check if enough stock is available
            if item.raw_material.current_stock < Decimal(str(item.actual_quantity)):
                flash(
                    f'Insufficient stock for {item.raw_material.name}. '
                    f'Available: {item.raw_material.current_stock}, '
                    f'Required: {item.actual_quantity}',
                    'error'
                )
                return redirect(url_for('production.view_production', production_id=production.id))
            
            # Calculate total cost of consumed materials
            total_consumed += item.total_cost
            
            # Check for low stock after consumption
            remaining_stock = item.raw_material.current_stock - Decimal(str(item.actual_quantity))  # Convert to Decimal for subtraction
            if item.raw_material.min_stock_level and remaining_stock < item.raw_material.min_stock_level:
                has_low_stock = True
        
        # Second pass: Update stock and record movements
        for item in production.production_items:
            raw_material = item.raw_material
            
            # Update raw material stock
            raw_material.current_stock -= Decimal(str(item.actual_quantity))  # Convert to Decimal for subtraction
            
            # Record stock movement
            movement = RawMaterialStockMovement(
                raw_material_id=raw_material.id,
                movement_type='production_consumption',
                quantity=-int(float(item.actual_quantity)),  # Convert Decimal to int and make negative
                unit_price=float(item.unit_cost) if item.unit_cost else 0.0,  # Convert Decimal to float
                reference_type='production',
                reference_id=production.id,
                notes=f'Consumed for production {production.production_number}',
                user_id=current_user.id
            )
            db.session.add(movement)
        
        # Update product stock
        if production.product:
            production.product.in_stock += production.batch_size  # No need for Decimal conversion since batch_size is now int
            
            # Calculate average cost per unit
            cost_per_unit = total_consumed / production.batch_size if production.batch_size > 0 else 0
            
            # Record stock movement for product
            product_movement = StockMovement(
                product_id=production.product_id,
                movement_type='production',
                quantity=production.batch_size,  # batch_size is now int, no conversion needed
                unit_price=float(cost_per_unit) if cost_per_unit else 0.0,  # Convert Decimal to float or use 0.0
                reference_type='production',
                reference_id=production.id,
                notes=f'Produced in batch {production.production_number}',
                user_id=current_user.id
            )
            db.session.add(product_movement)
            
            # Update product's production price to match the actual cost per unit from this production
            production.product.production_price = float(cost_per_unit) if cost_per_unit else 0.0
        
        # Update production status and costs
        production.status = 'completed'
        production.completed_at = datetime.utcnow()
        production.completed_by = current_user.id
        production.production_price = total_consumed
        production.total_price = total_consumed  # Update total price with actual cost
        
        db.session.commit()
        
        flash(f'Production {production.production_number} marked as completed!', 'success')
        if has_low_stock:
            flash('Warning: Some raw materials are now below their minimum stock levels', 'warning')
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Error completing production: {str(e)}', exc_info=True)
        flash(f'Error completing production: {str(e)}', 'error')
    
    return redirect(url_for('production.view_production', production_id=production.id))


@production_bp.route('/delete/<int:production_id>', methods=['POST'])
@admin_required
def delete_production(production_id):
    """Delete a production record and reverse stock movements"""
    production = Production.query.options(
        joinedload(Production.production_items).joinedload(ProductionItem.raw_material),
        joinedload(Production.product)
    ).get_or_404(production_id)

    if production.status == 'completed':
        flash('Cannot delete completed productions', 'error')
        return redirect(url_for('production.view_production', production_id=production.id))

    try:
        # Get stock movements related to this production
        product_movements = StockMovement.query.filter_by(
            reference_type='production',
            reference_id=production.id
        ).all()

        raw_material_movements = RawMaterialStockMovement.query.filter_by(
            reference_type='production',
            reference_id=production.id
        ).all()

        # Reverse product stock changes
        if production.product and product_movements:
            for movement in product_movements:
                if movement.movement_type == 'production':
                    production.product.in_stock -= movement.quantity

        # Reverse raw material stock changes
        for movement in raw_material_movements:
            if movement.movement_type == 'production_consumption' and movement.raw_material:
                # Add back the consumed quantity (since it was negative)
                movement.raw_material.current_stock -= movement.quantity  # movement.quantity is negative, so this adds back

        # Delete stock movements
        for movement in product_movements:
            db.session.delete(movement)

        for movement in raw_material_movements:
            db.session.delete(movement)

        # Delete production items
        for item in production.production_items:
            db.session.delete(item)

        # Delete the production
        db.session.delete(production)
        db.session.commit()

        flash(f'Production {production.production_number} deleted successfully!', 'success')

    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Error deleting production: {str(e)}', exc_info=True)
        flash(f'Error deleting production: {str(e)}', 'error')

    return redirect(url_for('production.index'))
