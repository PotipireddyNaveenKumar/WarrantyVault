# WarrantyVault — A Digital Warranty, Service and Asset Management System

**WarrantyVault** is a local web application designed to help households and small communities track warranties, organize service records, and prevent missed warranty deadlines.

Developed as a college **Community Service Project (CSP)**, WarrantyVault provides an accessible, self-hosted, and privacy-respecting solution for tracking home appliances, electronics, vehicles, gadgets, and tools.

---

## Table of Contents

1. [Project Overview](#1-project-overview)
2. [Main Features](#2-main-features)
3. [Technology Stack](#3-technology-stack)
4. [Project Folder Structure](#4-project-folder-structure)
5. [Prerequisites](#5-prerequisites)
6. [Installation and Local Setup](#6-installation-and-local-setup)
7. [Running the Application](#7-running-the-application)
8. [Database](#8-database)
9. [File Uploads](#9-file-uploads)
10. [Warranty Reminders](#10-warranty-reminders)
11. [Running Tests](#11-running-tests)
12. [Limitations](#12-limitations)
13. [Project Information](#13-project-information)

---

## 1. Project Overview

### Purpose
In everyday life, households and local community members accumulate numerous home appliances, electronics, tools, and vehicles. However, managing the warranties and maintenance schedules of these assets presents recurring challenges:
* **Lost Paper Receipts & Expired Claims**: Physical invoices and receipts fade or get misplaced over time, leaving owners unable to claim warranty replacements or free repairs when defects occur.
* **Lack of Maintenance Tracking**: Without an organized service history, equipment owners struggle to recall past repair dates, technician contacts, parts replaced, or total maintenance costs.
* **Missed Expiration Deadlines**: Products frequently cross their warranty expiry dates unnoticed, resulting in unnecessary out-of-pocket expenses for repairs that could have been claimed under active warranty.

### Context
WarrantyVault was created as a college Community Service Project (CSP) to solve these problems through a clean, intuitive web portal. It centralizes asset details, keeps digital copies of receipts and warranty cards safe, computes warranty statuses automatically, and generates scheduled milestone alerts before warranties expire.

---

## 2. Main Features

* **User Registration & Login**:
  * Secure local session management with Flask-Login.
  * Password hashing using Werkzeug's secure hash algorithms.
  * Robust CSRF token protection on all forms.
* **Product & Asset Management**:
  * Add, view, edit, and delete registered assets.
  * Five primary categories: **Electronics**, **Home Appliances**, **Vehicles**, **Gadgets**, and **Other**.
  * Track model numbers, serial numbers, purchase dates, warranty duration, and store details.
* **Secure Document Storage**:
  * Upload invoice receipts (PDF) and product photographs (PNG, JPG, JPEG).
  * Strict access control: Uploaded documents are stored privately on local disk and can only be viewed or downloaded by the authenticated product owner.
* **Automatic Warranty Tracking**:
  * Real-time calculation of active warranty days.
  * Dynamic status badges: **Active**, **Expiring Soon**, and **Expired**.
* **Automated Milestone Reminders**:
  * Proactive alerts evaluated at key milestones: **30 days**, **15 days**, **7 days**, **1 day**, and **0 days (day of expiry)**.
  * Duplicate prevention ensures running the reminder engine multiple times on the same day never creates duplicate alerts.
* **In-App Notification Center**:
  * Dedicated notification center showing milestone alerts.
  * Unread badge counter in the top navigation bar.
  * Ability to mark notifications as read individually or all at once.
* **Service & Maintenance History**:
  * Log repairs, routine maintenance, service costs, technician names, and contact numbers.
  * View historical service timelines tied directly to each product.
* **Interactive Dashboard**:
  * High-level summary metric cards: total registered products, active warranties, expiring warranties, and unread notifications.
  * Quick links to add new products or review urgent items.
* **User Profile & Security**:
  * View account details and update account password securely.
* **Responsive SaaS UI**:
  * Polished, modern interface styled with clean typography, subtle borders, and zero external framework bloat.
  * Fully responsive across desktop, tablet, and mobile browsers.
* **Barcode & QR Utilities**:
  * Visual barcode and QR code display for quick product identification.
  * Camera-based scanning support in the browser.

---

## 3. Technology Stack

WarrantyVault uses a lightweight, self-contained local technology stack:

* **Backend**: Python 3, Flask
* **Database**: SQLite with SQLAlchemy ORM
* **Database Migrations**: Flask-Migrate (Alembic)
* **Frontend**: HTML5, CSS3, JavaScript, Jinja2 templates
* **Forms & Validation**: Flask-WTF, WTForms
* **Authentication**: Flask-Login, Werkzeug password hashing
* **Icons & Scanning**: Native SVG icons, JsBarcode, html5-qrcode
* **Testing**: pytest

---

## 4. Project Folder Structure

```text
WarrantyVault/
├── app.py                      # Application entry point, factory (create_app), and error handlers
├── config.py                   # Local configuration settings and environment variable parsing
├── extensions.py               # Shared extensions (db, login_manager, csrf, limiter, migrate)
├── models.py                   # SQLAlchemy database tables and relationships
├── requirements.txt            # Python package dependencies
├── .env.example                # Template for local environment configuration
├── .env                        # Local environment configuration (created locally, excluded from Git)
├── .gitignore                  # Git ignore rules (excludes .env, warrantyvault.db, uploads/)
├── pytest.ini                  # Configuration for pytest test runner
├── warrantyvault.db            # Local SQLite database pre-populated with sample community data
├── migrations/                 # Database schema version control and migrations
│   ├── env.py
│   └── versions/               # Alembic schema version scripts
├── routes/                     # Blueprint route handlers
│   ├── auth.py                 # User authentication, registration, password recovery
│   ├── dashboard.py            # Overview metrics and warranty statistics
│   ├── health.py               # Application health check endpoints
│   ├── notifications.py        # In-app notification center and reminder actions
│   ├── products.py             # Product CRUD, barcode scanning, and document handling
│   ├── profile.py              # User account details and password management
│   └── service.py              # Service and maintenance log management
├── static/                     # Static frontend assets
│   ├── css/
│   │   └── style.css           # Modern SaaS-style responsive layout and styling
│   └── js/
│       └── main.js             # Client-side UI interactions and flash auto-dismissal
├── templates/                  # Jinja2 HTML templates
│   ├── auth/                   # Login, register, and password reset templates
│   ├── dashboard/              # Dashboard view template
│   ├── errors/                 # Branded error pages (400, 403, 404, 500, 503)
│   ├── notifications/          # Notification center template
│   ├── products/               # Product list, add, edit, and detail views
│   ├── profile/                # User profile template
│   ├── service/                # Service log entry and list views
│   └── base.html               # Master layout template with navigation
├── tests/                      # Automated test suite (27 test files)
├── uploads/                    # Private user-uploaded invoices and product photos
├── utils/                      # Helper utility modules
│   ├── email.py                # Email dispatch helper (optional SMTP)
│   └── scheduler.py            # Warranty milestone evaluation logic
└── scripts/                    # Automation and helper scripts
    ├── run_reminders.bat       # Windows batch script for reminder CLI
    ├── run_reminders.ps1       # Windows PowerShell script for reminder CLI
    ├── migrate_sqlite_to_postgres.py # SQLite-to-PostgreSQL data migration script
    └── windows/                # Windows Task Scheduler registration scripts
        ├── register_reminder_task.ps1
        └── WarrantyVault-Reminders.xml
```

### Purpose of Key Files & Directories
* `app.py`: Creates the Flask application, registers blueprints, configures error handlers, and defines CLI commands.
* `config.py`: Loads configuration settings, defines upload folders, session lifetimes, and security headers.
* `models.py`: Defines SQLAlchemy models for `User`, `Product`, `ServiceHistory`, and `Notification`.
* `routes/`: Contains modular blueprint route handlers separating authentication, products, services, profile, and dashboard.
* `templates/`: Contains Jinja2 HTML templates adhering to the modern SaaS design system.
* `static/`: Contains the CSS stylesheet and client-side JavaScript.
* `uploads/`: Stores private user-uploaded documents outside the web root.
* `warrantyvault.db`: The local SQLite database holding application tables and pre-loaded records.
* `tests/`: Automated unit and integration tests covering application logic and UI flows.
* `scripts/`: PowerShell and batch scripts to automate warranty reminder checks on Windows.
* `requirements.txt`: Lists pinned Python dependencies for straightforward installation.

---

## 5. Prerequisites

Before installing WarrantyVault, ensure your local computer meets the following requirements:

* **Python**: Python 3.10 or newer (tested with Python 3.10, 3.11, 3.12, 3.13, and 3.14).
* **Operating System**: Windows 10 or Windows 11.
* **Code Editor**: Visual Studio Code, PyCharm, or any text editor of your choice.
* **Git** *(Optional)*: Recommended if cloning from a repository.

---

## 6. Installation and Local Setup

Follow these step-by-step instructions in Windows PowerShell:

### Step 1: Open the Project Directory
Extract the project archive or navigate to the project directory:
```powershell
cd "path\to\WarrantyVault"
```

### Step 2: Create a Virtual Environment
Create an isolated Python virtual environment inside the `.venv` folder:
```powershell
python -m venv .venv
```

### Step 3: Activate the Virtual Environment
Activate the virtual environment in PowerShell:
```powershell
.\.venv\Scripts\Activate.ps1
```

> [!NOTE]
> If PowerShell displays a script execution error (`Execution_Policies`), enable script execution for the current process:
> ```powershell
> Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope Process
> .\.venv\Scripts\Activate.ps1
> ```

### Step 4: Install Dependencies
Upgrade pip and install the required Python libraries:
```powershell
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### Step 5: Configure the Environment File (`.env`)
Create a local `.env` configuration file from the provided example template:
```powershell
Copy-Item .env.example .env
```
The default settings in `.env.example` work out of the box for local development using the local SQLite database.

### Step 6: Database Initialization
The project repository includes `warrantyvault.db`, which is already pre-configured and populated with sample community products, service history, and notifications.

If you ever need to create a fresh database from scratch, run:
```powershell
flask db upgrade
```

---

## 7. Running the Application

### Start the Server
With your virtual environment activated, start the local development server:
```powershell
python app.py
```

### Access the Application
1. Open any web browser (Chrome, Edge, Firefox).
2. Navigate to:
   ```text
   http://127.0.0.1:5000
   ```
3. Log in using an existing account or click **Register** to create a new user profile.

### Stop the Server
To stop the local server, return to your PowerShell window and press:
```text
Ctrl + C
```

---

## 8. Database

* **Database Engine**: [SQLite](https://www.sqlite.org/), a self-contained, serverless database engine that stores all tables and data in a single local file (`warrantyvault.db`).
* **Zero Configuration**: SQLite requires no external server setup, user permissions, or network ports, making it ideal for local student projects and demonstrations.
* **Pre-Populated Data**: The included `warrantyvault.db` comes pre-populated with realistic household assets (smartphones, refrigerators, washing machines, water purifiers, induction cooktops, etc.) and associated service history records.

> [!WARNING]
> Do **not** delete `warrantyvault.db`. Deleting this file will erase all registered products, uploaded document references, service logs, and sample user accounts.

---

## 9. File Uploads

* **Upload Storage**: All uploaded files are stored in the local `uploads/` folder located in the project root.
* **Supported File Types**:
  * PDF documents (`.pdf`) — typical for invoices, bills, and warranty cards.
  * Images (`.png`, `.jpg`, `.jpeg`) — typical for product photos and serial tags.
* **Maximum File Size**: 16 MB (`MAX_CONTENT_LENGTH = 16 * 1024 * 1024`).
* **Access Security**: Uploaded files are **not** served from a public static URL. Instead, they are retrieved through secure Flask routes (`/products/<id>/attachment/invoice` and `/products/<id>/attachment/image`) that strictly verify that the logged-in user owns the product. Unauthorized users and directory traversal attempts are blocked.
* **Sample Attachments**: The `uploads/` directory contains sample invoices and product images corresponding to the pre-loaded items in `warrantyvault.db` for demonstration purposes.

---

## 10. Warranty Reminders

WarrantyVault includes a built-in reminder evaluation engine (`utils/scheduler.py`) that checks product expiration dates and generates in-app notifications.

### Milestone Schedule
Reminders are created for active products at the following intervals:
* **30 Days Before Expiry**: Early notification to review equipment condition.
* **15 Days Before Expiry**: Mid-range reminder.
* **7 Days Before Expiry**: Urgent one-week alert.
* **1 Day Before Expiry**: Tomorrow-expiry warning.
* **0 Days (Day of Expiry)**: Expiration notice.

### Duplicate Prevention (Idempotency)
Each notification is stamped with a composite unique key (`user_id:product_id:expiry_date:milestone_days`). Running the reminder command multiple times on the same day is completely safe—already issued alerts are skipped automatically.

### Running Reminders Manually
To trigger a reminder check from PowerShell:
```powershell
flask check-reminders
```

#### Optional Command-Line Flags
* **Target a Specific Date** (useful for testing upcoming milestones):
  ```powershell
  flask check-reminders --date 2026-12-31
  ```
* **Simulate Without Saving** (`--dry-run`):
  ```powershell
  flask check-reminders --dry-run
  ```
* **Verbose Output** (`--verbose`):
  ```powershell
  flask check-reminders --verbose
  ```

### Automating Reminders on Windows
To run the reminder check automatically every day, use the helper scripts located in `scripts/`:
* `scripts/run_reminders.ps1` (PowerShell runner)
* `scripts/run_reminders.bat` (Batch runner)

You can register this task in Windows Task Scheduler using the automated setup script:
```powershell
powershell -ExecutionPolicy Bypass -File scripts\windows\register_reminder_task.ps1
```
Alternatively, schedule `scripts/run_reminders.bat` directly via the Windows Task Scheduler UI (`taskschd.msc`).

---

## 11. Running Tests

WarrantyVault includes a comprehensive automated test suite verifying all aspects of authentication, CRUD operations, document security, reminder milestones, and input validation.

### Run with `pytest`
Make sure `pytest` is installed in your virtual environment:
```powershell
pip install pytest
```

Execute the full test suite:
```powershell
pytest
```
Or run using Python module syntax:
```powershell
python -m pytest
```

### Verified Test Results
All 27 test files execute and pass cleanly:
* **277 passed, 74 subtests passed, 0 failures**

---

## 12. Limitations

WarrantyVault is scoped and optimized for local college project demonstration:

1. **Local Scope**: Designed for single-computer use and evaluation.
2. **External Email Delivery**: Password reset token generation works locally. Delivering actual emails to external inboxes requires configuring valid SMTP server credentials (e.g., Gmail, Outlook, SendGrid) in `.env`. If SMTP credentials are not configured, token links are logged locally to the terminal.
3. **Database Concurrency**: SQLite is optimal for single-user local applications. It is not intended for high-concurrency multi-user production workloads.
4. **Reminder Execution**: In a local environment, reminder checks do not run continuously in the background unless triggered manually via `flask check-reminders` or scheduled via Windows Task Scheduler.
5. **Local File Storage**: Uploaded files reside directly on the local hard drive in `uploads/`.

---

## 13. Project Information

* **Project Type**: College Community Service Project (CSP)
* **Application Domain**: Technology-driven community asset, service, and warranty management
* **Platform**: Local Windows demonstration application using Python, Flask, and SQLite
# WarrantyVault
