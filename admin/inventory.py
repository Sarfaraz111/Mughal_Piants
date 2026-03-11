from flask import Blueprint, render_template, request, jsonify, flash, redirect, url_for, session
from flask_login import login_required, current_user
from .decorators import admin_required
from utils.audit_log import log_action
import sys
import logging
from sqlalchemy import inspect, text

# Set up logging
logging.basicConfig(level=logging.DEBUG)
logger = logging.getLogger(__name__)

# Debug: Print Python path
logger.debug(f"Python path: {sys.path}")

inventory_bp = Blueprint('inventory', __name__)

# Import models
try:
    from models import db, Product, StockMovement, Production
    from sqlalchemy.orm import joinedload
    logger.debug("Successfully imported models")
except ImportError as e:
    logger.error(f"Error importing models: {e}")
    # Try alternative import path
    try:
        from ..models import db, Product, StockMovement, Production
        logger.debug("Successfully imported models using relative import")
    except ImportError as e2:
        logger.error(f"Error with relative import: {e2}")
        raise

from extensions import db
from datetime import datetime, timezone


# Helper function to get FIFO cost price
def get_fifo_cost_price(product_id, quantity_needed):
    """Calculates the cost price of a product using the FIFO method."""
    product = Product.query.get(product_id)
    if not product or quantity_needed <= 0:
        # Fall back to computed cost (production + labour)
        return float(product.production_price or 0) + float(product.labour_fees or 0) if product else 0.0

    # Get stock movements for this product, ordered by date
    stock_movements = StockMovement.query.filter_by(
        product_id=product_id,
        movement_type='purchase'  # Only consider purchase movements
    ).order_by(StockMovement.created_at).all()

    current_quantity = 0
    total_cost = 0.0
    quantity_accounted_for = 0

    for movement in stock_movements:
        if quantity_accounted_for >= quantity_needed:
            break
            
        # Calculate how much we can take from this movement
        take_qty = min(movement.quantity, quantity_needed - quantity_accounted_for)
        
        # Add to our running totals
        current_quantity += take_qty
        total_cost += take_qty * movement.unit_price  # Assuming unit_price is the cost price
        
        # If we've reached the needed quantity, we're done
        if quantity_accounted_for + take_qty >= quantity_needed:
            break
    
        quantity_accounted_for += take_qty
    
    # If we didn't find enough stock, use the product's computed cost for the remainder
    if quantity_accounted_for < quantity_needed and product:
        fallback_cost = float(product.production_price or 0) + float(product.labour_fees or 0)
        total_cost += (quantity_needed - quantity_accounted_for) * fallback_cost
    
    # Calculate the average cost per unit
    if quantity_needed > 0:
        return total_cost / quantity_needed
    fallback_cost = float(product.production_price or 0) + float(product.labour_fees or 0)
    return fallback_cost if product else 0.0

@inventory_bp.route('/debug/db')
def debug_db():
    """Debug endpoint to check database connection and schema"""
    try:
        # Check database connection
        db.session.execute(text('SELECT 1'))
        
        # Get list of all tables
        inspector = inspect(db.engine)
        tables = inspector.get_table_names()
        
        # Get schema info for each table
        schema_info = {}
        for table in tables:
            columns = [col['name'] for col in inspector.get_columns(table)]
            schema_info[table] = {
                'columns': columns,
                'row_count': db.session.execute(text(f'SELECT COUNT(*) FROM {table}')).scalar()
            }
        
        return jsonify({
            'status': 'success',
            'tables': tables,
            'schema': schema_info,
            'session': dict(session)
        })
        
    except Exception as e:
        import traceback
        return jsonify({
            'status': 'error',
            'error': str(e),
            'traceback': traceback.format_exc()
        }), 500

