import os
import re
import socket
import smtplib
import email.utils
from email.message import EmailMessage
from flask import current_app


def sanitize_error_message(raw_msg: str) -> str:
    """
    Mask potential secrets, passwords, tokens, and credentials in error messages.
    """
    if not raw_msg:
        return ""
    text = str(raw_msg)
    text = re.sub(r'(password|secret|token|key|auth|pass)=([^\s&]+)', r'\1=***', text, flags=re.IGNORECASE)
    text = re.sub(r'://([^:]+):([^@]+)@', r'://\1:***@', text)
    return text


def validate_smtp_config():
    """
    Validates current SMTP configuration parameters.
    Returns: (is_configured: bool, config_dict: dict, error_message: str or None)
    """
    mail_server = (current_app.config.get('MAIL_SERVER') or os.environ.get('MAIL_SERVER') or '').strip()
    if not mail_server:
        return False, {}, "MAIL_SERVER is not configured."

    try:
        raw_port = current_app.config.get('MAIL_PORT')
        if raw_port is None or raw_port == '':
            raw_port = os.environ.get('MAIL_PORT')
        if raw_port is None or raw_port == '':
            raw_port = 587
        port = int(raw_port)
        if port < 1 or port > 65535:
            return False, {}, f"Invalid MAIL_PORT '{port}'. Must be between 1 and 65535."
    except (ValueError, TypeError):
        return False, {}, "MAIL_PORT must be an integer."

    raw_tls = current_app.config.get('MAIL_USE_TLS')
    if raw_tls is None:
        raw_tls = os.environ.get('MAIL_USE_TLS', 'true')
    use_tls = str(raw_tls).lower() in ('1', 'true', 'yes')

    raw_ssl = current_app.config.get('MAIL_USE_SSL')
    if raw_ssl is None:
        raw_ssl = os.environ.get('MAIL_USE_SSL', 'false')
    use_ssl = str(raw_ssl).lower() in ('1', 'true', 'yes')
    username = (current_app.config.get('MAIL_USERNAME') or os.environ.get('MAIL_USERNAME') or '').strip() or None
    password = (current_app.config.get('MAIL_PASSWORD') or os.environ.get('MAIL_PASSWORD') or '').strip() or None
    raw_sender = (current_app.config.get('MAIL_DEFAULT_SENDER') or os.environ.get('MAIL_DEFAULT_SENDER') or 'no-reply@warrantyvault.local').strip()
    sender_name = (current_app.config.get('MAIL_SENDER_NAME') or os.environ.get('MAIL_SENDER_NAME') or '').strip()
    parsed_name, parsed_addr = email.utils.parseaddr(raw_sender)
    clean_addr = parsed_addr if parsed_addr else raw_sender
    final_name = sender_name or parsed_name
    sender = email.utils.formataddr((final_name, clean_addr)) if final_name else clean_addr

    try:
        timeout = float(current_app.config.get('MAIL_TIMEOUT') or os.environ.get('MAIL_TIMEOUT') or 10.0)
    except (ValueError, TypeError):
        timeout = 10.0

    config = {
        'server': mail_server,
        'port': port,
        'use_tls': use_tls,
        'use_ssl': use_ssl,
        'username': username,
        'password': password,
        'sender': sender,
        'timeout': timeout,
    }
    return True, config, None


