import json
from flask import Blueprint, render_template, redirect, url_for, flash, request, jsonify, abort
from flask_login import login_required, current_user
from models import db, Formula, Product, RawMaterial, FormulaItem, ColorVariant
from .decorators import admin_required
from forms import FormulaForm, FormulaItemForm
from sqlalchemy.exc import SQLAlchemyError
from decimal import Decimal, InvalidOperation
from sqlalchemy.orm import joinedload
from extensions import csrf

formulas_bp = Blueprint('formulas', __name__, url_prefix='/formulas')

@formulas_bp.route('/')
@admin_required
def list_formulas():
    """List all formulas with their total cost"""
    try:
        # Get all formulas with their items and calculate total cost
        formulas = db.session.query(
            Formula,
            db.func.coalesce(db.func.sum(FormulaItem.quantity * RawMaterial.cost_per_unit), 0).label('total_cost')
        ).outerjoin(
            FormulaItem, Formula.id == FormulaItem.formula_id
        ).outerjoin(
            RawMaterial, FormulaItem.raw_material_id == RawMaterial.id
        ).group_by(Formula.id).all()
        
        return render_template('formulas/index.html', formulas=formulas)
    except SQLAlchemyError as e:
        db.session.rollback()
        flash('Error loading formulas. Please try again.', 'error')
        return render_template('formulas/index.html', formulas=[])
    except Exception as e:
        flash('An unexpected error occurred.', 'error')
        return render_template('formulas/index.html', formulas=[])