@inventory_bp.route('/')
@login_required
def index():
    logger.info("Entering inventory index route")
    logger.debug(f"Session data: {dict(session)}")
    
    # Check database connection
    try:
        db.session.execute(text('SELECT 1'))
        logger.debug("Database connection successful")
    except Exception as e:
        logger.error(f"Database connection error: {e}")
        flash('Database connection error', 'error')
        return render_template('inventory.html', products=[], categories=[])
    
    # Get all active products
    try:
        products = Product.query.filter_by(is_active=True).all()
        logger.debug(f"Found {len(products)} active products")
        return render_template('inventory.html', products=products, categories=[])
    except Exception as e:
        logger.error(f"Error fetching products: {e}")
        flash('Error loading products', 'error')
        return render_template('inventory.html', products=[], categories=[])

@inventory_bp.route('/api/products')
@login_required
def get_products():
    logger.info("Entering get_products endpoint")
    
    try:
        logger.info(f"Request from user_id: {current_user.id}, Params: {dict(request.args)}")
        
        # Parse request parameters
        try:
            page = int(request.args.get('page', 1))
            per_page = 20
            search = request.args.get('search', '').strip()
            stock_filter = request.args.get('stock_filter', '').strip()
            logger.debug(f"Parsed params - page: {page}, search: '{search}', stock_filter: '{stock_filter}'")
        except (ValueError, TypeError) as e:
            logger.error(f"Invalid request parameters: {e}")
            return jsonify({
                'success': False,
                'error': 'Invalid request',
                'message': 'Invalid pagination or filter parameters',
                'details': str(e)
            }), 400

        try:
            # Ensure database session is active
            db.session.execute(text('SELECT 1'))
            logger.debug("Database connection verified")
            
            # Basic query
            query = Product.query.options(joinedload(Product.color_variant)).filter(Product.is_active == True)
            logger.debug(f"Base query: {str(query)}")

            # Apply search filter if provided
            if search:
                query = query.filter(Product.name.ilike(f'%{search}%') | 
                                   Product.sku.ilike(f'%{search}%'))
                logger.debug(f"Applied search filter: {search}")

            # Apply stock filter if provided
            if stock_filter == 'low':
                # Use the actual column for min_stock_level, not the Python property
                query = query.filter(Product.in_stock <= Product._min_stock_level)
                logger.debug("Applied low stock filter")
            elif stock_filter == 'out':
                query = query.filter(Product.in_stock <= 0)
                logger.debug("Applied out of stock filter")
                
            # Order by name by default
            query = query.order_by(Product.name)
            logger.debug(f"Final query: {str(query)}")

            # Support export of all products without pagination
            if request.args.get('all', '').lower() == 'true':
                products = query.all()
                results = []
                for idx, product in enumerate(products):
                    try:
                        product_data = {
                            'id': product.id,
                            'name': getattr(product, 'name', ''),
                            'sku': getattr(product, 'sku', ''),
                            'description': getattr(product, 'description', ''),
                            'is_active': getattr(product, 'is_active', True)
                        }
                        numeric_fields = {
                            'selling_price': 0.0,
                            'in_stock': 0.0,
                            'min_stock_level': 0.0,
                            'production_price': 0.0,
                            'labour_fees': 0.0
                        }
                        for field, default in numeric_fields.items():
                            try:
                                value = getattr(product, field, None)
                                product_data[field] = float(value) if value is not None else default
                            except (ValueError, TypeError):
                                product_data[field] = default
                        product_data['cost_price'] = float(product_data.get('production_price', 0.0)) + float(product_data.get('labour_fees', 0.0))
                        product_data['stock_quantity'] = float(product.in_stock or 0)
                        product_data['unit'] = product.unit or 'liter'
                        product_data['color_variant_id'] = product.color_variant_id
                        product_data['low_stock'] = float(product.in_stock or 0) <= float(product.min_stock_level or 0)
                        if hasattr(product, 'color_variant') and product.color_variant:
                            product_data['color_variant'] = {
                                'id': product.color_variant.id,
                                'name': product.color_variant.name,
                                'color_code': product.color_variant.color_code_manual or product.color_variant.color_code
                            }
                        results.append(product_data)
                    except Exception as e:
                        logger.error(f"Error processing product at index {idx}: {str(e)}")
                        continue
                return jsonify({ 'success': True, 'products': results })
                
            # Get paginated results
            pagination = query.paginate(page=page, per_page=per_page, error_out=False)
            products = pagination.items
            logger.debug(f"Found {len(products)} products")
            
            # Debug: Log some product data if available
            if products:
                logger.debug(f"First product: {products[0].name if hasattr(products[0], 'name') else 'No name attribute'}")
                logger.debug(f"Product attributes: {dir(products[0]) if products else 'No products'}")
            
            # Format the response
            results = []
            for idx, product in enumerate(products):
                try:
                    # Safely get all attributes with defaults
                    product_data = {
                        'id': product.id,
                        'name': getattr(product, 'name', ''),
                        'sku': getattr(product, 'sku', ''),
                        'description': getattr(product, 'description', ''),
                        'is_active': getattr(product, 'is_active', True)
                    }
                    
                    # Handle numeric fields with type safety
                    numeric_fields = {
                        'selling_price': 0.0,
                        'in_stock': 0.0,
                        'min_stock_level': 0.0,
                        'production_price': 0.0,
                        'labour_fees': 0.0
                    }
                    
                    for field, default in numeric_fields.items():
                        try:
                            value = getattr(product, field, None)
                            if value is not None:
                                product_data[field] = float(value)
                            else:
                                product_data[field] = default
                        except (ValueError, TypeError) as e:
                            logger.warning(f"Error processing {field} for product {product.id}: {e}")
                            product_data[field] = default
                    
                    # Compute cost_price from production_price + labour_fees since there's no dedicated column
                    product_data['cost_price'] = float(product_data.get('production_price', 0.0)) + float(product_data.get('labour_fees', 0.0))

                    # Backward-compatible fields expected by existing frontend
                    try:
                        product_data['stock_quantity'] = float(product.in_stock or 0)
                        product_data['unit'] = product.unit or 'liter'
                        product_data['color_variant_id'] = product.color_variant_id
                        product_data['low_stock'] = float(product.in_stock or 0) <= float(product.min_stock_level or 0)
                    except Exception:
                        pass
                    
                    # Calculate profit margin safely
                    try:
                        selling = product_data['selling_price'] or 0
                        cost = product_data['cost_price'] or 0
                        product_data['profit_margin'] = ((selling - cost) / selling * 100) if selling > 0 else 0
                    except Exception as e:
                        logger.warning(f"Error calculating profit margin for product {product.id}: {e}")
                        product_data['profit_margin'] = 0
                    
                    # Add color variant info if available
                    try:
                        if hasattr(product, 'color_variant') and product.color_variant:
                            product_data['color_variant'] = {
                                'id': product.color_variant.id,
                                'name': product.color_variant.name,
                                'color_code': product.color_variant.color_code_manual or product.color_variant.color_code
                            }
                    except Exception as e:
                        logger.warning(f"Error processing color variant for product {product.id}: {e}")
                    
                    results.append(product_data)
                    
                except Exception as e:
                    logger.error(f"Error processing product at index {idx}: {str(e)}")
                    logger.error(f"Product data: {str(product.__dict__) if hasattr(product, '__dict__') else 'No dict available'}")
                    continue
            
            # Prepare the response
            response = {
                'success': True,
                'products': results,
                'total': pagination.total,
                'pages': pagination.pages,
                'current_page': page,
                'per_page': per_page,
                'has_next': pagination.has_next,
                'has_prev': pagination.has_prev,
                'next_num': pagination.next_num,
                'prev_num': pagination.prev_num
            }
            
            logger.info(f"Successfully returning {len(results)} products (page {page}/{pagination.pages}, total: {pagination.total})")
            logger.debug(f"Response structure: {str(response)[:500]}...")  # Log first 500 chars of response
            
            return jsonify(response)
            
        except Exception as db_error:
            logger.error(f"Database error in get_products: {str(db_error)}", exc_info=True)
            db.session.rollback()
            return jsonify({
                'success': False,
                'error': 'Database Error',
                'message': 'An error occurred while querying the database',
                'details': str(db_error)
            }), 500
            logger.error(f"Database connection error: {str(db_conn_error)}")
            raise Exception(f"Database connection failed: {str(db_conn_error)}")

        # Basic query
        query = Product.query.filter(Product.is_active == True)
        logger.debug(f"Base query: {str(query)}")

        # Apply search filter if provided
        if search:
            query = query.filter(Product.name.ilike(f'%{search}%') | 
                               Product.sku.ilike(f'%{search}%'))
            logger.debug(f"Applied search filter: {search}")

        # Apply stock filter if provided
        if stock_filter == 'low':
            query = query.filter(Product.in_stock <= Product.min_stock_level)
            logger.debug("Applied low stock filter")
        elif stock_filter == 'out':
            query = query.filter(Product.in_stock <= 0)
            logger.debug("Applied out of stock filter")
            
        # Order by name by default
        query = query.order_by(Product.name)
        logger.debug(f"Final query: {str(query)}")
            
        # Get paginated results
        pagination = query.paginate(page=page, per_page=per_page, error_out=False)
        products = pagination.items
        logger.debug(f"Found {len(products)} products")
        
        # Debug: Log some product data if available
        if products:
            logger.debug(f"First product: {products[0].name if hasattr(products[0], 'name') else 'No name attribute'}")
            logger.debug(f"Product attributes: {dir(products[0]) if products else 'No products'}")
        
        # Format the response
        results = []
        for idx, product in enumerate(products):
            try:
                # Safely get all attributes with defaults
                product_data = {
                    'id': product.id,
                    'name': getattr(product, 'name', ''),
                    'sku': getattr(product, 'sku', ''),
                    'description': getattr(product, 'description', ''),
                    'is_active': getattr(product, 'is_active', True)
                }
                
                # Handle numeric fields with type safety
                numeric_fields = {
                    'cost_price': 0.0,
                    'selling_price': 0.0,
                    'in_stock': 0.0,
                    'min_stock_level': 0.0,
                    'production_price': 0.0,
                    'labour_fees': 0.0
                }
                
                for field, default in numeric_fields.items():
                    try:
                        value = getattr(product, field, None)
                        if value is not None:
                            product_data[field] = float(value)
                        else:
                            product_data[field] = default
                    except (ValueError, TypeError) as e:
                        logger.warning(f"Error processing {field} for product {product.id}: {e}")
                        product_data[field] = default
                
                # Calculate profit margin safely
                try:
                    selling = product_data['selling_price'] or 0
                    cost = product_data['cost_price'] or 0
                    product_data['profit_margin'] = ((selling - cost) / selling * 100) if selling > 0 else 0
                except Exception as e:
                    logger.warning(f"Error calculating profit margin for product {product.id}: {e}")
                    product_data['profit_margin'] = 0
                
                # Add color variant info if available
                try:
                    if hasattr(product, 'color_variant') and product.color_variant:
                        product_data['color_variant'] = {
                            'id': product.color_variant.id,
                            'name': product.color_variant.name,
                            'color_code': product.color_variant.color_code_manual or product.color_variant.color_code
                        }
                except Exception as e:
                    logger.warning(f"Error processing color variant for product {product.id}: {e}")
                
                results.append(product_data)
                
            except Exception as e:
                logger.error(f"Error processing product at index {idx}: {str(e)}")
                logger.error(f"Product data: {str(product.__dict__) if hasattr(product, '__dict__') else 'No dict available'}")
                continue
            
        # Prepare the response
        response = {
            'success': True,
            'products': results,
            'total': pagination.total,
            'pages': pagination.pages,
            'current_page': page,
            'per_page': per_page,
            'has_next': pagination.has_next,
            'has_prev': pagination.has_prev,
            'next_num': pagination.next_num,
            'prev_num': pagination.prev_num
        }
        
        logger.info(f"Successfully returning {len(results)} products (page {page}/{pagination.pages}, total: {pagination.total})")
        logger.debug(f"Response structure: {str(response)[:500]}...")  # Log first 500 chars of response
        
        return jsonify(response)
        
    except Exception as e:
        error_msg = f"Unexpected error in get_products: {str(e)}"
        logger.error(error_msg, exc_info=True)
        import traceback
        traceback_str = traceback.format_exc()
        logger.error(f"Traceback: {traceback_str}")
        
        # Log the full error details for debugging
        error_details = {
            'error_type': type(e).__name__,
            'error_message': str(e),
            'traceback': traceback_str,
            'request_args': dict(request.args),
            'user_id': session.get('user_id')
        }
        logger.error(f"Error details: {error_details}")
        
        return jsonify({
            'success': False,
            'error': 'Server Error',
            'message': 'An unexpected error occurred while processing your request.',
            'error_type': type(e).__name__,
            'details': str(e)
        }), 500

