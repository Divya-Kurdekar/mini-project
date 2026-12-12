
import os
import re
import sqlite3
import uuid
import math
import secrets

from datetime import datetime

from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    flash,
    session,
    jsonify
)

from werkzeug.security import (
    generate_password_hash,
    check_password_hash
)

from werkzeug.utils import secure_filename

from database import initialize_database, get_db_connection
from language import language_bp


# ==========================================
# 1. APPLICATION CONFIGURATION
# ==========================================

app = Flask(__name__)

app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)

app.register_blueprint(language_bp)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

UPLOAD_FOLDER = os.path.join(BASE_DIR, "static", "uploads")

app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024

ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}

VALID_STATUSES = [
    "Pending",
    "Assigned",
    "Testing",
    "In Progress",
    "Resolved",
    "Rejected"
]

ALLOWED_ROLES = ["citizen", "admin", "officer"]

SECURITY_QUESTIONS = [
    "What is the name of your first school?",
    "What was your childhood nickname?",
    "What is the name of the village where you grew up?",
    "What was the name of your first pet?"
]

PASSWORD_RESET_TIMEOUT = 10 * 60

ALLOWED_TEST_RESULTS = [
    "Safe",
    "Unsafe",
    "Needs Further Testing"
]

os.makedirs(UPLOAD_FOLDER, exist_ok=True)

initialize_database()


# ==========================================
# 2. DATABASE MIGRATION
# ==========================================

# ==========================================
# 2. DATABASE SCHEMA CHECK
# ==========================================

def add_assignment_column():

    connection = get_db_connection()

    try:
        cursor = connection.cursor()

        # Get existing columns from the complaints table.
        cursor.execute("PRAGMA table_info(complaints)")

        existing_columns = {
            row["name"]
            for row in cursor.fetchall()
        }

        # Required columns for complaint assignment and location.
        required_columns = {
            "assigned_to": "INTEGER",
            "district_name": "TEXT",
            "district_code": "TEXT",
            "taluk_name": "TEXT",
            "subdistrict_code": "TEXT"
        }

        # Add only columns that are missing.
        for column_name, column_type in required_columns.items():

            if column_name not in existing_columns:

                cursor.execute(
                    f'ALTER TABLE complaints '
                    f'ADD COLUMN "{column_name}" {column_type}'
                )

                print(f"Added missing column: {column_name}")

        connection.commit()

        print("SQLite complaint schema verified successfully.")

    except sqlite3.Error:
        connection.rollback
        raise

    finally:
        connection.close()





# ==========================================
# 3. HELPER FUNCTIONS
# ==========================================

def allowed_file(filename):

    return (
        "." in filename
        and filename.rsplit(".", 1)[1].lower()
        in ALLOWED_EXTENSIONS
    )


def citizen_logged_in():

    return (
        "user_id" in session
        and session.get("user_role") == "citizen"
    )


def admin_logged_in():

    return (
        "user_id" in session
        and session.get("user_role") == "admin"
    )


def officer_logged_in():

    return (
        "user_id" in session
        and session.get("user_role") == "officer"
    )


def generate_complaint_number():

    return (
        "WQ-"
        + datetime.now().strftime("%Y%m%d")
        + "-"
        + uuid.uuid4().hex[:8].upper()
    )


def record_complaint_update(
    connection,
    complaint_id,
    updated_by,
    status,
    remarks
):

    connection.execute(
        """
        INSERT INTO complaint_updates (
            complaint_id,
            updated_by,
            status,
            remarks
        )
        VALUES (?, ?, ?, ?)
        """,
        (
            complaint_id,
            updated_by,
            status,
            remarks
        )
    )


# ==========================================
# 3A. SIMULATED SMS HELPER
# ==========================================

