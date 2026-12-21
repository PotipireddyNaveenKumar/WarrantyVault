from pathlib import Path
from flask import Blueprint, render_template, redirect, url_for, flash, request, abort, current_app, send_from_directory
from flask_login import login_required, current_user
from extensions import db
from models import Product, ServiceHistory, Notification
from routes.products import resolve_secure_path
from services.ai import classify_service_records
from utils.validation import parse_iso_date, parse_finite_float

service_bp = Blueprint('service', __name__, url_prefix='/service')


def get_product(product_id):
    product = Product.query.filter_by(id=product_id, user_id=current_user.id).first()
    if not product:
        abort(404)
    return product


def get_product_for_view(product_id):
    product = db.session.get(Product, product_id)
    if not product:
        abort(404)
    is_owner = product.user_id == current_user.id
    is_linked_vendor = (
        current_user.role == 'vendor'
        and product.vendor_id is not None
        and product.vendor_id == current_user.id
    )
    is_admin = current_user.role == 'admin'
    if not (is_owner or is_linked_vendor or is_admin):
        abort(404)
    return product


@service_bp.route('/<int:product_id>')
@login_required
def history(product_id):
    product = get_product_for_view(product_id)
    records = ServiceHistory.query.filter_by(product_id=product.id).order_by(ServiceHistory.service_date.desc()).all()
    
    total_records = len(records)
    completed_count = sum(1 for r in records if r.status == 'Completed')
    pending_count = sum(1 for r in records if r.status in ('In Progress', 'Pending Parts', 'Pending'))
    total_cost = sum(r.repair_cost or 0.0 for r in records)
    complaint_intel = classify_service_records(records, product=product)

    return render_template(
        'service/history.html',
        product=product,
        records=records,
        total_records=total_records,
        completed_count=completed_count,
        pending_count=pending_count,
        total_cost=total_cost,
        complaint_intel=complaint_intel,
    )


@service_bp.route('/<int:product_id>/add', methods=['POST'])
@login_required
def add_record(product_id):
    product = get_product(product_id)
    form = request.form

    date_text = form.get('service_date', '').strip()
    issue = form.get('issue', '').strip()
    if not date_text or not issue:
        flash('Service date and issue are required.', 'danger')
        return redirect(url_for('service.history', product_id=product.id))

    ok_date, service_date, err_date = parse_iso_date(date_text, allow_future=True, field_name="Service date")
    if not ok_date:
        flash(err_date, 'danger')
        return redirect(url_for('service.history', product_id=product.id))

    if product.purchase_date and service_date < product.purchase_date:
        flash(
            f'Service date cannot be earlier than the product purchase date ({product.purchase_date.strftime("%Y-%m-%d")}).',
            'danger'
        )
        return redirect(url_for('service.history', product_id=product.id))

    ok_cost, repair_cost, err_cost = parse_finite_float(form.get('repair_cost'), min_val=0.0, max_val=100000000.0, allow_none=True, field_name="Repair cost")
    if not ok_cost:
        flash(err_cost, 'danger')
        return redirect(url_for('service.history', product_id=product.id))
    repair_cost = repair_cost if repair_cost is not None else 0.0

    raw_service_type = form.get('service_type', '').strip().lower()
    service_type = raw_service_type if raw_service_type in ('doorstep', 'in_shop') else 'doorstep'

    time_slot = form.get('time_slot', '').strip()
    explicit_slot = form.get('scheduled_slot', '').strip()
    if explicit_slot:
        scheduled_slot = explicit_slot
    elif time_slot:
        scheduled_slot = f"{service_date.strftime('%Y-%m-%d')} {time_slot}"
    else:
        scheduled_slot = None

    customer_address = form.get('customer_address', '').strip() or None
    if service_type == 'in_shop':
        customer_address = None

    raw_status = form.get('status', '').strip()
    status = raw_status if raw_status else 'Pending'

    record = ServiceHistory(
        product_id=product.id,
        vendor_id=product.vendor_id,
        service_date=service_date,
        issue=issue,
        complaint_category=form.get('complaint_category', '').strip() or None,
        diagnosis=form.get('diagnosis', '').strip() or None,
        spare_parts=form.get('spare_parts', '').strip() or None,
        technician=form.get('technician', '').strip() or None,
        repair_cost=repair_cost,
        status=status,
        remarks=form.get('remarks', '').strip() or None,
        service_type=service_type,
        scheduled_slot=scheduled_slot,
        customer_address=customer_address,
    )
    db.session.add(record)
    db.session.flush()

    if product.vendor_id and product.vendor_id != current_user.id:
        slot_label = scheduled_slot or service_date.strftime('%Y-%m-%d')
        type_label = 'doorstep' if service_type == 'doorstep' else 'in-shop'
        notif = Notification(
            user_id=product.vendor_id,
            product_id=product.id,
            title='New Service Booking',
            message=f"New {type_label} service booked for {product.product_name} on {slot_label}.",
            notification_type='info',
        )
        db.session.add(notif)

    db.session.commit()
    flash('Service record saved.', 'success')
    return redirect(url_for('service.history', product_id=product.id))


