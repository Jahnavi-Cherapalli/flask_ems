import os
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent / ".env")
except ImportError:
    env_path = Path(__file__).resolve().parent / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

SMTP_SERVER = os.getenv("SMTP_SERVER", "smtp.gmail.com")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_SENDER_EMAIL = os.getenv("SMTP_SENDER_EMAIL", "").strip()
SMTP_APP_PASSWORD = os.getenv("SMTP_APP_PASSWORD", "").strip()


def _is_configured():
    return bool(SMTP_SENDER_EMAIL and SMTP_APP_PASSWORD)


def _send_html_email(to_emails, subject, html_body):
    if isinstance(to_emails, str):
        to_emails = [to_emails]

    to_emails = [addr.strip() for addr in to_emails if addr and addr.strip()]
    if not to_emails:
        return False, "No recipient email address found."

    if not _is_configured():
        return False, "SMTP_SENDER_EMAIL or SMTP_APP_PASSWORD is missing in .env file."

    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = SMTP_SENDER_EMAIL
        msg["To"] = ", ".join(to_emails)
        msg.attach(MIMEText(html_body, "html"))

        with smtplib.SMTP(SMTP_SERVER, SMTP_PORT, timeout=15) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(SMTP_SENDER_EMAIL, SMTP_APP_PASSWORD)
            server.sendmail(SMTP_SENDER_EMAIL, to_emails, msg.as_string())

        return True, None
    except Exception as exc:
        return False, str(exc)


def send_account_created_email(to_email, full_name, login_url):
    subject = "Welcome to EMS - Account Created Successfully"
    html_body = f"""
    <div style="font-family: Arial, sans-serif; line-height: 1.6; color: #1e293b;">
        <h2>Account Created Successfully</h2>
        <p>Hi {full_name},</p>
        <p>Your Employee Management System (EMS) account has been created successfully.</p>
        <p><a href="{login_url}" style="display:inline-block;padding:10px 16px;background:#2563eb;color:#fff;text-decoration:none;border-radius:6px;">Login here</a></p>
        <p>Or copy this link: <a href="{login_url}">{login_url}</a></p>
    </div>
    """
    return _send_html_email(to_email, subject, html_body)


def send_helpdesk_issue_email(admin_emails, emp_name, emp_email, emp_role, helpdesk_phone):
    subject = f"EMS Help Desk Alert - {emp_name}"
    html_body = f"""
    <div style="font-family: Arial, sans-serif; line-height: 1.6; color: #1e293b;">
        <h3>Employee Help Desk Alert</h3>
        <p>An employee clicked the Help Desk contact link in the EMS navbar.</p>
        <ul>
            <li><strong>Name:</strong> {emp_name}</li>
            <li><strong>Email:</strong> {emp_email}</li>
            <li><strong>Role:</strong> {emp_role}</li>
            <li><strong>Help Desk Phone:</strong> {helpdesk_phone}</li>
        </ul>
    </div>
    """
    return _send_html_email(admin_emails, subject, html_body)


def send_password_reset_email(to_email, full_name, reset_link):
    subject = "EMS Password Reset Request"
    html_body = f"""
    <div style="font-family: Arial, sans-serif; line-height: 1.6; color: #1e293b;">
        <h2>Reset Your Password</h2>
        <p>Hi {full_name},</p>
        <p>Click the button below to reset your EMS password (valid for 30 minutes):</p>
        <p><a href="{reset_link}" style="display:inline-block;padding:10px 16px;background:#16a34a;color:#fff;text-decoration:none;border-radius:6px;">Reset Password</a></p>
        <p>Or open this link: <a href="{reset_link}">{reset_link}</a></p>
    </div>
    """
    return _send_html_email(to_email, subject, html_body)