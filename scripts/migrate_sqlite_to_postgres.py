#!/usr/bin/env python3
"""
SQLite to PostgreSQL Data Migration Tool for WarrantyVault
Migrates all tables (users, products, service_history, notifications) while preserving:
- Primary key IDs and sequence synchronization
- Foreign key referential integrity
- Unique constraints and indexes
- File references (and verifies physical files in uploads/)
- Timestamps, dates, booleans, and floats
- Original SQLite database backup creation before migration
"""

import os
import sys
import shutil
import sqlite3
import datetime
from datetime import datetime as dt, date
import psycopg2
from psycopg2.extras import execute_batch


def create_sqlite_backup(sqlite_path):
    if not os.path.exists(sqlite_path):
        raise FileNotFoundError(f"SQLite database not found at {sqlite_path}")
    timestamp = dt.now().strftime("%Y%m%d_%H%M%S")
    backup_path = f"{sqlite_path}.backup_{timestamp}"
    shutil.copy2(sqlite_path, backup_path)
    return backup_path


def parse_dt(val):
    if val is None or val == "":
        return None
    if isinstance(val, (datetime.datetime, datetime.date)):
        return val
    # Handle ISO formats
    val_str = str(val).strip()
    try:
        return dt.fromisoformat(val_str.replace("Z", "+00:00"))
    except Exception:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return dt.strptime(val_str, fmt)
        except ValueError:
            pass
    return val_str


def parse_date(val):
    if val is None or val == "":
        return None
    if isinstance(val, datetime.date):
        return val
    val_str = str(val).strip()
    try:
        return dt.strptime(val_str[:10], "%Y-%m-%d").date()
    except Exception:
        return val_str


def parse_bool(val):
    if val is None:
        return None
    if isinstance(val, bool):
        return val
    return str(val).strip() in ("1", "true", "True", "t")


