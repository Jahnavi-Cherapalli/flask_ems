from datetime import timedelta
import os
import re
import smtplib
import uuid
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from functools import wraps

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request, redirect, url_for, session
from itsdangerous import URLSafeTimedSerializer, SignatureExpired, BadSignature
import mysql.connector
from werkzeug.security import generate_password_hash, check_password_hash

from email_service import (
    send_account_created_email,
    send_helpdesk_issue_email,
    send_password_reset_email,
)

load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "ems_super_secret_key_change_in_prod")
app.permanent_session_lifetime = timedelta(days=7)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
# Keep False on plain HTTP (like http://16.171.2.112:5000); set True only when using HTTPS
app.config["SESSION_COOKIE_SECURE"] = False

serializer = URLSafeTimedSerializer(app.secret_key)
HELPDESK_PHONE = "+91 98765 43210"
DEFAULT_ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "jahnavicherapalli@apicalsoftsolution.com")

DEPT_DESIGNATIONS = {
    "Engineering": [
        "Intern",
        "Junior Software Engineer",
        "Software Engineer",
        "Senior Software Engineer",
        "Tech Lead",
        "Engineering Manager",
    ],
    "Human Resources": [
        "HR Intern",
        "HR Executive",
        "Talent Acquisition Specialist",
        "HR Business Partner",
        "HR Manager",
    ],
    "Finance": [
        "Accounts Assistant",
        "Financial Analyst",
        "Accountant",
        "Senior Accountant",
        "Finance Manager",
    ],
    "Marketing": [
        "Marketing Intern",
        "Content Executive",
        "Digital Marketing Specialist",
        "Brand Strategist",
        "Marketing Manager",
    ],
    "Operations": [
        "Operations Coordinator",
        "Process Analyst",
        "Operations Executive",
        "Operations Manager",
    ],
    "Sales": [
        "Sales Executive",
        "Business Development Associate",
        "Account Manager",
        "Sales Lead",
        "Sales Manager",
    ],
}


def get_db_conn():
    return mysql.connector.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=int(os.getenv("DB_PORT", "3306")),
        user=os.getenv("DB_USER", "root"),
        password=os.getenv("DB_PASSWORD", "root1234"),
        database=os.getenv("DB_NAME", "ems_db"),
    )


def mask_phone(phone_val) -> str:
    """Stores full number in DB, displays first 4 digits + '******' (e.g., 9876******)."""
    if not phone_val:
        return "—"
    digits = re.sub(r"\D", "", str(phone_val))
    if len(digits) >= 4:
        return f"{digits[:4]}******"
    return "******"


def get_admin_emails(cursor):
    """Fetch admin emails from users table; fallback to default admin email."""
    try:
        cursor.execute(
            "SELECT email FROM users WHERE LOWER(role) = 'admin' AND email IS NOT NULL AND email != ''"
        )
        rows = cursor.fetchall()
        emails = [row["email"].strip() for row in rows if row.get("email") and row["email"].strip()]
        if emails:
            return list(dict.fromkeys(emails))
    except mysql.connector.Error:
        pass
    return [DEFAULT_ADMIN_EMAIL]


def notify_admins_new_ticket(admin_emails, ticket_code, emp_name, emp_email, subject, category, priority, description):
    smtp_server = os.getenv("SMTP_SERVER", "smtp.gmail.com")
    smtp_port = int(os.getenv("SMTP_PORT", "587"))
    sender_email = os.getenv("SMTP_SENDER_EMAIL")
    app_password = os.getenv("SMTP_APP_PASSWORD")

    if not sender_email or not app_password or not admin_emails:
        return False, "SMTP credentials or admin email not configured"

    msg = MIMEMultipart()
    msg["From"] = sender_email
    msg["To"] = ", ".join(admin_emails)
    msg["Subject"] = f"[EMS Helpdesk #{ticket_code}] {subject}"

    body = (
        f"New Helpdesk Ticket Raised\n"
        f"--------------------------\n"
        f"Ticket ID : {ticket_code}\n"
        f"Employee  : {emp_name} ({emp_email})\n"
        f"Category  : {category}\n"
        f"Priority  : {priority}\n"
        f"Subject   : {subject}\n\n"
        f"Issue Details:\n{description}\n"
    )
    msg.attach(MIMEText(body, "plain"))

    try:
        with smtplib.SMTP(smtp_server, smtp_port) as server:
            server.starttls()
            server.login(sender_email, app_password)
            server.sendmail(sender_email, admin_emails, msg.as_string())
        return True, None
    except Exception as exc:
        return False, str(exc)