@inventory_bp.route('/api/product/<int:product_id>')
@login_required
def get_product(product_id):

    product = Product.query.get_or_404(product_id)
    # Compute cost_price dynamically (production_price + labour_fees)
    computed_cost_price = float(product.production_price or 0) + float(product.labour_fees or 0)
    return jsonify({
        'id': product.id,
        'name': product.name,
        'sku': product.sku,
        'production_price': float(product.production_price or 0),
        'labour_fees': float(product.labour_fees or 0),
        'cost_price': computed_cost_price,
        'selling_price': float(product.selling_price or 0),
        'in_stock': float(product.in_stock or 0),
        'stock_quantity': float(product.in_stock or 0),
        'min_stock_level': float(product.min_stock_level or 0),
        'unit': product.unit,
        'color_variant_id': product.color_variant_id,
        'description': product.description,
        'is_active': product.is_active
    })

@inventory_bp.route('/api/save-product', methods=['POST'])
@login_required
def save_product():

    try:
        data = request.get_json()

        if data.get('id'):
            # Update existing product
            product = Product.query.get(data['id'])
            if not product:
                return jsonify({'error': 'Product not found'}), 404
        else:
            # Create new product
            product = Product()
            db.session.add(product)

        product.name = data['name']
        product.sku = data['sku']
        
        # Handle color_variant_id - convert empty string to None
        color_variant_id = data.get('color_variant_id')
        product.color_variant_id = int(color_variant_id) if color_variant_id else None
        
        # Handle numeric fields with proper conversion
        product.production_price = float(data.get('production_price', 0))
        product.labour_fees = float(data.get('labour_fees', 0))
        product.selling_price = float(data.get('selling_price', 0))
        product.min_stock_level = float(data.get('min_stock_level', 10))
        
        # Handle other fields
        product.unit = data.get('unit', 'liter')
        product.description = data.get('description', '')
        product.is_active = data.get('is_active', True)

        # Handle stock quantity (using in_stock for new products, stock_quantity for updates)
        if 'in_stock' in data:
            product.in_stock = float(data['in_stock'])
        elif not data.get('id') and 'stock_quantity' in data:  # For backward compatibility
            product.in_stock = float(data['stock_quantity'])
            
        # Note: No dedicated cost_price column on Product; cost is computed from production_price + labour_fees
        # If client sends cost_price, we will ignore it to avoid confusion

        db.session.commit()

        # Log the action
        action_type = "UPDATE" if data.get('id') else "CREATE"
        log_action(
            action=f"{action_type} Product: {product.name} ({product.sku})",
            module="Inventory",
            target_id=product.id,
            target_type="Product",
            details={
                "name": product.name,
                "sku": product.sku,
                "in_stock": float(product.in_stock or 0)
            }
        )

        return jsonify({
            'success': True,
            'product_id': product.id,
            'message': 'Product saved successfully'
        })

    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 400