def migrate_data(sqlite_path, pg_url, upload_folder=None, dry_run=False):
    print("=" * 80)
    print("WarrantyVault — SQLite to PostgreSQL Data Migration")
    print("=" * 80)

    # 1. Backup SQLite
    backup_file = create_sqlite_backup(sqlite_path)
    print(f"[OK] SQLite backup created: {backup_file}")

    # 2. Connect to SQLite
    s_conn = sqlite3.connect(sqlite_path)
    s_conn.row_factory = sqlite3.Row
    s_cur = s_conn.cursor()

    # 3. Connect to PostgreSQL
    pg_conn = psycopg2.connect(pg_url)
    pg_conn.autocommit = False
    pg_cur = pg_conn.cursor()

    try:
        # Tables to migrate in dependency order
        tables = [
            ("users", [
                "id", "name", "email", "phone", "password_hash", "address", "created_at"
            ]),
            ("products", [
                "id", "user_id", "product_name", "brand", "category", "model_number",
                "serial_number", "invoice_number", "purchase_date", "warranty_months",
                "warranty_expiry_date", "dealer_name", "dealer_phone", "customer_care",
                "service_centre", "service_phone", "purchase_price", "notes",
                "product_image", "invoice_document", "created_at"
            ]),
            ("service_history", [
                "id", "product_id", "service_date", "issue", "technician",
                "repair_cost", "status", "remarks", "created_at"
            ]),
            ("notifications", [
                "id", "user_id", "product_id", "title", "message",
                "notification_type", "is_read", "created_at", "reminder_key"
            ]),
        ]

        # Record Source Counts
        source_counts = {}
        for t, _ in tables:
            s_cur.execute(f"SELECT count(*) FROM {t}")
            source_counts[t] = s_cur.fetchone()[0]
        print(f"[INFO] Source SQLite row counts: {source_counts}")

        if dry_run:
            print("[DRY RUN] Skipping actual PostgreSQL write operations.")
            return True, source_counts, source_counts

        # Migrate each table
        dest_counts = {}
        for table, cols in tables:
            s_cur.execute(f"SELECT {', '.join(cols)} FROM {table} ORDER BY id ASC")
            rows = s_cur.fetchall()
            
            # Clean and convert rows
            cleaned_rows = []
            for r in rows:
                row_dict = dict(r)
                # Apply data type conversions
                for k, v in row_dict.items():
                    if k.endswith("_date"):
                        row_dict[k] = parse_date(v)
                    elif k.endswith("_at"):
                        row_dict[k] = parse_dt(v)
                    elif k == "is_read":
                        row_dict[k] = parse_bool(v)
                    elif k in ("purchase_price", "repair_cost"):
                        row_dict[k] = float(v) if v is not None else None
                    elif k in ("id", "user_id", "product_id", "warranty_months"):
                        row_dict[k] = int(v) if v is not None else None
                cleaned_rows.append(tuple(row_dict[c] for c in cols))

            # Truncate and insert
            pg_cur.execute(f"TRUNCATE TABLE {table} CASCADE;")
            if cleaned_rows:
                col_names = ", ".join(cols)
                val_placeholders = ", ".join(["%s"] * len(cols))
                insert_sql = f"INSERT INTO {table} ({col_names}) VALUES ({val_placeholders})"
                execute_batch(pg_cur, insert_sql, cleaned_rows, page_size=500)

            # Synchronize Sequence
            pg_cur.execute(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), COALESCE((SELECT MAX(id) FROM {table}), 1));")

            # Check dest count
            pg_cur.execute(f"SELECT count(*) FROM {table}")
            dest_counts[table] = pg_cur.fetchone()[0]
            print(f"[OK] Table '{table}': migrated {dest_counts[table]}/{source_counts[table]} rows, sequence synced.")

        # Commit Transaction
        pg_conn.commit()
        print("[OK] Migration transaction committed successfully.")

        # 4. Verify Constraints & Referrals
        print("\n--- Verifying Data Integrity ---")
        # Check source vs dest counts
        mismatches = []
        for t in source_counts:
            if source_counts[t] != dest_counts.get(t):
                mismatches.append(f"{t}: src={source_counts[t]} != dst={dest_counts.get(t)}")
        if mismatches:
            raise ValueError(f"Row count mismatch: {', '.join(mismatches)}")
        print("[OK] All table row counts match perfectly.")

        # Check Foreign Keys
        pg_cur.execute("""
            SELECT count(*) FROM products p LEFT JOIN users u ON p.user_id = u.id WHERE u.id IS NULL;
        """)
        orphaned_prods = pg_cur.fetchone()[0]
        if orphaned_prods != 0:
            raise ValueError(f"Orphaned products found: {orphaned_prods}")

        pg_cur.execute("""
            SELECT count(*) FROM service_history s LEFT JOIN products p ON s.product_id = p.id WHERE p.id IS NULL;
        """)
        orphaned_services = pg_cur.fetchone()[0]
        if orphaned_services != 0:
            raise ValueError(f"Orphaned service history records found: {orphaned_services}")

        pg_cur.execute("""
            SELECT count(*) FROM notifications n LEFT JOIN users u ON n.user_id = u.id WHERE u.id IS NULL;
        """)
        orphaned_notifs = pg_cur.fetchone()[0]
        if orphaned_notifs != 0:
            raise ValueError(f"Orphaned notifications found: {orphaned_notifs}")
        print("[OK] All foreign key relationships verified (0 orphans).")

        # Check Unique Constraints
        pg_cur.execute("SELECT email, count(*) FROM users GROUP BY email HAVING count(*) > 1;")
        dup_emails = pg_cur.fetchall()
        if dup_emails:
            raise ValueError(f"Duplicate emails found: {dup_emails}")

        pg_cur.execute("SELECT reminder_key, count(*) FROM notifications WHERE reminder_key IS NOT NULL GROUP BY reminder_key HAVING count(*) > 1;")
        dup_reminders = pg_cur.fetchall()
        if dup_reminders:
            raise ValueError(f"Duplicate reminder_keys found: {dup_reminders}")
        print("[OK] Unique constraints verified: users.email and notifications.reminder_key.")

        # 5. Verify File References
        if upload_folder and os.path.exists(upload_folder):
            pg_cur.execute("SELECT product_image, invoice_document FROM products;")
            prods = pg_cur.fetchall()
            files_referenced = []
            for img, inv in prods:
                if img:
                    files_referenced.append(img)
                if inv:
                    files_referenced.append(inv)

            missing_files = []
            for f in files_referenced:
                full_path = os.path.join(upload_folder, f)
                if not os.path.isfile(full_path):
                    missing_files.append(f)

            print(f"[OK] Total file references in PostgreSQL: {len(files_referenced)}")
            if missing_files:
                raise FileNotFoundError(f"Missing referenced upload files: {missing_files}")
            print(f"[OK] All {len(files_referenced)} file references successfully resolve in {upload_folder}.")

        return True, source_counts, dest_counts

    except Exception as e:
        pg_conn.rollback()
        print(f"[ERROR] Migration failed: {e}", file=sys.stderr)
        raise
    finally:
        s_conn.close()
        pg_conn.close()


if __name__ == "__main__":
    sqlite_db = os.environ.get("SQLITE_DATABASE", "warrantyvault.db")
    pg_db_url = os.environ.get("DATABASE_URL")
    if not pg_db_url:
        print("ERROR: DATABASE_URL environment variable is required.", file=sys.stderr)
        sys.exit(1)
    
    upload_dir = os.environ.get("UPLOAD_FOLDER", os.path.abspath("uploads"))
    is_dry_run = "--dry-run" in sys.argv

    success, src, dst = migrate_data(sqlite_db, pg_db_url, upload_folder=upload_dir, dry_run=is_dry_run)
    if success:
        print("\nPostgreSQL Data Migration Completed Successfully!")
        sys.exit(0)
    sys.exit(1)