def send_email(to_email: str, subject: str, text_body: str, html_body: str = None) -> tuple[bool, str | None]:
    """
    Dispatches an email via SMTP.
    Never reports success unless the message was actually accepted by the SMTP server.

    Returns:
    - (True, None) if successfully delivered to the SMTP transport.
    - (False, error_description) if unconfigured, connection failed, auth failed, or timed out.
    """
    is_configured, cfg, config_err = validate_smtp_config()
    if not is_configured:
        current_app.logger.info("Email dispatch skipped: %s", config_err)
        return False, config_err

    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = cfg['sender']
    msg['To'] = to_email
    msg.set_content(text_body)
    if html_body:
        msg.add_alternative(html_body, subtype='html')

    server = None
    try:
        if cfg['use_ssl']:
            server = smtplib.SMTP_SSL(cfg['server'], cfg['port'], timeout=cfg['timeout'])
        else:
            server = smtplib.SMTP(cfg['server'], cfg['port'], timeout=cfg['timeout'])
            if cfg['use_tls']:
                server.starttls()

        if cfg['username'] and cfg['password']:
            server.login(cfg['username'], cfg['password'])

        server.send_message(msg)
        current_app.logger.info("Email '%s' successfully dispatched to %s", subject, to_email)
        return True, None

    except smtplib.SMTPAuthenticationError as e:
        raw_error = e.smtp_error.decode(errors='replace') if isinstance(e.smtp_error, bytes) else str(e)
        err_msg = sanitize_error_message(f"SMTP authentication failed (invalid credentials): {raw_error}")
        current_app.logger.error("Failed to send email to %s: %s", to_email, err_msg)
        return False, err_msg

    except smtplib.SMTPRecipientsRefused as e:
        err_msg = sanitize_error_message(f"Recipient address rejected by SMTP provider: {e}")
        current_app.logger.error("Failed to send email to %s: %s", to_email, err_msg)
        return False, err_msg

    except (smtplib.SMTPConnectError, ConnectionRefusedError, socket.gaierror) as e:
        err_msg = sanitize_error_message(f"Unable to connect to SMTP server '{cfg['server']}:{cfg['port']}': {e}")
        current_app.logger.error("Failed to send email to %s: %s", to_email, err_msg)
        return False, err_msg

    except (socket.timeout, TimeoutError) as e:
        err_msg = sanitize_error_message(f"SMTP connection timed out after {cfg['timeout']}s: {e}")
        current_app.logger.error("Failed to send email to %s: %s", to_email, err_msg)
        return False, err_msg

    except smtplib.SMTPException as e:
        err_msg = sanitize_error_message(f"SMTP protocol error: {e}")
        current_app.logger.error("Failed to send email to %s: %s", to_email, err_msg)
        return False, err_msg

    except Exception as e:
        err_msg = sanitize_error_message(f"Unexpected email dispatch error: {e}")
        current_app.logger.error("Failed to send email to %s: %s", to_email, err_msg)
        return False, err_msg

    finally:
        if server is not None:
            try:
                server.quit()
            except Exception:
                pass


def send_password_reset_email(to_email: str, reset_url: str) -> tuple[bool, str | None]:
    """
    Constructs and sends a password reset email.
    """
    # Safe developer link logging (dev mode only)
    if current_app.debug and current_app.config.get('ALLOW_DEV_RESET_LOG'):
        current_app.logger.info("[DEV ONLY] Password reset link for %s: %s", to_email, reset_url)

    subject = "WarrantyVault — Password Reset Request"
    text_body = (
        f"Hello,\n\n"
        f"A password reset was requested for your WarrantyVault account ({to_email}).\n\n"
        f"To reset your password, visit the following link:\n"
        f"{reset_url}\n\n"
        f"This link expires in 30 minutes and can only be used once.\n"
        f"If you did not make this request, you can safely ignore this email.\n\n"
        f"Best regards,\nThe WarrantyVault Team"
    )
    html_body = f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Reset Your Password</title>
