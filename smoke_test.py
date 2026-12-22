"""
Automated smoke tests for the Smart Attendance System.

Run:  python smoke_test.py
Uses Flask's test client against a temporary database, so it never touches
the real instance/attendance.db. Exits non-zero if any check fails.
"""

import os
import sys
import tempfile

# Point the app at a throwaway database BEFORE importing it.
_tmp = tempfile.mkdtemp(prefix="attendance-test-")
import app as attendance_app  # noqa: E402

attendance_app.DATABASE = os.path.join(_tmp, "test.db")
attendance_app.init_db()
client = attendance_app.app.test_client()

failures = []


def check(label, condition):
    print(("PASS" if condition else "FAIL"), "-", label)
    if not condition:
        failures.append(label)


# Health endpoint + engine honesty
health = client.get("/api/health").get_json()
check("health endpoint ok", health["status"] == "ok")
print("     face_recognition_available =", health["face_recognition_available"])

# Access control: dashboard requires login
resp = client.get("/dashboard")
check("dashboard redirects when logged out", resp.status_code == 302)

# Bad login rejected, good login accepted
resp = client.post("/login", data={"username": "admin", "password": "wrong"})
check("bad password rejected", b"Invalid username or password" in resp.data)
resp = client.post(
    "/login", data={"username": "admin", "password": "admin123"},
    follow_redirects=True,
)
check("admin login works", b"Dashboard" in resp.data)

# Student registration (CRUD create + list)
resp = client.post(
    "/students/new",
    data={"roll_no": "SE-001", "name": "Test Student",
          "email": "test@example.com", "class_name": "BSSE-8A"},
    follow_redirects=True,
)
check("student registered and listed", b"Test Student" in resp.data)
resp = client.post(
    "/students/new",
    data={"roll_no": "SE-001", "name": "Duplicate", "email": "", "class_name": ""},
    follow_redirects=True,
)
check("duplicate roll number rejected", b"already registered" in resp.data)

# Manual attendance + duplicate prevention
with attendance_app.app.app_context():
    db = attendance_app.get_db()
    student_id = db.execute("SELECT id FROM students").fetchone()[0]
    subject_id = db.execute("SELECT id FROM subjects ORDER BY id").fetchone()[0]

form = {"mode": "manual", "subject_id": subject_id, "date": "2026-12-22",
        "student_ids": [str(student_id)]}
resp = client.post("/attendance/mark", data=form, follow_redirects=True)
check("manual attendance marked", b"1 marked present" in resp.data)
resp = client.post("/attendance/mark", data=form, follow_redirects=True)
check("duplicate attendance prevented",
      b"already marked" in resp.data or b"0 marked present" in resp.data)

# Reports + CSV export
resp = client.get("/reports")
check("report shows 100% for present student", b"100.0%" in resp.data)
resp = client.get("/reports/export.csv")
check("CSV export works",
      resp.status_code == 200 and b"SE-001" in resp.data
      and "text/csv" in resp.content_type)

# Absence notifications: student present in subject 1, absent check on subject 2
with attendance_app.app.app_context():
    db = attendance_app.get_db()
    other_subject = db.execute(
        "SELECT id FROM subjects WHERE id != ? ORDER BY id", (subject_id,)
    ).fetchone()[0]
resp = client.post(
    "/notifications",
    data={"subject_id": other_subject, "date": "2026-12-22"},
    follow_redirects=True,
)
check("absence notification logged", b"was absent" in resp.data)

# Face mode must refuse honestly when dlib is missing (never fake results)
if not health["face_recognition_available"]:
    resp = client.post(
        "/attendance/mark",
        data={"mode": "face", "subject_id": subject_id, "date": "2026-12-22"},
        follow_redirects=True,
    )
    check("face mode refuses without dlib (fallback honesty)",
          b"Automatic recognition is unavailable" in resp.data)
else:
    print("SKIP - fallback honesty check (dlib is installed)")

print()
if failures:
    print(f"{len(failures)} check(s) FAILED")
    sys.exit(1)
print("All smoke tests passed.")
