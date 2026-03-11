from flask import Blueprint, render_template, request, jsonify
from flask_login import login_required, current_user
from decimal import Decimal
from datetime import datetime, timezone, timedelta
from sqlalchemy import or_
from utils.audit_log import log_action

from extensions import db, csrf
from .decorators import cashier_or_admin_required, admin_required
from models import MonthlyExpense, MonthlyExpensePayment, AccountTransaction

monthly_expenses_bp = Blueprint('monthly_expenses', __name__)

@monthly_expenses_bp.route('/')
@cashier_or_admin_required
def index():
    return render_template('monthly_expenses/index.html')

@monthly_expenses_bp.route('/api/types')
@login_required
def get_types():
    # Static types for now; can be sourced from DB later
    types = [
        'Rent', 'Utilities', 'Salaries', 'Internet', 'Maintenance', 'Marketing', 'Insurance', 'Other'
    ]
    return jsonify(types)

@monthly_expenses_bp.route('/api/list')
@login_required
def list_monthly_expenses():
    try:
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 20, type=int)
        search = request.args.get('search', '', type=str).strip()
        is_active = request.args.get('is_active', '', type=str)
        expense_type = request.args.get('type', '', type=str)
        
        # Get month and year filters with current month/year as default
        current_date = datetime.now()
        month = request.args.get('month', current_date.month, type=int)
        year = request.args.get('year', current_date.year, type=int)

        query = MonthlyExpense.query
        if search:
            like = f"%{search}%"
            query = query.filter(or_(MonthlyExpense.name.ilike(like), MonthlyExpense.description.ilike(like)))
        if expense_type:
            query = query.filter(MonthlyExpense.expense_type == expense_type)
        if is_active in ['true', 'false']:
            query = query.filter(MonthlyExpense.is_active == (is_active == 'true'))
        
        # Filter recurring expenses only
        query = query.filter(MonthlyExpense.is_recurring == True)

        query = query.order_by(MonthlyExpense.due_date.asc(), MonthlyExpense.name.asc())
        pagination = query.paginate(page=page, per_page=per_page, error_out=False)

        items = []
        total_dues = Decimal('0.0')
        total_paid = Decimal('0.0')
        
        # Get the first and last day of the selected month
        first_day = datetime(year, month, 1)
        if month == 12:
            last_day = datetime(year + 1, 1, 1) - timedelta(days=1)
        else:
            last_day = datetime(year, month + 1, 1) - timedelta(days=1)
            
        for me in pagination.items:
            # Calculate payment for the selected month
            month_payment = Decimal('0.0')
            for payment in me.payments:
                payment_date = payment.payment_date
                if first_day <= payment_date <= last_day:
                    month_payment += payment.amount
            
            # Get the most recent payment for the 'Last Paid' column within the selected month
            latest_payment = MonthlyExpensePayment.query.filter(
                MonthlyExpensePayment.monthly_expense_id == me.id,
                MonthlyExpensePayment.payment_date >= first_day,
                MonthlyExpensePayment.payment_date <= last_day
            ).order_by(MonthlyExpensePayment.payment_date.desc()).first()
            
            last_paid_date = latest_payment.payment_date.isoformat() if latest_payment else None
            last_paid_amount = float(latest_payment.amount or 0) if latest_payment else 0.0

            total_dues += me.amount
            total_paid += month_payment
            
            items.append({
                'id': me.id,
                'name': me.name,
                'description': me.description or '',
                'amount': float(me.amount or 0),
                'due_date': me.due_date,
                'type': me.expense_type,
                'is_recurring': bool(me.is_recurring),
                'is_active': bool(me.is_active),
                'last_paid_date': last_paid_date,
                'last_paid_amount': last_paid_amount,
                'month_payment': float(month_payment),
                'payment_status': 'Paid' if month_payment >= me.amount else 'Partial' if month_payment > 0 else 'Unpaid'
            })

        return jsonify({
            'items': items,
            'current_page': page,
            'pages': pagination.pages,
            'total': pagination.total,
            'per_page': per_page,
            'summary': {
                'total_dues': float(total_dues),
                'total_paid': float(total_paid),
                'remaining_dues': float(total_dues - total_paid),
                'month': month,
                'year': year
            }
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@monthly_expenses_bp.route('/api/get/<int:item_id>')
@login_required
def get_monthly_expense(item_id):
    me = MonthlyExpense.query.get_or_404(item_id)
    return jsonify({
        'id': me.id,
        'name': me.name,
        'description': me.description or '',
        'amount': float(me.amount or 0),
        'due_date': me.due_date,
        'type': me.expense_type,
        'is_recurring': bool(me.is_recurring),
        'is_active': bool(me.is_active),
        'last_paid_date': me.last_paid_date.isoformat() if me.last_paid_date else None,
        'last_paid_amount': float(me.last_paid_amount or 0),
        'created_at': me.created_at.isoformat() if me.created_at else None,
        'updated_at': me.updated_at.isoformat() if me.updated_at else None,
    })

@monthly_expenses_bp.route('/api/save', methods=['POST'])
@login_required
def save_monthly_expense():
    try:
        data = request.get_json() or {}
    except Exception as e:
        return jsonify({'success': False, 'error': f'Invalid JSON: {str(e)}'}), 400

    # Validate
    required = ['name', 'amount', 'due_date', 'type']
    for field in required:
        if field not in data or data[field] in [None, '']:
            return jsonify({'success': False, 'error': f'Missing required field: {field}'}), 400

    # Parse and coerce
    try:
        amount = Decimal(str(data.get('amount', '0')))
        if amount <= 0:
            return jsonify({'success': False, 'error': 'Amount must be greater than zero'}), 400
    except Exception:
        return jsonify({'success': False, 'error': 'Invalid amount'}), 400

    try:
        due_date = int(data.get('due_date'))
        if due_date < 1 or due_date > 31:
            return jsonify({'success': False, 'error': 'Due date must be between 1 and 31'}), 400
    except Exception:
        return jsonify({'success': False, 'error': 'Invalid due date'}), 400

    try:
        with db.session.begin_nested():
            if data.get('id'):
                me = MonthlyExpense.query.get(data['id'])
                if not me:
                    return jsonify({'success': False, 'error': 'Monthly expense not found'}), 404
                me.name = data['name']
                me.description = data.get('description', '')
                me.amount = amount
                me.due_date = due_date
                me.expense_type = data.get('type', 'Other')
                # Legacy schema support
                me.category = me.expense_type
                me.is_recurring = bool(data.get('is_recurring', True))
                me.is_active = bool(data.get('is_active', True))
                message = 'Monthly expense updated'
            else:
                me = MonthlyExpense(
                    name=data['name'],
                    description=data.get('description', ''),
                    amount=amount,
                    due_date=due_date,
                    expense_type=data.get('type', 'Other'),
                    category=data.get('type', 'Other'),
                    is_recurring=bool(data.get('is_recurring', True)),
                    is_active=bool(data.get('is_active', True)),
                    user_id=current_user.id,
                )
                db.session.add(me)
                print(f"Adding new monthly expense for user ID: {current_user.id}")
                print(f"Monthly expense data: name={me.name}, amount={me.amount}, due_date={me.due_date}")
                message = 'Monthly expense created'
        db.session.flush()
        print(f"Session flushed, me.id = {me.id}")
        db.session.commit()  # Explicitly commit the transaction
        print("Database session committed.")
        print(f"Final me.id after commit: {me.id}")
        return jsonify({'success': True, 'id': me.id, 'message': message})
    except Exception as e:
        db.session.rollback()
        print(f"Error in save_monthly_expense: {e}")
        return jsonify({'success': False, 'error': f'Failed to save: {str(e)}'}), 400

@monthly_expenses_bp.route('/api/delete/<int:item_id>', methods=['DELETE'])
@admin_required
def delete_monthly_expense(item_id):
    try:
        with db.session.begin_nested():
            me = MonthlyExpense.query.get_or_404(item_id)
            # Delete associated payments and any account transactions referencing them
            for p in list(me.payments or []):
                AccountTransaction.query.filter_by(reference_type='monthly_expense_payment', reference_id=p.id).delete()
                db.session.delete(p)
            db.session.delete(me)
            db.session.commit()  # Explicitly commit the transaction

            # Log action
            log_action(
                action=f"DELETE Monthly Expense: {me.name}",
                module="Monthly Expenses",
                target_id=item_id,
                target_type="MonthlyExpense",
                details={"name": me.name, "amount": float(me.amount)}
            )

            return jsonify({'success': True, 'message': 'Monthly expense deleted'})
    except Exception as e:
        db.session.rollback()
        log_action(
            action=f"Failed to delete Monthly Expense",
            module="Monthly Expenses",
            target_id=item_id,
            target_type="MonthlyExpense",
            details={"error": str(e)}
        )
        return jsonify({'success': False, 'error': str(e)}), 400

@monthly_expenses_bp.route('/api/pay', methods=['POST'])
@cashier_or_admin_required
def pay_monthly_expense():
    try:
        data = request.get_json() or {}
    except Exception as e:
        return jsonify({'success': False, 'error': f'Invalid JSON: {str(e)}'}), 400

    # Validate
    for field in ['monthly_expense_id', 'amount', 'payment_date']:
        if field not in data:
            return jsonify({'success': False, 'error': f'Missing required field: {field}'}), 400

    me = MonthlyExpense.query.get(data['monthly_expense_id'])
    if not me:
        return jsonify({'success': False, 'error': 'Monthly expense not found'}), 404

    try:
        amount = Decimal(str(data.get('amount')))
        if amount <= 0:
            return jsonify({'success': False, 'error': 'Amount must be greater than zero'}), 400
    except Exception:
        return jsonify({'success': False, 'error': 'Invalid amount'}), 400
        
    # Check if payment already exists for this month
    try:
        payment_date = datetime.fromisoformat(str(data.get('payment_date')).replace('Z', '+00:00')) if 'T' in str(data.get('payment_date')) else datetime.strptime(str(data.get('payment_date')), '%Y-%m-%d')
        month_start = datetime(payment_date.year, payment_date.month, 1)
        if payment_date.month == 12:
            month_end = datetime(payment_date.year + 1, 1, 1) - timedelta(days=1)
        else:
            month_end = datetime(payment_date.year, payment_date.month + 1, 1) - timedelta(days=1)
            
        existing_payment = MonthlyExpensePayment.query.filter(
            MonthlyExpensePayment.monthly_expense_id == me.id,
            MonthlyExpensePayment.payment_date >= month_start,
            MonthlyExpensePayment.payment_date <= month_end
        ).first()
        
        if existing_payment and not data.get('force_payment', False):
            return jsonify({
                'success': False, 
                'error': f'Payment already recorded for {me.name} in {payment_date.strftime("%B %Y")}',
                'existing_payment': {
                    'id': existing_payment.id,
                    'date': existing_payment.payment_date.isoformat(),
                    'amount': float(existing_payment.amount)
                }
            }), 409
    except Exception as e:
        return jsonify({'success': False, 'error': f'Error checking existing payments: {str(e)}'}), 400

    # Parse date (accept ISO or YYYY-MM-DD)
    try:
        date_str = str(data.get('payment_date'))
        if 'T' in date_str:
            payment_date = datetime.fromisoformat(date_str.replace('Z', '+00:00'))
        else:
            payment_date = datetime.strptime(date_str, '%Y-%m-%d')
    except Exception:
        return jsonify({'success': False, 'error': 'Invalid payment_date'}), 400

    try:
        # Create the payment record for the specific month
        payment = MonthlyExpensePayment(
            monthly_expense_id=me.id,
            payment_date=payment_date,
            amount=amount,
            payment_method=data.get('payment_method', 'cash'),
            reference_number=data.get('reference_number', None),
            notes=data.get('notes', ''),
            user_id=current_user.id,
        )
        db.session.add(payment)
        db.session.flush() # Flush to get payment.id for AccountTransaction

        # Record an account transaction (cash_out)
        at = AccountTransaction(
            transaction_type='cash_out',
            amount=amount,
            description=f"Monthly expense payment: {me.name}",
            reference_type='monthly_expense_payment',
            reference_id=payment.id,
            transaction_date=payment_date,
            user_id=current_user.id,
        )
        db.session.add(at)
        
        # Update the last_paid fields on the monthly expense
        if me is not None:
            me.last_paid_date = payment_date
            me.last_paid_amount = amount
            # No need to db.session.add(me) if 'me' is already in the session and modified
            # The changes to 'me' will be committed when the outer transaction commits
        else:
            raise ValueError("Monthly expense object is None")

        db.session.commit() # This was commented out to fix the nested transaction issue.
        # The commit will happen at the end of the request context by Flask-SQLAlchemy

        # Log action
        log_action(
            action=f"Monthly Expense Payment: {me.name}",
            module="Monthly Expenses",
            target_id=payment.id,
            target_type="MonthlyExpensePayment",
            details={
                "expense_name": me.name,
                "paid_amount": float(payment.amount),
                "payment_date": payment.payment_date.isoformat()
            }
        )

        # flash('Payment added successfully!', 'success') # This line was commented out because flash is not imported
        return jsonify({'success': True, 'payment_id': payment.id, 'message': 'Payment recorded'})
    except Exception as e:
        db.session.rollback()
        log_action(
            action=f"Failed to record Monthly Expense Payment",
            module="Monthly Expenses",
            target_id=data.get('monthly_expense_id'),
            target_type="MonthlyExpensePayment",
            details={"error": str(e), "data": data}
        )
        return jsonify({'success': False, 'error': f'Failed to record payment: {str(e)}'}), 400