@formulas_bp.route('/new', methods=['GET', 'POST'])
@admin_required
def new_formula():
    """Create a new formula"""
    # Get all active raw materials
    materials = RawMaterial.query.filter_by(is_active=True).all()
    
    # Initialize form
    form = FormulaForm()
    
    if form.validate_on_submit():
        try:
            # Start transaction
            db.session.begin_nested()
            
            # Create formula
            formula = Formula(
                name=form.name.data,
                description=form.description.data
            )
            # Set created_by separately to avoid the invalid keyword argument error
            formula.created_by = current_user.id
            db.session.add(formula)
            db.session.flush()  # Get the formula ID for the items
            
            # Process material items
            material_data = []
            
            # Debug: Print all form data
            print("\n=== RAW FORM DATA ===")
            form_data = dict(request.form.items())
            print("Form data:", form_data)
            
            # Find all material_id and usage_qty fields
            material_fields = {}
            
            # First, find all material_id fields
            for key, value in form_data.items():
                if key.startswith('material_id_'):
                    index = key.replace('material_id_', '')
                    material_fields[index] = {'material_id': value}
            
            # Then, find matching usage_qty fields
            for key, value in form_data.items():
                if key.startswith('usage_qty_'):
                    index = key.replace('usage_qty_', '')
                    if index in material_fields:
                        material_fields[index]['usage_qty'] = value
            
            # Convert to list of material data
            for index, data in material_fields.items():
                material_id = data.get('material_id')
                usage_qty = data.get('usage_qty')
                
                try:
                    # Convert material_id to int if it's a string
                    material_id_int = int(material_id) if material_id else None
                    
                    if material_id_int is not None and usage_qty:
                        material_data.append({
                            'material_id': material_id_int,
                            'usage_qty': str(usage_qty)  # Keep as string for now, will convert to Decimal later
                        })
                        print(f"Added material {material_id_int} with quantity {usage_qty}")
                    else:
                        print(f"Skipping invalid material data (missing ID or quantity): {data}")
                except (ValueError, TypeError) as e:
                    print(f"Error processing material data {data}: {str(e)}")
            
            print("\n=== PROCESSED MATERIAL DATA ===")
            print("Material data to process:", material_data)
            
            valid_items = 0
            total_cost = Decimal('0.00')
            
            # Debug: Print received form data
            print("\n=== FORM DATA ===")
            print("All form data:", request.form)
            print("Material data pairs:", material_data)
            
            for item in material_data:
                try:
                    material_id = item.get('material_id')
                    usage_qty = str(item.get('usage_qty', '0')).strip()
                    
                    if not material_id or not usage_qty:
                        print(f"Skipping item with missing data: {item}")
                        continue
                    
                    # Convert to Decimal for calculations
                    try:
                        usage_decimal = Decimal(usage_qty)
                        if usage_decimal <= 0:
                            print(f"Skipping invalid quantity (must be > 0): {usage_qty}")
                            continue
                    except (ValueError, TypeError, InvalidOperation) as e:
                        print(f"Invalid quantity format: {usage_qty}. Error: {e}")
                        continue
                    
                    # Get the material
                    try:
                        material = RawMaterial.query.get(int(material_id))
                        if not material or not material.is_active:
                            print(f"Material not found or inactive: {material_id}")
                            continue
                            
                        print(f"\nProcessing material {material_id}:")
                        print(f"- Name: {material.name}")
                        print(f"- Quantity: {usage_qty}")
                        print(f"- Unit: {material.unit}")
                        print(f"- Unit Cost: {material.cost_per_unit}")
                    except Exception as e:
                        print(f"Error fetching material {material_id}: {str(e)}")
                        continue
                        
                    # Create formula item with detailed logging
                    try:
                        print(f"\nCreating FormulaItem with:")
                        print(f"- formula_id: {formula.id}")
                        print(f"- raw_material_id: {int(material_id)}")
                        print(f"- quantity: {usage_decimal}")
                        print(f"- unit: {material.unit}")
                        
                        formula_item = FormulaItem(
                            formula_id=formula.id,
                            raw_material_id=int(material_id),
                            quantity=usage_decimal,
                            unit=material.unit
                        )
                        
                        db.session.add(formula_item)
                        print("FormulaItem added to session")
                        
                        # Force flush to check for immediate errors
                        db.session.flush()
                        print("Successfully flushed FormulaItem to database")
                        
                    except Exception as e:
                        print(f"\n!!! ERROR creating FormulaItem: {str(e)}")
                        print(f"Exception type: {type(e).__name__}")
                        import traceback
                        print(traceback.format_exc())
                        raise  # Re-raise the exception to be caught by the outer try-except
                    
                    # Calculate total cost
                    material_cost = material.cost_per_unit * usage_decimal
                    total_cost += material_cost
                    valid_items += 1
                    
                    print(f"Successfully added material {material_id}")
                    print(f"- Calculated cost: {material_cost}")
                    print(f"- Running total: {total_cost}")
                    
                except Exception as e:
                    db.session.rollback()
                    error_msg = f'Error processing material with ID {material_id}: {str(e)}'
                    print("\n!!! ERROR !!!")
                    print(error_msg)
                    print("Exception type:", type(e).__name__)
                    import traceback
                    traceback.print_exc()
                    flash(error_msg, 'error')
                    continue
            
            # If no valid items were added, rollback
            if valid_items == 0:
                db.session.rollback()
                flash('At least one material with valid quantity is required.', 'error')
                return render_template('formulas/form_simple.html',
                                    form=form,
                                    materials=materials,
                                    formula_id=None)
            
            # Update formula with total cost
            formula.total_cost = total_cost
            
            try:
                # Commit all changes to the database
                db.session.commit()
                flash('Formula and materials saved successfully!', 'success')
                return redirect(url_for('formulas.view_formula', id=formula.id))
                
            except Exception as e:
                db.session.rollback()
                error_msg = f'Error saving formula: {str(e)}'
                print("\n!!! COMMIT ERROR !!!")
                print(error_msg)
                print("Exception type:", type(e).__name__)
                import traceback
                traceback.print_exc()
                flash(error_msg, 'error')
            
        except Exception as e:
            db.session.rollback()
            # Get the most specific error message
            error_msg = str(e.orig) if hasattr(e, 'orig') and e.orig else str(e)
            flash(f'Error creating formula. Details: {error_msg}', 'error')
            
            # Log detailed error information
            import traceback
            error_details = traceback.format_exc()
            print("\n" + "="*50)
            print("ERROR CREATING FORMULA:")
            print(f"Error type: {type(e).__name__}")
            print(f"Error message: {error_msg}")
            print("\nTraceback:")
            print(error_details)
            print("="*50 + "\n")
    
    # For GET requests or form validation errors
    return render_template('formulas/form_simple.html',
                         form=form,
                         materials=materials,
                         formula_id=None)