def create_demo_sms(
    connection,
    citizen_id,
    complaint_id,
    event_type,
    message
):
    """
    Store a simulated SMS message in SQLite.

    IMPORTANT:
    This function does not send a real SMS.
    It only saves a demonstration message.
    """

    citizen = connection.execute(
        """
        SELECT phone
        FROM users
        WHERE id = ?
          AND role = 'citizen'
        """,
        (citizen_id,)
    ).fetchone()

    if citizen is None:

        raise ValueError("Citizen account not found.")

    connection.execute(
        """
        INSERT INTO sms_logs (
            citizen_id,
            complaint_id,
            phone_number,
            event_type,
            message,
            delivery_status
        )
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            citizen_id,
            complaint_id,
            citizen["phone"],
            event_type,
            message,
            "Demo - Not sent"
        )
    )


# ==========================================
# 4. HOMEPAGE DATA
# ==========================================

def get_homepage_data():

    connection = get_db_connection()

    try:

        total_sources = connection.execute(
            "SELECT COUNT(*) FROM water_sources"
        ).fetchone()[0]

        total_tests = connection.execute(
            "SELECT COUNT(*) FROM water_tests"
        ).fetchone()[0]

        total_complaints = connection.execute(
            "SELECT COUNT(*) FROM complaints"
        ).fetchone()[0]

        latest_tests = connection.execute(
            """
            SELECT
                water_tests.id,
                water_tests.ph_value,
                water_tests.tds,
                water_tests.turbidity,
                water_tests.chlorine,
                water_tests.result,
                water_tests.remarks,
                water_tests.tested_at,
                water_sources.source_name,
                water_sources.source_type,
                water_sources.village_name,
                water_sources.ward_name,
                users.full_name AS officer_name
            FROM water_tests
            JOIN water_sources
                ON water_tests.source_id = water_sources.id
            JOIN users
                ON water_tests.officer_id = users.id
            ORDER BY
                water_tests.tested_at DESC,
                water_tests.id DESC
            LIMIT 5
            """
        ).fetchall()

        sources = connection.execute(
            """
            SELECT
                id,
                source_name,
                source_type,
                village_name,
                ward_name,
                location
            FROM water_sources
            ORDER BY created_at DESC, id DESC
            LIMIT 5
            """
        ).fetchall()

        resolved_complaints = connection.execute(
            """
            SELECT
                c.id,
                c.complaint_number,
                c.issue_type,
                c.description,
                c.village_name,
                c.ward_name,
                c.source_name,
                c.source_type,
                c.location,
                u.remarks AS resolution_remarks,
                u.updated_at AS resolved_at
            FROM complaints AS c
            JOIN complaint_updates AS u
                ON u.id = (
                    SELECT u2.id
                    FROM complaint_updates AS u2
                    WHERE u2.complaint_id = c.id
                      AND u2.status = 'Resolved'
                    ORDER BY
                        u2.updated_at DESC,
                        u2.id DESC
                    LIMIT 1
                )
            WHERE c.status = 'Resolved'
            ORDER BY
                u.updated_at DESC,
                c.id DESC
            LIMIT 5
            """
        ).fetchall()

        return {
            "total_sources": total_sources,
            "total_tests": total_tests,
            "total_complaints": total_complaints,
            "latest_tests": [dict(row) for row in latest_tests],
            "sources": [dict(row) for row in sources],
            "resolved_complaints": [
                dict(row) for row in resolved_complaints
            ]
        }

    finally:

        connection.close()


@app.route("/")
def home():

    try:

        data = get_homepage_data()

        return render_template(
            "index.html",
            homepage_data=data,
            **data,
            current_language=session.get("language", "en")
        )

    except sqlite3.Error as error:

        print("Homepage data error:", error)

        fallback = {
            "total_sources": 0,
            "total_tests": 0,
            "total_complaints": 0,
            "latest_tests": [],
            "sources": [],
            "resolved_complaints": []
        }

        return render_template(
            "index.html",
            homepage_data=fallback,
            **fallback,
            current_language=session.get("language", "en")
        )


@app.route("/api/homepage-data")
def homepage_data():

    try:

        data = get_homepage_data()
        return jsonify(data)

    except sqlite3.Error as error:

        print("Homepage API error:", error)

        return jsonify({
            "error": "Unable to load homepage data."
        }), 500


# ==========================================
# 4A. VIEW ALL WATER QUALITY RESULTS
# ==========================================

@app.route("/water-quality-results")
def all_water_quality_results():

    connection = get_db_connection()

    try:

        tests = connection.execute(
            """
            SELECT
                water_tests.id,
                water_tests.ph_value,
                water_tests.tds,
                water_tests.turbidity,
                water_tests.chlorine,
                water_tests.result,
                water_tests.remarks,
                water_tests.tested_at,
                water_sources.source_name,
                water_sources.source_type,
                water_sources.village_name,
                water_sources.ward_name,
                users.full_name AS officer_name
            FROM water_tests
            JOIN water_sources
                ON water_tests.source_id = water_sources.id
            JOIN users
                ON water_tests.officer_id = users.id
            ORDER BY
                water_tests.tested_at DESC,
                water_tests.id DESC
            """
        ).fetchall()

        return render_template(
            "all_water_quality_results.html",
            tests=tests,
            current_language=session.get("language", "en")
        )

    finally:

        connection.close()


# ==========================================
# 4B. VIEW ALL REGISTERED WATER SOURCES
# ==========================================

@app.route("/water-sources")
def all_water_sources():

    connection = get_db_connection()

    try:

        sources = connection.execute(
            """
            SELECT
                id,
                source_name,
                source_type,
                location,
                village_name,
                ward_name,
                latitude,
                longitude,
                created_at
            FROM water_sources
            ORDER BY created_at DESC, id DESC
            """
        ).fetchall()

        return render_template(
            "all_water_sources.html",
            sources=sources,
            current_language=session.get("language", "en")
        )

    finally:

        connection.close()


# ==========================================
# 4C. VIEW ALL RESOLVED COMPLAINTS
# ==========================================

@app.route("/resolved-complaints")
def all_resolved_complaints():

    connection = get_db_connection()

    try:

        complaints = connection.execute(
            """
            SELECT
                c.id,
                c.complaint_number,
                c.issue_type,
                c.description,
                c.village_name,
                c.ward_name,
                c.source_name,
                c.source_type,
                c.location,
                c.status,
                u.remarks AS resolution_remarks,
                u.updated_at AS resolved_at
            FROM complaints AS c
            JOIN complaint_updates AS u
                ON u.id = (
                    SELECT u2.id
                    FROM complaint_updates AS u2
                    WHERE u2.complaint_id = c.id
                      AND u2.status = 'Resolved'
                    ORDER BY
                        u2.updated_at DESC,
                        u2.id DESC
                    LIMIT 1
                )
            WHERE c.status = 'Resolved'
            ORDER BY
                u.updated_at DESC,
                c.id DESC
            """
        ).fetchall()

        return render_template(
            "all_resolved_complaints.html",
            complaints=complaints,
            current_language=session.get("language", "en")
        )

    finally:

        connection.close()


# ==========================================
# 5. CITIZEN REGISTRATION
# ==========================================

@app.route("/register", methods=["GET", "POST"])
def register():

    if request.method == "POST":

        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        security_question = request.form.get(
            "security_question", ""
        ).strip()

        security_answer = request.form.get(
            "security_answer", ""
        ).strip()

        if len(full_name) < 3:

            flash(
                "Full name must contain at least 3 characters.",
                "error"
            )

        elif not re.fullmatch(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):

            flash("Please enter a valid email address.", "error")

        elif not re.fullmatch(r"[6-9][0-9]{9}", phone):

            flash("Enter a valid 10-digit Indian mobile number.", "error")

        elif len(password) < 8:

            flash("Password must contain at least 8 characters.", "error")

        elif password != confirm_password:

            flash("Passwords do not match.", "error")

        elif security_question not in SECURITY_QUESTIONS:

            flash("Please select a valid security question.", "error")

        elif len(security_answer) < 2:

            flash("Security answer must contain at least 2 characters.", "error")

        else:

            connection = get_db_connection()

            try:

                existing_user = connection.execute(
                    """
                    SELECT id FROM users
                    WHERE email = ? OR phone = ?
                    """,
                    (email, phone)
                ).fetchone()

                if existing_user:

                    flash(
                        "This email address or mobile number is already registered.",
                        "error"
                    )

                else:

                    normalized_answer = security_answer.casefold()

                    connection.execute(
                        """
                        INSERT INTO users (
                            full_name,
                            email,
                            phone,
                            password_hash,
                            role,
                            security_question,
                            security_answer_hash
                        )
                        VALUES (?, ?, ?, ?, 'citizen', ?, ?)
                        """,
                        (
                            full_name,
                            email,
                            phone,
                            generate_password_hash(password),
                            security_question,
                            generate_password_hash(normalized_answer)
                        )
                    )

                    connection.commit()

                    flash(
                        "Registration successful! Please log in.",
                        "success"
                    )

                    return redirect(url_for("login", role="citizen"))

            except sqlite3.Error as error:

                connection.rollback()

                print("Registration error:", error)

                flash(
                    "Something went wrong. Please try again.",
                    "error"
                )

            finally:

                connection.close()

    return render_template(
        "register.html",
        security_questions=SECURITY_QUESTIONS
    )


# ==========================================
# 6. CITIZEN, ADMIN AND OFFICER LOGIN
# ==========================================

@app.route("/login", methods=["GET", "POST"])
def login():

    selected_role = request.args.get(
        "role", "citizen"
    ).strip().lower()

    if selected_role not in ALLOWED_ROLES:
        selected_role = "citizen"

    if request.method == "POST":

        email = request.form.get(
            "email", ""
        ).strip().lower()

        password = request.form.get("password", "")

        selected_role = request.form.get(
            "role", "citizen"
        ).strip().lower()

        if selected_role not in ALLOWED_ROLES:
            selected_role = "citizen"

        connection = get_db_connection()

        try:

            user = connection.execute(
                """
                SELECT
                    id,
                    full_name,
                    email,
                    password_hash,
                    role
                FROM users
                WHERE email = ?
                """,
                (email,)
            ).fetchone()

        finally:

            connection.close()

        if user and check_password_hash(
            user["password_hash"],
            password
        ):
            print("LOGIN DEBUG:")
            print("Email received:", email)
            print("Selected role:", selected_role)
            print("Account found:", user is not None)

        if user:
            print("Stored account role:", user["role"])
            print(
        "Password matches:",
        check_password_hash(user["password_hash"], password)
    )

            if user["role"] != selected_role:

                flash(
                    "This account is not registered as "
                    + selected_role.title()
                    + ". Please select the correct login option.",
                    "error"
                )

                return render_template(
                    "login.html",
                    selected_role=selected_role
                )

            selected_language = session.get(
                "language", "en"
            )

            session.clear()

            session["language"] = selected_language
            session["user_id"] = user["id"]
            session["user_name"] = user["full_name"]
            session["user_role"] = user["role"]

            flash("Login successful!", "success")

            if user["role"] == "admin":

                return redirect(url_for("admin_dashboard"))

            elif user["role"] == "officer":

                return redirect(url_for("officer_dashboard"))

            else:

                return redirect(url_for("citizen_dashboard"))

        flash(
            "Invalid email address or password.",
            "error"
        )

    return render_template(
        "login.html",
        selected_role=selected_role
    )


# ==========================================
# 6A. CITIZEN FORGOT PASSWORD
# ==========================================

@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():

    if request.method == "GET":

        session.pop("reset_user_id", None)
        session.pop("reset_verified", None)
        session.pop("reset_expires_at", None)
        session.pop("reset_question", None)

    phase = "email"
    security_question = None

    if request.method == "POST":

        action = request.form.get("action", "").strip()

        # STEP 1: VERIFY EMAIL

        if action == "email":

            email = request.form.get(
                "email", ""
            ).strip().lower()

            connection = get_db_connection()

            try:

                user = connection.execute(
                    """
                    SELECT
                        id,
                        security_question,
                        security_answer_hash
                    FROM users
                    WHERE email = ?
                      AND role = 'citizen'
                    """,
                    (email,)
                ).fetchone()

            finally:

                connection.close()

            if (
                user is None
                or not user["security_question"]
                or not user["security_answer_hash"]
            ):

                flash(
                    "Account not found or security question not configured. "
                    "Please check your details or contact support.",
                    "error"
                )

            else:

                session["reset_user_id"] = user["id"]
                session["reset_question"] = user["security_question"]
                session["reset_verified"] = False

                session["reset_expires_at"] = (
                    datetime.now().timestamp()
                    + PASSWORD_RESET_TIMEOUT
                )

                phase = "answer"
                security_question = user["security_question"]

        # STEP 2: VERIFY SECURITY ANSWER

        elif action == "answer":

            reset_user_id = session.get("reset_user_id")
            expires_at = session.get("reset_expires_at")

            if (
                not reset_user_id
                or not expires_at
                or datetime.now().timestamp() > expires_at
            ):

                session.pop("reset_user_id", None)
                session.pop("reset_question", None)
                session.pop("reset_verified", None)
                session.pop("reset_expires_at", None)

                flash(
                    "Password recovery session expired. Please start again.",
                    "error"
                )

            else:

                answer = request.form.get(
                    "security_answer", ""
                ).strip().casefold()

                connection = get_db_connection()

                try:

                    user = connection.execute(
                        """
                        SELECT security_answer_hash
                        FROM users
                        WHERE id = ? AND role = 'citizen'
                        """,
                        (reset_user_id,)
                    ).fetchone()

                finally:

                    connection.close()

                if (
                    user
                    and user["security_answer_hash"]
                    and check_password_hash(
                        user["security_answer_hash"],
                        answer
                    )
                ):

                    session["reset_verified"] = True
                    phase = "reset"

                else:

                    flash(
                        "Incorrect security answer. Please try again.",
                        "error"
                    )

                    phase = "answer"
                    security_question = session.get("reset_question")

        # STEP 3: RESET PASSWORD

        elif action == "reset":

            reset_user_id = session.get("reset_user_id")
            expires_at = session.get("reset_expires_at")

            if (
                not reset_user_id
                or not session.get("reset_verified")
                or not expires_at
                or datetime.now().timestamp() > expires_at
            ):

                session.pop("reset_user_id", None)
                session.pop("reset_question", None)
                session.pop("reset_verified", None)
                session.pop("reset_expires_at", None)

                flash(
                    "Password recovery session expired. Please start again.",
                    "error"
                )

            else:

                password = request.form.get("password", "")
                confirm_password = request.form.get(
                    "confirm_password", ""
                )

                if len(password) < 8:

                    flash(
                        "Password must contain at least 8 characters.",
                        "error"
                    )

                    phase = "reset"

                elif password != confirm_password:

                    flash("Passwords do not match.", "error")
                    phase = "reset"

                else:

                    connection = get_db_connection()

                    try:

                        connection.execute(
                            """
                            UPDATE users
                            SET password_hash = ?
                            WHERE id = ? AND role = 'citizen'
                            """,
                            (
                                generate_password_hash(password),
                                reset_user_id
                            )
                        )

                        connection.commit()

                    except sqlite3.Error as error:

                        connection.rollback()

                        print("Password reset error:", error)

                        flash(
                            "Unable to reset your password. Please try again.",
                            "error"
                        )

                        phase = "reset"

                    else:

                        session.pop("reset_user_id", None)
                        session.pop("reset_question", None)
                        session.pop("reset_verified", None)
                        session.pop("reset_expires_at", None)

                        flash(
                            "Password changed successfully. Please log in.",
                            "success"
                        )

                        return redirect(
                            url_for("login", role="citizen")
                        )

                    finally:

                        connection.close()

        else:

            flash("Invalid password recovery request.", "error")

    if session.get("reset_verified"):

        phase = "reset"

    elif session.get("reset_user_id"):

        phase = "answer"
        security_question = session.get("reset_question")

    return render_template(
        "forgot_password.html",
        phase=phase,
        security_question=security_question
    )


# ==========================================
# 7. CITIZEN DASHBOARD WITH NOTIFICATIONS
# ==========================================

@app.route("/citizen/dashboard")
def citizen_dashboard():

    if not citizen_logged_in():

        flash("Please log in to continue.", "error")

        return redirect(
            url_for("login", role="citizen")
        )

    connection = get_db_connection()

    try:

        complaints = connection.execute(
            """
            SELECT *
            FROM complaints
            WHERE citizen_id = ?
            ORDER BY created_at DESC, id DESC
            """,
            (session["user_id"],)
        ).fetchall()

        sources = connection.execute(
            """
            SELECT
                id,
                source_name,
                source_type,
                location,
                village_name,
                ward_name
            FROM water_sources
            ORDER BY village_name, ward_name, source_name
            """
        ).fetchall()

        notifications = connection.execute(
            """
            SELECT
                id,
                complaint_id,
                message_en,
                message_kn,
                is_read,
                created_at
            FROM notifications
            WHERE citizen_id = ?
            ORDER BY created_at DESC, id DESC
            LIMIT 20
            """,
            (session["user_id"],)
        ).fetchall()

        unread_count = connection.execute(
            """
            SELECT COUNT(*)
            FROM notifications
            WHERE citizen_id = ?
              AND is_read = 0
            """,
            (session["user_id"],)
        ).fetchone()[0]

        # Count SMS messages for the citizen.
        sms_count = connection.execute(
            """
            SELECT COUNT(*)
            FROM sms_logs
            WHERE citizen_id = ?
            """,
            (session["user_id"],)
        ).fetchone()[0]

        total = len(complaints)

        pending = sum(
            1 for c in complaints
            if c["status"] == "Pending"
        )

        in_progress = sum(
            1 for c in complaints
            if c["status"] in (
                "Assigned",
                "Testing",
                "In Progress"
            )
        )

        resolved = sum(
            1 for c in complaints
            if c["status"] == "Resolved"
        )

        return render_template(
            "citizen_dashboard.html",
            user_name=session["user_name"],
            complaints=complaints,
            sources=sources,
            total=total,
            pending=pending,
            in_progress=in_progress,
            resolved=resolved,
            notifications=notifications,
            unread_count=unread_count,
            sms_count=sms_count
        )

    finally:

        connection.close()


# ==========================================
# 7A. MARK NOTIFICATION AS READ
# ==========================================

@app.route(
    "/citizen/notifications/<int:notification_id>/read",
    methods=["POST"]
)
def mark_notification_read(notification_id):

    if not citizen_logged_in():

        flash(
            "Please log in to continue.",
            "error"
        )

        return redirect(
            url_for("login", role="citizen")
        )

    connection = get_db_connection()

    try:

        connection.execute(
            """
            UPDATE notifications
            SET is_read = 1
            WHERE id = ?
              AND citizen_id = ?
            """,
            (
                notification_id,
                session["user_id"]
            )
        )

        connection.commit()

    except sqlite3.Error as error:

        connection.rollback()

        print("Mark notification read error:", error)

        flash(
            "Unable to update the notification.",
            "error"
        )

    finally:

        connection.close()

    return redirect(
        url_for("citizen_dashboard")
    )


# ==========================================
# 7B. CITIZEN SMS HISTORY
# ==========================================

@app.route("/citizen/sms-history")
def citizen_sms_history():

    if not citizen_logged_in():

        flash(
            "Please log in to continue.",
            "error"
        )

        return redirect(
            url_for("login", role="citizen")
        )

    connection = get_db_connection()

    try:

        sms_messages = connection.execute(
            """
            SELECT
                sms_logs.id,
                sms_logs.phone_number,
                sms_logs.event_type,
                sms_logs.message,
                sms_logs.delivery_status,
                sms_logs.created_at,
                complaints.complaint_number

            FROM sms_logs

            JOIN complaints
                ON sms_logs.complaint_id = complaints.id

            WHERE sms_logs.citizen_id = ?

            ORDER BY
                sms_logs.created_at DESC,
                sms_logs.id DESC
            """,
            (session["user_id"],)
        ).fetchall()

        return render_template(
            "sms_history.html",
            sms_messages=sms_messages
        )

    finally:

        connection.close()


# ==========================================
# 8. CITIZEN PROFILE
# ==========================================

@app.route("/profile", methods=["GET", "POST"])
def profile():

    if not citizen_logged_in():

        flash(
            "Please log in to view your profile.",
            "error"
        )

        return redirect(url_for("login", role="citizen"))

    connection = get_db_connection()

    try:

        if request.method == "POST":

            full_name = request.form.get(
                "full_name", ""
            ).strip()

            email = request.form.get(
                "email", ""
            ).strip().lower()

            phone = request.form.get(
                "phone", ""
            ).strip()

            email_pattern = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"

            if len(full_name) < 3:

                flash(
                    "Full name must contain at least 3 characters.",
                    "error"
                )

            elif not re.fullmatch(email_pattern, email):

                flash("Enter a valid email address.", "error")

            elif not re.fullmatch(r"[6-9][0-9]{9}", phone):

                flash(
                    "Enter a valid 10-digit mobile number.",
                    "error"
                )

            else:

                duplicate = connection.execute(
                    """
                    SELECT id FROM users
                    WHERE (email = ? OR phone = ?)
                    AND id != ?
                    """,
                    (
                        email,
                        phone,
                        session["user_id"]
                    )
                ).fetchone()

                if duplicate:

                    flash(
                        "Email or mobile number is already used.",
                        "error"
                    )

                else:

                    connection.execute(
                        """
                        UPDATE users
                        SET full_name = ?, email = ?, phone = ?
                        WHERE id = ?
                        """,
                        (
                            full_name,
                            email,
                            phone,
                            session["user_id"]
                        )
                    )

                    connection.commit()

                    session["user_name"] = full_name

                    flash(
                        "Profile updated successfully.",
                        "success"
                    )

                    return redirect(url_for("profile"))

        user = connection.execute(
            """
            SELECT id, full_name, email, phone, role
            FROM users
            WHERE id = ?
            """,
            (session["user_id"],)
        ).fetchone()

        if user is None:

            session.clear()

            flash(
                "Account not found. Please log in again.",
                "error"
            )

            return redirect(url_for("login"))

        return render_template(
            "profile.html",
            user=user
        )

    finally:

        connection.close()


# ==========================================
# 8A. CITIZEN SECURITY QUESTION SETUP
# ==========================================

@app.route("/setup-security-question", methods=["GET", "POST"])
def setup_security_question():

    if not citizen_logged_in():

        flash("Please log in as a citizen.", "error")

        return redirect(url_for("login", role="citizen"))

    connection = get_db_connection()

    try:

        user = connection.execute(
            """
            SELECT id, password_hash, security_question
            FROM users
            WHERE id = ? AND role = 'citizen'
            """,
            (session["user_id"],)
        ).fetchone()

        if user is None:

            flash("Account not found.", "error")

            return redirect(url_for("logout"))

        if request.method == "POST":

            current_password = request.form.get(
                "current_password", ""
            )

            security_question = request.form.get(
                "security_question", ""
            ).strip()

            security_answer = request.form.get(
                "security_answer", ""
            ).strip()

            if not check_password_hash(
                user["password_hash"],
                current_password
            ):

                flash("Your current password is incorrect.", "error")

            elif security_question not in SECURITY_QUESTIONS:

                flash("Please select a valid security question.", "error")

            elif len(security_answer) < 2:

                flash(
                    "Security answer must contain at least 2 characters.",
                    "error"
                )

            else:

                connection.execute(
                    """
                    UPDATE users
                    SET security_question = ?,
                        security_answer_hash = ?
                    WHERE id = ? AND role = 'citizen'
                    """,
                    (
                        security_question,
                        generate_password_hash(
                            security_answer.casefold()
                        ),
                        session["user_id"]
                    )
                )

                connection.commit()

                flash(
                    "Security question saved successfully.",
                    "success"
                )

                return redirect(url_for("profile"))

        return render_template(
            "setup_security_question.html",
            security_questions=SECURITY_QUESTIONS,
            current_question=user["security_question"]
        )

    finally:

        connection.close()


# ==========================================
# 9. ADMIN WATER SOURCE MANAGEMENT
# ==========================================

@app.route("/admin/water-sources")
def admin_water_sources():

    if not admin_logged_in():

        flash("Admin access required.", "error")

        return redirect(url_for("login", role="admin"))

    connection = get_db_connection()

    try:

        sources = connection.execute(
            """
            SELECT *
            FROM water_sources
            ORDER BY created_at DESC, id DESC
            """
        ).fetchall()

        return render_template(
            "admin_water_sources.html",
            sources=sources
        )

    finally:

        connection.close()


# ==========================================
# 10. ADMIN REGISTERS WATER SOURCE
# ==========================================

@app.route("/admin/water-sources/create", methods=["POST"])
def create_water_source():

    if not admin_logged_in():

        flash("Admin access required.", "error")

        return redirect(url_for("login", role="admin"))

    source_name = request.form.get("source_name", "").strip()
    source_type = request.form.get("source_type", "").strip()
    village_name = request.form.get("village_name", "").strip()
    ward_name = request.form.get("ward_name", "").strip()
    location = request.form.get("location", "").strip()

    latitude_text = request.form.get("latitude", "").strip()
    longitude_text = request.form.get("longitude", "").strip()

    if not all([
        source_name,
        source_type,
        village_name,
        ward_name,
        location
    ]):

        flash(
            "Please complete all required water source fields.",
            "error"
        )

        return redirect(url_for("admin_water_sources"))

    latitude = None
    longitude = None

    try:

        if latitude_text:
            latitude = float(latitude_text)

        if longitude_text:
            longitude = float(longitude_text)

        if latitude is not None and (
            not math.isfinite(latitude)
            or not -90 <= latitude <= 90
        ):
            raise ValueError

        if longitude is not None and (
            not math.isfinite(longitude)
            or not -180 <= longitude <= 180
        ):
            raise ValueError

    except ValueError:

        flash(
            "Please enter valid latitude and longitude values.",
            "error"
        )

        return redirect(url_for("admin_water_sources"))

    connection = get_db_connection()

    try:

        ward = connection.execute(
            """
            SELECT id
            FROM wards
            WHERE LOWER(ward_name) = LOWER(?)
            AND LOWER(village_name) = LOWER(?)
            """,
            (ward_name, village_name)
        ).fetchone()

        ward_id = ward["id"] if ward else None

        connection.execute(
            """
            INSERT INTO water_sources (
                source_name,
                source_type,
                location,
                ward_id,
                latitude,
                longitude,
                village_name,
                ward_name
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                source_name,
                source_type,
                location,
                ward_id,
                latitude,
                longitude,
                village_name,
                ward_name
            )
        )

        connection.commit()

        flash(
            "Water source registered successfully.",
            "success"
        )

    except sqlite3.Error as error:

        connection.rollback()

        print("Water source registration error:", error)

        flash(
            "Unable to register water source. Please check the database.",
            "error"
        )

    finally:

        connection.close()

    return redirect(url_for("admin_water_sources"))


