from datetime import datetime, timezone
from flask import Blueprint, render_template, redirect, url_for, flash, request, abort, current_app
from flask_login import login_required, current_user
from extensions import db
from models import User, Product, ServiceHistory, Notification, VendorReview
from routes.products import save_uploaded_file, delete_uploaded_file, ALLOWED_DOC_EXTENSIONS
from services.ai import check_warranty_anomalies, detect_repeat_failures, classify_service_records, compute_vendor_performance
from utils.security import role_required, vendor_approved_required
from utils.validation import parse_iso_date, parse_finite_float

vendor_bp = Blueprint('vendor', __name__, url_prefix='/vendor')


@vendor_bp.route('/dashboard')
@login_required
@role_required('vendor')
@vendor_approved_required
def dashboard():
    search_query = request.args.get('q', '').strip()
    status_filter = request.args.get('status', '').strip()
    category_filter = request.args.get('category', '').strip()

    query = Product.query.filter_by(vendor_id=current_user.id)

    if search_query:
        like_term = f"%{search_query}%"
        query = query.filter(
            db.or_(
                Product.product_name.ilike(like_term),
                Product.brand.ilike(like_term),
                Product.serial_number.ilike(like_term),
                Product.invoice_number.ilike(like_term)
            )
        )

    if category_filter:
        query = query.filter(Product.category == category_filter)

    products = query.order_by(Product.created_at.desc()).all()

    # Filter by warranty status if requested
    if status_filter:
        products = [p for p in products if p.warranty_status == status_filter]

    total_registered = Product.query.filter_by(vendor_id=current_user.id).count()
    active_warranties = sum(1 for p in Product.query.filter_by(vendor_id=current_user.id).all() if p.warranty_status in ('active', 'expiring_soon'))
    
    # Total service records logged by this vendor
    vendor_service_count = ServiceHistory.query.filter_by(vendor_id=current_user.id).count()

    categories = db.session.query(Product.category).filter_by(vendor_id=current_user.id).distinct().all()
    categories = [c[0] for c in categories if c[0]]

    vendor_services = (
        ServiceHistory.query
        .join(Product, ServiceHistory.product_id == Product.id)
        .filter(db.or_(Product.vendor_id == current_user.id, ServiceHistory.vendor_id == current_user.id))
        .order_by(ServiceHistory.created_at.desc())
        .limit(25)
        .all()
    )

    vendor_reviews = (
        VendorReview.query
        .filter_by(vendor_id=current_user.id)
        .order_by(VendorReview.created_at.desc())
        .limit(25)
        .all()
    )

    product_intel = {}
    if products:
        all_products_for_serial = Product.query.all()
        pids = [p.id for p in products]
        svc_rows = ServiceHistory.query.filter(ServiceHistory.product_id.in_(pids)).all()
        svc_by_pid = {}
        for row in svc_rows:
            svc_by_pid.setdefault(row.product_id, []).append(row)

        for p in products:
            anomalies = check_warranty_anomalies(p, all_products=all_products_for_serial)
            repeats = detect_repeat_failures(p.id, records=svc_by_pid.get(p.id, []))
            product_intel[p.id] = {
                'anomalies_count': len(anomalies),
                'repeat_count': len(repeats),
                'total': len(anomalies) + len(repeats),
            }

    complaint_intel = classify_service_records(vendor_services)
    vendor_performance = compute_vendor_performance(current_user.id)

    return render_template(
        'vendor/dashboard.html',
        products=products,
        total_registered=total_registered,
        active_warranties=active_warranties,
        vendor_service_count=vendor_service_count,
        vendor_services=vendor_services,
        vendor_reviews=vendor_reviews,
        product_intel=product_intel,
        complaint_intel=complaint_intel,
        vendor_performance=vendor_performance,
        categories=categories,
        search_query=search_query,
        status_filter=status_filter,
        category_filter=category_filter
    )


