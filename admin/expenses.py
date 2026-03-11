from flask import Blueprint, render_template, request, jsonify, flash, redirect, url_for, session
from flask_login import login_required, current_user
from models import Expense, AccountTransaction
from extensions import db
from .decorators import cashier_or_admin_required
from datetime import datetime, timezone, timedelta
from sqlalchemy import or_
from werkzeug.exceptions import NotFound, InternalServerError

expenses_bp = Blueprint('expenses', __name__)

@expenses_bp.errorhandler(NotFound)
def handle_not_found(e):
    return jsonify({"error": "Expense not found", "code": 404}), 404

@expenses_bp.errorhandler(InternalServerError)
def handle_internal_server_error(e):
    db.session.rollback()
    return jsonify({"error": "Internal server error", "code": 500}), 500

@expenses_bp.route('/')
@cashier_or_admin_required
def index():
    
    # Get recent expenses
    expenses = Expense.query.order_by(Expense.expense_date.desc()).limit(50).all()
    return render_template('expenses.html', expenses=expenses)

@expenses_bp.route('/api/categories')
@login_required
def get_expense_categories():
    """Get all expense categories"""
    
    try:
        # Get unique expense types from existing expenses
        expense_types = db.session.query(
            Expense.expense_type.distinct().label('name')
        ).filter(Expense.expense_type.isnot(None)).all()
        
        # Convert to list of dictionaries
        categories = [{'name': t[0]} for t in expense_types if t[0]]
        
        # Add default categories if none exist
        if not categories:
            categories = [
                {'name': 'Office Supplies'},
                {'name': 'Utilities'},
                {'name': 'Rent'},
                {'name': 'Salaries'},
                {'name': 'Maintenance'},
                {'name': 'Marketing'},
                {'name': 'Travel'},
                {'name': 'Other'}
            ]
        
        return jsonify(categories)
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@expenses_bp.route('/api/expenses')
@login_required
def get_expenses():
    
    try:
        page = request.args.get('page', 1, type=int)
        per_page = 20
        category = request.args.get('category', '')
        date_from = request.args.get('date_from', '')
        date_to = request.args.get('date_to', '')
        search = request.args.get('search', '')
        
        # Build query
        query = Expense.query
        
        # Apply filters only if explicitly provided
        if date_from:
            query = query.filter(Expense.expense_date >= datetime.fromisoformat(date_from.replace('T', ' ')))
            
        if date_to:
            # Add 1 day to include the entire end date
            end_date = datetime.fromisoformat(date_to.replace('T', ' ')) + timedelta(days=1)
            query = query.filter(Expense.expense_date <= end_date)
            
        if search:
            query = query.filter(
                or_(
                    Expense.expense_number.ilike(f'%{search}%'),
                    Expense.description.ilike(f'%{search}%')
                )
            )
            
        # Order by date descending
        query = query.order_by(Expense.expense_date.desc())
        
        # Paginate
        pagination = query.paginate(page=page, per_page=per_page, error_out=False)
        
        expenses = []
        for expense in pagination.items:
            expenses.append({
                'id': expense.id,
                'expense_number': expense.expense_number,
                'expense_type': expense.expense_type,
                'description': expense.description,
                'amount': float(expense.amount),
                'expense_date': expense.expense_date.isoformat(),
                'user': expense.user.username if expense.user else 'Unknown',
                'payment_method': expense.payment_method,
                'reference_number': expense.reference_number or ''
            })
        
        return jsonify({
            'expenses': expenses,
            'current_page': page,
            'pages': pagination.pages,
            'total': pagination.total,
            'per_page': per_page
        })
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@expenses_bp.route('/new')
@cashier_or_admin_required
def new_expense():
    
    # Generate next expense number
    last_expense = Expense.query.order_by(Expense.id.desc()).first()
    if last_expense:
        try:
            last_num = int(last_expense.expense_number[3:])  # Extract number part after 'EXP'
            expense_number = f'EXP{last_num + 1:06d}'
        except (ValueError, IndexError):
            expense_number = 'EXP000001'
    else:
        expense_number = 'EXP000001'
    
    return render_template('expenses.html', expense_number=expense_number, new_expense=True)

