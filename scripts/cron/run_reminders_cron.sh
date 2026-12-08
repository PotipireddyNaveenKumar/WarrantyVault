#!/usr/bin/env bash
# ==============================================================================
# WarrantyVault — Recurring Warranty Expiry Reminder Task Runner (Linux Cron)
# ==============================================================================
set -euo pipefail

# Resolve project root dynamically to this script's grandparent directory
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"

cd "${PROJECT_DIR}"

# Ensure logs directory exists
mkdir -p "${PROJECT_DIR}/logs"
LOG_FILE="${PROJECT_DIR}/logs/reminders.log"

# Resolve virtual environment python executable
PYTHON_EXE="${PROJECT_DIR}/.venv/bin/python"
if [[ ! -x "${PYTHON_EXE}" ]]; then
    # Fallback to system python3 if venv is not in standard location
    PYTHON_EXE="$(command -v python3 || command -v python)"
fi

if [[ -z "${PYTHON_EXE}" ]]; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] ERROR: Python executable not found." | tee -a "${LOG_FILE}" >&2
    exit 1
fi

# Load environment configuration if available (never prints secrets)
if [[ -f "${PROJECT_DIR}/.env" ]]; then
    set -a
    # Source .env safely without echoing
    # shellcheck source=/dev/null
    source "${PROJECT_DIR}/.env"
    set +a
fi

# Explicit Timezone Enforcement: Default to Asia/Kolkata for local date consistency
export TZ="${TZ:-Asia/Kolkata}"
export REMINDER_TIMEZONE="${REMINDER_TIMEZONE:-Asia/Kolkata}"

echo "==============================================================================" >> "${LOG_FILE}"
echo "[$(date '+%Y-%m-%d %H:%M:%S %Z')] Starting scheduled warranty reminder check..." >> "${LOG_FILE}"

# Execute flask check-reminders command and capture exit code
set +e
"${PYTHON_EXE}" -m flask --app app check-reminders --verbose "$@" >> "${LOG_FILE}" 2>&1
EXIT_CODE=$?
set -e

if [[ ${EXIT_CODE} -eq 0 ]]; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S %Z')] Reminder check completed successfully." >> "${LOG_FILE}"
else
    echo "[$(date '+%Y-%m-%d %H:%M:%S %Z')] ERROR: Reminder check failed with exit code ${EXIT_CODE}." >> "${LOG_FILE}"
fi
echo "==============================================================================" >> "${LOG_FILE}"

exit ${EXIT_CODE}

