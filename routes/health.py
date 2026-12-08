import os
from flask import Blueprint, jsonify, current_app
from sqlalchemy import text
from extensions import db, limiter
from utils.email import validate_smtp_config
from config import is_production_mode

health_bp = Blueprint('health', __name__, url_prefix='/health')


@health_bp.route('/live', methods=['GET'])
@limiter.exempt
def liveness():
    """
    Liveness probe endpoint.
    Confirms that the Flask process is alive and receiving requests.
    Does not expose secrets, credentials, or internal configuration.
    """
    return jsonify({"status": "alive"}), 200


@health_bp.route('/ready', methods=['GET'])
@limiter.exempt
def readiness():
    """
    Readiness probe endpoint.
    Verifies that the application can serve traffic:
    1. Database connectivity verified via SELECT 1.
    2. Upload storage directory exists and is writable (checked non-destructively).

    Returns:
    - HTTP 200 with JSON status when ready.
    - HTTP 503 with JSON status if any required component is unavailable.
    Never exposes credentials, database URLs, or exception stack traces.
    """
    is_ready = True
    db_status = "connected"
    storage_status = "accessible"

    # 1. Database Connectivity Check
    try:
        db.session.execute(text("SELECT 1"))
    except Exception as e:
        is_ready = False
        db_status = "unavailable"
        current_app.logger.error("Readiness probe database check failed: %s", type(e).__name__)

    # 2. Upload Storage Check
    upload_folder = current_app.config.get('UPLOAD_FOLDER')
    if not upload_folder:
        is_ready = False
        storage_status = "unconfigured"
    else:
        try:
            if not os.path.exists(upload_folder):
                os.makedirs(upload_folder, exist_ok=True)
            if not os.access(upload_folder, os.W_OK):
                is_ready = False
                storage_status = "not_writable"
        except Exception as e:
            is_ready = False
            storage_status = "inaccessible"
            current_app.logger.error("Readiness probe storage check failed: %s", type(e).__name__)

    # 3. Transactional Email Readiness Check (MAIL-01 Phase 2)
    is_mail_configured, _, mail_err = validate_smtp_config()
    is_prod = (is_production_mode() or current_app.config.get('ENV') in ('production', 'prod')) and not current_app.config.get('TESTING')
    require_smtp = is_prod or str(current_app.config.get('REQUIRE_SMTP', '')).lower() in ('1', 'true', 'yes')

    if is_mail_configured:
        email_status = "configured"
    else:
        email_status = "unconfigured"
        if require_smtp:
            is_ready = False
            current_app.logger.error("Readiness probe email check failed (SMTP unconfigured in production): %s", mail_err)

    response_payload = {
        "status": "ready" if is_ready else "unhealthy",
        "database": db_status,
        "storage": storage_status,
        "email": email_status
    }

    status_code = 200 if is_ready else 503
    return jsonify(response_payload), status_code

