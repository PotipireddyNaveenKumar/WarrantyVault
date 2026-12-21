import os
import uuid
from datetime import date, timedelta
from pathlib import Path
from flask import Blueprint, render_template, redirect, url_for, flash, request, abort, current_app, send_from_directory
from flask_login import login_required, current_user
from werkzeug.utils import secure_filename
from extensions import db
from models import Product, Notification, User, ServiceHistory
from services.ai import check_warranty_anomalies, detect_repeat_failures, classify_service_records
from sqlalchemy import or_, inspect, text
from utils.validation import parse_finite_float, parse_finite_int, parse_iso_date

products_bp = Blueprint('products', __name__, url_prefix='/products')

CATEGORIES = [
    # Vehicles & Mobility
    'Bike / Motorcycle',
    'Car / Four-Wheeler',
    'Electric Vehicle (EV) / Scooter',
    'Vehicle Battery / Tires / Parts',
    
    # Electronics & Tech
    'Mobile Phone / Smartphone',
    'Laptop / Computer',
    'Tablet / iPad',
    'TV / Display',
    'Camera / Audio / Headphones',
    'Smartwatch / Fitness Band',
    'Gaming Console / Gadgets',
    'Printer / Office Tech',
    
    # Home & Kitchen Appliances
    'Air Conditioner',
    'Refrigerator',
    'Washing Machine / Dryer',
    'Microwave / Oven',
    'Water Purifier / RO',
    'Geyser / Water Heater',
    'Mixer / Grinder / Food Processor',
    'Dishwasher',
    'Vacuum Cleaner / Cleaning Appliance',
    'Fan / Cooler / Heater',
    'Solar Panels / Inverter / UPS',
    
    # Health & Personal Care
    'Health Device / Medical Equipment',
    'Eyewear / Prescription Glasses',
    'Personal Care / Grooming Device',
    'Hearing Aid / Wellness',
    
    # Home & Miscellaneous
    'Furniture / Mattress',
    'Power Tools / Equipment',
    'Insurance & Warranty Policy',
    'Other'
]

ALLOWED_IMAGE_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp'}
ALLOWED_DOC_EXTENSIONS = {'pdf', 'png', 'jpg', 'jpeg'}
ALLOWED_EXTENSIONS = ALLOWED_IMAGE_EXTENSIONS | ALLOWED_DOC_EXTENSIONS


def resolve_secure_path(base_folder: Path, filename: str) -> Path:
    """Resolve and enforce strict path containment to prevent path traversal."""
    if not filename or not isinstance(filename, str):
        raise ValueError("Invalid filename")

    # Detect traversal attempts before sanitization
    if '..' in filename or '/' in filename or '\\' in filename:
        raise PermissionError("Path traversal attempt detected")

    clean_name = secure_filename(filename)
    if not clean_name:
        raise ValueError("Invalid filename")

    base_resolved = base_folder.resolve()
    target_resolved = (base_folder / clean_name).resolve()

    try:
        target_resolved.relative_to(base_resolved)
    except ValueError:
        raise PermissionError("Path traversal attempt detected")

    return target_resolved


def validate_file_content(file_storage, allowed_extensions=None):
    """
    Validate both filename extension and file content signatures (magic bytes).
    Rejects spoofed extensions and mismatched binary content.
    """
    if not file_storage or not file_storage.filename:
        return False, None

    filename = secure_filename(file_storage.filename)
    if '.' not in filename:
        return False, None

    ext = filename.rsplit('.', 1)[1].lower()
    valid_set = allowed_extensions if allowed_extensions is not None else ALLOWED_EXTENSIONS
    if ext not in valid_set:
        return False, None

    # Read the first 32 header bytes
    header = file_storage.read(32)
    file_storage.seek(0)  # Always reset stream pointer

    if not header:
        return False, None

    detected_type = None
    if header.startswith(b'\x89PNG\r\n\x1a\n'):
        detected_type = 'png'
    elif header.startswith(b'\xff\xd8\xff'):
        detected_type = 'jpg' if ext == 'jpg' else 'jpeg'
    elif header.startswith(b'GIF87a') or header.startswith(b'GIF89a'):
        detected_type = 'gif'
    elif len(header) >= 12 and header.startswith(b'RIFF') and header[8:12] == b'WEBP':
        detected_type = 'webp'
    elif header.startswith(b'%PDF-'):
        detected_type = 'pdf'

    if not detected_type:
        return False, None

    expected_family = 'jpg' if ext in ('jpg', 'jpeg') else ext
    detected_family = 'jpg' if detected_type in ('jpg', 'jpeg') else detected_type
    if expected_family != detected_family:
        return False, None

    return True, ext


