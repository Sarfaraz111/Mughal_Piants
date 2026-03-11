from flask import Blueprint, render_template, redirect, url_for, jsonify
from flask_login import login_required, current_user
from models import Product, Sale, Purchase, Customer, Supplier, AccountTransaction
from extensions import db
from datetime import datetime, timezone
from sqlalchemy import func, and_

admin_bp = Blueprint('admin', __name__)

@admin_bp.route('/')
@login_required
def dashboard():
    
    # Get dashboard statistics
    today = datetime.now(timezone.utc).date()
    
    # Daily sales
    daily_sales = db.session.query(func.sum(Sale.total_amount)).filter(
        func.date(Sale.sale_date) == today
    ).scalar() or 0
    
    # Daily purchases
    daily_purchases = db.session.query(func.sum(Purchase.total_amount)).filter(
        func.date(Purchase.purchase_date) == today
    ).scalar() or 0
    
    # Net profit (simplified calculation)
    net_profit = daily_sales - daily_purchases
    
    # Low stock products - using direct column comparison
    low_stock_products = db.session.query(Product).filter(
        Product.in_stock <= Product._min_stock_level,
        Product.is_active == True
    ).count()
    
    # Recent transactions
    recent_sales = Sale.query.order_by(Sale.sale_date.desc()).limit(5).all()
    recent_purchases = Purchase.query.order_by(Purchase.purchase_date.desc()).limit(5).all()
    
    # Customer and supplier due amounts
    customers_due = db.session.query(func.sum(Customer.balance)).filter(Customer.balance > 0).scalar() or 0
    suppliers_due = db.session.query(func.sum(Supplier.balance)).filter(Supplier.balance > 0).scalar() or 0
    
    return render_template('dashboard.html', 
                         daily_sales=daily_sales,
                         daily_purchases=daily_purchases,
                         net_profit=net_profit,
                         low_stock_products=low_stock_products,
                         recent_sales=recent_sales,
                         recent_purchases=recent_purchases,
                         customers_due=customers_due,
                         suppliers_due=suppliers_due)

@admin_bp.route('/api/dashboard-data')
@login_required
def dashboard_data():
    
    # Get sales data for the last 7 days
    from datetime import timedelta
    end_date = datetime.now(timezone.utc).date()
    start_date = end_date - timedelta(days=6)
    
    sales_data = []
    for i in range(7):
        current_date = start_date + timedelta(days=i)
        daily_total = db.session.query(func.sum(Sale.total_amount)).filter(
            func.date(Sale.sale_date) == current_date
        ).scalar() or 0
        sales_data.append({
            'date': current_date.strftime('%Y-%m-%d'),
            'amount': float(daily_total)
        })
    
    return jsonify({'sales_chart': sales_data})
