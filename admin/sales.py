from flask import Blueprint, render_template, request, jsonify, flash, redirect, url_for, session
from flask_login import login_required, current_user
from models import Sale, SaleItem, Product, Customer, StockMovement, AccountTransaction
from extensions import db, csrf
from .decorators import cashier_or_admin_required
from datetime import datetime, timezone
from sqlalchemy import or_
import traceback

from utils.audit_log import log_action

sales_bp = Blueprint('sales', __name__)

from sqlalchemy.orm import joinedload

@sales_bp.route('/')
@cashier_or_admin_required
def index():

    # Get recent sales with eager loading
    sales = Sale.query.options(
        joinedload(Sale.customer),
        joinedload(Sale.user)
    ).order_by(Sale.sale_date.desc()).limit(50).all()
    return render_template('sales.html', sales=sales)

@sales_bp.route('/new')
@cashier_or_admin_required
def new_sale():

    # Support editing/returns: optional return_id to prefill
    return_id = request.args.get('return_id', type=int)
    return_data = None
    
    if return_id:
        # Use original invoice number when editing
        src = Sale.query.get(return_id)
        invoice_number = src.invoice_number if src else 'INV000001'
    else:
        # Generate new invoice number only for new sales
        last_sale = Sale.query.order_by(Sale.id.desc()).first()
        if last_sale:
            last_number = int(last_sale.invoice_number.replace('INV', ''))
            invoice_number = f'INV{last_number + 1:06d}'
        else:
            invoice_number = 'INV000001'
    
    if return_id:
        src = Sale.query.get(return_id)
        if src:
            items = []
            for it in src.sale_items:
                items.append({
                    'product_id': it.product_id,
                    'product_name': it.product.name if it.product else '',
                    'quantity': it.quantity,
                    'unit_price': float(it.unit_price),
                    'discount_percent': float(it.discount_percent or 0),
                    'discount_amount': float(it.discount_amount or 0),
                    'total_price': float(it.total_price)
                })
            return_data = {
                'id': src.id,
                'invoice_number': src.invoice_number,
                'customer_id': src.customer_id,
                'customer_name': src.customer.name if src.customer else '',
                'total_amount': float(src.total_amount or 0),
                'paid_amount': float(src.paid_amount or 0),
                'notes': src.notes or '',
                'items': items
            }

    return render_template('sales.html', invoice_number=invoice_number, new_sale=True, return_data=return_data)

@sales_bp.route('/new', methods=['POST'])
@login_required
@cashier_or_admin_required
def create_sale():
    data = request.get_json()

@sales_bp.route('/api/search-products')
@login_required
def search_products():

    query = request.args.get('q', '')
    if len(query) < 2:
        return jsonify([])

    search_terms = query.split()
    filters = [Product.is_active == True]
    for term in search_terms:
        filters.append(or_(
            Product.name.ilike(f'%{term}%'),
            Product.sku.ilike(f'%{term}%')
        ))

    products = Product.query.filter(*filters).limit(10).all()

    results = []
    for product in products:
        results.append({
            'id': product.id,
            'name': product.name,
            'sku': product.sku,
            'price': float(product.selling_price),
            'stock': product.stock_quantity,
            'unit': product.unit,
            'color_variant_id': product.color_variant_id,
            'color_name': product.color_variant.name if product.color_variant else None,
            'color_code': product.color_variant.get_display_code() if product.color_variant else None
        })

    return jsonify(results)

@sales_bp.route('/api/search-customers')
@login_required
def search_customers():

    query = request.args.get('q', '')
    if len(query) < 2:
        return jsonify([])

    customers = Customer.query.filter(
        or_(
            Customer.name.ilike(f'%{query}%'),
            Customer.phone.ilike(f'%{query}%')
        )
    ).limit(10).all()

    results = []
    for customer in customers:
        results.append({
            'id': customer.id,
            'name': customer.name,
            'phone': customer.phone,
            'balance': float(customer.balance)
        })

    return jsonify(results)