def allowed_file(filename, allowed_extensions=None):
    valid_set = allowed_extensions if allowed_extensions is not None else ALLOWED_EXTENSIONS
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in valid_set


def save_uploaded_file(file_storage, folder_path, allowed_extensions=None):
    """
    Saves an uploaded file after strict validation.
    Returns:
    - filename string on success.
    - None if no file was uploaded.
    - False if a file was uploaded but validation failed.
    """
    if not file_storage or not file_storage.filename:
        return None

    is_valid, ext = validate_file_content(file_storage, allowed_extensions=allowed_extensions)
    if not is_valid:
        return False

    os.makedirs(folder_path, exist_ok=True)
    filename = secure_filename(file_storage.filename)
    unique_name = f"{uuid.uuid4().hex}_{filename}"
    upload_dir = Path(folder_path)

    try:
        save_path = resolve_secure_path(upload_dir, unique_name)
    except (ValueError, PermissionError):
        return False

    file_storage.save(str(save_path))
    return unique_name


def delete_uploaded_file(filename, folder_path):
    if filename:
        upload_dir = Path(folder_path)
        try:
            full_path = resolve_secure_path(upload_dir, filename)
            if full_path.is_file():
                full_path.unlink()
        except (ValueError, PermissionError, OSError):
            pass
        # Also clean up from legacy static/uploads if file was there
        legacy_dir = Path(current_app.root_path) / 'static' / 'uploads'
        try:
            legacy_path = resolve_secure_path(legacy_dir, filename)
            if legacy_path.is_file():
                legacy_path.unlink()
        except (ValueError, PermissionError, OSError):
            pass


def ensure_db_columns():
    """Ensure product_image and invoice_document columns exist on products table (idempotent maintenance helper)."""
    try:
        inspector = inspect(db.engine)
        columns = [c['name'] for c in inspector.get_columns('products')]
        with db.engine.begin() as conn:
            if 'product_image' not in columns:
                conn.execute(text("ALTER TABLE products ADD COLUMN product_image VARCHAR(255)"))
            if 'invoice_document' not in columns:
                conn.execute(text("ALTER TABLE products ADD COLUMN invoice_document VARCHAR(255)"))
    except Exception as e:
        current_app.logger.warning("Column check/migration notice: %s", e)


def get_product(product_id):
    product = Product.query.filter_by(id=product_id, user_id=current_user.id).first()
    if not product:
        abort(404)
    return product