@inventory_bp.route('/api/product/<int:product_id>', methods=['DELETE'])
@login_required
def delete_product(product_id):
    try:
        product = Product.query.get_or_404(product_id)
        
        # Instead of deleting, we'll mark as inactive
        product.is_active = False
        db.session.commit()

        # Log the action
        log_action(
            action=f"Deactivation Product: {product.name}",
            module="Inventory",
            target_id=product.id,
            target_type="Product",
            details={"name": product.name, "sku": product.sku}
        )

        return jsonify({'success': True, 'message': 'Product deactivated successfully'})

    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 400

@inventory_bp.route('/api/adjust-stock', methods=['POST'])
@login_required
def adjust_stock():
    try:
        data = request.get_json()
        product = Product.query.get_or_404(data['product_id'])

        adjustment_quantity = data['adjustment_quantity']
        notes = data.get('notes', '')

        # Update product stock
        product.stock_quantity += adjustment_quantity

        # Create stock movement record
        stock_movement = StockMovement(
            product_id=product.id,
            movement_type='adjustment',
            quantity=abs(adjustment_quantity),
            reference_type='adjustment',
            notes=notes,
            user_id=current_user.id
        )
        db.session.add(stock_movement)

        db.session.commit()

        # Log the action
        log_action(
            action=f"Stock Adjustment: {product.name}",
            module="Inventory",
            target_id=product.id,
            target_type="Product",
            details={
                "adjustment": adjustment_quantity,
                "new_stock": float(product.stock_quantity),
                "notes": notes
            }
        )

        return jsonify({
            'success': True,
            'new_stock': float(product.stock_quantity),
            'message': 'Stock adjusted successfully'
        })

    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 400