@sales_bp.route('/api/save', methods=['POST'])
@sales_bp.route('/api/save-sale', methods=['POST'])
@login_required
def save_sale():
    print("\n\n\n!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!! save_sale FUNCTION CALLED !!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!\n\n\n")

    try:
        # Get JSON data from request
        if not request.is_json:
            return jsonify({'success': False, 'error': 'Missing JSON in request'}), 400
            
        data = request.get_json()
        
        # Validate required fields
        required_fields = ['subtotal', 'total_amount', 'items']
        for field in required_fields:
            if field not in data or (isinstance(data[field], str) and not data[field]):
                return jsonify({'success': False, 'error': f'Missing required field: {field}'}), 400
        
        # Validate items
        if not isinstance(data['items'], list) or len(data['items']) == 0:
            return jsonify({'success': False, 'error': 'At least one item is required'}), 400

        # Check if this is an update (sale_id provided)
        sale_id = data.get('sale_id')
        
        # Start a transaction
        if sale_id:
            # This is an update to an existing sale
            sale = Sale.query.get(sale_id)
            if not sale:
                return jsonify({'success': False, 'error': 'Sale not found'}), 404
            
            # Update sale fields
            sale.customer_id = data.get('customer_id')
            sale.subtotal = float(data['subtotal'])
            sale.discount_amount = float(data.get('discount_amount', 0))
            sale.tax_amount = float(data.get('tax_amount', 0))
            sale.total_amount = float(data['total_amount'])
            sale.paid_amount = float(data.get('paid_amount', 0))
            sale.payment_status = 'paid' if sale.paid_amount >= sale.total_amount else 'partial' if sale.paid_amount > 0 else 'pending'
            sale.notes = data.get('notes', '')
            
            # Clear existing items to replace them
            SaleItem.query.filter_by(sale_id=sale.id).delete()
            
        else:
            # This is a new sale
            sale = Sale(
                invoice_number=data.get('invoice_number', ''),
                customer_id=data.get('customer_id'),
                user_id=current_user.id,
                subtotal=float(data['subtotal']),
                discount_amount=float(data.get('discount_amount', 0)),
                tax_amount=float(data.get('tax_amount', 0)),
                total_amount=float(data['total_amount']),
                paid_amount=float(data.get('paid_amount', 0)),
                payment_status='paid' if float(data.get('paid_amount', 0)) >= float(data['total_amount']) else 'partial' if float(data.get('paid_amount', 0)) > 0 else 'pending',
                notes=data.get('notes', '')
            )
            db.session.add(sale)
            db.session.flush()  # This is crucial to get the sale.id before creating items

        sale_items_to_add = []
        # Process items for both new sales and updates
        for item in data['items']:
            if 'product_id' not in item or 'quantity' not in item or 'unit_price' not in item:
                db.session.rollback()
                return jsonify({'success': False, 'error': 'Invalid item data provided'}), 400

            discount_percent = float(item.get('discount_percent', 0))
            discount_amount = float(item.get('discount_amount', 0))
            unit_price = float(item['unit_price'])
            quantity = float(item['quantity'])

            if discount_percent > 0 and discount_amount == 0:
                discount_amount = (unit_price * quantity) * (discount_percent / 100)

            # Calculate net amount (total after discount)
            net_amount = (unit_price * quantity) - discount_amount
            
            sale_item = SaleItem(
                sale_id=sale.id,
                product_id=item['product_id'],
                quantity=quantity,
                unit_price=unit_price,
                discount_percent=discount_percent,
                discount_amount=discount_amount,
                net_amount=net_amount,
                total_price=net_amount  # total_price same as net_amount for backward compatibility
            )
            sale_items_to_add.append(sale_item)


        print(f"DEBUG: Sale items to add: {sale_items_to_add}")
        db.session.add_all(sale_items_to_add)
        print(f"DEBUG: Successfully added {len(sale_items_to_add)} sale items to session.")
        db.session.commit() # Explicitly commit to trigger after_insert events


        # Handle payments and customer balance
        paid_amount = float(data.get('paid_amount', 0))
        total_amount = float(data['total_amount'])

        if paid_amount > 0:
            # Prevent duplicate transactions
            existing_transaction = AccountTransaction.query.filter_by(
                reference_type='sale',
                reference_id=sale.id,
                amount=paid_amount
            ).first()
            if not existing_transaction:
                transaction = AccountTransaction(
                    transaction_type='cash_in',
                    amount=paid_amount,
                    description=f"Sale payment - Invoice: {sale.invoice_number}",
                    reference_type='sale',
                    reference_id=sale.id,
                    user_id=current_user.id
                )
                db.session.add(transaction)

        if data.get('customer_id') and paid_amount < total_amount:
            customer = Customer.query.get(data['customer_id'])
            if customer:
                balance_due = total_amount - paid_amount
                customer.balance = (customer.balance or 0) + balance_due

        # Commit all changes to the database
        db.session.commit()

        log_action(
            action='update' if sale_id else 'create',
            module='sales',
            target_id=sale.id,
            target_type='Sale',
            details=f"Sale {sale.invoice_number} saved. Total: {sale.total_amount}"
        )

        return jsonify({
            'success': True, 
            'sale_id': sale.id,
            'invoice_number': sale.invoice_number,
            'message': 'Sale processed successfully.'
        })

    except Exception as e:
        db.session.rollback()
        import traceback
        traceback.print_exc()
        return jsonify({
            'success': False,
            'error': f'Error saving sale: {str(e)}'
        }), 500