# ==========================================
# 10A. KARNATAKA DISTRICT AND TALUK APIs
# ==========================================

@app.route("/api/karnataka/districts")
def karnataka_districts_api():

    connection = get_db_connection()

    try:

        districts = connection.execute(
            """
            SELECT district_code, district_name
            FROM karnataka_districts
            ORDER BY LOWER(district_name)
            """
        ).fetchall()

        return jsonify({
            "districts": [
                {
                    "district_code": str(row["district_code"]),
                    "district_name": row["district_name"]
                }
                for row in districts
            ]
        })

    except sqlite3.Error as error:

        print("Karnataka district API error:", error)

        return jsonify({
            "error": "Unable to load districts."
        }), 500

    finally:

        connection.close()


@app.route("/api/karnataka/taluks/<district_code>")
def karnataka_taluks_api(district_code):

    connection = get_db_connection()

    try:

        district = connection.execute(
            """
            SELECT district_code
            FROM karnataka_districts
            WHERE CAST(district_code AS TEXT) = ?
            """,
            (str(district_code),)
        ).fetchone()

        if district is None:

            return jsonify({
                "error": "Invalid district."
            }), 404

        taluks = connection.execute(
            """
            SELECT subdistrict_code, subdistrict_name
            FROM karnataka_taluks
            WHERE CAST(district_code AS TEXT) = ?
            ORDER BY LOWER(subdistrict_name)
            """,
            (str(district_code),)
        ).fetchall()

        return jsonify({
            "taluks": [
                {
                    "subdistrict_code": str(row["subdistrict_code"]),
                    "subdistrict_name": row["subdistrict_name"]
                }
                for row in taluks
            ]
        })

    except sqlite3.Error as error:

        print("Karnataka taluk API error:", error)

        return jsonify({
            "error": "Unable to load taluks."
        }), 500

    finally:

        connection.close()

