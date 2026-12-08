"""
Warranty Expiry Reminder Processor.
Evaluates registered products against reminder milestones (30, 15, 7, 1, and 0 days)
and creates in-app Notification records with idempotent duplicate prevention.
"""
from datetime import date, datetime
import time
from zoneinfo import ZoneInfo
from sqlalchemy.exc import IntegrityError
from extensions import db
from models import Product, Notification

REMINDER_MILESTONES = [30, 15, 7, 1, 0]


def get_current_reminder_date(tz_name=None):
    """
    Resolve today's calendar date according to the configured deployment timezone.
    Defaults to 'Asia/Kolkata' or current_app.config['REMINDER_TIMEZONE'].
    Falls back to date.today() if timezone is invalid or unresolvable.
    """
    if not tz_name:
        try:
            from flask import current_app
            if current_app:
                tz_name = current_app.config.get('REMINDER_TIMEZONE', 'Asia/Kolkata')
        except Exception:
            pass
    tz_name = tz_name or 'Asia/Kolkata'
    try:
        return datetime.now(ZoneInfo(tz_name)).date()
    except Exception:
        return date.today()


def check_warranty_reminders(app=None, target_date=None, dry_run=False):
    """
    Check warranty expiration milestones and generate in-app notifications.

    Parameters:
    - app: Optional Flask application instance. If supplied, runs within app.app_context().
    - target_date: Optional datetime.date object. Defaults to date.today().
                   Allows deterministic automated testing and CLI date simulation.
    - dry_run: Optional boolean. Defaults to False. If True, simulates reminder evaluation
               without creating or committing notification records in the database.

    Returns:
    - dict: Summary of execution containing products_checked, reminders_created,
            duplicates_skipped, products_ignored, dry_run status, and detailed item events.
    """
    def _execute():
        start_time = time.perf_counter()
        eval_date = target_date or get_current_reminder_date()
        summary = {
            'target_date': eval_date.isoformat(),
            'dry_run': bool(dry_run),
            'products_checked': 0,
            'reminders_created': 0,
            'duplicates_skipped': 0,
            'products_ignored': 0,
            'failures': 0,
            'details': []
        }

        staged_candidates = []
        staged_keys = set()

        try:
            with db.session.no_autoflush:
                products = Product.query.all()
                for product in products:
                    summary['products_checked'] += 1

                    # 1. Skip products without a warranty expiry date, coercing defensively
                    raw_expiry = product.warranty_expiry_date
                    if not raw_expiry:
                        summary['products_ignored'] += 1
                        summary['details'].append({
                            'action': 'ignored',
                            'product_id': product.id,
                            'product_name': product.product_name,
                            'reason': 'No warranty expiry date'
                        })
                        continue

                    if isinstance(raw_expiry, datetime):
                        exp_date = raw_expiry.date()
                    elif isinstance(raw_expiry, date):
                        exp_date = raw_expiry
                    elif isinstance(raw_expiry, str):
                        try:
                            exp_date = date.fromisoformat(raw_expiry.strip())
                        except Exception:
                            summary['products_ignored'] += 1
                            summary['details'].append({
                                'action': 'ignored',
                                'product_id': product.id,
                                'product_name': product.product_name,
                                'reason': f"Invalid warranty expiry date format: '{raw_expiry}'"
                            })
                            continue
                    else:
                        summary['products_ignored'] += 1
                        continue

                    days_left = (exp_date - eval_date).days

                    # 2. Skip products that expired prior to the evaluated date
                    if days_left < 0:
                        summary['products_ignored'] += 1
                        summary['details'].append({
                            'action': 'ignored',
                            'product_id': product.id,
                            'product_name': product.product_name,
                            'reason': f'Warranty already expired ({abs(days_left)} days ago)'
                        })
                        continue

                    # 3. Skip products not matching any designated milestone
                    if days_left not in REMINDER_MILESTONES:
                        summary['products_ignored'] += 1
                        continue

                    expiry_str = exp_date.strftime('%d %b %Y')

                    # 4. Configure milestone payload according to existing conventions
                    if days_left == 0:
                        ntype = 'danger'
                        title = f"Warranty Expired – {product.product_name}"
                        msg = (f"❌ Your {product.brand} {product.product_name} warranty has expired today "
                               f"({expiry_str}). Contact the service centre for paid repairs.")
                        milestone_text = f"expired today ({expiry_str})"
                    elif days_left == 1:
                        ntype = 'warning'
                        title = f"Warranty Reminder – {product.product_name}"
                        msg = (f"⚠️ Your {product.brand} {product.product_name} warranty expires "
                               f"TOMORROW ({expiry_str})!")
                        milestone_text = f"expires TOMORROW ({expiry_str})"
                    else:
                        ntype = 'warning'
                        title = f"Warranty Reminder – {product.product_name}"
                        msg = (f"🔔 Your {product.brand} {product.product_name} warranty expires in "
                               f"{days_left} days on {expiry_str}.")
                        milestone_text = f"expires in {days_left} days on {expiry_str}"

                    # 5. Database-Level Duplicate Prevention
                    # Stable Uniqueness Key: user_id:product_id:warranty_expiry_date:milestone
                    rem_key = f"{product.user_id}:{product.id}:{exp_date.isoformat()}:{days_left}"

                    if rem_key in staged_keys:
                        summary['duplicates_skipped'] += 1
                        summary['details'].append({
                            'action': 'skipped',
                            'product_id': product.id,
                            'product_name': product.product_name,
                            'milestone': days_left,
                            'reason': 'Duplicate reminder already queued in this batch'
                        })
                        continue

                    # Fast check against reminder_key or legacy milestone text
                    existing_milestone = Notification.query.filter_by(reminder_key=rem_key).first()
                    if not existing_milestone:
                        existing_milestone = Notification.query.filter_by(
                            user_id=product.user_id,
                            product_id=product.id,
                            notification_type=ntype
                        ).filter(
                            Notification.message.like(f"%{milestone_text}%")
                        ).first()

                    if existing_milestone:
                        summary['duplicates_skipped'] += 1
                        summary['details'].append({
                            'action': 'skipped',
                            'product_id': product.id,
                            'product_name': product.product_name,
                            'milestone': days_left,
                            'reason': 'Duplicate reminder already exists for this milestone'
                        })
                        continue

                    # 6. Dry-run evaluation: simulate creation without writing to database
                    if dry_run:
                        summary['reminders_created'] += 1
                        summary['details'].append({
                            'action': 'dry_run_create',
                            'product_id': product.id,
                            'product_name': product.product_name,
                            'milestone': days_left,
                            'notification_type': ntype,
                            'reason': 'Would create in database (dry-run mode)'
                        })
                        continue

                    # 7. Collect Notification candidate
                    notif = Notification(
                        user_id=product.user_id,
                        product_id=product.id,
                        title=title,
                        message=msg,
                        notification_type=ntype,
                        reminder_key=rem_key,
                    )
                    staged_keys.add(rem_key)
                    staged_candidates.append((product, notif, days_left, ntype))
                    summary['reminders_created'] += 1
                    summary['details'].append({
                        'action': 'created',
                        'product_id': product.id,
                        'product_name': product.product_name,
                        'milestone': days_left,
                        'notification_type': ntype
                    })

            if not dry_run and staged_candidates:
                for _, notif, _, _ in staged_candidates:
                    db.session.add(notif)
                try:
                    db.session.commit()
                except IntegrityError:
                    # Concurrent collision caught on batch commit:
                    # Roll back the aborted batch transaction and process candidates individually
                    # so that non-conflicting valid notifications are not lost.
                    db.session.rollback()
                    summary['reminders_created'] = 0
                    summary['details'] = [d for d in summary['details'] if d.get('action') != 'created']

                    for prod, candidate_notif, d_left, notif_type in staged_candidates:
                        # Check if committed by the concurrent worker in the meantime
                        if Notification.query.filter_by(reminder_key=candidate_notif.reminder_key).first():
                            summary['duplicates_skipped'] += 1
                            summary['details'].append({
                                'action': 'skipped',
                                'product_id': prod.id,
                                'product_name': prod.product_name,
                                'milestone': d_left,
                                'reason': 'Database uniqueness constraint prevented concurrent duplicate'
                            })
                        else:
                            fresh_notif = Notification(
                                user_id=candidate_notif.user_id,
                                product_id=candidate_notif.product_id,
                                title=candidate_notif.title,
                                message=candidate_notif.message,
                                notification_type=candidate_notif.notification_type,
                                reminder_key=candidate_notif.reminder_key
                            )
                            db.session.add(fresh_notif)
                            try:
                                db.session.commit()
                                summary['reminders_created'] += 1
                                summary['details'].append({
                                    'action': 'created',
                                    'product_id': prod.id,
                                    'product_name': prod.product_name,
                                    'milestone': d_left,
                                    'notification_type': notif_type
                                })
                            except IntegrityError:
                                db.session.rollback()
                                summary['duplicates_skipped'] += 1
                                summary['details'].append({
                                    'action': 'skipped',
                                    'product_id': prod.id,
                                    'product_name': prod.product_name,
                                    'milestone': d_left,
                                    'reason': 'Database uniqueness constraint prevented concurrent duplicate'
                                })
                            except Exception as item_err:
                                db.session.rollback()
                                summary['failures'] += 1
                                summary['details'].append({
                                    'action': 'failed',
                                    'product_id': prod.id,
                                    'product_name': prod.product_name,
                                    'milestone': d_left,
                                    'reason': f'Item error: {item_err}'
                                })
            elif not dry_run:
                db.session.commit()

            summary['duration_seconds'] = round(time.perf_counter() - start_time, 4)
            return summary

        except Exception as e:
            db.session.rollback()
            raise e

    if app:
        with app.app_context():
            return _execute()
    return _execute()
