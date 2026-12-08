from flask import Blueprint, render_template, redirect, url_for, request
from flask_login import login_required, current_user
from extensions import db
from models import Notification
from utils.security import safe_redirect

notifications_bp = Blueprint('notifications', __name__, url_prefix='/notifications')


def is_expired_notif(n):
    ntype = (n.notification_type or '').lower()
    title = (n.title or '').lower()
    msg = (n.message or '').lower()
    return ntype in ('danger', 'expired') or 'expired' in title or 'expired' in msg


def is_expiring_notif(n):
    if is_expired_notif(n):
        return False
    ntype = (n.notification_type or '').lower()
    title = (n.title or '').lower()
    msg = (n.message or '').lower()
    return ntype in ('warning', 'expiring') or 'expir' in title or 'expir' in msg or 'reminder' in title


def is_service_notif(n):
    if is_expired_notif(n) or is_expiring_notif(n):
        return False
    title = (n.title or '').lower()
    msg = (n.message or '').lower()
    return 'service' in title or 'service' in msg


def is_general_notif(n):
    return not (is_expired_notif(n) or is_expiring_notif(n) or is_service_notif(n))


@notifications_bp.route('/')
@login_required
def index():
    all_notifs = Notification.query.filter_by(user_id=current_user.id).order_by(Notification.created_at.desc()).all()

    total_count = len(all_notifs)
    unread_count = sum(1 for n in all_notifs if not n.is_read)
    expiring_count = sum(1 for n in all_notifs if is_expiring_notif(n))
    expired_count = sum(1 for n in all_notifs if is_expired_notif(n))
    service_count = sum(1 for n in all_notifs if is_service_notif(n))
    general_count = sum(1 for n in all_notifs if is_general_notif(n))

    filter_type = request.args.get('filter', 'all').strip().lower()
    sort_order = request.args.get('sort', 'newest').strip().lower()

    if filter_type == 'unread':
        filtered = [n for n in all_notifs if not n.is_read]
    elif filter_type == 'read':
        filtered = [n for n in all_notifs if n.is_read]
    elif filter_type == 'expiring':
        filtered = [n for n in all_notifs if is_expiring_notif(n)]
    elif filter_type == 'expired':
        filtered = [n for n in all_notifs if is_expired_notif(n)]
    elif filter_type == 'service':
        filtered = [n for n in all_notifs if is_service_notif(n)]
    elif filter_type == 'general':
        filtered = [n for n in all_notifs if is_general_notif(n)]
    else:
        filter_type = 'all'
        filtered = list(all_notifs)

    def get_sort_key(n):
        dt = n.created_at
        if dt is None:
            return 0
        if hasattr(dt, 'timestamp'):
            return dt.timestamp()
        return str(dt)

    if sort_order == 'oldest':
        filtered = sorted(filtered, key=get_sort_key)
    else:
        sort_order = 'newest'
        filtered = sorted(filtered, key=get_sort_key, reverse=True)

    return render_template(
        'notifications/index.html',
        notifications=filtered,
        total_count=total_count,
        unread_count=unread_count,
        expiring_count=expiring_count,
        expired_count=expired_count,
        service_count=service_count,
        general_count=general_count,
        current_filter=filter_type,
        current_sort=sort_order
    )


@notifications_bp.route('/mark-read/<int:notif_id>', methods=['POST'])
@login_required
def mark_read(notif_id):
    notification = Notification.query.filter_by(id=notif_id, user_id=current_user.id).first_or_404()
    notification.is_read = True
    db.session.commit()
    return safe_redirect(url_for('notifications.index'), request.referrer)


@notifications_bp.route('/mark-unread/<int:notif_id>', methods=['POST'])
@login_required
def mark_unread(notif_id):
    notification = Notification.query.filter_by(id=notif_id, user_id=current_user.id).first_or_404()
    notification.is_read = False
    db.session.commit()
    return safe_redirect(url_for('notifications.index'), request.referrer)


@notifications_bp.route('/mark-all-read', methods=['POST'])
@login_required
def mark_all_read():
    Notification.query.filter_by(user_id=current_user.id, is_read=False).update({'is_read': True})
    db.session.commit()
    return safe_redirect(url_for('notifications.index'), request.referrer)


@notifications_bp.route('/delete/<int:notif_id>', methods=['POST'])
@login_required
def delete_notif(notif_id):
    notification = Notification.query.filter_by(id=notif_id, user_id=current_user.id).first_or_404()
    db.session.delete(notification)
    db.session.commit()
    return safe_redirect(url_for('notifications.index'), request.referrer)