# ==========================================
# 10B. KARNATAKA VILLAGE API
# ==========================================

@app.route("/api/karnataka/villages/<subdistrict_code>")
def karnataka_villages_api(subdistrict_code):

    connection = get_db_connection()

    try:

        taluk = connection.execute(
            """
            SELECT subdistrict_code
            FROM karnataka_taluks
            WHERE CAST(subdistrict_code AS TEXT) = ?
            """,
            (str(subdistrict_code),)
        ).fetchone()

        if taluk is None:

            return jsonify({
                "error": "Invalid taluk."
            }), 404

        villages = connection.execute(
            """
            SELECT
                village_lgd_code,
                village_name
            FROM karnataka_villages
            WHERE CAST(subdistrict_code AS TEXT) = ?
            ORDER BY LOWER(village_name)
            """,
            (str(subdistrict_code),)
        ).fetchall()

        return jsonify({
            "villages": [
                {
                    "village_code": str(row["village_lgd_code"]),
                    "village_name": row["village_name"]
                }
                for row in villages
            ]
        })

    except sqlite3.Error as error:

        print("Karnataka village API error:", error)

        return jsonify({
            "error": "Unable to load villages."
        }), 500

    finally:

        connection.close()


# ==========================================
# 11. REPORT WATER COMPLAINT
# ==========================================