@sales_bp.route('/receipt/<int:sale_id>')
@login_required
def print_receipt(sale_id):
    sale = Sale.query.get_or_404(sale_id)
    format_type = request.args.get('format', 'thermal')  # default to thermal

    if format_type == 'a4':
        return render_template('receipt_a4.html', sale=sale)
    else:
        return render_template('receipt.html', sale=sale)

@sales_bp.route('/api/get-sale/<int:sale_id>')
@login_required
def get_sale(sale_id):
    sale = Sale.query.get_or_404(sale_id)

    items = []
    for item in sale.sale_items:
        items.append({
            'product_id': item.product_id,
            'product_name': item.product.name,
            'quantity': item.quantity,
            'unit_price': float(item.unit_price),
            'discount_percent': float(item.discount_percent or 0),
            'discount_amount': float(item.discount_amount or 0),
            'total_price': float(item.total_price)
        })

    return jsonify({
        'id': sale.id,
        'invoice_number': sale.invoice_number,
        'customer_id': sale.customer_id,
        'customer_name': sale.customer.name if sale.customer else '',
        'subtotal': float(sale.subtotal),
        'discount_amount': float(sale.discount_amount),
        'tax_amount': float(sale.tax_amount),
        'total_amount': float(sale.total_amount),
        'paid_amount': float(sale.paid_amount),
        'payment_status': sale.payment_status,
        'sale_date': sale.sale_date.isoformat(),
        'notes': sale.notes or '',
        'items': items
    })

@sales_bp.route('/api/return-product', methods=['POST'])
@login_required
def return_product():
    try:
        data = request.get_json()
        sale = Sale.query.get_or_404(data['sale_id'])

        # Find the sale item
        sale_item = None
        for item in sale.sale_items:
            if item.product_id == data['product_id']:
                sale_item = item
                break

        if not sale_item:
            return jsonify({'error': 'Product not found in this sale'}), 404

        return_quantity = data['return_quantity']

        if return_quantity > sale_item.quantity:
            return jsonify({'error': 'Cannot return more than sold quantity'}), 400

        # Update product stock (return to inventory)
        product = Product.query.get(data['product_id'])
        product.stock_quantity += return_quantity

        # Create stock movement record
        stock_movement = StockMovement(
            product_id=product.id,
            movement_type='in',
            quantity=return_quantity,
            reference_type='return',
            reference_id=sale.id,
            user_id=current_user.id,
            notes=f"Product return - Invoice: {sale.invoice_number}"
        )
        db.session.add(stock_movement)

        # Update sale item quantity
        if return_quantity == sale_item.quantity:
            # Remove the item completely
            db.session.delete(sale_item)
        else:
            # Reduce quantity
            sale_item.quantity -= return_quantity
            sale_item.total_price = sale_item.quantity * sale_item.unit_price

        # Recalculate sale totals
        sale.subtotal = sum(item.total_price for item in sale.sale_items)
        sale.total_amount = sale.subtotal - sale.discount_amount + sale.tax_amount

        # Update payment status if necessary
        if sale.paid_amount >= sale.total_amount:
            sale.payment_status = 'paid'
        elif sale.paid_amount > 0:
            sale.payment_status = 'partial'
        else:
            sale.payment_status = 'pending'

        # Create negative account transaction for cash out
        transaction = AccountTransaction(
            transaction_type='cash_out',
            amount=return_quantity * sale_item.unit_price,
            description=f"Product return - Invoice: {sale.invoice_number}",
            reference_type='return',
            reference_id=sale.id,
                user_id=current_user.id
        )
        db.session.add(transaction)

        # Update customer balance if applicable
        if sale.customer:
            sale.customer.balance -= (return_quantity * sale_item.unit_price)

        db.session.commit()

        return jsonify({
            'success': True,
            'message': 'Product returned successfully'
        })

    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 400