@products_bp.route('/lookup-product-api/<string:code>')
@login_required
def lookup_product_api(code):
    """
    Backend product lookup API for QR/barcode scanning and manual expo tag search.
    Matches against:
    - Product.id (if code is numeric, "WV-PROD-<id>", or "WV-<id>")
    - Product.serial_number (case-insensitive)
    - Product.model_number (case-insensitive)
    Strict ownership: product.user_id == current_user.id
    """
    code_str = code.strip()
    target_product = None

    # 1. Check if numeric or prefixed ID format
    raw_id = None
    if code_str.isdigit():
        raw_id = int(code_str)
    elif code_str.upper().startswith('WV-PROD-'):
        sub = code_str[8:]
        if sub.isdigit():
            raw_id = int(sub)
    elif code_str.upper().startswith('WV-'):
        sub = code_str[3:]
        if sub.isdigit():
            raw_id = int(sub)

    if raw_id is not None:
        target_product = Product.query.filter_by(id=raw_id, user_id=current_user.id).first()

    # 2. If not found by ID, check serial number (case-insensitive)
    if not target_product:
        target_product = Product.query.filter(
            Product.user_id == current_user.id,
            Product.serial_number.ilike(code_str)
        ).first()

    # 3. If not found, check model number (case-insensitive)
    if not target_product:
        target_product = Product.query.filter(
            Product.user_id == current_user.id,
            Product.model_number.ilike(code_str)
        ).first()

    if not target_product:
        return {'error': 'Product not found'}, 404

    return {
        'id': target_product.id,
        'product_name': target_product.product_name,
        'brand': target_product.brand,
        'category': target_product.category,
        'model_number': target_product.model_number,
        'serial_number': target_product.serial_number,
        'warranty_status': target_product.warranty_status,
        'expiry_date': target_product.warranty_expiry_date.isoformat() if target_product.warranty_expiry_date else None,
        'detail_url': url_for('products.detail', product_id=target_product.id)
    }, 200


@products_bp.route('/')
@login_required
def list_products():
    query = Product.query.filter_by(user_id=current_user.id)
    q = request.args.get('q', '').strip()
    category = request.args.get('category', '').strip()
    status = request.args.get('status', '').strip().lower()
    sort = request.args.get('sort', '').strip().lower()

    if q:
        search = f'%{q}%'
        query = query.filter(
            or_(
                Product.product_name.ilike(search),
                Product.brand.ilike(search),
                Product.category.ilike(search),
                Product.model_number.ilike(search),
                Product.serial_number.ilike(search)
            )
        )
    if category:
        query = query.filter_by(category=category)

    # Filter by warranty status
    today = date.today()
    if status == 'active':
        query = query.filter(Product.warranty_expiry_date > today + timedelta(days=30))
    elif status in ('expiring_soon', 'expiring'):
        query = query.filter(
            Product.warranty_expiry_date >= today,
            Product.warranty_expiry_date <= today + timedelta(days=30)
        )
    elif status == 'expired':
        query = query.filter(Product.warranty_expiry_date < today)

    # Sort options: purchase date, expiry date, name, or default created_at
    if sort == 'purchase_desc':
        query = query.order_by(Product.purchase_date.desc().nullslast(), Product.id.desc())
    elif sort == 'purchase_asc':
        query = query.order_by(Product.purchase_date.asc().nullslast(), Product.id.asc())
    elif sort == 'expiry_asc':
        query = query.order_by(Product.warranty_expiry_date.asc().nullslast(), Product.id.asc())
    elif sort == 'expiry_desc':
        query = query.order_by(Product.warranty_expiry_date.desc().nullslast(), Product.id.desc())
    elif sort == 'name_asc':
        query = query.order_by(Product.product_name.asc(), Product.id.asc())
    elif sort == 'name_desc':
        query = query.order_by(Product.product_name.desc(), Product.id.desc())
    else:
        query = query.order_by(Product.created_at.desc(), Product.id.desc())

    products = query.all()

    return render_template(
        'products/list.html',
        products=products,
        categories=CATEGORIES,
        q=q,
        category=category,
        status=status,
        sort=sort
    )


