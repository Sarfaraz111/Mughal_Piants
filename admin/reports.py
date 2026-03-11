from flask import Blueprint, render_template, request, jsonify, flash, redirect, url_for, session
from flask_login import login_required, current_user
from models import Sale, Purchase, Product, Customer, Supplier, SaleItem, PurchaseItem, AccountTransaction
from extensions import db
from .decorators import admin_required
from datetime import datetime, timezone, timedelta
from sqlalchemy import func, and_, or_

reports_bp = Blueprint('reports', __name__)

@reports_bp.route('/')
@admin_required
def index():
    
    return render_template('reports.html')

@reports_bp.route('/api/sales-report')
@login_required
def sales_report():
    
    # Get filter parameters
    start_date_str = request.args.get('start_date')
    end_date_str = request.args.get('end_date')
    customer_id = request.args.get('customer_id', type=int)
    product_id = request.args.get('product_id', type=int)
    
    # Default to last 30 days if no dates provided
    if not start_date_str or not end_date_str:
        end_date = datetime.now(timezone.utc).date()
        start_date = end_date - timedelta(days=29)
    else:
        start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
        end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
    
    # Build query
    query = Sale.query.filter(
        and_(
            func.date(Sale.sale_date) >= start_date,
            func.date(Sale.sale_date) <= end_date
        )
    )
    
    if customer_id:
        query = query.filter_by(customer_id=customer_id)
    
    sales = query.order_by(Sale.sale_date.desc()).all()
    
    # If product filter is applied, filter by sale items
    if product_id:
        sales = [sale for sale in sales if any(item.product_id == product_id for item in sale.sale_items)]
    
    # Calculate totals
    total_amount = sum(sale.total_amount for sale in sales)
    total_paid = sum(sale.paid_amount for sale in sales)
    total_outstanding = total_amount - total_paid
    
    # Prepare data
    results = []
    for sale in sales:
        results.append({
            'id': sale.id,
            'invoice_number': sale.invoice_number,
            'customer_name': sale.customer.name if sale.customer else 'Walk-in',
            'total_amount': float(sale.total_amount),
            'paid_amount': float(sale.paid_amount),
            'outstanding': float(sale.total_amount - sale.paid_amount),
            'payment_status': sale.payment_status,
            'sale_date': sale.sale_date.isoformat(),
            'user': sale.user.username
        })
    
    return jsonify({
        'sales': results,
        'summary': {
            'total_sales': len(sales),
            'total_amount': float(total_amount),
            'total_paid': float(total_paid),
            'total_outstanding': float(total_outstanding)
        }
    })

@reports_bp.route('/api/purchase-report')
@login_required
def purchase_report():
    
    # Get filter parameters
    start_date_str = request.args.get('start_date')
    end_date_str = request.args.get('end_date')
    supplier_id = request.args.get('supplier_id', type=int)
    product_id = request.args.get('product_id', type=int)
    
    # Default to last 30 days if no dates provided
    if not start_date_str or not end_date_str:
        end_date = datetime.now(timezone.utc).date()
        start_date = end_date - timedelta(days=29)
    else:
        start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
        end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
    
    # Build query
    query = Purchase.query.filter(
        and_(
            func.date(Purchase.purchase_date) >= start_date,
            func.date(Purchase.purchase_date) <= end_date
        )
    )
    
    if supplier_id:
        query = query.filter_by(supplier_id=supplier_id)
    
    purchases = query.order_by(Purchase.purchase_date.desc()).all()
    
    # If product filter is applied, filter by purchase items
    if product_id:
        purchases = [purchase for purchase in purchases if any(item.product_id == product_id for item in purchase.purchase_items)]
    
    # Calculate totals
    total_amount = sum(purchase.total_amount for purchase in purchases)
    total_paid = sum(purchase.paid_amount for purchase in purchases)
    total_outstanding = total_amount - total_paid
    
    # Prepare data
    results = []
    for purchase in purchases:
        results.append({
            'id': purchase.id,
            'invoice_number': purchase.invoice_number,
            'supplier_name': purchase.supplier.name if purchase.supplier else 'Unknown',
            'total_amount': float(purchase.total_amount),
            'paid_amount': float(purchase.paid_amount),
            'outstanding': float(purchase.total_amount - purchase.paid_amount),
            'payment_status': purchase.payment_status,
            'purchase_date': purchase.purchase_date.isoformat(),
            'user': purchase.user.username
        })
    
    return jsonify({
        'purchases': results,
        'summary': {
            'total_purchases': len(purchases),
            'total_amount': float(total_amount),
            'total_paid': float(total_paid),
            'total_outstanding': float(total_outstanding)
        }
    })