@vendor_bp.route('/register-sale', methods=['GET', 'POST'])
@login_required
@role_required('vendor')
@vendor_approved_required
def register_sale():
    if request.method == 'POST':
        form = request.form
        customer_email = form.get('customer_email', '').strip().lower()
        product_name = form.get('product_name', '').strip()
        brand = form.get('brand', '').strip()
        category = form.get('category', '').strip()
        model_number = form.get('model_number', '').strip()
        serial_number = form.get('serial_number', '').strip()
        invoice_number = form.get('invoice_number', '').strip()
        purchase_date_str = form.get('purchase_date', '').strip()
        warranty_months_str = form.get('warranty_months', '').strip()
        dealer_name = form.get('dealer_name', '').strip() or current_user.business_name
        dealer_phone = form.get('dealer_phone', '').strip() or current_user.phone
        notes = form.get('notes', '').strip()

        if not all([customer_email, product_name, brand, category, purchase_date_str, warranty_months_str]):
            flash('Please fill in all required fields including customer email.', 'danger')
            return render_template('vendor/register_sale.html')

        # Find or require customer
        customer = User.query.filter_by(email=customer_email).first()
        if not customer:
            # If customer doesn't exist, create a temporary or active account with random password or prompt registration
            # Alternatively, auto-create customer account so product is linked immediately
            temp_password = User.make_random_password() if hasattr(User, 'make_random_password') else 'Customer123!'
            customer = User(
                name=form.get('customer_name', 'Valued Customer').strip(),
                email=customer_email,
                phone=form.get('customer_phone', '').strip(),
                role='customer'
            )
            customer.set_password(temp_password)
            db.session.add(customer)
            db.session.flush()

        ok_date, purchase_date, err_date = parse_iso_date(purchase_date_str, allow_future=False, field_name="Purchase date")
        if not ok_date:
            flash(err_date, 'danger')
            return render_template('vendor/register_sale.html')

        try:
            warranty_months = int(warranty_months_str)
            if warranty_months < 0:
                raise ValueError
        except ValueError:
            flash('Warranty months must be a valid non-negative integer.', 'danger')
            return render_template('vendor/register_sale.html')

        product = Product(
            user_id=customer.id,
            vendor_id=current_user.id,
            product_name=product_name,
            brand=brand,
            category=category,
            model_number=model_number or None,
            serial_number=serial_number or None,
            invoice_number=invoice_number or None,
            purchase_date=purchase_date,
            warranty_months=warranty_months,
            dealer_name=dealer_name,
            dealer_phone=dealer_phone,
            notes=notes or None
        )
        product.compute_expiry()
        db.session.add(product)
        db.session.commit()

        # Notify customer
        notif = Notification(
            user_id=customer.id,
            product_id=product.id,
            title='New Product Registered by Vendor',
            message=f'{current_user.business_name or current_user.name} registered {product_name} ({brand}) on your behalf.',
            notification_type='success'
        )
        db.session.add(notif)
        db.session.commit()

        flash('Product sale successfully registered and linked to customer!', 'success')
        return redirect(url_for('vendor.dashboard'))

    return render_template('vendor/register_sale.html')


