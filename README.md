# Smart Attendance System with Face Recognition

Final Year Project by **Muhammad Saif**
BS Software Engineering, The Islamia University of Bahawalpur (expected graduation 2028)

A web-based attendance system that registers students, enrolls their faces,
recognises them in a class photo or webcam capture, marks attendance once per
subject per day, and produces reports with absence notifications.

**Stack:** Python · Flask · SQLite · HTML/CSS/JavaScript · `face_recognition` (dlib)

---

## Demo login (seeded automatically on first run)

| Role    | Username  | Password     |
|---------|-----------|--------------|
| Admin   | `admin`   | `admin123`   |
| Teacher | `teacher` | `teacher123` |

Change these passwords before any real deployment. Three demo subjects
(SE-401, CS-302, AI-405) are also seeded. Students are added through the UI;
a student login account can be created in the database with role `student`
and `student_id` pointing at their student record (they then see only their
own attendance on the dashboard).

---

## Setup and run

### Linux / macOS

```bash
cd smart-attendance-system
python3 -m venv venv
source venv/bin/activate
pip install Flask
python app.py
```

Then open <http://127.0.0.1:5000> and log in as `admin` / `admin123`.

### Windows (PowerShell)

```powershell
cd smart-attendance-system
py -m venv venv
venv\Scripts\Activate.ps1
pip install Flask
python app.py
```

Then open <http://127.0.0.1:5000> and log in as `admin` / `admin123`.

> The commands above install only Flask, so the app starts in **manual
> marking mode**. To enable automatic face recognition, install the full
> requirements as described next.

## Installing face recognition (automatic mode)

```bash
pip install -r requirements.txt
```

`face_recognition` depends on **dlib**, a native library:

- **Linux:** usually needs `cmake` and a C++ compiler first:
  `sudo apt install cmake build-essential` then `pip install -r requirements.txt`.
- **Windows:** install [CMake](https://cmake.org/download/) and
  *Visual Studio Build Tools* (C++ workload), then
  `pip install -r requirements.txt`. Prebuilt dlib wheels are not available
  for every Python version; Python 3.10–3.12 is the safest range.
- If installation fails, the app **still runs**: enrollment photos are saved
  without encodings, the UI shows a "Manual marking mode" banner, and
  attendance is taken with the manual checklist. Nothing is faked — records
  are labelled `manual` instead of `face_recognition`. After installing
  dlib successfully, restart the app and re-enroll student photos so their
  encodings are created.

How recognition works: each enrolled photo becomes a 128-number encoding.
During marking, every face in the class photo is encoded and compared with
all enrolled encodings; the closest match within a distance tolerance of
0.6 is marked present, anything else is reported as an unknown face.
Duplicate marking is prevented by a database `UNIQUE (student_id,
subject_id, date)` constraint plus `INSERT OR IGNORE`.

---

## How to use (demo flow)

1. Log in as **admin**.
2. **Students → Register Student** (roll number, name, email, class).
3. **Enroll Face** for each student — upload a clear front-facing photo or
   capture one with the webcam (2–3 photos per student is best).
4. **Mark Attendance** — choose subject/date, upload a class photo or capture
   one, and submit. Recognised students are marked present; duplicates and
   unknown faces are reported. (Manual checklist is Option B on the same page.)
5. **Reports** — filter by subject/date, see attendance %, export CSV.
6. **Notifications → Check Absences** — logs absence notifications for
   students not marked present; emails them too if SMTP is configured.

### Optional email notifications

Email is off by default and no credentials are required to run the system.
To enable it, set environment variables before starting the app:

```bash
export SMTP_HOST=smtp.gmail.com
export SMTP_PORT=587
export SMTP_USER=you@example.com
export SMTP_PASSWORD=your-app-password
export SMTP_FROM=you@example.com
python app.py
```

---

## Project structure

```
smart-attendance-system/
├── app.py                  # Flask app: routes, auth, all six modules
├── face_engine.py          # dlib wrapper + honest fallback detection
├── requirements.txt
├── README.md
├── smoke_test.py           # automated checks (no server needed)
├── templates/              # Jinja2 pages (base, login, dashboard, ...)
├── static/
│   ├── css/style.css       # blue / dark grey / white / gold theme
│   └── js/app.js           # webcam capture helper
├── instance/               # SQLite database is created here on first run
└── uploads/
    ├── faces/              # enrollment photos
    └── attendance/         # class photos used for marking
```

## Proposal modules → code map

| Proposal module        | Where it lives in code |
|------------------------|------------------------|
| 1. Authentication      | `login`/`logout` routes, `login_required`/`role_required` decorators, Werkzeug password hashing, `users` table |
| 2. Student Registration| `/students` CRUD routes (`students`, `student_new`, `student_edit`, `student_delete`), `students` table |
| 3. Face Enrollment     | `/students/<id>/enroll`, `face_engine.encode_single_face()`, `face_encodings` table |
| 4. Attendance Marking  | `/attendance/mark`, `face_engine.recognise_faces()`, `mark_present()`, duplicate prevention via UNIQUE constraint |
| 5. Dashboard & Reports | `/dashboard`, `/reports`, `/reports/export.csv`, `report_rows()` |
| 6. Notifications       | `/notifications`, absence check query, optional `send_absence_email()` |

## Database schema (SQLite)

- **users** — id, username (unique), password_hash, full_name,
  role (`admin`/`teacher`/`student`), student_id (FK, for student logins)
- **students** — id, roll_no (unique), name, email, class_name, created_at
- **face_encodings** — id, student_id (FK), encoding (JSON list of 128
  floats; NULL in fallback mode), image_path, created_at
- **subjects** — id, code (unique), name
- **attendance** — id, student_id (FK), subject_id (FK), date,
  status (`present`/`absent`), method (`face_recognition`/`manual`),
  marked_by (FK users), created_at,
  UNIQUE(student_id, subject_id, date)
- **notifications** — id, student_id (FK), message, is_read, created_at

The database file is created automatically at `instance/attendance.db` on
first run, together with the demo users and subjects. Delete that file to
reset the system to a clean demo state.

## Testing notes

- `python smoke_test.py` runs automated checks with Flask's test client
  against a throwaway database: health endpoint, login (good and bad
  password), dashboard access control, student CRUD, subject creation,
  manual attendance + duplicate prevention, report + CSV export, absence
  notifications, and fallback-mode behaviour when dlib is absent.
- Manual testing checklist:
  - Enroll a student with a photo containing no face → error message, nothing saved.
  - Enroll with a group photo → "more than one face" error.
  - Mark attendance twice for the same subject/date → second time reports duplicates.
  - Mark with a photo of an unenrolled person → reported as unknown, nobody marked.
  - Try opening `/students` while logged out → redirected to login.
  - Vary lighting/distance and record recognition accuracy for the report
    (true accepts, false accepts, false rejects) as planned in the proposal.
- Known limitations: recognition quality depends on lighting, camera angle
  and enrollment photo quality; liveness/anti-spoofing (photo attacks) is
  future work, as are SMS notifications and a mobile app.