@inventory_bp.route('/api/stock-movements/<int:product_id>')
@login_required
def get_stock_movements(product_id):
    try:
        movements = StockMovement.query.filter_by(product_id=product_id).order_by(
            StockMovement.created_at.desc()
        ).limit(50).all()

        results = []
        for movement in movements:
            results.append({
                'id': movement.id,
                'movement_type': movement.movement_type,
                'quantity': movement.quantity,
                'reference_type': movement.reference_type or '-',
                'reference_id': movement.reference_id,
                'notes': movement.notes,
                'created_at': movement.created_at.isoformat() if movement.created_at else None,
                'user': movement.user.username if movement.user else 'System'
            })

        return jsonify(results)
    except Exception as e:
        print(f"ERROR in get_stock_movements for product {product_id}: {str(e)}")
        return jsonify({'error': 'Failed to load stock movements.'}), 500

@inventory_bp.route('/api/low-stock-alerts')
@login_required
def low_stock_alerts():

    # Get products that are below their minimum stock level
    products = Product.query.filter(
        Product.in_stock <= Product._min_stock_level,
        Product.is_active == True
    ).all()

    # Format the response
    result = [{
        'id': p.id,
        'name': p.name,
        'sku': p.sku,
        'in_stock': float(p.in_stock) if p.in_stock else 0.0,
        'min_stock_level': float(p.min_stock_level) if p.min_stock_level else 0.0,
        'unit': p.unit or 'units'
    } for p in products]

    return jsonify(result)

