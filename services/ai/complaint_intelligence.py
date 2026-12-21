"""Hybrid Offline Complaint Classifier & Service Priority Prediction Engine."""

import re
from services.ai.service_intelligence import _normalize_issue_key, detect_repeat_failures

SAFETY_WARNING_TEXT = (
    "Safety hazard detected. Advise customer to unplug the appliance immediately "
    "and escalate to an authorized technician."
)

SAFETY_KEYWORDS = (
    'short circuit',
    'electric shock',
    'gas leak',
    'refrigerant leak',
    'overheating',
    'overheat',
    'burning',
    'sparking',
    'sparks',
    'spark',
    'smoke',
    'shock',
    'fire',
    'flame',
    'melted',
    'melting',
)

CATEGORY_RULES = [
    (
        'Power / Electrical',
        'Electrical & PCB Diagnostics Team',
        (
            'short circuit', 'electric shock', 'burning', 'smoke', 'sparking', 'sparks', 'spark',
            'shock', 'overheating', 'overheat', 'fire', 'won\'t turn on', 'wont turn on',
            'not turning on', 'no power', 'power supply', 'voltage', 'charging', 'charger',
            'battery', 'pcb', 'wiring', 'fuse', 'plug', 'tripping', 'dead', 'power',
        ),
    ),
    (
        'Cooling',
        'HVAC & Refrigeration Specialists',
        (
            'not cooling', 'no cooling', 'low cooling', 'cooling', 'refrigerant', 'compressor',
            'freezer', 'defrost', 'thermostat', 'frost', 'chill', 'warm', 'ice',
        ),
    ),
    (
        'Drainage / Leak',
        'Plumbing & Seal Maintenance Team',
        (
            'gas leak', 'water leakage', 'water leak', 'leakage', 'leaking', 'leak',
            'drainage', 'drain', 'clog', 'overflow', 'dripping', 'pipe', 'hose',
        ),
    ),
    (
        'Display / Screen',
        'Display & Panel Repair Specialists',
        (
            'no display', 'blank screen', 'dead pixel', 'touchscreen', 'flickering', 'flicker',
            'cracked', 'screen', 'display', 'backlight', 'pixel', 'hdmi', 'panel',
        ),
    ),
    (
        'Mechanical / Noise',
        'Mechanical & Hardware Technicians',
        (
            'vibrating', 'vibration', 'rattling', 'grinding', 'spinning', 'spin',
            'noisy', 'noise', 'motor', 'drum', 'fan', 'hinge', 'door', 'jammed', 'stuck', 'broken',
        ),
    ),
    (
        'Software / Connectivity',
        'Firmware & Connectivity Support',
        (
            'error code', 'firmware', 'software', 'bluetooth', 'wi-fi', 'wifi', 'network',
            'update', 'pairing', 'sync', 'freezing', 'freeze', 'boot', 'crash', 'hang', 'app',
        ),
    ),
]

LOW_URGENCY_KEYWORDS = (
    'cosmetic', 'scratch', 'scratches', 'dent', 'scuff', 'minor', 'cleaning',
    'routine', 'dust', 'polish', 'paint', 'maintenance', 'checkup',
)

HIGH_URGENCY_KEYWORDS = (
    'not cooling', 'no cooling', 'won\'t turn on', 'wont turn on', 'not turning on',
    'no power', 'dead', 'water leak', 'leaking', 'leakage', 'no display', 'blank screen',
    'broken', 'completely stopped', 'urgent', 'emergency', 'failed', 'compressor',
)

PRIORITY_LADDER = ('Low', 'Normal', 'High', 'Critical')


def _find_matching_keywords(text_lower, candidates):
    matched = []
    for kw in candidates:
        pattern = r'\b' + re.escape(kw) + r'\b'
        if re.search(pattern, text_lower):
            matched.append(kw)
    return matched