@sales_bp.route('/api/customers')
@login_required
def get_customers():
    query = request.args.get('q', '')
    customers = Customer.query.filter(
        Customer.name.ilike(f'%{query}%')
    ).limit(10).all()

    results = [{
        'id': customer.id,
        'text': customer.name,
        'phone': customer.phone,
        'balance': float(customer.balance)
    } for customer in customers]

    return jsonify(results)

@sales_bp.route('/view/<int:sale_id>')
@login_required
def view_sale(sale_id):
    sale = Sale.query.get_or_404(sale_id)
    today = datetime.now(timezone.utc).date()
    sale_date = sale.sale_date.date()
    is_today = sale_date == today

    processed_items = []
    for item in sale.sale_items:
        unit_price = float(item.unit_price or 0)
        total_price = float(item.total_price or 0)
        cost_price = ((item.product.production_price or 0) + (item.product.labour_fees or 0)) if item.product else 0
        profit = unit_price - float(cost_price)

        processed_items.append({
            'id': item.id,
            'product_name': item.product.name if item.product else 'Product not found',
            'product_sku': item.product.sku if item.product else 'N/A',
            'quantity': item.quantity,
            'unit_price_formatted': f"PKR {unit_price:,.2f}",
            'total_price_formatted': f"PKR {total_price:,.2f}",
            'profit_formatted': f"PKR {profit:,.2f}"
        })

    return render_template('sale_details.html', sale=sale, items=processed_items, is_today=is_today)

@sales_bp.route('/api/sale/<int:sale_id>/items')
@login_required
def get_sale_items(sale_id):
    sale = Sale.query.get_or_404(sale_id)
    items = []

    for item in sale.sale_items:
        cost_price_unit = ((item.product.production_price or 0) + (item.product.labour_fees or 0)) if item.product else 0
        profit_amount = float(item.total_price) - float(cost_price_unit) * float(item.quantity)
        items.append({
            'id': item.id,
            'product_name': item.product.name,
            'product_sku': item.product.sku,
            'quantity': item.quantity,
            'unit_price': float(item.unit_price),
            'total_price': float(item.total_price),
            'cost_price': float(cost_price_unit),
            'profit': float(profit_amount)
        })

    remaining_due = float(sale.total_amount or 0) - float(sale.paid_amount or 0)
    return jsonify({
        'sale': {
            'id': sale.id,
            'invoice_number': sale.invoice_number,
            'customer_name': sale.customer.name if sale.customer else 'Walk-in Customer',
            'subtotal': float(sale.subtotal or 0),
            'discount_amount': float(sale.discount_amount or 0),
            'total_amount': float(sale.total_amount or 0),
            'paid_amount': float(sale.paid_amount or 0),
            'remaining_due': remaining_due,
            'payment_status': sale.payment_status,
            'sale_date': sale.sale_date.isoformat()
        },
        'items': items
    })