@inventory_bp.route('/api/product/<int:product_id>/batches')
@login_required
def get_product_batches(product_id):
    
    try:
        product = Product.query.get_or_404(product_id)
        
        # Get all purchase movements for this product with remaining quantity
        movements = StockMovement.query.filter_by(
            product_id=product_id,
            reference_type='purchase'
        ).order_by(StockMovement.created_at.desc()).all()

        # Format the response
        movements_data = []
        today = datetime.now(timezone.utc).date()

        for movement in movements:
            if movement.created_at:
                days_old = (today - movement.created_at.date()).days
                purchase_date = movement.created_at.strftime('%Y-%m-%d')
            else:
                days_old = -1
                purchase_date = 'N/A'

            unit_price = movement.unit_price or 0
            profit_per_unit = product.selling_price - unit_price

            movements_data.append({
                'id': movement.id,
                'purchase_date': purchase_date,
                'days_old': days_old,
                'cost_price': float(unit_price),
                'quantity_purchased': float(movement.quantity),
                'quantity_remaining': float(movement.quantity),  # Simplified: assumes full batch is remaining
                'total_value': float(movement.quantity * unit_price),
                'profit_per_unit': float(profit_per_unit)
            })

        return jsonify({
            'product': {
                'id': product.id,
                'name': product.name,
                'sku': product.sku,
                'selling_price': float(product.selling_price)
            },
            'batches': movements_data
        })
        
    except Exception as e:
        print(f"ERROR in get_product_batches for product {product_id}: {str(e)}")
        return jsonify({'error': 'Failed to load batch data.'}), 500

