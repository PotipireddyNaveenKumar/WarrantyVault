"""Deterministic Warranty Anomaly Detection (read-only diagnostic flags)."""

from sqlalchemy import func
from models import Product


def check_warranty_anomalies(product, all_products=None):
    """
    Evaluate a Product for deterministic warranty anomalies without mutating DB state.
    Returns a list of dicts: {"severity": "high"|"medium"|"low", "code": str, "message": str}.
    """
    if product is None:
        return []

    anomalies = []

    purchase_date = getattr(product, 'purchase_date', None)
    expiry_date = getattr(product, 'warranty_expiry_date', None)
    warranty_months = getattr(product, 'warranty_months', None)
    raw_serial = getattr(product, 'serial_number', None)
    serial = raw_serial.strip() if isinstance(raw_serial, str) else ''

    # 1. EXPIRY_BEFORE_PURCHASE (high)
    if expiry_date is not None and purchase_date is not None and expiry_date < purchase_date:
        anomalies.append({
            'severity': 'high',
            'code': 'EXPIRY_BEFORE_PURCHASE',
            'message': 'Warranty expiry date is earlier than the recorded purchase date.',
        })

    # 2. DUPLICATE_SERIAL (high)
    if serial:
        serial_lower = serial.lower()
        pid = getattr(product, 'id', None)
        is_duplicate = False

        if all_products is not None:
            for other in all_products:
                if other is product:
                    continue
                other_id = getattr(other, 'id', None)
                if pid is not None and other_id is not None and other_id == pid:
                    continue
                other_serial = getattr(other, 'serial_number', None)
                if isinstance(other_serial, str) and other_serial.strip().lower() == serial_lower:
                    is_duplicate = True
                    break
        else:
            q = Product.query.filter(func.lower(func.trim(Product.serial_number)) == serial_lower)
            if pid is not None:
                q = q.filter(Product.id != pid)
            is_duplicate = q.first() is not None

        if is_duplicate:
            anomalies.append({
                'severity': 'high',
                'code': 'DUPLICATE_SERIAL',
                'message': f'Serial number "{serial}" also appears on another registered product.',
            })

    # 3. LONG_WARRANTY_DURATION (medium)
    if warranty_months is not None:
        try:
            if int(warranty_months) > 120:
                anomalies.append({
                    'severity': 'medium',
                    'code': 'LONG_WARRANTY_DURATION',
                    'message': f'Warranty duration ({int(warranty_months)} months) exceeds 120 months (10 years).',
                })
        except (ValueError, TypeError):
            pass

    # 4. MISSING_CORE_INFO (low)
    if purchase_date is None or not serial:
        missing_parts = []
        if purchase_date is None:
            missing_parts.append('purchase date')
        if not serial:
            missing_parts.append('serial number')
        anomalies.append({
            'severity': 'low',
            'code': 'MISSING_CORE_INFO',
            'message': f'Missing core product information: {", ".join(missing_parts)}.',
        })

    return anomalies