@reports_bp.route('/api/profit-loss-report')
@login_required
def profit_loss_report():
    try:
        
        # Get filter parameters
        start_date_str = request.args.get('start_date')
        end_date_str = request.args.get('end_date')
        
        # Default to current month if no dates provided
        if not start_date_str or not end_date_str:
            today = datetime.now(timezone.utc).date()
            start_date = today.replace(day=1)
            end_date = today
        else:
            try:
                start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
                end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
            except ValueError as e:
                return jsonify({'error': f'Invalid date format. Use YYYY-MM-DD format. Error: {str(e)}'}), 400
        
        # Validate date range
        if start_date > end_date:
            return jsonify({'error': 'Start date cannot be after end date'}), 400
        
        # Get sales data with cost calculation
        try:
            sales_query = db.session.query(
                SaleItem.product_id,
                Product.name,
                func.coalesce(func.sum(SaleItem.quantity), 0).label('total_sold'),
                func.coalesce(func.sum(SaleItem.total_price), 0).label('total_revenue'),
                func.coalesce(func.avg(Product.production_price), 0).label('avg_cost_price')
            ).outerjoin(
                Sale, SaleItem.sale_id == Sale.id
            ).outerjoin(
                Product, SaleItem.product_id == Product.id
            ).filter(
                and_(
                    func.date(Sale.sale_date) >= start_date,
                    func.date(Sale.sale_date) <= end_date
                )
            ).group_by(SaleItem.product_id, Product.name).all()
            
            # Calculate profit for each product
            product_profits = []
            total_revenue = 0.0
            total_cost = 0.0
            
            for item in sales_query:
                try:
                    revenue = float(item.total_revenue or 0)
                    cost = float(item.avg_cost_price or 0) * float(item.total_sold or 0)
                    profit = revenue - cost
                    profit_margin = (profit / revenue * 100) if revenue > 0 else 0
                    
                    product_profits.append({
                        'product_name': item.name or 'Unknown Product',
                        'quantity_sold': int(item.total_sold or 0),
                        'revenue': revenue,
                        'cost': cost,
                        'profit': profit,
                        'profit_margin': profit_margin
                    })
                    
                    total_revenue += revenue
                    total_cost += cost
                except Exception as e:
                    print(f"Error processing product: {str(e)}")
                    continue
            
            # Get total sales and purchases for the period
            total_sales = db.session.query(func.coalesce(func.sum(Sale.total_amount), 0)).filter(
                and_(
                    func.date(Sale.sale_date) >= start_date,
                    func.date(Sale.sale_date) <= end_date
                )
            ).scalar() or 0.0
            
            total_purchases = db.session.query(func.coalesce(func.sum(Purchase.total_amount), 0)).filter(
                and_(
                    func.date(Purchase.purchase_date) >= start_date,
                    func.date(Purchase.purchase_date) <= end_date
                )
            ).scalar() or 0.0

            # Get expenses
            from models import Expense, MonthlyExpensePayment
            expenses_sum = db.session.query(func.coalesce(func.sum(Expense.amount), 0)).filter(
                and_(
                    func.date(Expense.expense_date) >= start_date,
                    func.date(Expense.expense_date) <= end_date
                )
            ).scalar() or 0.0

            monthly_payments_sum = db.session.query(func.coalesce(func.sum(MonthlyExpensePayment.amount), 0)).filter(
                and_(
                    func.date(MonthlyExpensePayment.payment_date) >= start_date,
                    func.date(MonthlyExpensePayment.payment_date) <= end_date
                )
            ).scalar() or 0.0

            total_expenses = float(expenses_sum) + float(monthly_payments_sum)
            
            # Calculate gross and net profit
            gross_profit = total_revenue - total_cost
            net_profit = gross_profit - total_expenses
            
            return jsonify({
                'period': {
                    'start_date': start_date.isoformat(),
                    'end_date': end_date.isoformat()
                },
                'summary': {
                    'total_revenue': float(total_sales or 0),
                    'total_cost_of_goods': float(total_cost or 0),
                    'total_expenses': total_expenses,
                    'total_purchases': float(total_purchases or 0),
                    'gross_profit': float(gross_profit or 0),
                    'net_profit': float(net_profit or 0),
                    'profit_margin': (float(gross_profit) / float(total_sales) * 100) if total_sales and float(total_sales) > 0 else 0.0
                },
                'product_wise_profit': product_profits
            })
            
        except Exception as e:
            print(f"Database error in profit_loss_report: {str(e)}")
            return jsonify({
                'error': 'Error generating profit report',
                'details': str(e)
            }), 500
            
    except Exception as e:
        print(f"Unexpected error in profit_loss_report: {str(e)}")
        return jsonify({
            'error': 'An unexpected error occurred',
            'details': str(e)
        }), 500