@service_bp.route('/<int:product_id>/edit/<int:record_id>', methods=['POST'])
@login_required
def edit_record(product_id, record_id):
    product = get_product(product_id)
    record = ServiceHistory.query.filter_by(id=record_id, product_id=product.id).first_or_404()
    form = request.form

    date_text = form.get('service_date', '').strip()
    issue = form.get('issue', '').strip()
    if not date_text or not issue:
        flash('Service date and issue are required.', 'danger')
        return redirect(url_for('service.history', product_id=product.id))

    ok_date, service_date, err_date = parse_iso_date(date_text, allow_future=True, field_name="Service date")
    if not ok_date:
        flash(err_date, 'danger')
        return redirect(url_for('service.history', product_id=product.id))

    if product.purchase_date and service_date < product.purchase_date:
        flash(
            f'Service date cannot be earlier than the product purchase date ({product.purchase_date.strftime("%Y-%m-%d")}).',
            'danger'
        )
        return redirect(url_for('service.history', product_id=product.id))

    ok_cost, repair_cost, err_cost = parse_finite_float(
        form.get('repair_cost'), min_val=0.0, max_val=100000000.0, allow_none=True, field_name="Repair cost"
    )
    if not ok_cost:
        flash(err_cost, 'danger')
        return redirect(url_for('service.history', product_id=product.id))
    repair_cost = repair_cost if repair_cost is not None else 0.0

    record.service_date = service_date
    record.issue = issue
    record.complaint_category = form.get('complaint_category', '').strip() or None
    record.diagnosis = form.get('diagnosis', '').strip() or None
    record.spare_parts = form.get('spare_parts', '').strip() or None
    record.technician = form.get('technician', '').strip() or None
    record.repair_cost = repair_cost
    record.status = form.get('status', 'Completed').strip() or 'Completed'
    record.remarks = form.get('remarks', '').strip() or None

    db.session.commit()
    flash('Service record updated successfully.', 'success')
    return redirect(url_for('service.history', product_id=product.id))


@service_bp.route('/<int:product_id>/delete/<int:record_id>', methods=['POST'])
@login_required
def delete_record(product_id, record_id):
    get_product(product_id)
    record = ServiceHistory.query.filter_by(id=record_id, product_id=product_id).first_or_404()
    db.session.delete(record)
    db.session.commit()
    flash('Service record deleted.', 'info')
    return redirect(url_for('service.history', product_id=product_id))


@service_bp.route('/<int:service_id>/proof')
@login_required
def view_proof(service_id):
    """Serve a signed service proof document only to the product owner, linked vendor, or admin."""
    record = db.session.get(ServiceHistory, service_id)
    if not record:
        abort(404)

    product = db.session.get(Product, record.product_id)
    if not product:
        abort(404)

    is_authorized = (
        current_user.id == product.user_id
        or (product.vendor_id is not None and current_user.id == product.vendor_id)
        or (record.vendor_id is not None and current_user.id == record.vendor_id)
        or current_user.role == 'admin'
    )
    if not is_authorized:
        abort(403)

    if not record.proof_document_path:
        abort(404)

    upload_dir = Path(current_app.config['UPLOAD_FOLDER'])
    try:
        resolved_file = resolve_secure_path(upload_dir, record.proof_document_path)
    except (ValueError, PermissionError):
        abort(403)

    if not resolved_file.is_file():
        abort(404)

    as_attachment = request.args.get('download') in ('1', 'true', 'yes')
    response = send_from_directory(str(upload_dir), resolved_file.name, as_attachment=as_attachment)
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response