# ==========================================
# 11. REPORT WATER COMPLAINT
# ==========================================

@app.route("/report-complaint", methods=["GET", "POST"])
def report_complaint():

    if not citizen_logged_in():

        flash(
            "Please log in to report a complaint.",
            "error"
        )

        return redirect(url_for("login", role="citizen"))

    connection = get_db_connection()

    try:

        sources = connection.execute(
            """
            SELECT
                id,
                source_name,
                source_type,
                location,
                village_name,
                ward_name,
                ward_id
            FROM water_sources
            ORDER BY village_name, ward_name, source_name
            """
        ).fetchall()

        if request.method == "POST":

            village_code = request.form.get(
                "village_code", ""
            ).strip()

            ward_name = request.form.get(
                "ward_name", ""
            ).strip()

            source_name = request.form.get(
                "source_name", ""
            ).strip()

            source_type = request.form.get(
                "source_type", ""
            ).strip()

            location = request.form.get(
                "location", ""
            ).strip()

            issue_type = request.form.get(
                "issue_type", ""
            ).strip()

            description = request.form.get(
                "description", ""
            ).strip()

            district_code = request.form.get(
                "district_code", ""
            ).strip()

            taluk_code = request.form.get(
                "taluk_code", ""
            ).strip()

            photo = request.files.get("photo")

            source_id = request.form.get(
                "source_id", type=int
            )

            selected_source = None

            # Check selected water source if provided.
            if source_id:

                selected_source = connection.execute(
                    """
                    SELECT *
                    FROM water_sources
                    WHERE id = ?
                    """,
                    (source_id,)
                ).fetchone()

                if selected_source is None:

                    flash(
                        "Please select a valid water source.",
                        "error"
                    )

                    return render_template(
                        "report_complaint.html",
                        sources=sources,
                        source=None
                    )

                village_name = (
                    selected_source["village_name"] or ""
                )

                ward_name = (
                    selected_source["ward_name"] or ""
                )

                source_name = selected_source["source_name"]
                source_type = selected_source["source_type"]
                location = selected_source["location"]

            # Validate district.
            district = connection.execute(
                """
                SELECT
                    district_code,
                    district_name
                FROM karnataka_districts
                WHERE CAST(district_code AS TEXT) = ?
                """,
                (district_code,)
            ).fetchone() if district_code else None

            if district is None:

                flash(
                    "Please select a valid Karnataka district.",
                    "error"
                )

                return render_template(
                    "report_complaint.html",
                    sources=sources,
                    source=selected_source
                )

            # Validate taluk under the selected district.
            taluk = connection.execute(
                """
                SELECT
                    subdistrict_code,
                    subdistrict_name
                FROM karnataka_taluks
                WHERE CAST(subdistrict_code AS TEXT) = ?
                  AND CAST(district_code AS TEXT) = ?
                """,
                (
                    taluk_code,
                    district_code
                )
            ).fetchone() if taluk_code else None

            if taluk is None:

                flash(
                    "Please select a valid taluk for the selected district.",
                    "error"
                )

                return render_template(
                    "report_complaint.html",
                    sources=sources,
                    source=selected_source
                )

            # Validate village under the selected taluk.
            village = connection.execute(
                """
                SELECT
                    village_lgd_code,
                    village_name
                FROM karnataka_villages
                WHERE CAST(village_lgd_code AS TEXT) = ?
                  AND CAST(subdistrict_code AS TEXT) = ?
                """,
                (
                    village_code,
                    taluk_code
                )
            ).fetchone() if village_code else None

            if village is None:

                flash(
                    "Please select a valid village for the selected taluk.",
                    "error"
                )

                return render_template(
                    "report_complaint.html",
                    sources=sources,
                    source=selected_source
                )

            # Get official names from the database.
            district_name = district["district_name"]
            taluk_name = taluk["subdistrict_name"]
            village_name = village["village_name"]

            # Validate required fields.
            if not all([
                village_name,
                ward_name,
                source_name,
                source_type,
                location,
                issue_type,
                description
            ]):

                flash(
                    "Please complete all required fields.",
                    "error"
                )

                return render_template(
                    "report_complaint.html",
                    sources=sources,
                    source=selected_source
                )

            if len(description) < 10:

                flash(
                    "Please enter at least 10 characters in the description.",
                    "error"
                )

                return render_template(
                    "report_complaint.html",
                    sources=sources,
                    source=selected_source
                )

            # Validate uploaded photo.
            if photo and photo.filename and not allowed_file(photo.filename):

                flash(
                    "Only PNG, JPG, JPEG and WEBP images are allowed.",
                    "error"
                )

                return render_template(
                    "report_complaint.html",
                    sources=sources,
                    source=selected_source
                )

            complaint_number = generate_complaint_number()
            photo_path = None

            # Save uploaded photo.
            if photo and photo.filename:

                original_filename = secure_filename(
                    photo.filename
                )

                extension = original_filename.rsplit(
                    ".", 1
                )[1].lower()

                saved_filename = (
                    uuid.uuid4().hex + "." + extension
                )

                full_photo_path = os.path.join(
                    app.config["UPLOAD_FOLDER"],
                    saved_filename
                )

                photo.save(full_photo_path)

                photo_path = "uploads/" + saved_filename

            # Find ward ID if it exists.
            ward = connection.execute(
                """
                SELECT id
                FROM wards
                WHERE LOWER(ward_name) = LOWER(?)
                  AND LOWER(village_name) = LOWER(?)
                """,
                (
                    ward_name,
                    village_name
                )
            ).fetchone()

            ward_id = (
                selected_source["ward_id"]
                if selected_source
                else (ward["id"] if ward else None)
            )

            # Insert complaint.
            cursor = connection.execute(
                """
                INSERT INTO complaints (
                    complaint_number,
                    citizen_id,
                    source_id,
                    issue_type,
                    description,
                    location,
                    village_name,
                    ward_name,
                    source_name,
                    source_type,
                    photo_path,
                    ward_id,
                    district_name,
                    district_code,
                    taluk_name,
                    subdistrict_code
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    complaint_number,
                    session["user_id"],
                    source_id,
                    issue_type,
                    description,
                    location,
                    village_name,
                    ward_name,
                    source_name,
                    source_type,
                    photo_path,
                    ward_id,
                    district_name,
                    district_code,
                    taluk_name,
                    taluk_code
                )
            )

            complaint_id = cursor.lastrowid

            # Save simulated SMS history.
            create_demo_sms(
                connection,
                session["user_id"],
                complaint_id,
                "Complaint Submitted",
                (
                    "Demo SMS: Your water complaint "
                    + complaint_number
                    + " has been submitted successfully. "
                    "Current status: Pending. "
                    "This is a project demonstration; no real SMS was sent."
                )
            )

            connection.commit()

            flash(
                "Complaint submitted successfully. Complaint ID: "
                + complaint_number,
                "success"
            )

            return redirect(
                url_for("citizen_dashboard")
            )

        return render_template(
            "report_complaint.html",
            sources=sources,
            source=None
        )

    except (sqlite3.Error, ValueError) as error:

        connection.rollback()

        print("Complaint submission error:", error)

        flash(
            "Unable to process your complaint. Please try again.",
            "error"
        )

        return redirect(
            url_for("citizen_dashboard")
        )

    finally:

        connection.close()
# ==========================================
# 11A. PUBLIC RESOLUTION DETAILS
# ==========================================

@app.route("/resolution/<int:complaint_id>")
def public_resolution_detail(complaint_id):

    connection = get_db_connection()

    try:

        complaint = connection.execute(
            """
            SELECT
                c.id,
                c.complaint_number,
                c.issue_type,
                c.description,
                c.village_name,
                c.ward_name,
                c.source_name,
                c.source_type,
                c.location,
                c.status,
                u.remarks AS resolution_remarks,
                u.updated_at AS resolved_at
            FROM complaints AS c
            JOIN complaint_updates AS u
                ON u.id = (
                    SELECT u2.id
                    FROM complaint_updates AS u2
                    WHERE u2.complaint_id = c.id
                      AND u2.status = 'Resolved'
                    ORDER BY
                        u2.updated_at DESC,
                        u2.id DESC
                    LIMIT 1
                )
            WHERE c.id = ?
              AND c.status = 'Resolved'
            """,
            (complaint_id,)
        ).fetchone()

        if complaint is None:

            return render_template(
                "resolution_detail.html",
                complaint=None,
                water_test=None
            ), 404

        water_test = None

        if complaint["source_name"]:

            water_test = connection.execute(
                """
                SELECT
                    ph_value,
                    tds,
                    turbidity,
                    chlorine,
                    result,
                    remarks,
                    tested_at
                FROM water_tests
                WHERE source_id = (
                    SELECT source_id
                    FROM complaints
                    WHERE id = ?
                )
                AND tested_at >= ?
                ORDER BY
                    tested_at DESC,
                    id DESC
                LIMIT 1
                """,
                (
                    complaint_id,
                    complaint["resolved_at"]
                )
            ).fetchone()

        return render_template(
            "resolution_detail.html",
            complaint=complaint,
            water_test=water_test
        )

    finally:

        connection.close()


# ==========================================
# 12. CITIZEN COMPLAINT DETAILS AND HISTORY
# ==========================================

@app.route("/complaint/<int:complaint_id>")
def complaint_detail(complaint_id):

    if not citizen_logged_in():

        flash(
            "Please log in to continue.",
            "error"
        )

        return redirect(url_for("login", role="citizen"))

    connection = get_db_connection()

    try:

        complaint = connection.execute(
            """
            SELECT *
            FROM complaints
            WHERE id = ?
              AND citizen_id = ?
            """,
            (complaint_id, session["user_id"])
        ).fetchone()

        if complaint is None:

            flash("Complaint not found.", "error")

            return redirect(url_for("citizen_dashboard"))

        updates = connection.execute(
            """
            SELECT
                complaint_updates.status,
                complaint_updates.remarks,
                complaint_updates.updated_at,
                users.full_name AS officer_name
            FROM complaint_updates
            JOIN users
                ON complaint_updates.updated_by = users.id
            WHERE complaint_updates.complaint_id = ?
            ORDER BY
                complaint_updates.updated_at ASC,
                complaint_updates.id ASC
            """,
            (complaint_id,)
        ).fetchall()

        return render_template(
            "complaint_detail.html",
            complaint=complaint,
            updates=updates
        )

    finally:

        connection.close()


# ==========================================
# 13. ADMIN DASHBOARD
# ==========================================

@app.route("/admin/dashboard")
def admin_dashboard():

    if not admin_logged_in():

        flash("Admin access required.", "error")

        return redirect(url_for("login", role="admin"))

    connection = get_db_connection()

    try:

        complaints = connection.execute(
            """
            SELECT
                complaints.*,
                users.full_name AS citizen_name,
                users.phone AS citizen_phone,
                officers.full_name AS officer_name
            FROM complaints
            JOIN users
                ON complaints.citizen_id = users.id
            LEFT JOIN users AS officers
                ON complaints.assigned_to = officers.id
            ORDER BY complaints.created_at DESC
            """
        ).fetchall()

        officers = connection.execute(
            """
            SELECT id, full_name, email, phone
            FROM users
            WHERE role = 'officer'
            ORDER BY full_name
            """
        ).fetchall()

        total = len(complaints)

        pending = sum(
            1 for c in complaints
            if c["status"] == "Pending"
        )

        active = sum(
            1 for c in complaints
            if c["status"] in (
                "Assigned",
                "Testing",
                "In Progress"
            )
        )

        resolved = sum(
            1 for c in complaints
            if c["status"] == "Resolved"
        )

        return render_template(
            "admin_dashboard.html",
            admin_name=session["user_name"],
            complaints=complaints,
            officers=officers,
            total=total,
            pending=pending,
            active=active,
            resolved=resolved
        )

    finally:

        connection.close()


# ==========================================
# 14. ADMIN CREATES OFFICER ACCOUNTS
# ==========================================

@app.route("/admin/create-officer", methods=["POST"])
def create_officer():

    if not admin_logged_in():

        flash("Admin access required.", "error")

        return redirect(url_for("login", role="admin"))

    full_name = request.form.get(
        "full_name", ""
    ).strip()

    email = request.form.get(
        "email", ""
    ).strip().lower()

    phone = request.form.get(
        "phone", ""
    ).strip()

    password = request.form.get("password", "")

    email_pattern = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"

    if len(full_name) < 3:

        flash(
            "Officer name must contain at least 3 characters.",
            "error"
        )

    elif not re.fullmatch(email_pattern, email):

        flash(
            "Enter a valid officer email address.",
            "error"
        )

    elif not re.fullmatch(r"[6-9][0-9]{9}", phone):

        flash(
            "Enter a valid 10-digit mobile number.",
            "error"
        )

    elif len(password) < 8:

        flash(
            "Officer password must contain at least 8 characters.",
            "error"
        )

    else:

        connection = get_db_connection()

        try:

            connection.execute(
                """
                INSERT INTO users (
                    full_name,
                    email,
                    phone,
                    password_hash,
                    role
                )
                VALUES (?, ?, ?, ?, 'officer')
                """,
                (
                    full_name,
                    email,
                    phone,
                    generate_password_hash(password)
                )
            )

            connection.commit()

            flash(
                "Officer account created successfully.",
                "success"
            )

        except sqlite3.IntegrityError:

            connection.rollback()

            flash(
                "This email or phone number is already registered.",
                "error"
            )

        finally:

            connection.close()

    return redirect(url_for("admin_dashboard"))


# ==========================================
# 15. ADMIN ASSIGNS COMPLAINT TO OFFICER
# ==========================================

@app.route("/admin/assign/<int:complaint_id>", methods=["POST"])
def assign_complaint(complaint_id):

    if not admin_logged_in():

        flash("Admin access required.", "error")

        return redirect(url_for("login", role="admin"))

    officer_id = request.form.get(
        "officer_id", type=int
    )

    remarks = request.form.get(
        "remarks",
        "Complaint assigned to an officer."
    ).strip()

    if not officer_id:

        flash("Please select an officer.", "error")

        return redirect(url_for("admin_dashboard"))

    connection = get_db_connection()

    try:

        officer = connection.execute(
            """
            SELECT id
            FROM users
            WHERE id = ?
              AND role = 'officer'
            """,
            (officer_id,)
        ).fetchone()

        complaint = connection.execute(
            """
            SELECT
                id,
                status,
                citizen_id,
                complaint_number
            FROM complaints
            WHERE id = ?
            """,
            (complaint_id,)
        ).fetchone()

        if officer is None or complaint is None:

            flash(
                "Invalid officer or complaint.",
                "error"
            )

            return redirect(url_for("admin_dashboard"))

        if complaint["status"] in ("Resolved", "Rejected"):

            flash(
                "A closed complaint cannot be reassigned.",
                "error"
            )

            return redirect(url_for("admin_dashboard"))

        connection.execute(
            """
            UPDATE complaints
            SET assigned_to = ?,
                status = 'Assigned'
            WHERE id = ?
            """,
            (officer_id, complaint_id)
        )

        record_complaint_update(
            connection,
            complaint_id,
            session["user_id"],
            "Assigned",
            remarks or "Complaint assigned to an officer."
        )

        # Create simulated SMS after assignment.
        create_demo_sms(
            connection,
            complaint["citizen_id"],
            complaint_id,
            "Officer Assigned",
            (
                "Demo SMS: Officer assigned to your complaint "
                + complaint["complaint_number"]
                + ". Your complaint is now Assigned. "
                "This is a project demonstration; no real SMS was sent."
            )
        )

        connection.commit()

        flash(
            "Complaint assigned successfully.",
            "success"
        )

    except (sqlite3.Error, ValueError) as error:

        connection.rollback()

        print("Assignment error:", error)

        flash(
            "Unable to assign complaint.",
            "error"
        )

    finally:

        connection.close()

    return redirect(url_for("admin_dashboard"))


# ==========================================
# 16. OFFICER DASHBOARD
# ==========================================

@app.route("/officer/dashboard")
def officer_dashboard():

    if not officer_logged_in():

        flash("Officer access required.", "error")

        return redirect(url_for("login", role="officer"))

    connection = get_db_connection()

    try:

        complaints = connection.execute(
            """
            SELECT
                complaints.*,
                users.full_name AS citizen_name,
                users.phone AS citizen_phone
            FROM complaints
            JOIN users
                ON complaints.citizen_id = users.id
            WHERE complaints.assigned_to = ?
            ORDER BY complaints.created_at DESC
            """,
            (session["user_id"],)
        ).fetchall()

        total = len(complaints)

        pending = sum(
            1 for c in complaints
            if c["status"] == "Assigned"
        )

        testing = sum(
            1 for c in complaints
            if c["status"] == "Testing"
        )

        resolved = sum(
            1 for c in complaints
            if c["status"] == "Resolved"
        )

        return render_template(
            "officer_dashboard.html",
            officer_name=session["user_name"],
            complaints=complaints,
            total=total,
            pending=pending,
            testing=testing,
            resolved=resolved,
            statuses=VALID_STATUSES
        )

    finally:

        connection.close()


# ==========================================
# 17. OFFICER WATER QUALITY TEST ENTRY
# ==========================================

@app.route("/officer/water-tests/new", methods=["GET", "POST"])
def officer_water_test_entry():

    if not officer_logged_in():

        flash("Officer access required.", "error")

        return redirect(url_for("login", role="officer"))

    connection = get_db_connection()

    try:

        sources = connection.execute(
            """
            SELECT
                id,
                source_name,
                source_type,
                location,
                village_name,
                ward_name
            FROM water_sources
            ORDER BY village_name, ward_name, source_name
            """
        ).fetchall()

        if request.method == "POST":

            source_id = request.form.get(
                "source_id", type=int
            )

            ph_text = request.form.get(
                "ph_value", ""
            ).strip()

            tds_text = request.form.get(
                "tds", ""
            ).strip()

            turbidity_text = request.form.get(
                "turbidity", ""
            ).strip()

            chlorine_text = request.form.get(
                "chlorine", ""
            ).strip()

            result = request.form.get(
                "result", ""
            ).strip()

            remarks = request.form.get(
                "remarks", ""
            ).strip()

            source = connection.execute(
                """
                SELECT id
                FROM water_sources
                WHERE id = ?
                """,
                (source_id,)
            ).fetchone() if source_id else None

            if source is None:

                flash(
                    "Please select a valid water source.",
                    "error"
                )

                return render_template(
                    "water_test_form.html",
                    sources=sources
                )

            try:

                if not all([
                    ph_text,
                    tds_text,
                    turbidity_text,
                    chlorine_text
                ]):

                    raise ValueError(
                        "Please enter all four water test measurements."
                    )

                ph_value = float(ph_text)
                tds = float(tds_text)
                turbidity = float(turbidity_text)
                chlorine = float(chlorine_text)

                if not all([
                    math.isfinite(ph_value),
                    math.isfinite(tds),
                    math.isfinite(turbidity),
                    math.isfinite(chlorine)
                ]):

                    raise ValueError(
                        "Measurements must be valid finite numbers."
                    )

                if not 0 <= ph_value <= 14:

                    raise ValueError(
                        "pH must be between 0 and 14."
                    )

                if tds < 0:

                    raise ValueError(
                        "TDS cannot be negative."
                    )

                if turbidity < 0:

                    raise ValueError(
                        "Turbidity cannot be negative."
                    )

                if chlorine < 0:

                    raise ValueError(
                        "Chlorine cannot be negative."
                    )

            except ValueError as error:

                flash(str(error), "error")

                return render_template(
                    "water_test_form.html",
                    sources=sources
                )

            if result not in ALLOWED_TEST_RESULTS:

                flash(
                    "Please select a valid test assessment.",
                    "error"
                )

                return render_template(
                    "water_test_form.html",
                    sources=sources
                )

            if len(remarks) > 1000:

                flash(
                    "Remarks cannot exceed 1000 characters.",
                    "error"
                )

                return render_template(
                    "water_test_form.html",
                    sources=sources
                )

            connection.execute(
                """
                INSERT INTO water_tests (
                    source_id,
                    officer_id,
                    ph_value,
                    turbidity,
                    tds,
                    chlorine,
                    result,
                    remarks
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    source_id,
                    session["user_id"],
                    ph_value,
                    turbidity,
                    tds,
                    chlorine,
                    result,
                    remarks
                )
            )

            connection.commit()

            flash(
                "Water quality test results saved successfully.",
                "success"
            )

            return redirect(
                url_for("officer_water_test_entry")
            )

        return render_template(
            "water_test_form.html",
            sources=sources
        )

    except sqlite3.Error as error:

        connection.rollback()

        print("Water test entry error:", error)

        flash(
            "Unable to save water test results. Please try again.",
            "error"
        )

        return redirect(url_for("officer_dashboard"))

    finally:

        connection.close()


