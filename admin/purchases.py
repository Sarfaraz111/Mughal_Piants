from flask import Blueprint, render_template, request, jsonify, flash, redirect, url_for, session
from flask_login import login_required, current_user
from functools import wraps
from decimal import Decimal
from models import Purchase, PurchaseItem, Product, Supplier, StockMovement, AccountTransaction, RawMaterial, RawMaterialStockMovement, BusinessSettings
from extensions import db, csrf
from .decorators import admin_required
from datetime import datetime, timezone
from sqlalchemy import or_
from utils.audit_log import log_action

purchases_bp = Blueprint('purchases', __name__)

from sqlalchemy.orm import joinedload

# Remove custom login_required as we'll use Flask-Login's

@purchases_bp.route('/')
@admin_required
def index():
    
    # Get recent purchases with eager loading
    purchases = Purchase.query.options(
        joinedload(Purchase.supplier),
        joinedload(Purchase.user)
    ).order_by(Purchase.purchase_date.desc()).limit(50).all()
    return render_template('purchases.html', purchases=purchases)

@purchases_bp.route('/new')
@login_required
def new_purchase():
    # Support editing/returns: optional return_id to prefill
    return_id = request.args.get('return_id', type=int)
    return_data = None
    invoice_number = None
    
    if return_id:
        # Use original invoice number when editing
        src = Purchase.query.get(return_id)
        invoice_number = src.invoice_number if src else None
    
    if not invoice_number:  # Generate new number if not editing or no source found
        # Get business settings for prefix
        business_settings = BusinessSettings.query.first()
        prefix = business_settings.purchase_prefix.rstrip('-') if business_settings and business_settings.purchase_prefix else 'PUR'
        today = datetime.now(timezone.utc).strftime('%Y%m%d')
        
        # Get the last invoice number for today
        last_purchase = Purchase.query.filter(
            Purchase.invoice_number.like(f'{prefix}-{today}-%')
        ).order_by(Purchase.id.desc()).first()
        
        # Generate new invoice number
        if last_purchase:
            try:
                # Split by dash and get the last part
                parts = last_purchase.invoice_number.split('-')
                last_num = int(parts[-1])
                invoice_number = f"{prefix}-{today}-{str(last_num + 1).zfill(4)}"
            except (ValueError, IndexError):
                # If parsing fails, start with 0001
                invoice_number = f"{prefix}-{today}-0001"
        else:
            invoice_number = f"{prefix}-{today}-0001"
    
    if return_id:
        src = Purchase.query.get(return_id)
        if src:
            items = []
            for it in src.purchase_items:
                # Determine if it's a product or raw material
                if it.product_id:
                    item_type = 'product'
                    item_id = f'p_{it.product_id}'
                    item_name = it.product.name if it.product else ''
                elif it.raw_material_id:
                    item_type = 'raw_material'
                    item_id = f'rm_{it.raw_material_id}'
                    item_name = it.raw_material.name if it.raw_material else ''
                else:
                    continue  # Skip items without product or raw material
                
                items.append({
                    'id': item_id,
                    'type': item_type,
                    'product_id': it.product_id,
                    'raw_material_id': it.raw_material_id,
                    'product_name': item_name,
                    'name': item_name,
                    'quantity': float(it.quantity),
                    'unit_cost': float(it.unit_cost),
                    'price': float(it.unit_cost),  # Add price field for compatibility
                    'unit': it.product.unit if it.product else (it.raw_material.unit if it.raw_material else 'pcs'),  # Add unit field
                    'in_stock': float(it.product.in_stock if it.product else (it.raw_material.current_stock if it.raw_material else 0)),  # Add in_stock field
                    'discount_percent': float(it.discount_percent or 0),
                    'discount_amount': float(it.discount_amount or 0),
                    'total_cost': float(it.total_cost)
                })
            return_data = {
                'id': src.id,
                'invoice_number': src.invoice_number,
                'supplier_id': src.supplier_id,
                'supplier_name': src.supplier.name if src.supplier else '',
                'total_amount': float(src.total_amount or 0),
                'paid_amount': float(src.paid_amount or 0),
                'notes': src.notes or '',
                'items': items
            }

    return render_template('purchases.html', invoice_number=invoice_number, new_purchase=True, return_data=return_data)

