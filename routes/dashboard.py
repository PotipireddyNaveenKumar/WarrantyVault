from datetime import date, timedelta
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit, quote_plus
from flask import Blueprint, render_template, request, jsonify, redirect, url_for, flash, abort, current_app, send_from_directory
from flask_login import login_required, current_user
from sqlalchemy import func, case, or_
from extensions import db
from models import User, Product, Notification, ServiceHistory, VendorReview
from routes.products import save_uploaded_file, resolve_secure_path

ALLOWED_REVIEW_IMAGE_EXTENSIONS = {'png', 'jpg', 'jpeg', 'webp'}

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
    if current_user.role == 'vendor':
        if not current_user.is_vendor_approved:
            return redirect(url_for('auth.vendor_pending'))
        return redirect(url_for('vendor.dashboard'))
    if current_user.role == 'admin':
        return redirect(url_for('admin.dashboard'))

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


@dashboard_bp.route('/vendors/search')
@login_required
def search_vendors():
    """Search approved vendors/repair shops by business name or contact name."""
    query = (request.args.get('q') or '').strip()
    if not query:
        return jsonify([])

    pattern = f'%{query}%'
    vendors = (
        User.query.filter(
            User.role == 'vendor',
            User.is_vendor_approved.is_(True),
            or_(
                User.business_name.ilike(pattern),
                User.name.ilike(pattern),
            ),
        )
        .order_by(User.business_name.asc(), User.name.asc())
        .limit(25)
        .all()
    )

    results = []
    for vendor in vendors:
        safe_maps_url = None
        if vendor.maps_url:
            parsed = urlsplit(vendor.maps_url.strip())
            if parsed.scheme in ('http', 'https') and parsed.netloc:
                safe_maps_url = vendor.maps_url.strip()

        results.append({
            'id': vendor.id,
            'business_name': vendor.business_name or '',
            'name': vendor.name or '',
            'phone': vendor.phone or '',
            'address': vendor.address or '',
            'maps_url': safe_maps_url or '',
            'latitude': vendor.latitude,
            'longitude': vendor.longitude,
            'service_categories': vendor.service_categories or '',
            'offers_doorstep': bool(vendor.offers_doorstep),
            'accepts_out_of_warranty': bool(vendor.accepts_out_of_warranty),
        })

    return jsonify(results)


@dashboard_bp.route('/shops')
@login_required
def shops():
    """Public-to-members Shop & Repair Marketplace listing approved vendors only."""
    q = (request.args.get('q') or '').strip()
    doorstep_only = request.args.get('doorstep') == '1'
    out_of_warranty_only = request.args.get('out_of_warranty') == '1'

    query = User.query.filter(
        User.role == 'vendor',
        User.is_vendor_approved.is_(True),
    )

    if q:
        pattern = f'%{q}%'
        query = query.filter(
            or_(
                User.business_name.ilike(pattern),
                User.name.ilike(pattern),
                User.address.ilike(pattern),
                User.service_categories.ilike(pattern),
            )
        )

    if doorstep_only:
        query = query.filter(User.offers_doorstep.is_(True))

    if out_of_warranty_only:
        query = query.filter(User.accepts_out_of_warranty.is_(True))

    vendors = query.order_by(User.business_name.asc(), User.name.asc()).all()

    rating_rows = (
        db.session.query(
            VendorReview.vendor_id,
            func.avg(VendorReview.rating),
            func.count(VendorReview.id),
        )
        .group_by(VendorReview.vendor_id)
        .all()
    )
    rating_map = {
        vid: (round(float(avg_val), 1) if avg_val is not None else None, int(cnt))
        for vid, avg_val, cnt in rating_rows
    }

    shop_cards = []
    for vendor in vendors:
        directions_url = None
        if vendor.maps_url:
            parsed = urlsplit(vendor.maps_url.strip())
            if parsed.scheme in ('http', 'https') and parsed.netloc:
                directions_url = vendor.maps_url.strip()
        if not directions_url and vendor.latitude is not None and vendor.longitude is not None:
            directions_url = f"https://www.google.com/maps?q={vendor.latitude},{vendor.longitude}"
        if not directions_url and vendor.address:
            directions_url = f"https://www.google.com/maps/search/?api=1&query={quote_plus(vendor.address)}"

        cats = [c.strip() for c in (vendor.service_categories or '').split(',') if c.strip()]
        avg_rating, review_count = rating_map.get(vendor.id, (None, 0))

        shop_cards.append({
            'id': vendor.id,
            'business_name': vendor.business_name or vendor.name,
            'name': vendor.name,
            'phone': vendor.phone or '',
            'address': vendor.address or '',
            'categories': cats,
            'offers_doorstep': bool(vendor.offers_doorstep),
            'accepts_out_of_warranty': bool(vendor.accepts_out_of_warranty),
            'directions_url': directions_url,
            'avg_rating': avg_rating,
            'review_count': review_count,
        })

    user_products = (
        Product.query.filter_by(user_id=current_user.id)
        .order_by(Product.created_at.desc())
        .all()
    )

    return render_template(
        'shops/index.html',
        shops=shop_cards,
        q=q,
        doorstep=doorstep_only,
        out_of_warranty=out_of_warranty_only,
        user_products=user_products,
    )