@formulas_bp.route('/<int:id>')
@admin_required
def view_formula(id):
    """View a formula"""
    formula = Formula.query.options(
        joinedload(Formula.formula_items).joinedload(FormulaItem.raw_material)
    ).get_or_404(id)
    return render_template('formulas/view.html', formula=formula)

@formulas_bp.route('/<int:id>/edit', methods=['GET', 'POST'])
@admin_required
def edit_formula(id):
    """Edit a formula"""
    formula = Formula.query.get_or_404(id)
    
    if request.method == 'POST':
        try:
            # Update formula details
            formula.name = request.form.get('name', formula.name)
            formula.description = request.form.get('description', formula.description)
            
            # Update or add formula items
            item_count = 0
            try:
                item_count = int(request.form.get('item_count', 0) or 0)
            except (ValueError, TypeError):
                item_count = 0
                
            existing_item_ids = [item.id for item in formula.formula_items]
            updated_item_ids = []
            
            for i in range(1, item_count + 1):
                item_id = request.form.get(f'item_{i}_id')
                raw_material_id = request.form.get(f'item_{i}_raw_material_id')
                quantity_str = request.form.get(f'item_{i}_quantity', '').strip()
                
                # Skip if either raw material or quantity is missing or invalid
                if not raw_material_id or not quantity_str:
                    continue
                
                try:
                    quantity = float(quantity_str)
                    if quantity <= 0:
                        continue
                        
                    if item_id and item_id.isdigit():
                        # Update existing item
                        item = FormulaItem.query.get(int(item_id))
                        if item:
                            item.raw_material_id = raw_material_id
                            item.quantity = quantity
                            raw_material = RawMaterial.query.get(raw_material_id)
                            if raw_material:
                                item.unit = raw_material.unit
                            updated_item_ids.append(item.id)
                    else:
                        # Add new item
                        raw_material = RawMaterial.query.get(raw_material_id)
                        if raw_material:
                            item = FormulaItem(
                                formula_id=formula.id,
                                raw_material_id=raw_material_id,
                                quantity=quantity,
                                unit=raw_material.unit
                            )
                            db.session.add(item)
                            db.session.flush()
                            updated_item_ids.append(item.id)
                except (ValueError, TypeError) as e:
                    flash(f'Invalid value in formula item {i}: {str(e)}', 'error')
                    continue
            
            # Remove deleted items
            for item_id in existing_item_ids:
                if item_id not in updated_item_ids:
                    item = FormulaItem.query.get(item_id)
                    if item:
                        db.session.delete(item)
            
            db.session.commit()
            flash('Formula updated successfully!', 'success')
            return redirect(url_for('formulas.view_formula', id=formula.id))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error updating formula: {str(e)}', 'error')
            return render_template('formulas/edit.html', 
                                 formula=formula, 
                                 products=Product.query.filter_by(is_active=True).all(), 
                                 raw_materials=RawMaterial.query.filter_by(is_active=True).all())

    # GET request - show form
    products = Product.query.filter_by(is_active=True).all()
    raw_materials = RawMaterial.query.filter_by(is_active=True).all()
    return render_template('formulas/edit.html', 
                         formula=formula, 
                         products=products, 
                         raw_materials=raw_materials)

@formulas_bp.route('/<int:id>/delete', methods=['POST'])
@admin_required
def delete_formula(id):
    """Delete a formula"""
    formula = Formula.query.get_or_404(id)
    
    try:
        # Delete associated formula items first
        FormulaItem.query.filter_by(formula_id=formula.id).delete()
        
        # Delete the formula
        db.session.delete(formula)
        db.session.commit()
        
        # Return JSON for AJAX requests
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or 'application/json' in (request.headers.get('Accept', '') or ''):
            return jsonify({'success': True, 'message': 'Formula deleted successfully'})
        
        flash('Formula deleted successfully!', 'success')
        return redirect(url_for('formulas.list_formulas'))
        
    except Exception as e:
        db.session.rollback()
        # Return JSON for AJAX requests
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or 'application/json' in (request.headers.get('Accept', '') or ''):
            return jsonify({'success': False, 'message': str(e)}), 400
        
        flash(f'Error deleting formula: {str(e)}', 'error')
        return redirect(url_for('formulas.view_formula', id=formula.id))