@reports_bp.route('/api/inventory-report')
@login_required
def inventory_report():
    try:
        # Get all active products with their current stock
        products = Product.query.filter_by(is_active=True).all()
        
        inventory_data = []
        total_stock_value = 0
        low_stock_count = 0
        
        for product in products:
            try:
                # Safely handle product data
                production_price = float(product.production_price or 0)
                stock_quantity = float(product.stock_quantity or 0)
                selling_price = float(product.selling_price or 0)
                min_stock_level = float(product.min_stock_level or 0)
                
                stock_value = production_price * stock_quantity
                is_low_stock = stock_quantity <= min_stock_level
                
                if is_low_stock:
                    low_stock_count += 1
                
                inventory_data.append({
                    'id': product.id,
                    'name': product.name or 'Unknown',
                    'sku': product.sku or 'N/A',
                    'current_stock': stock_quantity,
                    'min_stock_level': min_stock_level,
                    'cost_price': production_price,
                    'selling_price': selling_price,
                    'stock_value': stock_value,
                    'is_low_stock': is_low_stock,
                    'unit': product.unit or 'unit'
                })
                
                total_stock_value += stock_value
                
            except Exception as e:
                print(f"Error processing product {product.id}: {str(e)}")
                continue
        
        return jsonify({
            'inventory': inventory_data,
            'summary': {
                'total_products': len(products),
                'total_stock_value': total_stock_value,
                'low_stock_items': low_stock_count
            }
        })
        
    except Exception as e:
        print(f"Error in inventory_report: {str(e)}")
        return jsonify({
            'error': 'Error loading inventory report',
            'details': str(e)
        }), 500

@reports_bp.route('/api/top-selling-products')
@login_required
def top_selling_products():
    
    # Get date range (default last 30 days)
    start_date_str = request.args.get('start_date')
    end_date_str = request.args.get('end_date')
    limit = request.args.get('limit', 10, type=int)
    
    if not start_date_str or not end_date_str:
        end_date = datetime.now(timezone.utc).date()
        start_date = end_date - timedelta(days=29)
    else:
        start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
        end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
    
    # Query top selling products
    top_products = db.session.query(
        Product.name,
        Product.sku,
        func.sum(SaleItem.quantity).label('total_sold'),
        func.sum(SaleItem.total_price).label('total_revenue')
    ).join(
        SaleItem, Product.id == SaleItem.product_id
    ).join(
        Sale, SaleItem.sale_id == Sale.id
    ).filter(
        and_(
            func.date(Sale.sale_date) >= start_date,
            func.date(Sale.sale_date) <= end_date
        )
    ).group_by(
        Product.id, Product.name, Product.sku
    ).order_by(
        func.sum(SaleItem.quantity).desc()
    ).limit(limit).all()
    
    results = []
    for product in top_products:
        results.append({
            'name': product.name,
            'sku': product.sku,
            'quantity_sold': product.total_sold,
            'revenue': float(product.total_revenue)
        })
    
    return jsonify(results)
