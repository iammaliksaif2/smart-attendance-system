// Smart Attendance System — webcam capture helper.
// Each .capture-form may contain a webcam box. "Start Webcam" requests the
// camera, "Capture Photo" stores a JPEG snapshot (base64 data URL) in the
// hidden .snapshot-input field, which the Flask backend decodes and saves.
// If the camera is unavailable, file upload still works as a fallback.
document.querySelectorAll(".capture-form").forEach(function (form) {
  var video = form.querySelector(".webcam");
  var canvas = form.querySelector(".snapshot-canvas");
  var input = form.querySelector(".snapshot-input");
  var startBtn = form.querySelector(".start-camera");
  var captureBtn = form.querySelector(".capture-photo");
  var status = form.querySelector(".capture-status");
  if (!video || !startBtn || !captureBtn) return;

  var stream = null;

  startBtn.addEventListener("click", function () {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      status.textContent = "Webcam is not supported in this browser — please upload a photo instead.";
      return;
    }
    navigator.mediaDevices.getUserMedia({ video: true })
      .then(function (mediaStream) {
        stream = mediaStream;
        video.srcObject = stream;
        captureBtn.disabled = false;
        status.textContent = "Camera on. Position the face(s), then capture.";
      })
      .catch(function () {
        status.textContent = "Camera permission denied — please upload a photo instead.";
      });
  });

  captureBtn.addEventListener("click", function () {
    if (!stream) return;
    canvas.width = video.videoWidth || 640;
    canvas.height = video.videoHeight || 480;
    canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
    input.value = canvas.toDataURL("image/jpeg", 0.9);
    status.textContent = "Photo captured ✓ — now submit the form.";
    stream.getTracks().forEach(function (track) { track.stop(); });
    stream = null;
    captureBtn.disabled = true;
  });
});
