"""
Face-recognition engine for the Smart Attendance System.

The real engine uses the `face_recognition` library (built on dlib):
  * a face is converted into a 128-number encoding (embedding),
  * two faces are compared by the distance between their encodings,
  * a distance below the tolerance (default 0.6) counts as a match.

If `face_recognition` / dlib is not installed (common on Windows without
build tools), this module reports that honestly through
``FACE_RECOGNITION_AVAILABLE = False`` and raises
:class:`FaceEngineUnavailable` instead of pretending to recognise anyone.
The web app then switches to a clearly labelled manual-marking mode so the
rest of the system can still be demonstrated.
"""

try:
    import face_recognition  # type: ignore
    import numpy as np  # type: ignore

    FACE_RECOGNITION_AVAILABLE = True
    ENGINE_MESSAGE = "face_recognition (dlib) engine active."
except Exception as exc:  # ImportError or a broken native build
    face_recognition = None  # type: ignore
    np = None  # type: ignore
    FACE_RECOGNITION_AVAILABLE = False
    ENGINE_MESSAGE = (
        "face_recognition/dlib is not installed, so automatic recognition "
        f"is unavailable ({exc.__class__.__name__}). Manual marking mode is active."
    )

# Lower tolerance = stricter matching (fewer false accepts, more false rejects).
DEFAULT_TOLERANCE = 0.6


class FaceEngineUnavailable(RuntimeError):
    """Raised when recognition is requested but dlib is not installed."""


class NoFaceFound(ValueError):
    """Raised when an image contains no detectable face."""


def _require_engine():
    if not FACE_RECOGNITION_AVAILABLE:
        raise FaceEngineUnavailable(ENGINE_MESSAGE)


def encode_faces(image_path):
    """
    Return a list of 128-d encodings, one per face found in the image.

    Raises FaceEngineUnavailable in fallback mode and NoFaceFound when the
    image contains no face.
    """
    _require_engine()
    image = face_recognition.load_image_file(image_path)
    encodings = face_recognition.face_encodings(image)
    if not encodings:
        raise NoFaceFound("No face was detected in the uploaded image.")
    return [encoding.tolist() for encoding in encodings]


def encode_single_face(image_path):
    """Encode an enrollment photo; exactly one face is expected."""
    encodings = encode_faces(image_path)
    if len(encodings) > 1:
        raise NoFaceFound(
            "More than one face was detected. Enrollment photos must show "
            "only the student being enrolled."
        )
    return encodings[0]


def recognise_faces(image_path, known, tolerance=DEFAULT_TOLERANCE):
    """
    Recognise every face in ``image_path`` against enrolled students.

    ``known`` is a list of dicts: {"student_id": int, "encoding": [128 floats]}.
    Returns a list of dicts, one per detected face:
        {"student_id": int or None, "distance": float or None}
    ``student_id`` is None when no enrolled student matches within tolerance
    (an unknown person) — the caller must not mark anyone present for it.
    """
    _require_engine()
    if not known:
        raise NoFaceFound("No students are enrolled yet, so nobody can be recognised.")

    image = face_recognition.load_image_file(image_path)
    unknown_encodings = face_recognition.face_encodings(image)
    if not unknown_encodings:
        raise NoFaceFound("No face was detected in the uploaded image.")

    known_encodings = [np.array(item["encoding"], dtype=float) for item in known]
    results = []
    for unknown in unknown_encodings:
        distances = face_recognition.face_distance(known_encodings, unknown)
        best_index = int(np.argmin(distances))
        best_distance = float(distances[best_index])
        if best_distance <= tolerance:
            results.append(
                {"student_id": known[best_index]["student_id"], "distance": best_distance}
            )
        else:
            results.append({"student_id": None, "distance": best_distance})
    return results
