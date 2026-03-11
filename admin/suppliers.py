from flask import Blueprint, render_template, request, redirect, url_for, session, flash, jsonify
from flask_login import login_required, current_user
from admin.decorators import admin_required
from models import Supplier, Purchase, AccountTransaction
from extensions import db, csrf
from datetime import datetime, timezone
from decimal import Decimal

suppliers_bp = Blueprint('suppliers', __name__)

@suppliers_bp.route('/')
@admin_required
def index():
    suppliers = Supplier.query.all()
    return render_template('suppliers.html', suppliers=suppliers)

@suppliers_bp.route('/api/suppliers')
@admin_required
def get_suppliers():
    
    page = request.args.get('page', 1, type=int)
    per_page = 25
    search = request.args.get('search', '')
    
    query = Supplier.query
    
    if search:
        query = query.filter(Supplier.name.ilike(f'%{search}%'))
    
    suppliers = query.paginate(page=page, per_page=per_page, error_out=False)
    
    results = []
    for supplier in suppliers.items:
        results.append({
            'id': supplier.id,
            'name': supplier.name,
            'phone': supplier.phone,
            'email': supplier.email,
            'address': supplier.address,
            'balance': float(supplier.balance),
            'created_at': supplier.created_at.isoformat()
        })
    
    return jsonify({
        'suppliers': results,
        'total': suppliers.total,
        'pages': suppliers.pages,
        'current_page': page
    })

@suppliers_bp.route('/api/supplier/<int:supplier_id>')
@admin_required
def get_supplier(supplier_id):
    supplier = Supplier.query.get_or_404(supplier_id)
    return jsonify({
        'id': supplier.id,
        'name': supplier.name,
        'phone': supplier.phone,
        'email': supplier.email,
        'address': supplier.address,
        'balance': float(supplier.balance),
        'created_at': supplier.created_at.isoformat()
    })

@suppliers_bp.route('/api/save-supplier', methods=['POST'])
@admin_required
def save_supplier():
    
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
        
        # Check if supplier exists (for updates)
        if 'id' in data and data['id']:
            supplier = Supplier.query.get(data['id'])
            if not supplier:
                return jsonify({'success': False, 'error': 'Supplier not found'}), 404
        else:
            # Check if supplier with same name already exists (for new suppliers)
            if Supplier.query.filter_by(name=data['name']).first():
                return jsonify({'success': False, 'error': 'Supplier with this name already exists'}), 400
                
            # Create new supplier
            supplier = Supplier()
            db.session.add(supplier)
        
        # Update supplier data
        supplier.name = data['name']
        supplier.phone = data.get('phone', '')
        supplier.email = data.get('email', '')
        supplier.address = data.get('address', '')
        
        # Only admin can modify balance directly
        if current_user.role == 'admin' and 'balance' in data:
            try:
                supplier.balance = float(data['balance'])
            except (ValueError, TypeError):
                return jsonify({'success': False, 'error': 'Invalid balance value'}), 400
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'supplier_id': supplier.id,
            'message': 'Supplier saved successfully'
        })
        
    except Exception as e:
        db.session.rollback()
        import traceback
        traceback.print_exc()  # Print full traceback for debugging
        return jsonify({'success': False, 'error': str(e)}), 500

@suppliers_bp.route('/api/supplier-transactions/<int:supplier_id>')
@admin_required
def get_supplier_transactions(supplier_id):
    purchases = Purchase.query.filter_by(supplier_id=supplier_id).order_by(
        Purchase.purchase_date.desc()
    ).limit(50).all()
    
    transactions = []
    for purchase in purchases:
        transactions.append({
            'id': purchase.id,
            'invoice_number': purchase.invoice_number,
            'total_amount': float(purchase.total_amount),
            'paid_amount': float(purchase.paid_amount),
            'payment_status': purchase.payment_status,
            'purchase_date': purchase.purchase_date.isoformat(),
            'outstanding': float(purchase.total_amount - purchase.paid_amount)
        })
    
    return jsonify(transactions)