# ==========================================
# 18. OFFICER WATER TEST HISTORY
# ==========================================

@app.route("/officer/water-tests/history")
def officer_water_test_history():

    if not officer_logged_in():

        flash("Officer access required.", "error")

        return redirect(url_for("login", role="officer"))

    connection = get_db_connection()

    try:

        sources = connection.execute(
            """
            SELECT
                id,
                source_name,
                village_name,
                ward_name
            FROM water_sources
            ORDER BY source_name
            """
        ).fetchall()

        source_filter = request.args.get(
            "source_id", ""
        ).strip()

        result_filter = request.args.get(
            "result", ""
        ).strip()

        query = """
            SELECT
                water_tests.id,
                water_tests.ph_value,
                water_tests.tds,
                water_tests.turbidity,
                water_tests.chlorine,
                water_tests.result,
                water_tests.remarks,
                water_tests.tested_at,
                water_sources.source_name,
                water_sources.source_type,
                water_sources.village_name,
                water_sources.ward_name,
                users.full_name AS officer_name
            FROM water_tests
            JOIN water_sources
                ON water_tests.source_id = water_sources.id
            JOIN users
                ON water_tests.officer_id = users.id
            WHERE 1 = 1
        """

        parameters = []

        if source_filter:

            if not source_filter.isdigit():

                flash(
                    "Invalid water source filter.",
                    "error"
                )

                source_filter = ""

            else:

                query += " AND water_tests.source_id = ? "
                parameters.append(int(source_filter))

        if result_filter:

            if result_filter not in ALLOWED_TEST_RESULTS:

                flash(
                    "Invalid assessment filter.",
                    "error"
                )

                result_filter = ""

            else:

                query += " AND water_tests.result = ? "
                parameters.append(result_filter)

        query += """
            ORDER BY
                water_tests.tested_at DESC,
                water_tests.id DESC
        """

        tests = connection.execute(
            query,
            parameters
        ).fetchall()

        return render_template(
            "water_test_history.html",
            tests=tests,
            sources=sources,
            source_filter=source_filter,
            result_filter=result_filter
        )

    except sqlite3.Error as error:

        print("Water test history error:", error)

        flash(
            "Unable to load water test history.",
            "error"
        )

        return redirect(url_for("officer_dashboard"))

    finally:

        connection.close()


