from flask import Blueprint, render_template, request, jsonify, flash, redirect, url_for, session
from flask_login import login_required, current_user
from admin.decorators import cashier_or_admin_required, admin_required
from models import Customer, Sale, AccountTransaction
from extensions import db, csrf
from datetime import datetime, timezone
from decimal import Decimal

customers_bp = Blueprint('customers', __name__)

@customers_bp.route('/')
@cashier_or_admin_required
def index():
    customers = Customer.query.all()
    return render_template('customers.html', customers=customers)

@customers_bp.route('/api/customers')
@cashier_or_admin_required
def get_customers():
    
    page = request.args.get('page', 1, type=int)
    per_page = 25
    search = request.args.get('search', '')
    
    query = Customer.query
    
    if search:
        query = query.filter(Customer.name.ilike(f'%{search}%'))
    
    customers = query.paginate(page=page, per_page=per_page, error_out=False)
    
    results = []
    for customer in customers.items:
        results.append({
            'id': customer.id,
            'name': customer.name,
            'phone': customer.phone,
            'email': customer.email,
            'address': customer.address,
            'balance': float(customer.balance),
            'created_at': customer.created_at.isoformat()
        })
    
    return jsonify({
        'customers': results,
        'total': customers.total,
        'pages': customers.pages,
        'current_page': page
    })

@customers_bp.route('/api/customer/<int:customer_id>')
@cashier_or_admin_required
def get_customer(customer_id):
    
    customer = Customer.query.get_or_404(customer_id)
    return jsonify({
        'id': customer.id,
        'name': customer.name,
        'phone': customer.phone,
        'email': customer.email,
        'address': customer.address,
        'balance': float(customer.balance),
        'created_at': customer.created_at.isoformat()
    })

@customers_bp.route('/api/save-customer', methods=['POST'])
@cashier_or_admin_required
def save_customer():
    
    try:
        # Get JSON data from request
        if not request.is_json:
            return jsonify({'success': False, 'error': 'Missing JSON in request'}), 400
            
        data = request.get_json()
        
        # Validate required fields
        required_fields = ['name']
        for field in required_fields:
            if field not in data or not data[field]:
                return jsonify({'success': False, 'error': f'Missing required field: {field}'}), 400
        
        # Check if customer exists (for updates)
        if 'id' in data and data['id']:
            customer = Customer.query.get(data['id'])
            if not customer:
                return jsonify({'success': False, 'error': 'Customer not found'}), 404
        else:
            # Check if customer with same name already exists (for new customers)
            if Customer.query.filter_by(name=data['name']).first():
                return jsonify({'success': False, 'error': 'Customer with this name already exists'}), 400
                
            # Create new customer
            customer = Customer()
            db.session.add(customer)
        
        # Update customer data
        customer.name = data['name']
        customer.phone = data.get('phone', '')
        customer.email = data.get('email', '')
        customer.address = data.get('address', '')
        
        # Only admin can modify balance directly
        if current_user.role == 'admin' and 'balance' in data:
            try:
                customer.balance = float(data['balance'])
            except (ValueError, TypeError):
                return jsonify({'success': False, 'error': 'Invalid balance value'}), 400
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'customer_id': customer.id,
            'message': 'Customer saved successfully'
        })
        
    except Exception as e:
        db.session.rollback()
        import traceback
        traceback.print_exc()  # Print full traceback for debugging
        return jsonify({'success': False, 'error': str(e)}), 500

@customers_bp.route('/api/customer-transactions/<int:customer_id>')
@cashier_or_admin_required
def get_customer_transactions(customer_id):
    
    sales = Sale.query.filter_by(customer_id=customer_id).order_by(
        Sale.sale_date.desc()
    ).limit(50).all()
    
    transactions = []
    for sale in sales:
        transactions.append({
            'id': sale.id,
            'invoice_number': sale.invoice_number,
            'total_amount': float(sale.total_amount),
            'paid_amount': float(sale.paid_amount),
            'payment_status': sale.payment_status,
            'sale_date': sale.sale_date.isoformat(),
            'outstanding': float(sale.total_amount - sale.paid_amount)
        })
    
    return jsonify(transactions)