@suppliers_bp.route('/api/payment', methods=['POST'])
@admin_required
def record_payment():
    
    try:
        data = request.get_json()
        supplier = Supplier.query.get_or_404(data['supplier_id'])
        
        payment_amount = Decimal(data['payment_amount'])
        
        # Update supplier balance
        supplier.balance -= payment_amount
        
        # If specific purchase mentioned, update that purchase
        if data.get('purchase_id'):
            purchase = Purchase.query.get(data['purchase_id'])
            if purchase and purchase.supplier_id == supplier.id:
                purchase.paid_amount += payment_amount
                if purchase.paid_amount >= purchase.total_amount:
                    purchase.payment_status = 'paid'
                elif purchase.paid_amount > 0:
                    purchase.payment_status = 'partial'
        
        # Create account transaction
        transaction = AccountTransaction(
            transaction_type='cash_out',
            amount=payment_amount,
            description=f"Supplier payment - {supplier.name}",
            reference_type='supplier_payment',
            reference_id=supplier.id,
            user_id=current_user.id
        )
        db.session.add(transaction)
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'new_balance': float(supplier.balance),
            'message': 'Payment recorded successfully'
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 400

@suppliers_bp.route('/api/due-suppliers')
@admin_required
def get_due_suppliers():
    
    suppliers = Supplier.query.filter(Supplier.balance > 0).order_by(
        Supplier.balance.desc()
    ).all()
    
    results = []
    for supplier in suppliers:
        results.append({
            'id': supplier.id,
            'name': supplier.name,
            'phone': supplier.phone,
            'balance': float(supplier.balance)
        })
    
@suppliers_bp.route('/ledger/<int:supplier_id>')
@login_required
def supplier_ledger(supplier_id):
    supplier = Supplier.query.get_or_404(supplier_id)
    return render_template('supplier_ledger.html', supplier=supplier)

@suppliers_bp.route('/api/supplier-ledger/<int:supplier_id>')
@login_required
def get_supplier_ledger_data(supplier_id):
    from sqlalchemy import or_
    supplier = Supplier.query.get_or_404(supplier_id)
    
    # Get all purchases
    purchases = Purchase.query.filter_by(supplier_id=supplier_id).all()
    purchase_ids = [p.id for p in purchases]
    
    # Get all related transactions
    transactions = AccountTransaction.query.filter(
        or_(
            (AccountTransaction.reference_type == 'supplier_payment') & (AccountTransaction.reference_id == supplier_id),
            (AccountTransaction.reference_type == 'purchase') & (AccountTransaction.reference_id.in_(purchase_ids)) if purchase_ids else False
        )
    ).all()
    
    ledger = []
    
    # Add Purchases as Credits (Liability increases)
    for p in purchases:
        ledger.append({
            'date': p.purchase_date,
            'type': 'Purchase',
            'reference': p.invoice_number,
            'description': f"Purchase Invoice: {p.invoice_number}",
            'debit': 0,
            'credit': float(p.total_amount),
            'sort_key': p.purchase_date
        })
        
    # Add Transactions as Debits (Liability decreases)
    for tx in transactions:
        amount = float(tx.amount)
        ledger.append({
            'date': tx.transaction_date,
            'type': 'Payment',
            'reference': f"PAY-{tx.id}",
            'description': tx.description,
            'debit': amount,
            'credit': 0,
            'sort_key': tx.transaction_date
        })
            
    ledger.sort(key=lambda x: x['sort_key'])
    
    running_balance = 0
    for item in ledger:
        running_balance += (item['credit'] - item['debit'])
        item['balance'] = running_balance
        item['date'] = item['date'].strftime('%Y-%m-%d %H:%M')
        del item['sort_key']
        
    return jsonify({
        'supplier': {
            'name': supplier.name,
            'phone': supplier.phone,
            'balance': float(supplier.balance)
        },
        'ledger': ledger
    })
@suppliers_bp.route('/api/delete-supplier/<int:supplier_id>', methods=['POST'])
@admin_required  # Only admins can delete suppliers
def delete_supplier(supplier_id):
    
    try:
        supplier = Supplier.query.get_or_404(supplier_id)
        
        # Check if supplier has any outstanding balance or transactions
        if supplier.balance > 0:
            return jsonify({'success': False, 'error': 'Cannot delete supplier with outstanding balance. Please settle all payments first.'}), 400
        
        # Check if supplier has any purchase records
        purchases_count = Purchase.query.filter_by(supplier_id=supplier_id).count()
        if purchases_count > 0:
            return jsonify({'success': False, 'error': f'Cannot delete supplier with {purchases_count} purchase records. Please delete purchase records first.'}), 400
        
        # Delete the supplier
        db.session.delete(supplier)
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Supplier deleted successfully'
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(e)}), 500