@products_bp.route('/add', methods=['GET', 'POST'])
@login_required
def add_product():
    if request.method == 'POST':
        form = request.form
        name = form.get('product_name', '').strip()
        brand = form.get('brand', '').strip()
        category = form.get('category', '').strip()
        invoice_number = form.get('invoice_number', '').strip() or None
        purchase_date = form.get('purchase_date', '').strip()
        warranty_months = form.get('warranty_months', '').strip()
        purchase_price = form.get('purchase_price', '').strip()

        if not name or not brand or not category or not purchase_date or not warranty_months:
            flash('Product name, brand, category, purchase date, and warranty months are required.', 'danger')
            return render_template('products/add.html', categories=CATEGORIES, form=form)

        ok_date, purchase_date, err_date = parse_iso_date(purchase_date, allow_future=False, field_name="Purchase date")
        if not ok_date:
            flash(err_date, 'danger')
            return render_template('products/add.html', categories=CATEGORIES, form=form)

        ok_wm, warranty_months, err_wm = parse_finite_int(warranty_months, min_val=0, max_val=1200, field_name="Warranty duration")
        if not ok_wm:
            flash(err_wm, 'danger')
            return render_template('products/add.html', categories=CATEGORIES, form=form)

        ok_price, purchase_price, err_price = parse_finite_float(purchase_price, min_val=0.0, max_val=100000000.0, allow_none=True, field_name="Purchase price")
        if not ok_price:
            flash(err_price, 'danger')
            return render_template('products/add.html', categories=CATEGORIES, form=form)

        # Handle File Uploads
        upload_folder = current_app.config['UPLOAD_FOLDER']
        product_image_file = request.files.get('product_image')
        invoice_doc_file = request.files.get('invoice_document')

        product_image_filename = save_uploaded_file(product_image_file, upload_folder, allowed_extensions=ALLOWED_IMAGE_EXTENSIONS)
        if product_image_filename is False:
            flash('Invalid product image format. Allowed formats: PNG, JPG, JPEG, GIF, WEBP.', 'danger')
            return render_template('products/add.html', categories=CATEGORIES, form=form)

        invoice_doc_filename = save_uploaded_file(invoice_doc_file, upload_folder, allowed_extensions=ALLOWED_DOC_EXTENSIONS)
        if invoice_doc_filename is False:
            if product_image_filename:
                delete_uploaded_file(product_image_filename, upload_folder)
            flash('Invalid invoice document format. Allowed formats: PDF, PNG, JPG, JPEG.', 'danger')
            return render_template('products/add.html', categories=CATEGORIES, form=form)

        product = Product(
            user_id=current_user.id,
            product_name=name,
            brand=brand,
            category=category,
            model_number=form.get('model_number', '').strip() or None,
            serial_number=form.get('serial_number', '').strip() or None,
            invoice_number=invoice_number,
            purchase_date=purchase_date,
            warranty_months=warranty_months,
            dealer_name=form.get('dealer_name', '').strip() or None,
            dealer_phone=form.get('dealer_phone', '').strip() or None,
            customer_care=form.get('customer_care', '').strip() or None,
            service_centre=form.get('service_centre', '').strip() or None,
            service_phone=form.get('service_phone', '').strip() or None,
            purchase_price=purchase_price,
            notes=form.get('notes', '').strip() or None,
            product_image=product_image_filename,
            invoice_document=invoice_doc_filename,
        )
        product.compute_expiry()

        try:
            db.session.add(product)
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            if product_image_filename:
                delete_uploaded_file(product_image_filename, upload_folder)
            if invoice_doc_filename:
                delete_uploaded_file(invoice_doc_filename, upload_folder)
            current_app.logger.error("Failed to add product: %s", e)
            flash('Failed to save product. Please try again.', 'danger')
            return render_template('products/add.html', categories=CATEGORIES, form=form)

        notification = Notification(
            user_id=current_user.id,
            product_id=product.id,
            title='Product Added',
            message=f'{product.brand} {product.product_name} was added successfully.',
            notification_type='success',
        )
        db.session.add(notification)
        db.session.commit()

        flash(f'Product "{product.product_name}" added successfully.', 'success')
        return redirect(url_for('products.detail', product_id=product.id))

    return render_template('products/add.html', categories=CATEGORIES, form={})


