from datetime import date, timedelta
from collections import Counter
from flask import Blueprint, render_template
from flask_login import login_required, current_user
from sqlalchemy import func, case
from models import Product, Notification

dashboard_bp = Blueprint('dashboard', __name__)


def build_reminder(product):
    days = product.days_remaining
    if days is None:
        return None
    if days == 0:
        return f"Warranty expires today for {product.product_name}."
    if days == 1:
        return f"Warranty expires tomorrow for {product.product_name}."
    if days in (7, 15, 30):
        return f"Warranty expires in {days} days for {product.product_name}."
    return None


@dashboard_bp.route('/dashboard')
@login_required
def index():
    products = Product.query.filter_by(user_id=current_user.id).all()

    total = len(products)
    active = sum(1 for product in products if product.warranty_status == 'active')
    expiring_soon = sum(1 for product in products if product.warranty_status == 'expiring_soon')
    expired = sum(1 for product in products if product.warranty_status == 'expired')
    unknown = sum(1 for product in products if product.warranty_status == 'unknown')

    upcoming = sorted(
        [
            product for product in products
            if product.days_remaining is not None and 0 <= product.days_remaining <= 30
        ],
        key=lambda product: product.days_remaining
    )[:5]

    reminders = []
    for product in products:
        message = build_reminder(product)
        if message:
            reminders.append({
                'product': product,
                'message': message,
                'days': product.days_remaining,
            })

    category_counts = Counter(product.category for product in products if product.category)
    recent_notifications = Notification.query.filter_by(user_id=current_user.id).order_by(Notification.created_at.desc()).limit(5).all()

    return render_template(
        'dashboard/index.html',
        total=total,
        active=active,
        expiring_soon=expiring_soon,
        expired=expired,
        unknown=unknown,
        upcoming=upcoming,
        reminders=reminders,
        category_counts=category_counts,
        recent_notifications=recent_notifications,
    )