@customers_bp.route('/api/payment', methods=['POST'])
@cashier_or_admin_required
def record_payment():
    
    try:
        data = request.get_json()
        customer = Customer.query.get_or_404(data['customer_id'])
        
        payment_amount = Decimal(data['payment_amount'])
        
        # Update customer balance
        customer.balance -= payment_amount
        
        # If specific sale mentioned, update that sale
        if data.get('sale_id'):
            sale = Sale.query.get(data['sale_id'])
            if sale and sale.customer_id == customer.id:
                sale.paid_amount += payment_amount
                if sale.paid_amount >= sale.total_amount:
                    sale.payment_status = 'paid'
                elif sale.paid_amount > 0:
                    sale.payment_status = 'partial'
        
        # Create account transaction
        from models import AccountTransaction
        transaction = AccountTransaction(
            transaction_type='cash_in',
            amount=payment_amount,
            description=f"Customer payment - {customer.name}",
            reference_type='customer_payment',
            reference_id=customer.id,
            user_id=current_user.id
        )
        db.session.add(transaction)
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'new_balance': float(customer.balance),
            'message': 'Payment recorded successfully'
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 400

@customers_bp.route('/api/due-customers')
@cashier_or_admin_required
def get_due_customers():
    customers = Customer.query.filter(Customer.balance > 0).order_by(
        Customer.balance.desc()
    ).all()
    
    results = []
    for customer in customers:
        results.append({
            'id': customer.id,
            'name': customer.name,
            'phone': customer.phone,
            'balance': float(customer.balance)
        })
    return jsonify(results)

@customers_bp.route('/api/delete-customer/<int:customer_id>', methods=['POST'])
@admin_required  # Only admins can delete customers
def delete_customer(customer_id):
    
    try:
        customer = Customer.query.get_or_404(customer_id)
        
        # Check if customer has any outstanding balance or transactions
        if customer.balance > 0:
            return jsonify({'success': False, 'error': 'Cannot delete customer with outstanding balance.'}), 400
        
        # Check if customer has any sales records
        sales_count = Sale.query.filter_by(customer_id=customer_id).count()
        if sales_count > 0:
            return jsonify({'success': False, 'error': f'Cannot delete customer with {sales_count} sales records.'}), 400
        
        # Delete the customer
        db.session.delete(customer)
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Customer deleted successfully'
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(e)}), 500

@customers_bp.route('/ledger/<int:customer_id>')
@cashier_or_admin_required
def customer_ledger(customer_id):
    customer = Customer.query.get_or_404(customer_id)
    return render_template('customer_ledger.html', customer=customer)

@customers_bp.route('/api/customer-ledger/<int:customer_id>')
@cashier_or_admin_required
def get_customer_ledger_data(customer_id):
    from sqlalchemy import or_
    customer = Customer.query.get_or_404(customer_id)
    
    # Get all sales
    sales = Sale.query.filter_by(customer_id=customer_id).all()
    sale_ids = [s.id for s in sales]
    
    # Get all related transactions
    transactions = AccountTransaction.query.filter(
        or_(
            (AccountTransaction.reference_type == 'customer_payment') & (AccountTransaction.reference_id == customer_id),
            (AccountTransaction.reference_type == 'sale') & (AccountTransaction.reference_id.in_(sale_ids)) if sale_ids else False,
            (AccountTransaction.reference_type == 'return') & (AccountTransaction.reference_id.in_(sale_ids)) if sale_ids else False
        )
    ).all()
    
    ledger = []
    # Add Sales as Debits
    for sale in sales:
        ledger.append({
            'date': sale.sale_date,
            'type': 'Sale',
            'reference': sale.invoice_number,
            'description': f"Invoice: {sale.invoice_number}",
            'debit': float(sale.total_amount),
            'credit': 0,
            'sort_key': sale.sale_date
        })
        
    # Add Transactions as Credits (mostly)
    for tx in transactions:
        amount = float(tx.amount)
        if tx.reference_type == 'return':
            ledger.append({
                'date': tx.transaction_date,
                'type': 'Return',
                'reference': f"RTN-{tx.reference_id}",
                'description': tx.description,
                'debit': 0,
                'credit': amount,
                'sort_key': tx.transaction_date
            })
        else:
            ledger.append({
                'date': tx.transaction_date,
                'type': 'Payment',
                'reference': f"PAY-{tx.id}",
                'description': tx.description,
                'debit': 0,
                'credit': amount,
                'sort_key': tx.transaction_date
            })
            
    ledger.sort(key=lambda x: x['sort_key'])
    running_balance = 0
    for item in ledger:
        running_balance += (item['debit'] - item['credit'])
        item['balance'] = running_balance
        item['date'] = item['date'].strftime('%Y-%m-%d %H:%M')
        del item['sort_key']
        
    return jsonify({
        'customer': {
            'name': customer.name,
            'phone': customer.phone,
            'balance': float(customer.balance)
        },
        'ledger': ledger
    })