@inventory_bp.route('/api/batch/<int:movement_id>', methods=['DELETE'])
@login_required
def delete_stock_batch(movement_id):

    try:
        movement = StockMovement.query.get_or_404(movement_id)
        
        # If it's a purchase, adjust the product's stock quantity
        if movement.movement_type == 'purchase':
            product = Product.query.get(movement.product_id)
            if product:
                product.stock_quantity -= movement.quantity
        
        db.session.delete(movement)
        db.session.commit()

        return jsonify({'success': True, 'message': 'Stock batch deleted successfully'})

    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 400

@inventory_bp.route('/api/inventory-summary')
@login_required
def inventory_summary():

    # Get all products with stock
    products = Product.query.filter(Product.is_active == True).all()

    inventory_data = []
    total_investment = 0
    total_potential_profit = 0

    for product in products:
        if product.stock_quantity > 0:
            # Get all purchase movements for this product
            movements = StockMovement.query.filter_by(
                product_id=product.id,
                movement_type='purchase'  # Only consider purchase movements
            ).order_by(StockMovement.created_at).all()
            
            # Calculate total quantity and value using FIFO
            total_quantity = sum(movement.quantity for movement in movements)
            total_cost_value = sum(movement.quantity * movement.unit_price for movement in movements)
            avg_cost = total_cost_value / total_quantity if total_quantity > 0 else (float(product.production_price or 0) + float(product.labour_fees or 0))

            # Calculate potential profit
            potential_profit = (product.selling_price - avg_cost) * product.stock_quantity

            inventory_data.append({
                'id': product.id,
                'name': product.name,
                'sku': product.sku,
                'stock_quantity': product.stock_quantity,
                'selling_price': float(product.selling_price),
                'avg_cost_price': float(avg_cost),
                'total_cost_value': float(total_cost_value),
                'potential_revenue': float(product.selling_price * product.stock_quantity),
                'potential_profit': float(potential_profit),
                'profit_margin': float((potential_profit / (product.selling_price * product.stock_quantity)) * 100) if product.selling_price > 0 else 0,
                'batch_count': len(movements),
                'low_stock': product.stock_quantity <= product.min_stock_level
            })

            total_investment += total_cost_value
            total_potential_profit += potential_profit

    return jsonify({
        'inventory': inventory_data,
        'summary': {
            'total_products': len(inventory_data),
            'total_investment': float(total_investment),
            'potential_revenue': float(total_investment + total_potential_profit),
            'potential_profit': float(total_potential_profit),
            'profit_margin': float((total_potential_profit / (total_investment + total_potential_profit)) * 100) if total_investment > 0 else 0
        }
    })

@inventory_bp.route('/profit-calculation')
@login_required
def profit_calculation():

    return render_template('inventory_profit.html')