@purchases_bp.route('/search-items')
@login_required
def search_items():
    query = request.args.get('q', '').strip()
    if not query:
        return jsonify([])
    
    results = []
    
    # Search for products by name or SKU
    products = Product.query.filter(
        or_(
            Product.name.ilike(f'%{query}%'),
            Product.sku.ilike(f'%{query}%')
        ),
        Product.is_active == True
    ).limit(5).all()
    
    # Search for raw materials by name or SKU
    raw_materials = RawMaterial.query.filter(
        or_(
            RawMaterial.name.ilike(f"%{query}%"),
            RawMaterial.sku.ilike(f"%{query}%")
        ),
        RawMaterial.is_active == True
    ).limit(5).all()
    
    # Format product results
    for p in products:
        results.append({
            'id': f'p_{p.id}',
            'type': 'product',
            'name': p.name,
            'sku': p.sku,
            'price': float((p.production_price or 0) + (p.labour_fees or 0)),
            'in_stock': float(p.in_stock) if p.in_stock else 0.00,
            'unit': p.unit or 'pcs',
            'is_raw_material': False
        })
    
    # Format raw material results
    for rm in raw_materials:
        results.append({
            'id': f'rm_{rm.id}',
            'type': 'raw_material',
            'name': rm.name,
            'sku': rm.sku,
            'price': float(rm.cost_per_unit) if rm.cost_per_unit else 0.00,
            'in_stock': float(rm.current_stock) if rm.current_stock else 0.00,
            'unit': rm.unit or 'kg',
            'is_raw_material': True
        })
    
    return jsonify(results)

@purchases_bp.route('/api/search-items')
@login_required
def search_items_for_purchase():
    query = request.args.get('q', '').strip()
    item_type = request.args.get('type', 'all')  # 'product', 'raw_material', or 'all'
    
    if not query:
        return jsonify([])
    
    results = []
    
    # Search products
    if item_type in ['all', 'product']:
        products = Product.query.filter(
            or_(
                Product.name.ilike(f'%{query}%'),
                Product.sku.ilike(f'%{query}%')
            ),
            Product.is_active == True
        ).limit(20).all()
        
        for p in products:
            results.append({
                'id': f'p_{p.id}',  # Prefix with 'p_' to identify as product
                'name': p.name,
                'sku': p.sku,
                'price': float((p.production_price or 0) + (p.labour_fees or 0)),
                'in_stock': float(p.in_stock) if p.in_stock else 0.0,
                'unit': p.unit or 'pcs',
                'type': 'product'
            })
    
    # Search raw materials
    if item_type in ['all', 'raw_material']:
        raw_materials = RawMaterial.query.filter(
            or_(
                RawMaterial.name.ilike(f'%{query}%'),
                RawMaterial.sku.ilike(f'%{query}%')
            ),
            RawMaterial.is_active == True
        ).limit(20).all()
        
        for rm in raw_materials:
            results.append({
                'id': f'rm_{rm.id}',  # Prefix with 'rm_' to identify as raw material
                'name': f"{rm.name} (Raw Material)",
                'sku': rm.sku,
                'barcode': '',
                'price': float(rm.cost_per_unit) if rm.cost_per_unit else 0.0,
                'in_stock': float(rm.current_stock) if rm.current_stock else 0.0,
                'unit': rm.unit or 'kg',
                'type': 'raw_material'
            })
    
    # Sort results by type (products first) and then by name
    results.sort(key=lambda x: (x['type'] != 'product', x['name'].lower()))
    
    return jsonify(results)

@purchases_bp.route('/api/search-suppliers')
@login_required
def search_suppliers():
    query = request.args.get('q', '').strip()
    if not query:
        return jsonify([])
    
    suppliers = Supplier.query.filter(
        or_(
            Supplier.name.ilike(f'%{query}%'),
            Supplier.phone.ilike(f'%{query}%')
        )
    ).limit(10).all()
    
    results = []
    for supplier in suppliers:
        results.append({
            'id': supplier.id,
            'name': supplier.name,
            'phone': supplier.phone or '',
            'email': supplier.email or '',
            'address': supplier.address or '',
            'balance': float(supplier.balance or 0)
        })
    
    return jsonify(results)