# ==========================================
# 19. OFFICER UPDATES COMPLAINT STATUS
# ==========================================

@app.route("/officer/update/<int:complaint_id>", methods=["POST"])
def update_complaint_status(complaint_id):

    if not officer_logged_in():

        flash(
            "Officer access required.",
            "error"
        )

        return redirect(url_for("login", role="officer"))

    new_status = request.form.get(
        "status", ""
    ).strip()

    remarks = request.form.get(
        "remarks", ""
    ).strip()

    if new_status not in VALID_STATUSES:

        flash("Invalid complaint status.", "error")

        return redirect(url_for("officer_dashboard"))

    if len(remarks) < 3:

        flash(
            "Please enter remarks of at least 3 characters.",
            "error"
        )

        return redirect(url_for("officer_dashboard"))

    connection = get_db_connection()

    try:

        complaint = connection.execute(
            """
            SELECT
                id,
                status,
                citizen_id,
                complaint_number
            FROM complaints
            WHERE id = ?
              AND assigned_to = ?
            """,
            (complaint_id, session["user_id"])
        ).fetchone()

        if complaint is None:

            flash(
                "This complaint is not assigned to you.",
                "error"
            )

            return redirect(url_for("officer_dashboard"))

        if complaint["status"] in ("Resolved", "Rejected"):

            flash(
                "This complaint is already closed.",
                "error"
            )

            return redirect(url_for("officer_dashboard"))

        if new_status == "Pending":

            flash(
                "An assigned complaint cannot be changed back to Pending.",
                "error"
            )

            return redirect(url_for("officer_dashboard"))

        connection.execute(
            """
            UPDATE complaints
            SET status = ?
            WHERE id = ?
              AND assigned_to = ?
            """,
            (
                new_status,
                complaint_id,
                session["user_id"]
            )
        )

        record_complaint_update(
            connection,
            complaint_id,
            session["user_id"],
            new_status,
            remarks
        )

        # Create simulated SMS for the status update.
        create_demo_sms(
            connection,
            complaint["citizen_id"],
            complaint_id,
            "Status Updated",
            (
                "Demo SMS: Your complaint "
                + complaint["complaint_number"]
                + " status has been updated to "
                + new_status
                + ". Remarks: "
                + remarks
                + ". This is a project demonstration; no real SMS was sent."
            )
        )

        # Existing database trigger still creates the
        # citizen notification when the status becomes Resolved.
        connection.commit()

        flash(
            "Complaint status updated successfully.",
            "success"
        )

    except (sqlite3.Error, ValueError) as error:

        connection.rollback()

        print("Status update error:", error)

        flash(
            "Unable to update complaint status.",
            "error"
        )

    finally:

        connection.close()

    return redirect(url_for("officer_dashboard"))


# ==========================================
# 20. LOGOUT
# ==========================================

@app.route("/logout")
def logout():

    selected_language = session.get(
        "language", "en"
    )

    session.clear()

    session["language"] = selected_language

    flash(
        "You have been logged out successfully.",
        "success"
    )

    return redirect(url_for("home"))


# ==========================================
# 21. FILE SIZE ERROR
# ==========================================

@app.errorhandler(413)
def file_too_large(error):

    flash(
        "Photo size must not exceed 5 MB.",
        "error"
    )

    return redirect(
        url_for("report_complaint")
    )


# ==========================================
# 22. RUN APPLICATION
# ==========================================

if __name__ == "__main__":

    print("====================================")
    print("Water Quality Reporting System")
    print("====================================")
    print("Application is running on port 5000.")
    print("Protocol: HTTPS")
    print("SMS mode: Demonstration only.")
    print("No real SMS messages will be sent.")
    print("====================================")

    app.run(
    host="0.0.0.0",
    port=5000,
    debug=True
)