@products_bp.route('/<int:product_id>')
@login_required
def detail(product_id):
    product = get_product(product_id)
    vendor = db.session.get(User, product.vendor_id) if product.vendor_id else None
    service_records = (
        ServiceHistory.query
        .filter_by(product_id=product.id)
        .order_by(ServiceHistory.service_date.desc(), ServiceHistory.created_at.desc())
        .all()
    )
    warranty_anomalies = check_warranty_anomalies(product)
    repeat_failures = detect_repeat_failures(product.id, records=service_records)
    complaint_intel = classify_service_records(service_records, product=product)
    return render_template(
        'products/detail.html',
        product=product,
        vendor=vendor,
        service_records=service_records,
        warranty_anomalies=warranty_anomalies,
        repeat_failures=repeat_failures,
        complaint_intel=complaint_intel,
    )


@products_bp.route('/<int:product_id>/edit', methods=['GET', 'POST'])
@login_required
def edit_product(product_id):
    product = get_product(product_id)
    upload_folder = current_app.config['UPLOAD_FOLDER']

    if request.method == 'POST':
        form = request.form
        name = form.get('product_name', '').strip()
        brand = form.get('brand', '').strip()
        category = form.get('category', '').strip()
        purchase_date_str = form.get('purchase_date', '').strip()
        warranty_months_str = form.get('warranty_months', '').strip()
        purchase_price_str = form.get('purchase_price', '').strip()

        if not name or not brand or not category or not purchase_date_str or not warranty_months_str:
            flash('Product name, brand, category, purchase date, and warranty months are required.', 'danger')
            return render_template('products/edit.html', product=product, categories=CATEGORIES)

        ok_date, purchase_date, err_date = parse_iso_date(purchase_date_str, allow_future=False, field_name="Purchase date")
        if not ok_date:
            flash(err_date, 'danger')
            return render_template('products/edit.html', product=product, categories=CATEGORIES)

        ok_wm, warranty_months, err_wm = parse_finite_int(warranty_months_str, min_val=0, max_val=1200, field_name="Warranty duration")
        if not ok_wm:
            flash(err_wm, 'danger')
            return render_template('products/edit.html', product=product, categories=CATEGORIES)

        ok_price, purchase_price, err_price = parse_finite_float(purchase_price_str, min_val=0.0, max_val=100000000.0, allow_none=True, field_name="Purchase price")
        if not ok_price:
            flash(err_price, 'danger')
            return render_template('products/edit.html', product=product, categories=CATEGORIES)

        old_image_to_delete = None
        old_doc_to_delete = None

        if form.get('remove_product_image'):
            old_image_to_delete = product.product_image
            product.product_image = None

        if form.get('remove_invoice_document'):
            old_doc_to_delete = product.invoice_document
            product.invoice_document = None

        # Check for new file uploads
        new_image = request.files.get('product_image')
        new_doc = request.files.get('invoice_document')

        saved_new_image = None
        saved_new_doc = None

        if new_image and new_image.filename:
            res_image = save_uploaded_file(new_image, upload_folder, allowed_extensions=ALLOWED_IMAGE_EXTENSIONS)
            if res_image is False:
                flash('Invalid product image format. Allowed formats: PNG, JPG, JPEG, GIF, WEBP.', 'danger')
                return render_template('products/edit.html', product=product, categories=CATEGORIES)
            saved_new_image = res_image
            old_image_to_delete = product.product_image
            product.product_image = saved_new_image

        if new_doc and new_doc.filename:
            res_doc = save_uploaded_file(new_doc, upload_folder, allowed_extensions=ALLOWED_DOC_EXTENSIONS)
            if res_doc is False:
                if saved_new_image:
                    delete_uploaded_file(saved_new_image, upload_folder)
                flash('Invalid invoice document format. Allowed formats: PDF, PNG, JPG, JPEG.', 'danger')
                return render_template('products/edit.html', product=product, categories=CATEGORIES)
            saved_new_doc = res_doc
            old_doc_to_delete = product.invoice_document
            product.invoice_document = saved_new_doc

        product.product_name = name
        product.brand = brand
        product.category = category
        product.model_number = form.get('model_number', '').strip() or None
        product.serial_number = form.get('serial_number', '').strip() or None
        product.invoice_number = form.get('invoice_number', '').strip() or None
        product.purchase_date = purchase_date
        product.warranty_months = warranty_months
        product.purchase_price = purchase_price
        product.dealer_name = form.get('dealer_name', '').strip() or None
        product.dealer_phone = form.get('dealer_phone', '').strip() or None
        product.customer_care = form.get('customer_care', '').strip() or None
        product.service_centre = form.get('service_centre', '').strip() or None
        product.service_phone = form.get('service_phone', '').strip() or None
        product.notes = form.get('notes', '').strip() or None
        product.compute_expiry()

        try:
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            if saved_new_image:
                delete_uploaded_file(saved_new_image, upload_folder)
            if saved_new_doc:
                delete_uploaded_file(saved_new_doc, upload_folder)
            current_app.logger.error("Failed to update product %s: %s", product.id, e)
            flash('Failed to update product. Changes were rolled back.', 'danger')
            return render_template('products/edit.html', product=product, categories=CATEGORIES)

        # Commit succeeded: safely delete previous files that were replaced or marked for removal
        if old_image_to_delete and old_image_to_delete != product.product_image:
            delete_uploaded_file(old_image_to_delete, upload_folder)
        if old_doc_to_delete and old_doc_to_delete != product.invoice_document:
            delete_uploaded_file(old_doc_to_delete, upload_folder)

        flash('Product updated successfully.', 'success')
        return redirect(url_for('products.detail', product_id=product.id))

    return render_template('products/edit.html', product=product, categories=CATEGORIES)


