from flask import Blueprint, render_template, request, jsonify, flash, redirect, url_for, session
from flask_login import current_user
from models import AccountTransaction, Customer, Supplier, Sale, Purchase, Expense
from extensions import db
from .decorators import admin_required
from datetime import datetime, timezone, timedelta
from sqlalchemy import func, and_

accounts_bp = Blueprint('accounts', __name__)

@accounts_bp.route('/')
@admin_required
def index():
    
    return render_template('accounts.html')

@accounts_bp.route('/api/daybook')
@admin_required
def get_daybook():
    try:
        date_str = request.args.get('date')
        if not date_str:
            # If no date provided, use current date
            selected_date = datetime.now(timezone.utc).date()
        else:
            try:
                selected_date = datetime.strptime(date_str, '%Y-%m-%d').date()
            except Exception:
                selected_date = datetime.now(timezone.utc).date()

        # Get manual transactions for the selected date
        transactions = AccountTransaction.query.filter(
            func.date(AccountTransaction.transaction_date) == selected_date,
            AccountTransaction.reference_type != 'sale'  # Exclude transactions already covered by sales
        ).order_by(AccountTransaction.transaction_date.desc()).all()

        # Get sales for the day (cash_in)
        sales = Sale.query.filter(
            func.date(Sale.sale_date) == selected_date
        ).all()

        # Get purchases for the day (cash_out)
        purchases = Purchase.query.filter(
            func.date(Purchase.purchase_date) == selected_date
        ).all()

        # Get expenses for the day (cash_out)
        expenses = Expense.query.filter(
            func.date(Expense.expense_date) == selected_date
        ).all()

        # Combine all transactions
        all_transactions = []

        # Add manual transactions
        for t in transactions:
            all_transactions.append({
                'id': f"manual_{t.id}",
                'transaction_type': t.transaction_type,
                'amount': float(t.amount or 0),
                'description': t.description or '-',
                'reference_type': t.reference_type or 'manual',
                'reference_id': t.reference_id,
                'transaction_date': (t.transaction_date or datetime.now(timezone.utc)).isoformat(),
                'user': (t.user.username if getattr(t, 'user', None) else 'System'),
            })

        # Add sales as cash_in transactions
        for s in sales:
            all_transactions.append({
                'id': f"sale_{s.id}",
                'transaction_type': 'cash_in',
                'amount': float(s.total_amount or 0),
                'description': f"Sale #{s.id} - {s.customer.name if getattr(s, 'customer', None) else 'Walk-in Customer'}",
                'reference_type': 'sale',
                'reference_id': s.id,
                'transaction_date': (s.sale_date or datetime.now()).isoformat(),
                'user': (s.user.username if getattr(s, 'user', None) else 'System'),
            })

        # Add purchases as cash_out transactions
        for p in purchases:
            all_transactions.append({
                'id': f"purchase_{p.id}",
                'transaction_type': 'cash_out',
                'amount': float(p.total_amount or 0),
                'description': f"Purchase #{p.id} - {p.supplier.name if getattr(p, 'supplier', None) else 'Supplier'}",
                'reference_type': 'purchase',
                'reference_id': p.id,
                'transaction_date': (p.purchase_date or datetime.now()).isoformat(),
                'user': (p.user.username if getattr(p, 'user', None) else 'System'),
            })

        # Add expenses as cash_out transactions
        for e in expenses:
            all_transactions.append({
                'id': f"expense_{e.id}",
                'transaction_type': 'cash_out',
                'amount': float(e.amount or 0),
                'description': f"Expense: {getattr(e, 'expense_type', 'General')}",
                'reference_type': 'expense',
                'reference_id': e.id,
                'transaction_date': (e.expense_date or datetime.now(timezone.utc)).isoformat(),
                'user': (e.user.username if getattr(e, 'user', None) else 'System'),
            })

        # Sort all transactions by date (newest first)
        all_transactions.sort(key=lambda x: x['transaction_date'], reverse=True)

        # Calculate totals
        cash_in_total = sum(t['amount'] for t in all_transactions if t['transaction_type'] == 'cash_in')
        cash_out_total = sum(t['amount'] for t in all_transactions if t['transaction_type'] == 'cash_out')

        # Calculate daily totals from fetched data (no redundant queries needed)
        daily_sales = sum(float(s.total_amount or 0) for s in sales)
        daily_purchases = sum(float(p.total_amount or 0) for p in purchases)

        return jsonify({
            'success': True,
            'transactions': all_transactions,
            'cash_in_total': float(cash_in_total),
            'cash_out_total': float(cash_out_total),
            'net_cash_flow': float(cash_in_total - cash_out_total),
            'daily_sales': float(daily_sales),
            'daily_purchases': float(daily_purchases),
            'net_profit': float(daily_sales - daily_purchases)
        })
    except Exception as e:
        # Always return JSON so the frontend can parse safely
        return jsonify({'success': False, 'error': str(e)}), 400