def _build_vendor_directions_url(vendor):
    if vendor.maps_url:
        parsed = urlsplit(vendor.maps_url.strip())
        if parsed.scheme in ('http', 'https') and parsed.netloc:
            return vendor.maps_url.strip()
    if vendor.latitude is not None and vendor.longitude is not None:
        return f"https://www.google.com/maps?q={vendor.latitude},{vendor.longitude}"
    if vendor.address:
        return f"https://www.google.com/maps/search/?api=1&query={quote_plus(vendor.address)}"
    return None


@dashboard_bp.route('/shops/<int:vendor_id>/reviews', methods=['GET', 'POST'])
@login_required
def shop_reviews(vendor_id):
    """Display approved vendor reviews and handle customer review submissions."""
    vendor = User.query.filter_by(id=vendor_id, role='vendor', is_vendor_approved=True).first()
    if not vendor:
        abort(404)

    if request.method == 'POST':
        raw_rating = (request.form.get('rating') or '').strip()
        try:
            rating = int(raw_rating)
            if rating < 1 or rating > 5:
                raise ValueError
        except (ValueError, TypeError):
            flash('Please select a rating between 1 and 5 stars.', 'danger')
            return redirect(url_for('dashboard.shop_reviews', vendor_id=vendor.id))

        comment = (request.form.get('comment') or '').strip() or None

        service_id = None
        raw_service_id = (request.form.get('service_id') or '').strip()
        if raw_service_id:
            try:
                sid = int(raw_service_id)
                svc = db.session.get(ServiceHistory, sid)
                if svc and svc.product and svc.product.user_id == current_user.id:
                    service_id = svc.id
            except (ValueError, TypeError):
                pass

        img_file = request.files.get('image') or request.files.get('review_image')
        saved_image = None
        if img_file and img_file.filename:
            saved_image = save_uploaded_file(
                img_file,
                current_app.config['UPLOAD_FOLDER'],
                allowed_extensions=ALLOWED_REVIEW_IMAGE_EXTENSIONS,
            )
            if saved_image is False:
                flash('Invalid review photo. Allowed formats: JPG, PNG, WEBP.', 'danger')
                return redirect(url_for('dashboard.shop_reviews', vendor_id=vendor.id))

        review = VendorReview(
            vendor_id=vendor.id,
            customer_id=current_user.id,
            service_id=service_id,
            rating=rating,
            comment=comment,
            image_path=saved_image,
        )
        db.session.add(review)
        db.session.commit()
        flash('Your review has been submitted.', 'success')
        return redirect(url_for('dashboard.shop_reviews', vendor_id=vendor.id))

    reviews = (
        VendorReview.query
        .filter_by(vendor_id=vendor.id)
        .order_by(VendorReview.created_at.desc())
        .all()
    )
    review_count = len(reviews)
    avg_rating = round(sum(r.rating for r in reviews) / review_count, 1) if review_count else None

    shop = {
        'id': vendor.id,
        'business_name': vendor.business_name or vendor.name,
        'name': vendor.name,
        'phone': vendor.phone or '',
        'address': vendor.address or '',
        'categories': [c.strip() for c in (vendor.service_categories or '').split(',') if c.strip()],
        'offers_doorstep': bool(vendor.offers_doorstep),
        'accepts_out_of_warranty': bool(vendor.accepts_out_of_warranty),
        'directions_url': _build_vendor_directions_url(vendor),
    }

    return render_template(
        'shops/reviews.html',
        shop=shop,
        reviews=reviews,
        avg_rating=avg_rating,
        review_count=review_count,
    )


@dashboard_bp.route('/reviews/<int:review_id>/image')
@login_required
def review_image(review_id):
    """Serve uploaded review photo safely via send_from_directory."""
    review = db.session.get(VendorReview, review_id)
    if not review or not review.image_path:
        abort(404)

    vendor = review.vendor
    if not vendor or (
        not vendor.is_vendor_approved
        and current_user.id not in (review.customer_id, review.vendor_id)
        and current_user.role != 'admin'
    ):
        abort(403)

    upload_dir = Path(current_app.config['UPLOAD_FOLDER'])
    try:
        resolved_file = resolve_secure_path(upload_dir, review.image_path)
    except (ValueError, PermissionError):
        abort(403)

    if not resolved_file.is_file():
        abort(404)

    response = send_from_directory(str(upload_dir), resolved_file.name, as_attachment=False)
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response