@products_bp.route('/<int:product_id>/delete', methods=['POST'])
@login_required
def delete_product(product_id):
    # 1. Verify authenticated ownership (aborts 404 if not owned by current_user)
    product = get_product(product_id)
    upload_folder = current_app.config['UPLOAD_FOLDER']

    # 2. Identify the associated files before deletion
    image_filename = product.product_image
    doc_filename = product.invoice_document
    product_name = product.product_name

    # 3. Commit the database deletion safely
    try:
        db.session.delete(product)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        current_app.logger.error("Failed to delete product %s from database: %s", product_id, e)
        flash('Failed to delete product due to a database error. Files and records were preserved.', 'danger')
        return redirect(url_for('products.detail', product_id=product_id))

    # 4. Delete physical files only after the database transaction succeeds
    if image_filename:
        delete_uploaded_file(image_filename, upload_folder)
    if doc_filename:
        delete_uploaded_file(doc_filename, upload_folder)

    flash(f'Product "{product_name}" deleted.', 'info')
    return redirect(url_for('products.list_products'))


@products_bp.route('/<int:product_id>/attachment/<file_type>')
@login_required
def get_attachment(product_id, file_type):
    """
    Authenticated, access-controlled attachment serving endpoint.
    Verifies that the logged-in user owns the product before serving private documents.
    """
    product = get_product(product_id)  # Verifies current_user.id == product.user_id; aborts 404 otherwise

    if file_type == 'image':
        filename = product.product_image
    elif file_type == 'invoice':
        filename = product.invoice_document
    else:
        abort(404)

    if not filename:
        abort(404)

    upload_dir = Path(current_app.config['UPLOAD_FOLDER'])
    try:
        resolved_file = resolve_secure_path(upload_dir, filename)
    except (ValueError, PermissionError):
        abort(403)

    serve_dir = upload_dir
    if not resolved_file.is_file():
        # Fallback check in legacy static/uploads if file was uploaded prior to migration
        legacy_dir = Path(current_app.root_path) / 'static' / 'uploads'
        try:
            legacy_resolved = resolve_secure_path(legacy_dir, filename)
            if legacy_resolved.is_file():
                resolved_file = legacy_resolved
                serve_dir = legacy_dir
            else:
                abort(404)
        except (ValueError, PermissionError):
            abort(404)

    as_attachment = request.args.get('download') in ('1', 'true', 'yes')
    response = send_from_directory(str(serve_dir), resolved_file.name, as_attachment=as_attachment)
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response
