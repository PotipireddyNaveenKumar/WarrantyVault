from flask import Blueprint, render_template, redirect, url_for, flash, request, abort
from flask_login import login_required, current_user
from extensions import db
from models import Product, ServiceHistory
from utils.validation import parse_iso_date, parse_finite_float

service_bp = Blueprint('service', __name__, url_prefix='/service')


def get_product(product_id):
    product = Product.query.filter_by(id=product_id, user_id=current_user.id).first()
    if not product:
        abort(404)
    return product


@service_bp.route('/<int:product_id>')
@login_required
def history(product_id):
    product = get_product(product_id)
    records = ServiceHistory.query.filter_by(product_id=product.id).order_by(ServiceHistory.service_date.desc()).all()
    
    total_records = len(records)
    completed_count = sum(1 for r in records if r.status == 'Completed')
    pending_count = sum(1 for r in records if r.status in ('In Progress', 'Pending Parts', 'Pending'))
    total_cost = sum(r.repair_cost or 0.0 for r in records)

    return render_template(
        'service/history.html',
        product=product,
        records=records,
        total_records=total_records,
        completed_count=completed_count,
        pending_count=pending_count,
        total_cost=total_cost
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

    record = ServiceHistory(
        product_id=product.id,
        service_date=service_date,
        issue=issue,
        technician=form.get('technician', '').strip() or None,
        repair_cost=repair_cost,
        status=form.get('status', 'Completed').strip() or 'Completed',
        remarks=form.get('remarks', '').strip() or None,
    )
    db.session.add(record)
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