def validate_registration(full_name: str, email: str, password: str, department: str, designation: str):
    errors = []
    if len(full_name.strip()) < 2:
        errors.append("Full name must be at least 2 characters long.")
    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email.strip()):
        errors.append("Please enter a valid email address.")
    if not department.strip():
        errors.append("Department is required.")
    if not designation.strip():
        errors.append("Designation is required.")
    if len(password) < 8:
        errors.append("Password must be at least 8 characters long.")
    if not re.search(r"[A-Z]", password):
        errors.append("Password must contain at least one capital (uppercase) letter.")
    return errors


def validate_employee_data(emp_name: str, email: str, department: str, designation: str, salary_raw: str):
    errors = []
    if len(emp_name.strip()) < 2:
        errors.append("Employee name must be at least 2 characters.")
    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email.strip()):
        errors.append("Valid employee email is required.")
    if not department.strip():
        errors.append("Department is required.")
    if not designation.strip():
        errors.append("Designation is required.")
    try:
        salary_val = float(salary_raw)
        if salary_val < 0:
            errors.append("Salary cannot be negative.")
    except (ValueError, TypeError):
        errors.append("Salary must be a valid number.")
        salary_val = 0.0
    return errors, salary_val


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        if session.get("role") != "admin":
            return redirect(url_for("home"))
        return f(*args, **kwargs)
    return decorated


# ---------------- THEME COOKIE & SESSION SYNC ---------------- #
@app.route("/set-theme", methods=["POST"])
def set_theme():
    data = request.get_json(silent=True) or {}
    theme = (data.get("theme") or request.form.get("theme") or "light").strip().lower()
    if theme not in ("light", "dark"):
        theme = "light"

    session["theme"] = theme
    resp = jsonify({"ok": True, "theme": theme})
    resp.set_cookie(
        "ems_theme",
        theme,
        max_age=60 * 60 * 24 * 30,
        path="/",
        samesite="Lax",
        httponly=False,
    )
    return resp