@purchases_bp.route('/api/save', methods=['POST'])
@login_required
def save_purchase():
    try:
        data = request.get_json()
        if not data:
            return jsonify({'success': False, 'error': 'Invalid JSON data received'}), 400

        # Validate required fields
        if not data.get('supplier_id'):
            return jsonify({'success': False, 'error': 'Supplier is required'}), 400
        
        if not isinstance(data.get('supplier_id'), (int, str)):
            return jsonify({'success': False, 'error': 'Invalid supplier ID format'}), 400

        if not data.get('items') or not isinstance(data['items'], list) or len(data['items']) == 0:
            return jsonify({'success': False, 'error': 'At least one valid item is required'}), 400

        # Validate each item
        for idx, item in enumerate(data['items']):
            if not isinstance(item, dict):
                return jsonify({'success': False, 'error': f'Invalid item format at position {idx}'}), 400
            
            if not item.get('id'):
                return jsonify({'success': False, 'error': f'Item ID is required at position {idx}'}), 400
                
            if not isinstance(item.get('quantity'), (int, float)) or item['quantity'] <= 0:
                return jsonify({'success': False, 'error': f'Invalid quantity for item at position {idx}'}), 400

            if not isinstance(item.get('unit_cost'), (int, float)) or item['unit_cost'] < 0:
                return jsonify({'success': False, 'error': f'Invalid unit cost for item at position {idx}'}), 400
    except Exception as e:
        return jsonify({'success': False, 'error': f'Error processing request: {str(e)}'}), 400
    
    try:
        # Generate invoice number
        business_settings = BusinessSettings.query.first()
        prefix = business_settings.purchase_prefix.rstrip('-') if business_settings and business_settings.purchase_prefix else 'PUR'
        today = datetime.now(timezone.utc).strftime('%Y%m%d')
        
        # Get the last invoice number for today
        last_purchase = Purchase.query.filter(
            Purchase.invoice_number.like(f'{prefix}-{today}-%')
        ).order_by(Purchase.id.desc()).first()
        
        # Generate new invoice number
        if last_purchase:
            try:
                # Split by dash and get the last part
                parts = last_purchase.invoice_number.split('-')
                last_num = int(parts[-1])
                new_num = f"{prefix}-{today}-{str(last_num + 1).zfill(4)}"
            except (ValueError, IndexError):
                # If parsing fails, start with 0001
                new_num = f"{prefix}-{today}-0001"
        else:
            new_num = f"{prefix}-{today}-0001"
        
        # Create purchase record
        purchase = Purchase(
            invoice_number=new_num,
            supplier_id=data['supplier_id'],
            user_id=current_user.id,
            subtotal=0,
            tax_amount=0,
            discount_amount=0,
            total_amount=0,
            paid_amount=0,
            payment_status='pending',
            notes=data.get('notes', '')
        )
        db.session.add(purchase)
        db.session.flush() # Flush to get the purchase.id before committing
        
        # Process items
        total_subtotal = 0
        total_tax = 0
        total_discount = 0

        for item_data in data['items']:
            item_id = item_data['id']
            item_type = item_data.get('type', 'product') # Default to product
            quantity = Decimal(str(item_data['quantity']))
            unit_cost = Decimal(str(item_data['unit_cost']))
            discount_percent = Decimal(str(item_data.get('discount_percent', 0)))
            discount_amount = Decimal(str(item_data.get('discount_amount', 0)))
            tax_rate = Decimal(str(item_data.get('tax_rate', 0)))

            # Calculate item totals
            item_subtotal = quantity * unit_cost
            item_discount_amount = (item_subtotal * discount_percent / 100) + discount_amount
            item_tax_amount = (item_subtotal - item_discount_amount) * tax_rate / 100
            item_total_cost = item_subtotal - item_discount_amount + item_tax_amount

            total_subtotal += item_subtotal
            total_tax += item_tax_amount
            total_discount += item_discount_amount

            purchase_item = PurchaseItem(
                purchase_id=purchase.id,
                product_id=int(item_id.replace('p_', '')) if item_type == 'product' else None,
                raw_material_id=int(item_id.replace('rm_', '')) if item_type == 'raw_material' else None,
                quantity=quantity,
                unit_cost=unit_cost,
                discount_percent=discount_percent,
                discount_amount=item_discount_amount,
                total_cost=item_total_cost
            )
            db.session.add(purchase_item)

            # Update stock and raw material cost
            if item_type == 'product' or (isinstance(item_id, str) and item_id.startswith('p_')):
                # Handle product
                product_id = int(item_id.replace('p_', ''))
                product = Product.query.get(product_id)
                if product:
                    product.in_stock = (product.in_stock or Decimal('0.0')) + quantity
                    db.session.add(product)
                    
                    # Record stock movement
                    stock_movement = StockMovement(
                        product_id=product_id,
                        movement_type='purchase',
                        quantity=quantity,
                        unit_price=unit_cost,
                        reference_type='purchase',
                        reference_id=purchase.id,
                        notes=f'Purchase {purchase.invoice_number}',
                        user_id=current_user.id
                    )
                    db.session.add(stock_movement)
            elif item_type == 'raw_material' or (isinstance(item_id, str) and item_id.startswith('rm_')):
                # Handle raw material
                raw_material_id = int(item_id.replace('rm_', ''))
                raw_material = RawMaterial.query.get(raw_material_id)
                if raw_material:
                    if not raw_material.cost_per_unit or unit_cost != Decimal(str(raw_material.cost_per_unit or 0)):
                        raw_material.cost_per_unit = unit_cost
                        raw_material.last_purchase_price = unit_cost
                        db.session.add(raw_material)
                    
                    # Update raw material stock
                    raw_material.current_stock = (raw_material.current_stock or Decimal('0.0')) + quantity
                    
                    # Record stock movement
                    stock_movement = RawMaterialStockMovement(
                        raw_material_id=raw_material_id,
                        movement_type='purchase',
                        quantity=quantity,
                        unit_price=unit_cost,
                        reference_type='purchase',
                        reference_id=purchase.id,
                        notes=f'Purchase {purchase.invoice_number}',
                        user_id=current_user.id
                    )
                    db.session.add(stock_movement)
        
        # Update purchase totals
        purchase.subtotal = total_subtotal
        purchase.discount_amount = total_discount
        purchase.tax_amount = total_tax
        purchase.total_amount = total_subtotal - total_discount + total_tax
        purchase.paid_amount = Decimal(str(data.get('paid_amount', 0)))
        # Calculate payment status based on paid amount and total amount
        if purchase.paid_amount >= purchase.total_amount:
            purchase.payment_status = 'paid'
        elif purchase.paid_amount > 0:
            purchase.payment_status = 'partial'
        else:
            purchase.payment_status = 'pending'

        db.session.commit()

        # Log the action
        log_action(
            action=f"New Purchase: {purchase.invoice_number}",
            module="Purchases",
            target_id=purchase.id,
            target_type="Purchase",
            details={
                "invoice_number": purchase.invoice_number,
                "total_amount": float(purchase.total_amount),
                "supplier_id": purchase.supplier_id
            }
        )

        return jsonify({'success': True, 'message': 'Purchase saved successfully', 'purchase_id': purchase.id}), 200
    except Exception as e:
        db.session.rollback()
        from flask import current_app
        current_app.logger.error(f'Error saving purchase: {str(e)}', exc_info=True)
        return jsonify({'success': False, 'error': f'An unexpected server error occurred: {str(e)}'}), 500

