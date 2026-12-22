"""
Smart Attendance System with Face Recognition
==============================================
Final Year Project — Muhammad Saif
BS Software Engineering, The Islamia University of Bahawalpur (expected 2028)

A Flask + SQLite web application with six modules:
  1. Authentication      — admin / teacher / student roles, hashed passwords
  2. Student Registration— CRUD for student records
  3. Face Enrollment     — upload/capture face photos, store 128-d encodings
  4. Attendance Marking  — recognise faces in an image, mark present once
  5. Dashboard & Reports — attendance %, filters, CSV export
  6. Notifications       — in-app absence log (optional email via config)

Face recognition uses `face_recognition` (dlib) when installed. Without it
the app still runs in a clearly labelled manual-marking mode; it never
pretends a face was recognised. See face_engine.py and README.md.

Run:  python app.py   then open http://127.0.0.1:5000
Demo admin login is seeded automatically (see README.md).
"""

import base64
import csv
import io
import json
import os
import smtplib
import sqlite3
import uuid
from datetime import date, datetime
from email.message import EmailMessage
from functools import wraps

from flask import (
    Flask,
    Response,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

import face_engine

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATABASE = os.path.join(BASE_DIR, "instance", "attendance.db")
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}

app = Flask(__name__)
app.config.update(
    # Change this secret key before any real deployment.
    SECRET_KEY=os.environ.get("SECRET_KEY", "dev-only-change-me"),
    MAX_CONTENT_LENGTH=16 * 1024 * 1024,  # 16 MB upload limit
    # Optional email notifications. Leave blank to keep email disabled;
    # absence notifications are always recorded in-app.
    SMTP_HOST=os.environ.get("SMTP_HOST", ""),
    SMTP_PORT=int(os.environ.get("SMTP_PORT", "587")),
    SMTP_USER=os.environ.get("SMTP_USER", ""),
    SMTP_PASSWORD=os.environ.get("SMTP_PASSWORD", ""),
    SMTP_FROM=os.environ.get("SMTP_FROM", ""),
)

# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------