def classify_complaint(description, product_category=None, under_warranty=None, repeat_count=0):
    """
    Classify an issue description and predict service priority using deterministic
    offline rules and safety overrides (requires zero external API keys).
    """
    text = str(description or '').strip()
    text_lower = text.lower()

    matched_keywords = []
    selected_category = 'General'
    suggested_team = 'General After-Sales Service Desk'
    best_hits = 0

    for cat_name, team_name, kw_list in CATEGORY_RULES:
        hits = _find_matching_keywords(text_lower, kw_list)
        if len(hits) > best_hits:
            best_hits = len(hits)
            selected_category = cat_name
            suggested_team = team_name
        for kw in hits:
            if kw not in matched_keywords:
                matched_keywords.append(kw)

    # Safety override rule (ALWAYS runs)
    safety_hits = _find_matching_keywords(text_lower, SAFETY_KEYWORDS)
    for kw in safety_hits:
        if kw not in matched_keywords:
            matched_keywords.append(kw)

    if safety_hits:
        return {
            'category': selected_category if selected_category != 'General' else 'Power / Electrical',
            'priority': 'Critical',
            'safety_flag': True,
            'safety_warning': SAFETY_WARNING_TEXT,
            'keywords': matched_keywords,
            'suggested_team': suggested_team if selected_category != 'General' else 'Electrical & PCB Diagnostics Team',
        }

    # Base priority estimation
    high_hits = _find_matching_keywords(text_lower, HIGH_URGENCY_KEYWORDS)
    low_hits = _find_matching_keywords(text_lower, LOW_URGENCY_KEYWORDS)

    if high_hits:
        priority = 'High'
    elif low_hits and not high_hits:
        priority = 'Low'
    else:
        priority = 'Normal'

    # Escalate by one level on repeat failure (repeat_count >= 2)
    try:
        rep_val = int(repeat_count or 0)
    except (ValueError, TypeError):
        rep_val = 0

    if rep_val >= 2:
        idx = PRIORITY_LADDER.index(priority)
        # Non-safety escalation bumps Low->Normal, Normal->High; keeps High at High unless repeat>=3
        if idx < 2:
            priority = PRIORITY_LADDER[idx + 1]
        elif rep_val >= 3 and idx < 3:
            priority = 'Critical'

    # Incorporate warranty status hint in suggested team when active under warranty
    if under_warranty is True and priority == 'Low' and rep_val >= 1:
        priority = 'Normal'

    return {
        'category': selected_category,
        'priority': priority,
        'safety_flag': False,
        'safety_warning': None,
        'keywords': matched_keywords,
        'suggested_team': suggested_team,
    }


def classify_service_records(records, product=None):
    """
    Classify a collection of ServiceHistory records and return a dict keyed by service.id.
    Computes repeat counts per product without mutating database state.
    """
    records_list = list(records or [])
    if not records_list:
        return {}

    # Precompute repeat counts grouped by product_id
    by_product = {}
    for rec in records_list:
        by_product.setdefault(rec.product_id, []).append(rec)

    repeat_counts_by_pid = {}
    for pid, pid_records in by_product.items():
        # Query full history for accurate repeat count if we only received a subset, or use existing when complete
        alerts = detect_repeat_failures(pid)
        counts_map = {}
        for alert in alerts:
            counts_map[alert['category'].strip().lower()] = alert['count']
        repeat_counts_by_pid[pid] = counts_map

    results = {}
    for rec in records_list:
        rec_prod = product if product is not None else getattr(rec, 'product', None)
        prod_cat = getattr(rec_prod, 'category', None) if rec_prod is not None else None
        warranty_status = getattr(rec_prod, 'warranty_status', None) if rec_prod is not None else None
        under_warranty = warranty_status in ('active', 'expiring_soon') if warranty_status is not None else None

        key, _ = _normalize_issue_key(rec)
        rep_count = repeat_counts_by_pid.get(rec.product_id, {}).get(key, 0) if key else 0

        results[rec.id] = classify_complaint(
            getattr(rec, 'issue', '') or getattr(rec, 'issue_description', ''),
            product_category=prod_cat,
            under_warranty=under_warranty,
            repeat_count=rep_count,
        )

    return results