# ---------------- REGISTER ---------------- #
@app.route("/register", methods=["GET", "POST"])
def register():
    errors = []
    form_data = {
        "full_name": "",
        "email": "",
        "phone": "",
        "dept_select": next(iter(DEPT_DESIGNATIONS.keys()), "Other"),
        "dept_other": "",
        "desig_select": "",
        "desig_other": "",
    }

    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone_raw = request.form.get("phone", "").strip()
        phone_digits = re.sub(r"\D", "", phone_raw)
        dept_select = request.form.get("dept_select", "").strip()
        dept_other = request.form.get("dept_other", "").strip()
        desig_select = request.form.get("desig_select", "").strip()
        desig_other = request.form.get("desig_other", "").strip()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        form_data.update({
            "full_name": full_name,
            "email": email,
            "phone": phone_raw,
            "dept_select": dept_select,
            "dept_other": dept_other,
            "desig_select": desig_select,
            "desig_other": desig_other,
        })

        department = dept_other if dept_select == "Other" else dept_select
        designation = desig_other if desig_select == "Other" else desig_select

        if len(full_name) < 2:
            errors.append("Full Name must be at least 2 characters.")
        if not email or "@" not in email:
            errors.append("Valid Email ID is required.")
        if len(phone_digits) != 10:
            errors.append("Please enter a valid 10-digit mobile number.")
        if not department:
            errors.append("Department is required.")
        if not designation:
            errors.append("Designation is required.")
        if len(password) < 8 or not re.search(r"[A-Z]", password):
            errors.append("Password must be at least 8 characters and include at least 1 capital letter (A-Z).")
        if password != confirm_password:
            errors.append("Password and Confirm Password do not match.")

        if not errors:
            conn = get_db_conn()
            cursor = conn.cursor(dictionary=True)
            cursor.execute("SELECT id FROM users WHERE email = %s", (email,))
            existing = cursor.fetchone()

            if existing:
                errors.append("An account with this email already exists.")
                cursor.close()
                conn.close()
            else:
                pw_hash = generate_password_hash(password)
                cursor.execute(
                    """
                    INSERT INTO users (full_name, email, role, department, designation, password_hash)
                    VALUES (%s, %s, 'employee', %s, %s, %s)
                    """,
                    (full_name, email, department, designation, pw_hash),
                )
                cursor.execute(
                    """
                    INSERT INTO employees (emp_name, email, department, designation, salary, phone)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (full_name, email, department, designation, 0.00, phone_digits),
                )
                conn.commit()
                cursor.close()
                conn.close()

                login_url = url_for("login", _external=True)
                ok, err = send_account_created_email(
                    to_email=email,
                    full_name=full_name,
                    login_url=login_url,
                )
                if not ok:
                    print("Registration email failed:", err)

                session["flash_msg"] = "Account created successfully! Please login."
                session["flash_type"] = "success"
                return redirect(url_for("login"))

    return render_template(
        "register.html",
        errors=errors,
        form_data=form_data,
        dept_designations=DEPT_DESIGNATIONS,
    )


# ---------------- LOGIN (EMPLOYEE & ADMIN TABS + SESSION/COOKIES) ---------------- #
@app.route("/", methods=["GET", "POST"])
@app.route("/login", methods=["GET", "POST"])
def login():
    error = None
    registered = request.args.get("registered") == "1"
    login_mode = request.args.get("mode", "employee")
    if login_mode not in ("employee", "admin"):
        login_mode = "employee"

    if request.method == "POST":
        login_mode = request.form.get("login_mode", "employee")
        if login_mode not in ("employee", "admin"):
            login_mode = "employee"

        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not email or not password:
            error = "Both email and password are required."
        else:
            conn = get_db_conn()
            cursor = conn.cursor(dictionary=True)
            cursor.execute("SELECT * FROM users WHERE email = %s", (email,))
            user = cursor.fetchone()
            cursor.close()
            conn.close()

            if user and check_password_hash(user["password_hash"], password):
                if login_mode == "admin" and user["role"] != "admin":
                    error = "This account does not have Admin privileges. Please use Employee Login."
                elif login_mode == "employee" and user["role"] == "admin":
                    error = "Admin account detected. Please switch to the Admin Login tab."
                else:
                    session.permanent = True
                    session["session_id"] = str(uuid.uuid4())
                    session["user_id"] = user["id"]
                    session["full_name"] = user["full_name"]
                    session["email"] = user["email"]
                    session["role"] = user["role"]
                    session["login_view"] = login_mode

                    theme_cookie = (request.cookies.get("ems_theme") or session.get("theme") or "light").lower()
                    if theme_cookie not in ("light", "dark"):
                        theme_cookie = "light"
                    session["theme"] = theme_cookie

                    resp = redirect(url_for("home"))
                    max_age = 60 * 60 * 24 * 7
                    resp.set_cookie(
                        "ems_session_id",
                        session["session_id"],
                        max_age=max_age,
                        path="/",
                        httponly=True,
                        samesite="Lax",
                    )
                    resp.set_cookie(
                        "ems_user_role",
                        user["role"],
                        max_age=max_age,
                        path="/",
                        httponly=False,
                        samesite="Lax",
                    )
                    resp.set_cookie(
                        "ems_theme",
                        theme_cookie,
                        max_age=60 * 60 * 24 * 30,
                        path="/",
                        httponly=False,
                        samesite="Lax",
                    )
                    return resp
            else:
                error = "Invalid email or password."

    return render_template("login.html", error=error, registered=registered, login_mode=login_mode)


# ---------------- HOME PAGE (ID ASCENDING) ---------------- #
@app.route("/home")
@login_required
def home():
    conn = get_db_conn()
    cursor = conn.cursor(dictionary=True)

    cursor.execute("SELECT COUNT(*) AS total_emp FROM employees")
    total_emp = cursor.fetchone()["total_emp"]

    cursor.execute("SELECT COUNT(DISTINCT department) AS total_dept FROM employees")
    total_dept = cursor.fetchone()["total_dept"]

    cursor.execute("SELECT COUNT(*) AS total_users FROM users")
    total_users = cursor.fetchone()["total_users"]

    cursor.execute("SELECT * FROM employees ORDER BY id ASC")
    home_employees = cursor.fetchall()
    for emp in home_employees:
        emp["masked_phone"] = mask_phone(emp.get("phone"))

    cursor.close()
    conn.close()

    is_admin = session.get("role") == "admin"

    return render_template(
        "home.html",
        total_emp=total_emp,
        total_dept=total_dept,
        total_users=total_users,
        home_employees=home_employees,
        is_admin=is_admin,
    )


# ---------------- HELPDESK ALERT ROUTE ---------------- #
@app.route("/helpdesk-alert")
@login_required
def helpdesk_alert():
    emp_name = session.get("full_name", "Employee")
    emp_email = session.get("email", "Unknown Email")
    emp_role = session.get("role", "employee")

    conn = get_db_conn()
    cursor = conn.cursor(dictionary=True)
    admin_emails = get_admin_emails(cursor)
    cursor.close()
    conn.close()

    ok, err = send_helpdesk_issue_email(
        admin_emails=admin_emails,
        emp_name=emp_name,
        emp_email=emp_email,
        emp_role=emp_role,
        helpdesk_phone=HELPDESK_PHONE,
    )

    if ok:
        session["flash_msg"] = "Help desk alert sent to Admin."
        session["flash_type"] = "success"
    else:
        session["flash_msg"] = f"Help desk alert could not be sent ({err})."
        session["flash_type"] = "error"

    return redirect(request.referrer or url_for("helpdesk"))


# ---------------- EMPLOYEE HELPDESK TICKETS ---------------- #
@app.route("/helpdesk", methods=["GET", "POST"])
@login_required
def helpdesk():
    user_id = session["user_id"]
    emp_name = session.get("full_name", "Employee")
    emp_email = session.get("email", "")

    conn = get_db_conn()
    cursor = conn.cursor(dictionary=True)

    if request.method == "POST":
        subject = request.form.get("subject", "").strip()
        category = request.form.get("category", "General").strip()
        priority = request.form.get("priority", "Medium").strip()
        description = request.form.get("description", "").strip()

        if not subject or not description:
            session["flash_msg"] = "Please enter both Subject and Issue Description to raise a ticket."
            session["flash_type"] = "error"
        else:
            ticket_code = f"TKT-{uuid.uuid4().hex[:6].upper()}"
            cursor.execute(
                """
                INSERT INTO helpdesk_tickets
                    (ticket_code, user_id, employee_name, employee_email, subject, category, priority, description, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'Open')
                """,
                (ticket_code, user_id, emp_name, emp_email, subject, category, priority, description),
            )
            conn.commit()

            admin_emails = get_admin_emails(cursor)
            ok, err = notify_admins_new_ticket(
                admin_emails=admin_emails,
                ticket_code=ticket_code,
                emp_name=emp_name,
                emp_email=emp_email,
                subject=subject,
                category=category,
                priority=priority,
                description=description,
            )
            if ok:
                session["flash_msg"] = f"Ticket {ticket_code} created and sent to admin!"
                session["flash_type"] = "success"
            else:
                session["flash_msg"] = f"Ticket {ticket_code} created, but email alert failed: {err}"
                session["flash_type"] = "error"

        cursor.close()
        conn.close()
        return redirect(url_for("helpdesk"))

    cursor.execute(
        """
        SELECT id, ticket_code, subject, category, priority, description, status, admin_reply, assigned_to, created_at
        FROM helpdesk_tickets
        WHERE user_id = %s
        ORDER BY created_at DESC
        """,
        (user_id,),
    )
    my_tickets = cursor.fetchall()
    cursor.close()
    conn.close()

    flash_msg = session.pop("flash_msg", None)
    flash_type = session.pop("flash_type", "success")

    return render_template(
        "helpdesk.html",
        tickets=my_tickets,
        flash_msg=flash_msg,
        flash_type=flash_type,
        is_admin=(session.get("role") == "admin"),
    )


# ---------------- FORGOT PASSWORD ROUTE ---------------- #
@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    message = None
    message_type = "success"

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        if not email:
            message = "Please enter your registered email address."
            message_type = "error"
        else:
            conn = get_db_conn()
            cursor = conn.cursor(dictionary=True)
            cursor.execute("SELECT id, full_name, email FROM users WHERE email = %s", (email,))
            user = cursor.fetchone()
            cursor.close()
            conn.close()

            if user:
                token = serializer.dumps(user["email"], salt="ems-password-reset")
                reset_link = url_for("reset_password", token=token, _external=True)
                ok, err = send_password_reset_email(
                    to_email=user["email"],
                    full_name=user["full_name"],
                    reset_link=reset_link,
                )
                if ok:
                    message = "A password reset link has been sent to your email address."
                else:
                    message = f"Reset link generated, but SMTP isn't configured yet ({err}). Link: {reset_link}"
                    message_type = "error"
            else:
                message = "No account found with that email address."
                message_type = "error"

    return render_template("forgot_password.html", message=message, message_type=message_type)


# ---------------- RESET PASSWORD ROUTE ---------------- #
@app.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    try:
        email = serializer.loads(token, salt="ems-password-reset", max_age=1800)
    except SignatureExpired:
        return render_template("reset_password.html", token=token, error="Reset link has expired. Please request a new one.", done=False)
    except BadSignature:
        return render_template("reset_password.html", token=token, error="Invalid password reset link.", done=False)

    error = None
    done = False

    if request.method == "POST":
        new_password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        if len(new_password) < 8 or not re.search(r"[A-Z]", new_password):
            error = "Password must be at least 8 characters and include at least 1 capital letter (A-Z)."
        elif new_password != confirm_password:
            error = "Password and Confirm Password do not match."
        else:
            pw_hash = generate_password_hash(new_password)
            conn = get_db_conn()
            cursor = conn.cursor()
            cursor.execute("UPDATE users SET password_hash = %s WHERE email = %s", (pw_hash, email))
            conn.commit()
            cursor.close()
            conn.close()
            done = True

    return render_template("reset_password.html", token=token, error=error, done=done)


# ---------------- EMPLOYEES PAGE (SEARCH + ADMIN ADD/VIEW) ---------------- #
@app.route("/employees", methods=["GET", "POST"])
@login_required
def employees():
    message = None
    message_type = "success"
    search_query = request.args.get("q", "").strip()
    is_admin = session.get("role") == "admin"

    conn = get_db_conn()
    cursor = conn.cursor(dictionary=True)

    if request.method == "POST":
        if not is_admin:
            cursor.close()
            conn.close()
            return redirect(url_for("employees"))

        emp_name = request.form.get("emp_name", "").strip()
        emp_email = request.form.get("emp_email", "").strip().lower()
        department = request.form.get("department", "").strip()
        designation = request.form.get("designation", "").strip()
        phone = request.form.get("phone", "").strip()
        salary_raw = request.form.get("salary", "0")

        errors, salary_val = validate_employee_data(
            emp_name, emp_email, department, designation, salary_raw
        )

        if errors:
            message = " | ".join(errors)
            message_type = "error"
        else:
            try:
                cursor.execute(
                    """
                    INSERT INTO employees (emp_name, email, department, designation, salary, phone)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (emp_name, emp_email, department, designation, salary_val, phone),
                )
                conn.commit()
                message = "Employee added successfully."
            except mysql.connector.IntegrityError:
                conn.rollback()
                message = "An employee with this email already exists."
                message_type = "error"
            except mysql.connector.Error as err:
                conn.rollback()
                message = f"Failed to add employee: {err}"
                message_type = "error"

    if search_query:
        like_pattern = f"%{search_query}%"
        cursor.execute(
            """
            SELECT * FROM employees
            WHERE emp_name LIKE %s
               OR email LIKE %s
               OR department LIKE %s
               OR designation LIKE %s
               OR phone LIKE %s
            ORDER BY id ASC
            """,
            (like_pattern, like_pattern, like_pattern, like_pattern, like_pattern),
        )
    else:
        cursor.execute("SELECT * FROM employees ORDER BY id ASC")

    emp_list = cursor.fetchall()
    q_lower = search_query.lower()
    filtered_list = []
    for emp in emp_list:
        emp["masked_phone"] = mask_phone(emp.get("phone"))
        if q_lower:
            combined = " ".join([
                str(emp.get("emp_name", "")),
                str(emp.get("email", "")),
                str(emp.get("department", "")),
                str(emp.get("designation", "")),
                str(emp.get("phone", "")),
                str(emp["masked_phone"]),
            ]).lower()
            if q_lower not in combined:
                continue
        filtered_list.append(emp)

    cursor.close()
    conn.close()

    return render_template(
        "employees.html",
        employees=filtered_list,
        search_query=search_query,
        message=message,
        message_type=message_type,
        is_admin=is_admin,
    )