@sales_bp.route('/api/sale-item/<int:item_id>/edit', methods=['POST'])
@login_required
def edit_sale_item(item_id):
    item = SaleItem.query.get_or_404(item_id)
    sale = item.sale

    # Check if sale is from today
    today = datetime.now(timezone.utc).date()
    if sale.sale_date.date() != today:
        return jsonify({'error': 'Can only edit items from today\'s sales'}), 403

    try:
        new_quantity = int(request.json.get('quantity'))
        new_unit_price = float(request.json.get('unit_price'))

        if new_quantity <= 0:
            return jsonify({'error': 'Quantity must be greater than 0'}), 400

        # Check stock availability for increase
        quantity_diff = new_quantity - item.quantity
        if quantity_diff > 0:
            if item.product.stock_quantity < quantity_diff:
                return jsonify({'error': 'Insufficient stock'}), 400

        # Update stock
        item.product.stock_quantity -= quantity_diff

        # Update item
        item.quantity = new_quantity
        item.unit_price = new_unit_price
        item.total_price = new_quantity * new_unit_price

        # Recalculate sale totals
        sale.subtotal = sum(si.total_price for si in sale.sale_items)
        sale.total_amount = sale.subtotal - sale.discount_amount
        sale.remaining_due = sale.total_amount - sale.paid_amount

        # Create stock movement
        if quantity_diff != 0:
            movement = StockMovement(
                product_id=item.product_id,
                movement_type='out' if quantity_diff > 0 else 'in',
                quantity=abs(quantity_diff),
                reference_type='sale_edit',
                reference_id=sale.id,
                user_id=current_user.id,
                notes=f'Sale item edit for invoice {sale.invoice_number}'
            )
            db.session.add(movement)

        db.session.commit()
        return jsonify({'message': 'Item updated successfully'})

    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500

@sales_bp.route('/api/sale-item/<int:item_id>/return', methods=['POST'])
@login_required
def return_sale_item(item_id):
    item = SaleItem.query.get_or_404(item_id)
    sale = item.sale

    try:
        return_quantity = int(request.json.get('quantity'))
        reason = request.json.get('reason', '')

        if return_quantity <= 0 or return_quantity > item.quantity:
            return jsonify({'error': 'Invalid return quantity'}), 400

        # Calculate return amount
        return_amount = (item.unit_price * return_quantity)

        # Create customer return record
        customer_return = CustomerReturn(
            customer_id=sale.customer_id,
            sale_id=sale.id,
            product_id=item.product_id,
            quantity=return_quantity,
            unit_price=item.unit_price,
            total_amount=return_amount,
            reason=reason,
            user_id=current_user.id
        )
        db.session.add(customer_return)

        # Update stock
        item.product.stock_quantity += return_quantity

        # Create stock movement
        movement = StockMovement(
            product_id=item.product_id,
            movement_type='in',
            quantity=return_quantity,
            reference_type='return',
            reference_id=sale.id,
            user_id=current_user.id,
            notes=f'Return from invoice {sale.invoice_number}: {reason}'
        )
        db.session.add(movement)

        # Update sale item
        if return_quantity == item.quantity:
            # Full return - remove item
            db.session.delete(item)
        else:
            # Partial return - update quantities
            item.quantity -= return_quantity
            item.total_price = item.quantity * item.unit_price

        # Recalculate sale totals
        sale.subtotal = sum(si.total_price for si in sale.sale_items)
        sale.total_amount = sale.subtotal - sale.discount_amount
        sale.remaining_due = sale.total_amount - sale.paid_amount

        # Update customer balance if applicable
        if sale.customer:
            sale.customer.balance += return_amount

        # Create account transaction
        transaction = AccountTransaction(
            transaction_type='cash_out',
            amount=return_amount,
            description=f'Product return - {item.product.name}',
            reference_type='return',
            reference_id=customer_return.id,
            user_id=current_user.id
        )
        db.session.add(transaction)

        db.session.commit()
        
        log_action(
            action='return_item',
            module='sales',
            target_id=customer_return.id,
            target_type='CustomerReturn',
            details=f"Returned {return_quantity} of {item.product.name} from invoice {sale.invoice_number}"
        )
        
        return jsonify({'message': 'Item returned successfully'})

    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500