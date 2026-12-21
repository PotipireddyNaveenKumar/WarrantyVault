"""Vendor Performance & After-Sales Business Intelligence Engine."""

from extensions import db
from models import Product, ServiceHistory, VendorReview
from services.ai.service_intelligence import detect_repeat_failures


def compute_vendor_performance(vendor_id):
    """
    Compute deterministic performance metrics for a single vendor from only that
    vendor's linked products, ServiceHistory records, and VendorReview ratings.
    """
    if not vendor_id:
        return {
            'score': None,
            'sample_size': 0,
            'review_count': 0,
            'avg_rating': None,
            'completion_rate': 0.0,
            'repeat_complaint_rate': 0.0,
            'label': 'Insufficient Data',
        }

    vendor_products = Product.query.filter_by(vendor_id=vendor_id).all()
    prod_ids = [p.id for p in vendor_products]

    if prod_ids:
        services = (
            ServiceHistory.query.filter(
                db.or_(
                    ServiceHistory.vendor_id == vendor_id,
                    ServiceHistory.product_id.in_(prod_ids),
                )
            ).all()
        )
    else:
        services = ServiceHistory.query.filter_by(vendor_id=vendor_id).all()

    reviews = VendorReview.query.filter_by(vendor_id=vendor_id).all()

    sample_size = len(services)
    review_count = len(reviews)

    avg_rating = (
        round(sum(r.rating for r in reviews) / review_count, 1)
        if review_count > 0
        else None
    )

    completed_count = sum(1 for s in services if s.status == 'Completed')
    completion_rate = (
        round((completed_count / sample_size) * 100.0, 1)
        if sample_size > 0
        else 0.0
    )

    svc_by_pid = {}
    for s in services:
        svc_by_pid.setdefault(s.product_id, []).append(s)

    tracked_product_ids = set(prod_ids) | set(svc_by_pid.keys())
    if tracked_product_ids:
        repeat_products = sum(
            1
            for pid in tracked_product_ids
            if detect_repeat_failures(pid, records=svc_by_pid.get(pid, []))
        )
        repeat_complaint_rate = round((repeat_products / len(tracked_product_ids)) * 100.0, 1)
    else:
        repeat_complaint_rate = 0.0

    if sample_size == 0:
        return {
            'score': None,
            'sample_size': 0,
            'review_count': review_count,
            'avg_rating': avg_rating,
            'completion_rate': 0.0,
            'repeat_complaint_rate': repeat_complaint_rate,
            'label': 'Insufficient Data',
        }

    low_repeat_score = 100.0 - repeat_complaint_rate

    if review_count > 0 and avg_rating is not None:
        sat_score = (avg_rating / 5.0) * 100.0
        raw_score = (0.40 * sat_score) + (0.35 * completion_rate) + (0.25 * low_repeat_score)
    else:
        # Redistribute 40% satisfaction weight proportionally between Completion (35/60) and Low Repeat (25/60)
        raw_score = ((35.0 / 60.0) * completion_rate) + ((25.0 / 60.0) * low_repeat_score)

    score = round(max(0.0, min(100.0, raw_score)), 1)

    if score >= 85.0:
        label = 'Excellent'
    elif score >= 70.0:
        label = 'Good'
    else:
        label = 'Needs Attention'

    return {
        'score': score,
        'sample_size': sample_size,
        'review_count': review_count,
        'avg_rating': avg_rating,
        'completion_rate': completion_rate,
        'repeat_complaint_rate': repeat_complaint_rate,
        'label': label,
    }