# ---------------- EDIT / UPDATE EMPLOYEE (ADMIN ONLY) ---------------- #
@app.route("/employees/edit/<int:emp_id>", methods=["POST"])
@admin_required
def edit_employee(emp_id):
    emp_name = request.form.get("emp_name", "").strip()
    emp_email = request.form.get("emp_email", "").strip().lower()
    department = request.form.get("department", "").strip()
    designation = request.form.get("designation", "").strip()
    phone = request.form.get("phone", "").strip()
    salary_raw = request.form.get("salary", "0")

    errors, salary_val = validate_employee_data(
        emp_name, emp_email, department, designation, salary_raw
    )

    if not errors:
        conn = get_db_conn()
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                UPDATE employees
                SET emp_name = %s, email = %s, department = %s,
                    designation = %s, phone = %s, salary = %s
                WHERE id = %s
                """,
                (emp_name, emp_email, department, designation, phone, salary_val, emp_id),
            )
            cursor.execute(
                """
                UPDATE users
                SET full_name = %s, department = %s, designation = %s
                WHERE email = %s
                """,
                (emp_name, department, designation, emp_email),
            )
            conn.commit()
        except mysql.connector.Error:
            conn.rollback()
        finally:
            cursor.close()
            conn.close()

    return redirect(url_for("employees"))


# ---------------- DELETE EMPLOYEE (ADMIN ONLY) ---------------- #
@app.route("/employees/delete/<int:emp_id>", methods=["POST"])
@admin_required
def delete_employee(emp_id):
    conn = get_db_conn()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM employees WHERE id = %s", (emp_id,))
    conn.commit()
    cursor.close()
    conn.close()
    return redirect(url_for("employees"))


# ---------------- ADMIN PAGE ---------------- #
@app.route("/admin", methods=["GET", "POST"])
@admin_required
def admin_panel():
    conn = get_db_conn()
    cursor = conn.cursor(dictionary=True)

    if request.method == "POST":
        target_user_id = request.form.get("user_id")
        new_role = request.form.get("role")
        if new_role in ("admin", "employee") and target_user_id:
            cursor.execute(
                "UPDATE users SET role = %s WHERE id = %s",
                (new_role, target_user_id),
            )
            conn.commit()
            if str(session.get("user_id")) == str(target_user_id):
                session["role"] = new_role

    cursor.execute("SELECT id, full_name, email, role, department, designation, created_at FROM users ORDER BY id ASC")
    users = cursor.fetchall()
    cursor.close()
    conn.close()

    return render_template("admin.html", users=users)


# ---------------- ADMIN TICKETS QUEUE ---------------- #
@app.route("/admin/tickets", methods=["GET", "POST"])
@admin_required
def admin_tickets():
    conn = get_db_conn()
    cursor = conn.cursor(dictionary=True)

    if request.method == "POST":
        ticket_id = request.form.get("ticket_id")
        new_status = request.form.get("status", "Open").strip()
        admin_reply = request.form.get("admin_reply", "").strip()
        assign_to_me = request.form.get("assign_to_me")

        if new_status not in ("Open", "In Progress", "Resolved"):
            new_status = "Open"

        admin_email = session.get("email") or DEFAULT_ADMIN_EMAIL
        if ticket_id:
            if assign_to_me:
                cursor.execute(
                    """
                    UPDATE helpdesk_tickets
                    SET status = %s, admin_reply = %s, assigned_to = %s
                    WHERE id = %s
                    """,
                    (new_status, admin_reply, admin_email, ticket_id),
                )
            else:
                cursor.execute(
                    """
                    UPDATE helpdesk_tickets
                    SET status = %s, admin_reply = %s
                    WHERE id = %s
                    """,
                    (new_status, admin_reply, ticket_id),
                )
            conn.commit()
            session["flash_msg"] = "Ticket updated successfully."
            session["flash_type"] = "success"

        cursor.close()
        conn.close()
        return redirect(url_for("admin_tickets"))

    status_filter = request.args.get("status", "").strip()
    if status_filter in ("Open", "In Progress", "Resolved"):
        cursor.execute(
            "SELECT * FROM helpdesk_tickets WHERE status = %s ORDER BY created_at DESC",
            (status_filter,),
        )
    else:
        cursor.execute("SELECT * FROM helpdesk_tickets ORDER BY created_at DESC")

    all_tickets = cursor.fetchall()
    cursor.close()
    conn.close()

    flash_msg = session.pop("flash_msg", None)
    flash_type = session.pop("flash_type", "success")

    return render_template(
        "admin_tickets.html",
        tickets=all_tickets,
        active_status=status_filter,
        flash_msg=flash_msg,
        flash_type=flash_type,
    )


# ---------------- PROFILE PAGE (EDIT & SAVE TO DB) ---------------- #
@app.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    saved_msg = None
    error_msg = None
    conn = get_db_conn()
    cursor = conn.cursor(dictionary=True)

    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        department = request.form.get("department", "").strip()
        designation = request.form.get("designation", "").strip()

        if len(full_name) < 2 or not department or not designation:
            error_msg = "Please fill all required basic details (*)."
        else:
            try:
                cursor.execute(
                    """
                    UPDATE users
                    SET full_name = %s, department = %s, designation = %s
                    WHERE id = %s
                    """,
                    (full_name, department, designation, session["user_id"]),
                )
                cursor.execute(
                    """
                    UPDATE employees
                    SET emp_name = %s, department = %s, designation = %s
                    WHERE email = %s
                    """,
                    (full_name, department, designation, session["email"]),
                )
                conn.commit()
                session["full_name"] = full_name
                saved_msg = "Profile details saved successfully."
            except mysql.connector.Error as err:
                conn.rollback()
                error_msg = f"Failed to update profile in database: {err}"

    cursor.execute(
        "SELECT id, full_name, email, role, department, designation, created_at FROM users WHERE id = %s",
        (session["user_id"],),
    )
    user_info = cursor.fetchone()
    cursor.close()
    conn.close()

    return render_template("profile.html", user_info=user_info, saved_msg=saved_msg, error_msg=error_msg)


# ---------------- LOGOUT (CLEAR SESSION & COOKIES) ---------------- #
@app.route("/logout")
def logout():
    session.clear()
    resp = redirect(url_for("login"))
    resp.delete_cookie("ems_session_id", path="/")
    resp.delete_cookie("ems_user_role", path="/")
    return resp


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)