@vendor_bp.route('/service/log', methods=['GET', 'POST'])
@login_required
@role_required('vendor')
@vendor_approved_required
def log_service():
    # Allow vendor to service any product or update a booked service on their linked products
    all_products = Product.query.order_by(Product.created_at.desc()).all()
    vendor_bookings = (
        ServiceHistory.query
        .join(Product, ServiceHistory.product_id == Product.id)
        .filter(db.or_(Product.vendor_id == current_user.id, ServiceHistory.vendor_id == current_user.id))
        .order_by(ServiceHistory.created_at.desc())
        .limit(50)
        .all()
    )
    selected_service_id = request.args.get('service_id', type=int)
    selected_booking = None
    if selected_service_id:
        candidate = db.session.get(ServiceHistory, selected_service_id)
        if candidate and candidate.product and (
            candidate.product.vendor_id == current_user.id or candidate.vendor_id == current_user.id
        ):
            selected_booking = candidate

    if request.method == 'POST':
        form = request.form
        existing_service_id = form.get('existing_service_id', '').strip()
        product_id = form.get('product_id')
        service_date_str = form.get('service_date', '').strip()
        issue = form.get('issue', '').strip()
        complaint_category = form.get('complaint_category', '').strip() or None
        diagnosis = form.get('diagnosis', '').strip() or None
        spare_parts = form.get('spare_parts', '').strip() or None
        technician = form.get('technician', '').strip() or current_user.name
        status = form.get('status', 'Completed').strip()
        signed_by_customer = form.get('signed_by_customer') in ('1', 'true', 'yes', 'on')

        raw_service_type = form.get('service_type', '').strip().lower()
        service_type = raw_service_type if raw_service_type in ('doorstep', 'in_shop') else 'doorstep'

        ok_cost, repair_cost, err_cost = parse_finite_float(form.get('repair_cost'), min_val=0.0, max_val=100000000.0, allow_none=True, field_name="Repair cost")
        if not ok_cost:
            flash(err_cost, 'danger')
            return redirect(url_for('vendor.log_service'))
        repair_cost = repair_cost if repair_cost is not None else 0.0

        upload_folder = current_app.config['UPLOAD_FOLDER']
        proof_file = request.files.get('proof_document')
        saved_proof = None
        if proof_file and proof_file.filename:
            saved_proof = save_uploaded_file(
                proof_file,
                upload_folder,
                allowed_extensions=ALLOWED_DOC_EXTENSIONS,
            )
            if saved_proof is False:
                flash('Invalid proof document. Allowed formats: PDF, PNG, JPG, JPEG with valid file content.', 'danger')
                return redirect(url_for('vendor.log_service'))

        if existing_service_id:
            try:
                existing_id_int = int(existing_service_id)
            except (ValueError, TypeError):
                existing_id_int = None
            record = db.session.get(ServiceHistory, existing_id_int) if existing_id_int else None
            if not record or not record.product or (
                record.product.vendor_id != current_user.id and record.vendor_id != current_user.id
            ):
                if saved_proof:
                    delete_uploaded_file(saved_proof, upload_folder)
                flash('Selected service booking was not found.', 'danger')
                return redirect(url_for('vendor.log_service'))

            product = record.product
            if service_date_str:
                ok_date, service_date, err_date = parse_iso_date(service_date_str, allow_future=True, field_name="Service date")
                if not ok_date:
                    if saved_proof:
                        delete_uploaded_file(saved_proof, upload_folder)
                    flash(err_date, 'danger')
                    return redirect(url_for('vendor.log_service', service_id=record.id))
                record.service_date = service_date

            if issue:
                record.issue = issue
            record.vendor_id = current_user.id
            record.complaint_category = complaint_category or record.complaint_category
            record.diagnosis = diagnosis or record.diagnosis
            record.spare_parts = spare_parts or record.spare_parts
            record.technician = technician
            record.repair_cost = repair_cost
            record.status = status or record.status
            record.remarks = form.get('remarks', '').strip() or record.remarks
            record.signed_by_customer = signed_by_customer or bool(record.signed_by_customer)
            if saved_proof:
                if record.proof_document_path:
                    delete_uploaded_file(record.proof_document_path, upload_folder)
                record.proof_document_path = saved_proof
            db.session.commit()
        else:
            product = db.session.get(Product, product_id)
            if not product:
                if saved_proof:
                    delete_uploaded_file(saved_proof, upload_folder)
                flash('Selected product not found.', 'danger')
                return redirect(url_for('vendor.log_service'))

            ok_date, service_date, err_date = parse_iso_date(service_date_str, allow_future=True, field_name="Service date")
            if not ok_date:
                if saved_proof:
                    delete_uploaded_file(saved_proof, upload_folder)
                flash(err_date, 'danger')
                return redirect(url_for('vendor.log_service'))

            record = ServiceHistory(
                product_id=product.id,
                vendor_id=current_user.id,
                service_date=service_date,
                issue=issue,
                complaint_category=complaint_category,
                diagnosis=diagnosis,
                spare_parts=spare_parts,
                technician=technician,
                repair_cost=repair_cost,
                status=status,
                remarks=form.get('remarks', '').strip() or None,
                service_type=service_type,
                proof_document_path=saved_proof,
                signed_by_customer=signed_by_customer,
            )
            db.session.add(record)
            db.session.commit()

        # Notify product owner
        notif = Notification(
            user_id=product.user_id,
            product_id=product.id,
            title='Service Record Updated',
            message=f'Vendor {current_user.business_name or current_user.name} logged service for {product.product_name}.',
            notification_type='info'
        )
        db.session.add(notif)
        db.session.commit()

        flash('Service record logged successfully!', 'success')
        return redirect(url_for('vendor.dashboard'))

    return render_template(
        'vendor/log_service.html',
        products=all_products,
        vendor_bookings=vendor_bookings,
        selected_booking=selected_booking,
    )


@vendor_bp.route('/reviews/<int:review_id>/reply', methods=['POST'])
@login_required
@role_required('vendor')
@vendor_approved_required
def reply_review(review_id):
    """Allow an approved vendor to post or update a reply on their own shop review."""
    review = db.session.get(VendorReview, review_id)
    if not review:
        abort(404)

    if review.vendor_id != current_user.id:
        abort(403)

    reply_text = (request.form.get('vendor_reply') or '').strip()
    if not reply_text:
        flash('Reply text cannot be empty.', 'danger')
        return redirect(url_for('vendor.dashboard'))

    review.vendor_reply = reply_text
    review.replied_at = datetime.now(timezone.utc)
    db.session.commit()
    flash('Reply posted successfully.', 'success')
    return redirect(url_for('vendor.dashboard'))
