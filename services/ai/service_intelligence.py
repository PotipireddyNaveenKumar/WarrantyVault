"""Deterministic Repeat Failure Detection on ServiceHistory records."""

import re
from collections import defaultdict
from models import ServiceHistory


def _normalize_issue_key(record):
    """Extract a normalized grouping key and display label from a ServiceHistory record."""
    raw_cat = getattr(record, 'complaint_category', None)
    if isinstance(raw_cat, str) and raw_cat.strip():
        cleaned = re.sub(r'\s+', ' ', raw_cat.strip())
        display = cleaned[:1].upper() + cleaned[1:]
        return cleaned.lower(), display

    raw_issue = getattr(record, 'issue', None) or getattr(record, 'issue_description', None)
    if isinstance(raw_issue, str) and raw_issue.strip():
        cleaned = re.sub(r'\s+', ' ', raw_issue.strip())
        key = re.sub(r'[^a-z0-9\s]', '', cleaned.lower()).strip()
        if key:
            display = cleaned[:1].upper() + cleaned[1:]
            return key, display

    return None, None


def detect_repeat_failures(product_id, records=None):
    """
    Detect repeated complaints/issues (2 or more occurrences) for a product.
    Returns a list of dicts: {"category": str, "count": int, "message": str}.
    """
    if records is None:
        if not product_id:
            return []
        records = ServiceHistory.query.filter_by(product_id=product_id).all()

    counts = defaultdict(int)
    labels = {}

    for rec in records:
        key, display_label = _normalize_issue_key(rec)
        if not key:
            continue
        counts[key] += 1
        if key not in labels:
            labels[key] = display_label

    alerts = []
    for key, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
        if count >= 2:
            label = labels[key]
            alerts.append({
                'category': label,
                'count': count,
                'message': f'Repeated issue detected: {label} ({count} occurrences)',
            })

    return alerts
