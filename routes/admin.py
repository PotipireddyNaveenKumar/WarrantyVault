from flask import Blueprint, render_template, redirect, url_for, flash, request, abort
from flask_login import login_required, current_user
from sqlalchemy import func, or_
from extensions import db
from models import User, Product, ServiceHistory, Notification, VendorReview
from services.ai import compute_vendor_performance
from utils.security import role_required

admin_bp = Blueprint('admin', __name__, url_prefix='/admin')


@admin_bp.route('/dashboard')
@login_required
@role_required('admin')
def dashboard():
    total_users = User.query.count()
    total_customers = User.query.filter_by(role='customer').count()
    total_vendors = User.query.filter_by(role='vendor').count()
    approved_vendors_count = User.query.filter_by(role='vendor', is_vendor_approved=True).count()
    pending_vendors_count = User.query.filter_by(role='vendor', is_vendor_approved=False).count()

    vendors = User.query.filter_by(role='vendor').order_by(User.created_at.desc()).all()
    customers = User.query.filter_by(role='customer').order_by(User.created_at.desc()).limit(50).all()
    vendor_scores = {
        v.id: compute_vendor_performance(v.id)
        for v in vendors
        if v.is_vendor_approved
    }

    role_chart_data = {
        'labels': ['Customers', 'Approved Vendors', 'Pending Vendors'],
        'values': [total_customers, approved_vendors_count, pending_vendors_count],
    }

    category_rows = (
        db.session.query(Product.category, func.count(Product.id))
        .group_by(Product.category)
        .order_by(func.count(Product.id).desc())
        .all()
    )
    category_chart_data = {
        'labels': [row[0] or 'Uncategorized' for row in category_rows],
        'values': [int(row[1]) for row in category_rows],
    }

    return render_template(
        'admin/dashboard.html',
        total_users=total_users,
        total_customers=total_customers,
        total_vendors=total_vendors,
        approved_vendors_count=approved_vendors_count,
        pending_vendors_count=pending_vendors_count,
        vendors=vendors,
        vendor_scores=vendor_scores,
        customers=customers,
        role_chart_data=role_chart_data,
        category_chart_data=category_chart_data,
    )


@admin_bp.route('/vendors/<int:vendor_id>')
@login_required
@role_required('admin')
def vendor_detail(vendor_id):
    vendor = db.session.get(User, vendor_id)
    if not vendor or vendor.role != 'vendor':
        abort(404)

    vendor_products = (
        Product.query.filter_by(vendor_id=vendor.id)
        .order_by(Product.created_at.desc())
        .all()
    )
    product_ids = [p.id for p in vendor_products]
    customer_ids = {p.user_id for p in vendor_products if p.user_id is not None}
    customer_count = len(customer_ids)
    customers_map = (
        {c.id: c for c in User.query.filter(User.id.in_(customer_ids)).all()}
        if customer_ids
        else {}
    )

    if product_ids:
        vendor_services = (
            ServiceHistory.query.filter(
                or_(
                    ServiceHistory.vendor_id == vendor.id,
                    ServiceHistory.product_id.in_(product_ids),
                )
            )
            .order_by(ServiceHistory.service_date.desc())
            .all()
        )
    else:
        vendor_services = (
            ServiceHistory.query.filter_by(vendor_id=vendor.id)
            .order_by(ServiceHistory.service_date.desc())
            .all()
        )

    vendor_reviews = (
        VendorReview.query.filter_by(vendor_id=vendor.id)
        .order_by(VendorReview.created_at.desc())
        .all()
    )
    performance = compute_vendor_performance(vendor.id)

    return render_template(
        'admin/vendor_detail.html',
        vendor=vendor,
        customer_count=customer_count,
        customers_map=customers_map,
        vendor_products=vendor_products,
        vendor_services=vendor_services,
        vendor_reviews=vendor_reviews,
        performance=performance,
    )


@admin_bp.route('/vendor/<int:vendor_id>/approve', methods=['POST'])
@login_required
@role_required('admin')
def approve_vendor(vendor_id):
    vendor = db.session.get(User, vendor_id)
    if not vendor or vendor.role != 'vendor':
        flash('Vendor not found.', 'danger')
        return redirect(url_for('admin.dashboard'))

    vendor.is_vendor_approved = True
    db.session.commit()

    # Send notification
    notif = Notification(
        user_id=vendor.id,
        title='Vendor Account Approved!',
        message='Your vendor account has been approved by the administrator. You can now access the vendor portal and register sales.',
        notification_type='success'
    )
    db.session.add(notif)
    db.session.commit()

    flash(f'Vendor "{vendor.business_name or vendor.name}" has been approved successfully.', 'success')
    return redirect(url_for('admin.dashboard'))


@admin_bp.route('/vendor/<int:vendor_id>/reject', methods=['POST'])
@login_required
@role_required('admin')
def reject_vendor(vendor_id):
    vendor = db.session.get(User, vendor_id)
    if not vendor or vendor.role != 'vendor':
        flash('Vendor not found.', 'danger')
        return redirect(url_for('admin.dashboard'))

    vendor.is_vendor_approved = False
    db.session.commit()

    notif = Notification(
        user_id=vendor.id,
        title='Vendor Account Status Update',
        message='Your vendor account approval status was revoked or rejected by the administrator.',
        notification_type='warning'
    )
    db.session.add(notif)
    db.session.commit()

    flash(f'Vendor "{vendor.business_name or vendor.name}" approval has been rejected/revoked.', 'warning')
    return redirect(url_for('admin.dashboard'))