@inventory_bp.route('/api/profit-calculation-data')
@admin_required
def get_profit_calculation_data():
    """Get data for inventory profit calculation"""
    # The admin_required decorator handles authentication and authorization
    # No need for manual session check here

    try:
        # Get all active products
        products = Product.query.filter(Product.is_active == True).all()

        profit_data = []

        for product in products:
            try:
                # Get the latest completed production for this product
                latest_production = Production.query.filter_by(
                    product_id=product.id,
                    status='completed'
                ).order_by(Production.updated_at.desc()).first()

                production_price = 0.0
                if latest_production:
                    # Calculate cost per unit from the latest production
                    if latest_production.batch_size and latest_production.batch_size > 0:
                        production_price = float(latest_production.production_price / latest_production.batch_size)
                    else:
                        logger.warning(f"Production {latest_production.id} has invalid batch_size: {latest_production.batch_size}")
                else:
                    # Fallback: use the product's current production_price if no completed productions found
                    production_price = float(product.production_price or 0)
                    logger.debug(f"No completed productions found for product {product.id}, using current production_price: {production_price}")

                # Calculate total cost (production price + labour fees)
                labour_fees = float(product.labour_fees or 0)
                total_cost = production_price + labour_fees

                # Calculate profit
                selling_price = float(product.selling_price or 0)
                profit = selling_price - total_cost

                # Calculate profit margin (avoid division by zero)
                profit_margin = 0.0
                if selling_price > 0:
                    profit_margin = (profit / selling_price * 100)

                profit_data.append({
                    'id': product.id,
                    'name': product.name or 'Unknown',
                    'sku': product.sku or 'No SKU',
                    'production_price': production_price,
                    'labour_fees': labour_fees,
                    'total_cost': total_cost,
                    'selling_price': selling_price,
                    'profit': profit,
                    'profit_margin': profit_margin,
                    'in_stock': float(product.in_stock or 0),
                    'unit': product.unit or 'units'
                })

            except Exception as e:
                logger.error(f"Error processing product {product.id} ({product.name}): {str(e)}")
                # Add product with default values to avoid breaking the entire response
                profit_data.append({
                    'id': product.id,
                    'name': product.name or 'Unknown',
                    'sku': product.sku or 'No SKU',
                    'production_price': 0.0,
                    'labour_fees': 0.0,
                    'total_cost': 0.0,
                    'selling_price': float(product.selling_price or 0),
                    'profit': 0.0,
                    'profit_margin': 0.0,
                    'in_stock': float(product.in_stock or 0),
                    'unit': product.unit or 'units'
                })

        # Calculate totals
        total_production_cost = sum(p['production_price'] * p['in_stock'] for p in profit_data if p['in_stock'] > 0)
        total_labour_cost = sum(p['labour_fees'] * p['in_stock'] for p in profit_data if p['in_stock'] > 0)
        total_cost = total_production_cost + total_labour_cost
        total_revenue = sum(p['selling_price'] * p['in_stock'] for p in profit_data if p['in_stock'] > 0)
        total_profit = sum(p['profit'] * p['in_stock'] for p in profit_data if p['in_stock'] > 0)
        overall_margin = (total_profit / total_revenue * 100) if total_revenue > 0 else 0

        return jsonify({
            'products': profit_data,
            'summary': {
                'total_products': len(profit_data),
                'total_production_cost': total_production_cost,
                'total_labour_cost': total_labour_cost,
                'total_cost': total_cost,
                'total_revenue': total_revenue,
                'total_profit': total_profit,
                'overall_margin': overall_margin
            }
        })

    except Exception as e:
        logger.error(f"Error getting profit calculation data: {str(e)}", exc_info=True)
        return jsonify({'error': f'Error loading profit calculation data: {str(e)}'}), 500

@inventory_bp.route('/stock-history/<int:product_id>')
@login_required
def stock_history(product_id):
    """Serve the dedicated stock movement history page for a product."""
    product = Product.query.get_or_404(product_id)
    return render_template('stock_history.html', product=product)