@expenses_bp.route('/api/save', methods=['POST'])
@login_required
def save_expense():
    
    try:
        # Get JSON data with proper error handling
        if not request.is_json:
            return jsonify({'success': False, 'error': 'Request must be JSON'}), 400
            
        data = request.get_json()
        
        # Debug log the received data
        print("Received expense data:", data)
        
        # Validate required fields
        required_fields = ['description', 'amount', 'expense_date', 'category']
        for field in required_fields:
            if field not in data or not data[field]:
                return jsonify({'success': False, 'error': f'Missing required field: {field}'}), 400
        
        # Convert amount to float
        try:
            amount = float(data['amount'])
            if amount <= 0:
                raise ValueError('Amount must be greater than zero')
        except (ValueError, TypeError) as e:
            print(f"Amount conversion error: {e}")
            return jsonify({'success': False, 'error': 'Invalid amount'}), 400
        
        # Parse date
        try:
            # Handle both ISO format and YYYY-MM-DD
            date_str = data['expense_date']
            if 'T' in date_str:
                expense_date = datetime.fromisoformat(date_str.replace('Z', '+00:00'))
            else:
                expense_date = datetime.strptime(date_str, '%Y-%m-%d')
        except (ValueError, TypeError) as e:
            print(f"Date parsing error: {e}")
            return jsonify({'success': False, 'error': f'Invalid date format: {data["expense_date"]}'}), 400
        
        # Create or update expense
        if data.get('id'):
            # Update existing expense
            expense = Expense.query.get(data['id'])
            if not expense:
                return jsonify({'success': False, 'error': 'Expense not found'}), 404
                
            if expense.user_id != current_user.id:
                return jsonify({'success': False, 'error': 'Unauthorized'}), 403
                
            expense.description = data['description']
            expense.amount = amount
            expense.expense_date = expense_date
            expense.notes = data.get('notes', '')
            expense.expense_type = data.get('category', 'Other')
            expense.payment_method = data.get('payment_method', 'cash')
            message = 'Expense updated successfully'
            
        else:
            # Create new expense
            # Generate expense number
            last_expense = Expense.query.order_by(Expense.id.desc()).first()
            if last_expense:
                try:
                    last_num = int(last_expense.expense_number[3:])  # Extract number part after 'EXP'
                    expense_number = f'EXP{last_num + 1:06d}'
                except (ValueError, IndexError) as e:
                    print(f"Expense number generation error: {e}")
                    expense_number = 'EXP000001'
            else:
                expense_number = 'EXP000001'
            
            # Get the category, default to 'Other' if not provided
            category = data.get('category', 'Other')
            
            # Create the expense with all required fields
            expense = Expense(
                expense_number=expense_number,
                description=data.get('description', ''),  # Ensure description is not None
                amount=amount,
                expense_date=expense_date,
                notes=data.get('notes', ''),
                user_id=current_user.id,
                expense_type=category,  # This is the category field
                payment_method=data.get('payment_method', 'cash'),
                reference_number=data.get('reference_number', None)  # Add reference number if provided
            )
            db.session.add(expense)
            message = 'Expense saved successfully'

        db.session.commit()
        
        return jsonify({
            'success': True, 
            'expense_id': expense.id,
            'expense_number': expense.expense_number,
            'message': message
        })
        
    except Exception as e:
        db.session.rollback()
        import traceback
        print("Error in save_expense:")
        traceback.print_exc()
        return jsonify({
            'success': False,
            'error': str(e),
            'traceback': traceback.format_exc()
        }), 400

@expenses_bp.route('/api/delete/<int:expense_id>', methods=['DELETE'])
@login_required
def delete_expense(expense_id):
    if current_user.role != 'admin':
        return jsonify({'error': 'Unauthorized'}), 401

    try:
        expense = Expense.query.get_or_404(expense_id)
        
        # Find and delete the associated account transaction
        AccountTransaction.query.filter_by(reference_type='expense', reference_id=expense.id).delete()
        
        db.session.delete(expense)
        db.session.commit()
        
        return jsonify({'success': True, 'message': 'Expense deleted successfully'})
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500

@expenses_bp.route('/api/get-expense/<int:expense_id>')
@login_required
def get_expense(expense_id):
    
    try:
        expense = Expense.query.get_or_404(expense_id)
        
        return jsonify({
            'id': expense.id,
            'expense_number': expense.expense_number,
            'expense_type': expense.expense_type,
            'amount': float(expense.amount),
            'description': expense.description,
            'payment_method': expense.payment_method,
            'reference_number': expense.reference_number,
            'expense_date': expense.expense_date.isoformat(),
            'created_at': expense.created_at.isoformat() if expense.created_at else None
        })
    except NotFound:
        return jsonify({'error': 'Expense not found'}), 404
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@expenses_bp.route('/api/expense-types')
@login_required
def get_expense_types():
    
    expense_types = [
        'Office Supplies',
        'Utilities',
        'Rent',
        'Transportation',
        'Marketing',
        'Maintenance',
        'Salaries',
        'Insurance',
        'Taxes',
        'Other'
    ]
    
    return jsonify(expense_types)

@expenses_bp.route('/receipt/<int:expense_id>')
@login_required
def expense_receipt(expense_id):
    
    expense = Expense.query.get_or_404(expense_id)
    format_type = request.args.get('format', 'thermal')  # default to thermal

    if format_type == 'a4':
        return render_template('expense_receipt_a4.html', expense=expense)
    else:
        return render_template('expense_receipt.html', expense=expense)