@purchases_bp.route('/api/get-purchase/<int:purchase_id>')
@login_required
def get_purchase(purchase_id):
    
    purchase = Purchase.query.get_or_404(purchase_id)
    
    items = []
    for item in purchase.purchase_items:
        if item.product_id:
            items.append({
                'type': 'product',
                'product_id': item.product_id,
                'product_name': item.product.name if item.product else '',
                'quantity': item.quantity,
                'unit_cost': float(item.unit_cost),
                'discount_percent': float(item.discount_percent or 0),
                'discount_amount': float(item.discount_amount or 0),
                'total_cost': float(item.total_cost)
            })
        elif item.raw_material_id:
            items.append({
                'type': 'raw_material',
                'raw_material_id': item.raw_material_id,
                'raw_material_name': item.raw_material.name if item.raw_material else '',
                'quantity': item.quantity,
                'unit_cost': float(item.unit_cost),
                'discount_percent': float(item.discount_percent or 0),
                'discount_amount': float(item.discount_amount or 0),
                'total_cost': float(item.total_cost)
            })
    
    return jsonify({
        'id': purchase.id,
        'invoice_number': purchase.invoice_number,
        'supplier_id': purchase.supplier_id,
        'supplier_name': purchase.supplier.name if purchase.supplier else '',
        'subtotal': float(purchase.subtotal),
        'discount_amount': float(purchase.discount_amount),
        'tax_amount': float(purchase.tax_amount),
        'total_amount': float(purchase.total_amount),
        'paid_amount': float(purchase.paid_amount),
        'payment_status': purchase.payment_status,
        'purchase_date': purchase.purchase_date.isoformat(),
        'notes': purchase.notes or '',
        'items': items
    })

@purchases_bp.route('/receipt/<int:purchase_id>')
@login_required
def purchase_receipt(purchase_id):
    
    purchase = Purchase.query.get_or_404(purchase_id)
    format_type = request.args.get('format', 'thermal')  # default to thermal

    if format_type == 'a4':
        return render_template('purchase_receipt_a4.html', purchase=purchase)
    else:
        # Provide a server-side formatted timestamp to avoid using moment() in Jinja
        generated_at = datetime.now().strftime('%d/%m/%Y %H:%M')
        return render_template('purchase_receipt.html', purchase=purchase, generated_at=generated_at)