@accounts_bp.route('/api/cash-transaction', methods=['POST'])
@admin_required
def add_cash_transaction():
    
    try:
        data = request.get_json()
        
        transaction = AccountTransaction(
            transaction_type=data['transaction_type'],  # cash_in or cash_out
            amount=data['amount'],
            description=data['description'],
            reference_type='manual',
            user_id=current_user.id
        )
        
        db.session.add(transaction)
        db.session.commit()
        
        return jsonify({
            'success': True,
            'transaction_id': transaction.id,
            'message': 'Transaction recorded successfully'
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 400

@accounts_bp.route('/api/cash-summary')
@admin_required
def get_cash_summary():
    
    # Get date range
    start_date_str = request.args.get('start_date')
    end_date_str = request.args.get('end_date')
    
    if not start_date_str or not end_date_str:
        # Default to current month if no dates provided
        today = datetime.now(timezone.utc).date()
        start_date = today.replace(day=1)
        end_date = today
    else:
        start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
        end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
    
    # Get cash in/out summary
    cash_in = db.session.query(func.sum(AccountTransaction.amount)).filter(
        and_(
            AccountTransaction.transaction_type == 'cash_in',
            func.date(AccountTransaction.transaction_date) >= start_date,
            func.date(AccountTransaction.transaction_date) <= end_date
        )
    ).scalar() or 0
    
    cash_out = db.session.query(func.sum(AccountTransaction.amount)).filter(
        and_(
            AccountTransaction.transaction_type == 'cash_out',
            func.date(AccountTransaction.transaction_date) >= start_date,
            func.date(AccountTransaction.transaction_date) <= end_date
        )
    ).scalar() or 0
    
    # Get sales and purchases summary
    total_sales = db.session.query(func.sum(Sale.total_amount)).filter(
        and_(
            func.date(Sale.sale_date) >= start_date,
            func.date(Sale.sale_date) <= end_date
        )
    ).scalar() or 0
    
    total_purchases = db.session.query(func.sum(Purchase.total_amount)).filter(
        and_(
            func.date(Purchase.purchase_date) >= start_date,
            func.date(Purchase.purchase_date) <= end_date
        )
    ).scalar() or 0
    
    return jsonify({
        'cash_in': float(cash_in),
        'cash_out': float(cash_out),
        'net_cash_flow': float(cash_in - cash_out),
        'total_sales': float(total_sales),
        'total_purchases': float(total_purchases),
        'gross_profit': float(total_sales - total_purchases),
        'start_date': start_date.isoformat(),
        'end_date': end_date.isoformat()
    })

@accounts_bp.route('/api/monthly-summary')
@admin_required
def get_monthly_summary():
    
    # Get last 12 months data
    end_date = datetime.now(timezone.utc).date()
    
    monthly_data = []
    for i in range(12):
        # Calculate month start and end
        if i == 0:
            month_end = end_date
            month_start = month_end.replace(day=1)
        else:
            month_end = (end_date.replace(day=1) - timedelta(days=1))
            end_date = month_end
            month_start = month_end.replace(day=1)
        
        # Get monthly totals
        monthly_sales = db.session.query(func.sum(Sale.total_amount)).filter(
            and_(
                func.date(Sale.sale_date) >= month_start,
                func.date(Sale.sale_date) <= month_end
            )
        ).scalar() or 0
        
        monthly_purchases = db.session.query(func.sum(Purchase.total_amount)).filter(
            and_(
                func.date(Purchase.purchase_date) >= month_start,
                func.date(Purchase.purchase_date) <= month_end
            )
        ).scalar() or 0
        
        monthly_data.append({
            'month': month_start.strftime('%Y-%m'),
            'month_name': month_start.strftime('%B %Y'),
            'sales': float(monthly_sales),
            'purchases': float(monthly_purchases),
            'profit': float(monthly_sales - monthly_purchases)
        })
    
    return jsonify(list(reversed(monthly_data)))