def get_db():
    """Return one SQLite connection per request (Flask `g` pattern)."""
    if "db" not in g:
        os.makedirs(os.path.dirname(DATABASE), exist_ok=True)
        g.db = sqlite3.connect(DATABASE)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(_error):
    db = g.pop("db", None)
    if db is not None:
        db.close()


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    full_name     TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('admin', 'teacher', 'student')),
    student_id    INTEGER REFERENCES students(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS students (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    roll_no    TEXT UNIQUE NOT NULL,
    name       TEXT NOT NULL,
    email      TEXT DEFAULT '',
    class_name TEXT DEFAULT '',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS face_encodings (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    encoding   TEXT,               -- JSON list of 128 floats; NULL in fallback mode
    image_path TEXT DEFAULT '',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS subjects (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS attendance (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    date       TEXT NOT NULL,      -- ISO date YYYY-MM-DD
    status     TEXT NOT NULL DEFAULT 'present' CHECK (status IN ('present', 'absent')),
    method     TEXT NOT NULL DEFAULT 'manual'
               CHECK (method IN ('face_recognition', 'manual')),
    marked_by  INTEGER REFERENCES users(id),
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (student_id, subject_id, date)   -- prevents duplicate marking
);

CREATE TABLE IF NOT EXISTS notifications (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER REFERENCES students(id) ON DELETE CASCADE,
    message    TEXT NOT NULL,
    is_read    INTEGER NOT NULL DEFAULT 0,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
"""


def init_db():
    """Create tables and seed demo accounts/subjects on first run."""
    os.makedirs(os.path.join(UPLOAD_DIR, "faces"), exist_ok=True)
    os.makedirs(os.path.join(UPLOAD_DIR, "attendance"), exist_ok=True)
    db = sqlite3.connect(DATABASE)
    db.executescript(SCHEMA)

    # Seed demo users only when the users table is empty.
    if db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        demo_users = [
            ("admin", "admin123", "System Administrator", "admin"),
            ("teacher", "teacher123", "Demo Teacher", "teacher"),
        ]
        for username, password, full_name, role in demo_users:
            db.execute(
                "INSERT INTO users (username, password_hash, full_name, role) "
                "VALUES (?, ?, ?, ?)",
                (username, generate_password_hash(password), full_name, role),
            )

    if db.execute("SELECT COUNT(*) FROM subjects").fetchone()[0] == 0:
        for code, name in [
            ("SE-401", "Software Engineering"),
            ("CS-302", "Database Systems"),
            ("AI-405", "Artificial Intelligence"),
        ]:
            db.execute("INSERT INTO subjects (code, name) VALUES (?, ?)", (code, name))

    db.commit()
    db.close()


# ---------------------------------------------------------------------------
# Authentication (Module 1)
# ---------------------------------------------------------------------------


def current_user():
    user_id = session.get("user_id")
    if not user_id:
        return None
    return get_db().execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


@app.context_processor
def inject_globals():
    return {
        "current_user": current_user(),
        "face_available": face_engine.FACE_RECOGNITION_AVAILABLE,
        "engine_message": face_engine.ENGINE_MESSAGE,
        "today": date.today().isoformat(),
    }


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("user_id"):
            flash("Please log in to continue.", "warning")
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapped


def role_required(*roles):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            user = current_user()
            if user["role"] not in roles:
                flash("You do not have permission to access that page.", "danger")
                return redirect(url_for("dashboard"))
            return view(*args, **kwargs)

        return wrapped

    return decorator


@app.route("/")
def index():
    return redirect(url_for("dashboard" if session.get("user_id") else "login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = get_db().execute(
            "SELECT * FROM users WHERE username = ?", (username,)
        ).fetchone()
        if user and check_password_hash(user["password_hash"], password):
            session.clear()
            session["user_id"] = user["id"]
            flash(f"Welcome back, {user['full_name']}.", "success")
            return redirect(url_for("dashboard"))
        flash("Invalid username or password.", "danger")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("login"))


# ---------------------------------------------------------------------------
# Dashboard (Module 5, overview)
# ---------------------------------------------------------------------------


@app.route("/dashboard")
@login_required
def dashboard():
    db = get_db()
    user = current_user()
    stats = {
        "students": db.execute("SELECT COUNT(*) FROM students").fetchone()[0],
        "subjects": db.execute("SELECT COUNT(*) FROM subjects").fetchone()[0],
        "enrolled": db.execute(
            "SELECT COUNT(DISTINCT student_id) FROM face_encodings"
        ).fetchone()[0],
        "present_today": db.execute(
            "SELECT COUNT(*) FROM attendance WHERE date = ? AND status = 'present'",
            (date.today().isoformat(),),
        ).fetchone()[0],
        "unread_notifications": db.execute(
            "SELECT COUNT(*) FROM notifications WHERE is_read = 0"
        ).fetchone()[0],
    }
    # Students see only their own attendance summary.
    my_attendance = []
    if user["role"] == "student" and user["student_id"]:
        my_attendance = db.execute(
            """
            SELECT s.code, s.name, a.date, a.status, a.method
            FROM attendance a JOIN subjects s ON s.id = a.subject_id
            WHERE a.student_id = ? ORDER BY a.date DESC LIMIT 20
            """,
            (user["student_id"],),
        ).fetchall()
    recent = db.execute(
        """
        SELECT st.name, st.roll_no, s.code, a.date, a.method
        FROM attendance a
        JOIN students st ON st.id = a.student_id
        JOIN subjects s ON s.id = a.subject_id
        ORDER BY a.id DESC LIMIT 10
        """
    ).fetchall()
    return render_template(
        "dashboard.html", stats=stats, recent=recent, my_attendance=my_attendance
    )


# ---------------------------------------------------------------------------
# Student registration (Module 2) — CRUD
# ---------------------------------------------------------------------------


@app.route("/students")
@role_required("admin", "teacher")
def students():
    rows = get_db().execute(
        """
        SELECT st.*,
               (SELECT COUNT(*) FROM face_encodings f WHERE f.student_id = st.id)
                   AS face_count
        FROM students st ORDER BY st.roll_no
        """
    ).fetchall()
    return render_template("students.html", students=rows)


@app.route("/students/new", methods=["GET", "POST"])
@role_required("admin", "teacher")
def student_new():
    if request.method == "POST":
        return save_student()
    return render_template("student_form.html", student=None)


@app.route("/students/<int:student_id>/edit", methods=["GET", "POST"])
@role_required("admin", "teacher")
def student_edit(student_id):
    student = get_db().execute(
        "SELECT * FROM students WHERE id = ?", (student_id,)
    ).fetchone()
    if student is None:
        flash("Student not found.", "danger")
        return redirect(url_for("students"))
    if request.method == "POST":
        return save_student(student_id)
    return render_template("student_form.html", student=student)


def save_student(student_id=None):
    roll_no = request.form.get("roll_no", "").strip()
    name = request.form.get("name", "").strip()
    email = request.form.get("email", "").strip()
    class_name = request.form.get("class_name", "").strip()
    if not roll_no or not name:
        flash("Roll number and name are required.", "danger")
        return redirect(request.url)
    db = get_db()
    try:
        if student_id:
            db.execute(
                "UPDATE students SET roll_no=?, name=?, email=?, class_name=? WHERE id=?",
                (roll_no, name, email, class_name, student_id),
            )
            flash("Student updated.", "success")
        else:
            db.execute(
                "INSERT INTO students (roll_no, name, email, class_name) VALUES (?,?,?,?)",
                (roll_no, name, email, class_name),
            )
            flash("Student registered. Now enroll their face.", "success")
        db.commit()
    except sqlite3.IntegrityError:
        flash("That roll number is already registered.", "danger")
        return redirect(request.url)
    return redirect(url_for("students"))


@app.route("/students/<int:student_id>/delete", methods=["POST"])
@role_required("admin")
def student_delete(student_id):
    db = get_db()
    db.execute("DELETE FROM students WHERE id = ?", (student_id,))
    db.commit()
    flash("Student deleted (attendance and face data removed with them).", "info")
    return redirect(url_for("students"))


# ---------------------------------------------------------------------------
# Subjects (small admin helper used by attendance/reports)
# ---------------------------------------------------------------------------


@app.route("/subjects", methods=["GET", "POST"])
@role_required("admin", "teacher")
def subjects():
    db = get_db()
    if request.method == "POST":
        code = request.form.get("code", "").strip().upper()
        name = request.form.get("name", "").strip()
        if code and name:
            try:
                db.execute("INSERT INTO subjects (code, name) VALUES (?, ?)", (code, name))
                db.commit()
                flash("Subject added.", "success")
            except sqlite3.IntegrityError:
                flash("That subject code already exists.", "danger")
        return redirect(url_for("subjects"))
    rows = db.execute("SELECT * FROM subjects ORDER BY code").fetchall()
    return render_template("subjects.html", subjects=rows)


# ---------------------------------------------------------------------------
# Image upload helpers (shared by enrollment and attendance)
# ---------------------------------------------------------------------------


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def save_uploaded_image(subfolder):
    """
    Save an image sent either as a file upload or as a webcam snapshot
    (base64 data URL in the `snapshot` form field).
    Returns the saved file path, or None when no image was provided.
    """
    snapshot = request.form.get("snapshot", "")
    if snapshot.startswith("data:image"):
        header, encoded = snapshot.split(",", 1)
        extension = "png" if "png" in header else "jpg"
        filename = f"{uuid.uuid4().hex}.{extension}"
        path = os.path.join(UPLOAD_DIR, subfolder, filename)
        with open(path, "wb") as handle:
            handle.write(base64.b64decode(encoded))
        return path

    uploaded = request.files.get("image")
    if uploaded and uploaded.filename:
        if not allowed_file(uploaded.filename):
            raise ValueError("Only PNG, JPG, JPEG or WebP images are allowed.")
        filename = f"{uuid.uuid4().hex}_{secure_filename(uploaded.filename)}"
        path = os.path.join(UPLOAD_DIR, subfolder, filename)
        uploaded.save(path)
        return path
    return None


# ---------------------------------------------------------------------------
# Face enrollment (Module 3)
# ---------------------------------------------------------------------------


@app.route("/students/<int:student_id>/enroll", methods=["GET", "POST"])
@role_required("admin", "teacher")
def enroll_face(student_id):
    db = get_db()
    student = db.execute("SELECT * FROM students WHERE id = ?", (student_id,)).fetchone()
    if student is None:
        flash("Student not found.", "danger")
        return redirect(url_for("students"))

    if request.method == "POST":
        try:
            image_path = save_uploaded_image("faces")
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(request.url)
        if not image_path:
            flash("Please upload a photo or capture one with the webcam.", "warning")
            return redirect(request.url)

        encoding_json = None
        if face_engine.FACE_RECOGNITION_AVAILABLE:
            try:
                encoding = face_engine.encode_single_face(image_path)
                encoding_json = json.dumps(encoding)
            except face_engine.NoFaceFound as exc:
                os.remove(image_path)
                flash(str(exc), "danger")
                return redirect(request.url)
        # In fallback mode we keep the photo but store no encoding, and the
        # UI says so — recognition stays unavailable until dlib is installed.
        db.execute(
            "INSERT INTO face_encodings (student_id, encoding, image_path) VALUES (?,?,?)",
            (student_id, encoding_json, os.path.relpath(image_path, BASE_DIR)),
        )
        db.commit()
        if encoding_json:
            flash(f"Face enrolled for {student['name']}.", "success")
        else:
            flash(
                "Photo saved, but no encoding was created because "
                "face_recognition/dlib is not installed (fallback mode).",
                "warning",
            )
        return redirect(url_for("enroll_face", student_id=student_id))

    faces = db.execute(
        "SELECT * FROM face_encodings WHERE student_id = ? ORDER BY id DESC",
        (student_id,),
    ).fetchall()
    return render_template("enroll.html", student=student, faces=faces)


# ---------------------------------------------------------------------------
# Attendance marking (Module 4)
# ---------------------------------------------------------------------------


def mark_present(db, student_id, subject_id, day, method, marked_by):
    """Insert a present record; return False if it already existed."""
    cursor = db.execute(
        """
        INSERT OR IGNORE INTO attendance
            (student_id, subject_id, date, status, method, marked_by)
        VALUES (?, ?, ?, 'present', ?, ?)
        """,
        (student_id, subject_id, day, method, marked_by),
    )
    return cursor.rowcount == 1


@app.route("/attendance/mark", methods=["GET", "POST"])
@role_required("admin", "teacher")
def mark_attendance():
    db = get_db()
    subjects = db.execute("SELECT * FROM subjects ORDER BY code").fetchall()
    all_students = db.execute("SELECT * FROM students ORDER BY roll_no").fetchall()
    result = None

    if request.method == "POST":
        subject_id = request.form.get("subject_id", type=int)
        day = request.form.get("date") or date.today().isoformat()
        mode = request.form.get("mode", "face")
        user = current_user()
        if not subject_id:
            flash("Please choose a subject.", "warning")
            return redirect(request.url)

        if mode == "manual":
            # Honest manual mode: a human ticks who is present.
            marked, duplicates = [], []
            for raw_id in request.form.getlist("student_ids"):
                student_id = int(raw_id)
                if mark_present(db, student_id, subject_id, day, "manual", user["id"]):
                    marked.append(student_id)
                else:
                    duplicates.append(student_id)
            db.commit()
            result = {"mode": "manual", "marked": marked, "duplicates": duplicates,
                      "unknown_faces": 0}
            flash(f"Manual attendance saved: {len(marked)} marked present.", "success")

        else:  # mode == "face"
            if not face_engine.FACE_RECOGNITION_AVAILABLE:
                flash(
                    "Automatic recognition is unavailable (dlib not installed). "
                    "Use manual marking, or install face_recognition first.",
                    "danger",
                )
                return redirect(request.url)
            try:
                image_path = save_uploaded_image("attendance")
            except ValueError as exc:
                flash(str(exc), "danger")
                return redirect(request.url)
            if not image_path:
                flash("Please upload a class photo or capture one with the webcam.",
                      "warning")
                return redirect(request.url)

            known_rows = db.execute(
                "SELECT student_id, encoding FROM face_encodings "
                "WHERE encoding IS NOT NULL"
            ).fetchall()
            known = [
                {"student_id": row["student_id"], "encoding": json.loads(row["encoding"])}
                for row in known_rows
            ]
            try:
                matches = face_engine.recognise_faces(image_path, known)
            except face_engine.NoFaceFound as exc:
                flash(str(exc), "danger")
                return redirect(request.url)

            marked, duplicates, unknown = [], [], 0
            seen = set()
            for match in matches:
                student_id = match["student_id"]
                if student_id is None:
                    unknown += 1
                elif student_id in seen:
                    continue  # same student detected twice in one photo
                else:
                    seen.add(student_id)
                    if mark_present(db, student_id, subject_id, day,
                                    "face_recognition", user["id"]):
                        marked.append(student_id)
                    else:
                        duplicates.append(student_id)
            db.commit()
            result = {"mode": "face", "marked": marked, "duplicates": duplicates,
                      "unknown_faces": unknown}
            flash(
                f"Recognition complete: {len(marked)} marked present, "
                f"{len(duplicates)} already marked, {unknown} unknown face(s).",
                "success",
            )

    # Resolve names for the result summary.
    if result:
        names = {s["id"]: f"{s['name']} ({s['roll_no']})" for s in all_students}
        result["marked_names"] = [names.get(i, str(i)) for i in result["marked"]]
        result["duplicate_names"] = [names.get(i, str(i)) for i in result["duplicates"]]

    return render_template(
        "attendance.html", subjects=subjects, students=all_students, result=result
    )


# ---------------------------------------------------------------------------
# Reports (Module 5)
# ---------------------------------------------------------------------------


def report_rows(subject_id=None, day=None):
    """Per-student attendance summary, optionally filtered."""
    db = get_db()
    # Sessions held = distinct (subject, date) pairs that were marked.
    session_sql = "SELECT COUNT(DISTINCT subject_id || '-' || date) FROM attendance"
    session_params = []
    if subject_id:
        session_sql += " WHERE subject_id = ?"
        session_params.append(subject_id)
    total_sessions = db.execute(session_sql, session_params).fetchone()[0]

    sql = """
        SELECT st.id, st.roll_no, st.name, st.class_name,
               COUNT(a.id) AS present_count
        FROM students st
        LEFT JOIN attendance a
               ON a.student_id = st.id AND a.status = 'present'
    """
    conditions, params = [], []
    if subject_id:
        conditions.append("a.subject_id = ?")
        params.append(subject_id)
    if day:
        conditions.append("a.date = ?")
        params.append(day)
    if conditions:
        sql += " AND " + " AND ".join(conditions)
    sql += " GROUP BY st.id ORDER BY st.roll_no"
    rows = []
    for row in db.execute(sql, params).fetchall():
        percentage = (
            round(100 * row["present_count"] / total_sessions, 1)
            if total_sessions
            else 0.0
        )
        rows.append({**dict(row), "percentage": percentage})
    return rows, total_sessions


@app.route("/reports")
@role_required("admin", "teacher")
def reports():
    subject_id = request.args.get("subject_id", type=int)
    day = request.args.get("date") or None
    rows, total_sessions = report_rows(subject_id, day)
    subjects = get_db().execute("SELECT * FROM subjects ORDER BY code").fetchall()
    return render_template(
        "reports.html", rows=rows, subjects=subjects,
        total_sessions=total_sessions, selected_subject=subject_id, selected_date=day,
    )


@app.route("/reports/export.csv")
@role_required("admin", "teacher")
def reports_csv():
    subject_id = request.args.get("subject_id", type=int)
    day = request.args.get("date") or None
    rows, total_sessions = report_rows(subject_id, day)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Roll No", "Name", "Class", "Present", "Sessions", "Attendance %"])
    for row in rows:
        writer.writerow([row["roll_no"], row["name"], row["class_name"],
                         row["present_count"], total_sessions, row["percentage"]])
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=attendance-report.csv"},
    )


# ---------------------------------------------------------------------------
# Notifications (Module 6)
# ---------------------------------------------------------------------------


def send_absence_email(student, subject, day):
    """Optional email; silently skipped unless SMTP is configured."""
    if not (app.config["SMTP_HOST"] and student["email"]):
        return False
    message = EmailMessage()
    message["Subject"] = f"Absence notification — {subject['code']} on {day}"
    message["From"] = app.config["SMTP_FROM"] or app.config["SMTP_USER"]
    message["To"] = student["email"]
    message.set_content(
        f"Dear {student['name']},\n\n"
        f"You were marked absent in {subject['code']} ({subject['name']}) on {day}.\n"
        "Please contact your teacher if this is incorrect.\n"
    )
    try:
        with smtplib.SMTP(app.config["SMTP_HOST"], app.config["SMTP_PORT"],
                          timeout=10) as server:
            server.starttls()
            if app.config["SMTP_USER"]:
                server.login(app.config["SMTP_USER"], app.config["SMTP_PASSWORD"])
            server.send_message(message)
        return True
    except Exception:
        return False  # in-app notification still exists; email is best-effort


@app.route("/notifications", methods=["GET", "POST"])
@role_required("admin", "teacher")
def notifications():
    db = get_db()
    subjects = db.execute("SELECT * FROM subjects ORDER BY code").fetchall()

    if request.method == "POST":
        subject_id = request.form.get("subject_id", type=int)
        day = request.form.get("date") or date.today().isoformat()
        subject = db.execute("SELECT * FROM subjects WHERE id = ?",
                             (subject_id,)).fetchone()
        if subject is None:
            flash("Please choose a subject.", "warning")
            return redirect(request.url)
        # Absent = registered students with no present record that day.
        absent = db.execute(
            """
            SELECT st.* FROM students st
            WHERE st.id NOT IN (
                SELECT student_id FROM attendance
                WHERE subject_id = ? AND date = ? AND status = 'present'
            ) ORDER BY st.roll_no
            """,
            (subject_id, day),
        ).fetchall()
        emailed = 0
        for student in absent:
            text = (f"{student['name']} ({student['roll_no']}) was absent in "
                    f"{subject['code']} on {day}.")
            already = db.execute(
                "SELECT COUNT(*) FROM notifications WHERE student_id = ? AND message = ?",
                (student["id"], text),
            ).fetchone()[0]
            if not already:
                db.execute(
                    "INSERT INTO notifications (student_id, message) VALUES (?, ?)",
                    (student["id"], text),
                )
                if send_absence_email(student, subject, day):
                    emailed += 1
        db.commit()
        flash(
            f"Absence check complete: {len(absent)} absent student(s) logged"
            + (f", {emailed} email(s) sent." if emailed else "."),
            "success",
        )
        return redirect(url_for("notifications"))

    rows = db.execute(
        """
        SELECT n.*, st.name, st.roll_no
        FROM notifications n LEFT JOIN students st ON st.id = n.student_id
        ORDER BY n.id DESC LIMIT 100
        """
    ).fetchall()
    return render_template("notifications.html", notifications=rows, subjects=subjects)


@app.route("/notifications/<int:notification_id>/read", methods=["POST"])
@role_required("admin", "teacher")
def notification_read(notification_id):
    db = get_db()
    db.execute("UPDATE notifications SET is_read = 1 WHERE id = ?", (notification_id,))
    db.commit()
    return redirect(url_for("notifications"))


@app.route("/api/health")
def health():
    """Simple JSON health check (useful for testing/deployment)."""
    return {
        "status": "ok",
        "face_recognition_available": face_engine.FACE_RECOGNITION_AVAILABLE,
        "engine": face_engine.ENGINE_MESSAGE,
        "time": datetime.now().isoformat(timespec="seconds"),
    }


if __name__ == "__main__":
    init_db()
    # debug=True is convenient for development/demo only.
    app.run(host="127.0.0.1", port=5000, debug=True)