</head>
<body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background-color: #f8fafc; margin: 0; padding: 24px; color: #1e293b;">
  <table width="100%" border="0" cellspacing="0" cellpadding="0" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; border: 1px solid #e2e8f0; overflow: hidden;">
    <tr>
      <td style="padding: 24px 32px; background-color: #0f172a; text-align: left;">
        <span style="font-size: 20px; font-weight: 700; color: #ffffff; letter-spacing: -0.5px;">WarrantyVault</span>
      </td>
    </tr>
    <tr>
      <td style="padding: 32px;">
        <h1 style="font-size: 20px; font-weight: 600; margin: 0 0 16px; color: #0f172a;">Password Reset Request</h1>
        <p style="font-size: 14px; line-height: 1.6; color: #475569; margin: 0 0 24px;">
          A password reset was requested for your WarrantyVault account (<strong>{to_email}</strong>). Click the button below to choose a new password:
        </p>
        <div style="text-align: center; margin: 32px 0;">
          <a href="{reset_url}" style="display: inline-block; background-color: #2563eb; color: #ffffff; text-decoration: none; font-size: 14px; font-weight: 600; padding: 12px 28px; border-radius: 6px;">Reset Password</a>
        </div>
        <p style="font-size: 13px; line-height: 1.5; color: #64748b; margin: 24px 0 0;">
          Or copy and paste this link into your browser:<br>
          <a href="{reset_url}" style="color: #2563eb; word-break: break-all;">{reset_url}</a>
        </p>
        <hr style="border: none; border-top: 1px solid #e2e8f0; margin: 24px 0;">
        <p style="font-size: 12px; color: #94a3b8; margin: 0; line-height: 1.5;">
          This link expires in 30 minutes and can only be used once.<br>
          If you did not request this password reset, you can safely ignore this email.
        </p>
      </td>
    </tr>
  </table>
</body>
</html>"""
    return send_email(to_email, subject, text_body, html_body=html_body)


def send_verification_email(to_email: str, verify_url: str) -> tuple[bool, str | None]:
    """
    Constructs and sends an email change verification email.
    """
    if current_app.debug and current_app.config.get('ALLOW_DEV_RESET_LOG'):
        current_app.logger.info("[DEV ONLY] Email verification link for %s: %s", to_email, verify_url)

    subject = "WarrantyVault — Verify Your New Email Address"
    text_body = (
        f"Hello,\n\n"
        f"You requested to update your WarrantyVault account email to {to_email}.\n\n"
        f"To confirm this change, visit the following link:\n"
        f"{verify_url}\n\n"
        f"This link expires in 30 minutes. Your account email will remain unchanged until you verify this address.\n"
        f"If you did not request this, please contact support or ignore this message.\n\n"
        f"Best regards,\nThe WarrantyVault Team"
    )
    html_body = f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Verify Your Email Address</title>
</head>
<body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background-color: #f8fafc; margin: 0; padding: 24px; color: #1e293b;">
  <table width="100%" border="0" cellspacing="0" cellpadding="0" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; border: 1px solid #e2e8f0; overflow: hidden;">
    <tr>
      <td style="padding: 24px 32px; background-color: #0f172a; text-align: left;">
        <span style="font-size: 20px; font-weight: 700; color: #ffffff; letter-spacing: -0.5px;">WarrantyVault</span>
      </td>
    </tr>
    <tr>
      <td style="padding: 32px;">
        <h1 style="font-size: 20px; font-weight: 600; margin: 0 0 16px; color: #0f172a;">Verify Your New Email Address</h1>
        <p style="font-size: 14px; line-height: 1.6; color: #475569; margin: 0 0 24px;">
          You requested to update your WarrantyVault account email to <strong>{to_email}</strong>. Click the button below to confirm and activate this email address:
        </p>
        <div style="text-align: center; margin: 32px 0;">
          <a href="{verify_url}" style="display: inline-block; background-color: #2563eb; color: #ffffff; text-decoration: none; font-size: 14px; font-weight: 600; padding: 12px 28px; border-radius: 6px;">Verify Email Address</a>
        </div>
        <p style="font-size: 13px; line-height: 1.5; color: #64748b; margin: 24px 0 0;">
          Or copy and paste this link into your browser:<br>
          <a href="{verify_url}" style="color: #2563eb; word-break: break-all;">{verify_url}</a>
        </p>
        <hr style="border: none; border-top: 1px solid #e2e8f0; margin: 24px 0;">
        <p style="font-size: 12px; color: #94a3b8; margin: 0; line-height: 1.5;">
          This verification link expires in 30 minutes.<br>
          If you did not request this change, please ignore this email or contact support.
        </p>
      </td>
    </tr>
  </table>
</body>
</html>"""
    return send_email(to_email, subject, text_body, html_body=html_body)
