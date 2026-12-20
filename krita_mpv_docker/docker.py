import os
import sys
import glob
import json
import uuid
import atexit
import ctypes
import shutil
import signal
import socket
import tempfile
import subprocess
from urllib.parse import urlparse

from krita import (
    DockWidget,
    DockWidgetFactory,
    DockWidgetFactoryBase,
    Krita
)

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtNetwork import QLocalSocket
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QFileDialog,
    QApplication,
    QSlider,
    QComboBox,
    QToolButton,
    QMenu,
    QStyle
)


SETTINGS_GROUP = "krita_mpv_docker"
YTDL_SETTING = "ytdl_path"

SOCKET_PREFIX = os.path.join(tempfile.gettempdir(), "krita-mpv-")
LOG_PATH = os.path.join(tempfile.gettempdir(), "krita-mpv-docker.log")

IPC_CONNECT_INTERVAL_MS = 100
IPC_CONNECT_ATTEMPTS = 50
STATUS_MAX_LENGTH = 200

PR_SET_PDEATHSIG = 1

try:
    # Loaded up front so the child process only has to make the call.
    _prctl = (
        ctypes.CDLL(None).prctl
        if sys.platform.startswith("linux") else None
    )
except (OSError, AttributeError):
    _prctl = None


def die_with_parent():
    """Run in the MPV child before exec: have the kernel terminate MPV if
    Krita dies without getting the chance to stop it (crash, SIGKILL)."""
    _prctl(PR_SET_PDEATHSIG, signal.SIGTERM)


def remove_stale_sockets():
    """Delete IPC sockets left by MPV processes that are no longer running.

    MPV does not remove its socket when it is terminated, so a Krita crash
    leaves one behind. A socket nobody listens on refuses connections;
    sockets of players in other Krita instances accept and are kept.
    """
    for path in glob.glob(SOCKET_PREFIX + "*.sock"):
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)

        try:
            probe.connect(path)
        except ConnectionRefusedError:
            try:
                os.unlink(path)
            except OSError:
                pass
        except OSError:
            pass
        finally:
            probe.close()


def is_video_url(text):
    """True if text is a single well-formed HTTP(S) URL."""
    if not text or any(char.isspace() for char in text):
        return False

    try:
        parsed = urlparse(text)
    except ValueError:
        return False

    return parsed.scheme in ("http", "https") and "." in parsed.netloc


def load_icon(names, fallback=None):
    """Return the first available icon from Krita, then the system theme,
    then an optional QStyle standard pixmap."""
    for name in names:
        icon = Krita.instance().icon(name)

        if not icon.isNull():
            return icon

    for name in names:
        icon = QIcon.fromTheme(name)

        if not icon.isNull():
            return icon

    if fallback is not None:
        return QApplication.style().standardIcon(fallback)

    return QIcon()


def is_executable(path):
    return (
        bool(path)
        and os.path.isfile(path)
        and os.access(path, os.X_OK)
    )


def find_ytdl(configured=""):
    """Return the absolute path of yt-dlp, or None if it cannot be found.

    A valid user-configured path wins. Otherwise search PATH, then a few
    common install locations, because Krita started from a desktop launcher
    does not inherit the PATH additions of an interactive shell.
    """
    if configured:
        configured = os.path.expanduser(configured)

        if is_executable(configured):
            return configured

    found = shutil.which("yt-dlp")

    if found:
        return found

    home = os.path.expanduser("~")

    directories = [
        os.path.join(home, ".local", "bin"),
        os.path.join(home, "bin"),
        os.path.join(home, ".venv", "bin"),
        "/usr/local/bin",
    ]

    virtual_env = os.environ.get("VIRTUAL_ENV")

    if virtual_env:
        directories.insert(0, os.path.join(virtual_env, "bin"))

    for directory in directories:
        candidate = os.path.join(directory, "yt-dlp")

        if is_executable(candidate):
            return candidate

    return None


class MPVDocker(DockWidget):

    def __init__(self):
        super().__init__()

        self.setWindowTitle("MPV Reference Player")

        self.process = None
        self.video_path = None
        self.ytdl_path = None
        self.socket_path = None
        self.request_id = 0
        self.duration = 0
        self.current_position = 0
        self.connect_attempts = 0
        self.load_error = None
        self.shut_down = False

        # Main container
        self.container = QWidget()
        self.container.setMinimumSize(240, 180)

        layout = QVBoxLayout(self.container)

        # Video surface
        self.video_widget = QWidget()
        self.video_widget.setAttribute(
            Qt.WA_NativeWindow, True
        )
        self.video_widget.setAttribute(
            Qt.WA_DontCreateNativeAncestors, True
        )
        self.video_widget.setStyleSheet(
            "background-color: black;"
        )

        layout.addWidget(self.video_widget, 1)

        # Timeline
        timeline_layout = QHBoxLayout()

        self.time_label = QLabel("00:00")
        self.timeline = QSlider(Qt.Horizontal)
        self.timeline.setRange(0, 1000)
        self.duration_label = QLabel("00:00")

        timeline_layout.addWidget(self.time_label)
        timeline_layout.addWidget(self.timeline, 1)
        timeline_layout.addWidget(self.duration_label)

        layout.addLayout(timeline_layout)

        # Playback controls
        controls = QHBoxLayout()

        self.play_icon = load_icon(
            ["animation_play", "media-playback-start"],
            QStyle.SP_MediaPlay
        )
        self.pause_icon = load_icon(
            ["animation_pause", "media-playback-pause"],
            QStyle.SP_MediaPause
        )

        self.open_button = self.make_button(
            "Open video file",
            ["document-open"],
            QStyle.SP_DialogOpenButton,
            "Open"
        )
        self.paste_button = self.make_button(
            "Play video URL from clipboard",
            ["edit-paste"],
            None,
            "Paste URL"
        )
        self.play_button = QToolButton()
        self.play_button.setAutoRaise(True)
        self.stop_button = self.make_button(
            "Stop",
            ["animation_stop", "media-playback-stop"],
            QStyle.SP_MediaStop,
            "Stop"
        )

        self.set_paused(True)

        self.speed_selector = QComboBox()
        self.speed_selector.addItems([
            "0.25x",
            "0.5x",
            "0.75x",
            "1.0x",
            "1.25x",
            "1.5x",
            "1.75x",
            "2.0x"
        ])
        self.speed_selector.setCurrentText("1.0x")

        controls.addWidget(self.open_button)
        controls.addWidget(self.paste_button)
        controls.addWidget(self.play_button)
        controls.addWidget(self.stop_button)
        controls.addStretch(1)
        controls.addWidget(self.speed_selector)

        # Settings menu
        self.settings_button = QToolButton()
        self.settings_button.setToolTip("Settings")
        self.settings_button.setPopupMode(QToolButton.InstantPopup)
        self.settings_button.setAutoRaise(True)

        icon = load_icon(["configure"])

        if icon.isNull():
            self.settings_button.setText("Settings")
        else:
            self.settings_button.setIcon(icon)

        self.settings_menu = QMenu(self.settings_button)

        self.ytdl_info_action = self.settings_menu.addAction("")
        self.ytdl_info_action.setEnabled(False)

        self.settings_menu.addSeparator()

        self.settings_menu.addAction(
            "Set yt-dlp path..."
        ).triggered.connect(self.choose_ytdl_path)

        self.ytdl_reset_action = self.settings_menu.addAction(
            "Auto-detect yt-dlp"
        )
        self.ytdl_reset_action.triggered.connect(self.reset_ytdl_path)

        self.settings_menu.aboutToShow.connect(
            self.update_settings_menu
        )

        self.settings_button.setMenu(self.settings_menu)

        controls.addWidget(self.settings_button)

        layout.addLayout(controls)

        # Status
        self.status = QLabel("No video loaded")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        self.setWidget(self.container)

        # IPC socket
        self.ipc = QLocalSocket(self)
        self.ipc.connected.connect(self.on_ipc_connected)
        self.ipc.readyRead.connect(self.on_ipc_data)

        # Signals
        self.open_button.clicked.connect(self.open_video)
        self.play_button.clicked.connect(self.toggle_pause)
        # clicked passes a "checked" bool, which must not reach
        # stop_video's status argument.
        self.stop_button.clicked.connect(lambda: self.stop_video())

        self.paste_button.clicked.connect(self.paste_url)

        self.speed_selector.currentTextChanged.connect(
            self.change_speed
        )

        self.timeline.sliderReleased.connect(
            self.seek_video
        )

        # Periodically check process state
        self.process_timer = QTimer(self)
        self.process_timer.timeout.connect(self.check_process)
        self.process_timer.start(500)

        # Retries the IPC connection until MPV has created its socket
        self.connect_timer = QTimer(self)
        self.connect_timer.setInterval(IPC_CONNECT_INTERVAL_MS)
        self.connect_timer.timeout.connect(self.connect_ipc)

        # closeEvent is not delivered when Krita quits, so MPV is also
        # stopped when the application exits.
        remove_stale_sockets()
        QApplication.instance().aboutToQuit.connect(self.shutdown)
        atexit.register(self.shutdown)

    def canvasChanged(self, canvas):
        pass

    # -------------------------
    # Buttons
    # -------------------------

    @staticmethod
    def make_button(tooltip, icon_names, fallback, text):
        button = QToolButton()
        button.setToolTip(tooltip)
        button.setAutoRaise(True)

        icon = load_icon(icon_names, fallback)

        if icon.isNull():
            button.setText(text)
        else:
            button.setIcon(icon)

        return button

    def set_paused(self, paused):
        """Show the action the play button will perform next."""
        icon = self.play_icon if paused else self.pause_icon
        label = "Play" if paused else "Pause"

        self.play_button.setToolTip(label)

        if icon.isNull():
            self.play_button.setText(label)
        else:
            self.play_button.setIcon(icon)

    # -------------------------
    # Video loading
    # -------------------------

    def open_video(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open Reference Video",
            os.path.expanduser("~"),
            "Video Files (*.mp4 *.mkv *.webm *.avi *.mov *.m4v);;All Files (*)"
        )

        if path:
            self.video_path = path
            self.start_mpv()

    def paste_url(self):
        text = QApplication.clipboard().text().strip()

        if not is_video_url(text):
            self.set_status("Clipboard does not contain a video URL")
            return

        self.video_path = text
        self.start_mpv()

    # -------------------------
    # yt-dlp settings
    # -------------------------

    def configured_ytdl_path(self):
        return Krita.instance().readSetting(
            SETTINGS_GROUP, YTDL_SETTING, ""
        ) or ""

    def update_settings_menu(self):
        configured = self.configured_ytdl_path()
        path = find_ytdl(configured)

        if not path:
            text = "yt-dlp: not found"
        elif configured and path == os.path.expanduser(configured):
            text = "yt-dlp: {}".format(path)
        elif configured:
            text = "yt-dlp: {} (configured path is invalid)".format(path)
        else:
            text = "yt-dlp: {} (auto-detected)".format(path)

        self.ytdl_info_action.setText(text)
        self.ytdl_reset_action.setEnabled(bool(configured))

    def choose_ytdl_path(self):
        current = find_ytdl(self.configured_ytdl_path())

        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select yt-dlp Executable",
            current or os.path.expanduser("~")
        )

        if not path:
            return

        if not is_executable(path):
            self.set_status("Not an executable file: " + path)
            return

        Krita.instance().writeSetting(
            SETTINGS_GROUP, YTDL_SETTING, path
        )

        self.set_status("yt-dlp path set to " + path)

    def reset_ytdl_path(self):
        Krita.instance().writeSetting(
            SETTINGS_GROUP, YTDL_SETTING, ""
        )

        path = find_ytdl()

        if path:
            self.set_status("yt-dlp auto-detected at " + path)
        else:
            self.set_status("yt-dlp not found")

    # -------------------------
    # Status
    # -------------------------

    def set_status(self, text):
        """Show text in the status line, shortened if it is very long.
        The tooltip always holds the full text."""
        self.status.setToolTip(text)

        if len(text) > STATUS_MAX_LENGTH:
            text = text[:STATUS_MAX_LENGTH - 3].rstrip() + "..."

        self.status.setText(text)

    # -------------------------
    # MPV process
    # -------------------------

    def start_mpv(self):
        self.stop_video()

        if not shutil.which("mpv"):
            self.set_status(
                "mpv not found. Install mpv to play videos."
            )
            return

        self.socket_path = SOCKET_PREFIX + str(uuid.uuid4()) + ".sock"

        wid = int(self.video_widget.winId())

        self.ytdl_path = find_ytdl(self.configured_ytdl_path())

        # MPV starts idle and the video is loaded over IPC once connected,
        # so that a load failure is reported as an event instead of MPV
        # just exiting.
        args = [
            "mpv",
            "--wid={}".format(wid),
            "--no-terminal",
            "--idle=yes",
            "--keep-open=yes",
            "--keepaspect=yes",
            "--panscan=0",
            "--video-unscaled=no",
            "--speed={}".format(self.selected_speed()),

            # The docker provides the controls, so hide MPV's own
            # on-screen controller and keep it from taking input.
            "--osc=no",
            "--osd-bar=no",
            "--input-cursor=no",
            "--input-vo-keyboard=no",
            "--cursor-autohide=no",

            # YouTube / yt-dlp
            "--ytdl=yes",

            # IPC
            "--input-default-bindings=no",
            "--input-ipc-server={}".format(self.socket_path),

            # Native MPV logging
            "--log-file={}".format(LOG_PATH),
            "--msg-level=all=info,ytdl_hook=debug",
        ]

        # Without a known path MPV falls back to looking up yt-dlp itself.
        if self.ytdl_path:
            args.append(
                "--script-opts=ytdl_hook-ytdl_path={}".format(
                    self.ytdl_path
                )
            )

        try:
            self.process = subprocess.Popen(
                args,
                preexec_fn=die_with_parent if _prctl else None
            )

        except OSError as e:
            self.process = None
            self.socket_path = None
            self.set_status("Could not start mpv: " + str(e))
            return

        self.duration = 0
        self.current_position = 0
        self.load_error = None
        self.timeline.setValue(0)
        self.time_label.setText("00:00")
        self.duration_label.setText("00:00")
        self.set_paused(False)

        self.set_status("Starting MPV...")

        self.connect_attempts = 0
        self.connect_timer.start()

    def kill_mpv(self):
        """Terminate MPV and remove its socket. Uses no Qt objects, so it
        is safe to call while the application is shutting down."""
        process = self.process
        self.process = None

        if process and process.poll() is None:
            process.terminate()

            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

        socket_path = self.socket_path
        self.socket_path = None

        if socket_path:
            try:
                os.unlink(socket_path)
            except OSError:
                pass

    # -------------------------
    # IPC connection
    # -------------------------

    def connect_ipc(self):
        if not self.process or self.process.poll() is not None:
            # check_process reports the exit.
            self.connect_timer.stop()
            return

        if self.ipc.state() == QLocalSocket.ConnectedState:
            self.connect_timer.stop()
            return

        self.connect_attempts += 1

        if self.connect_attempts > IPC_CONNECT_ATTEMPTS:
            self.stop_video(
                "Could not connect to MPV. See " + LOG_PATH
            )
            return

        self.ipc.abort()
        self.ipc.connectToServer(self.socket_path)

    def on_ipc_connected(self):
        self.connect_timer.stop()
        self.set_status("Loading...")

        self.send_command(["request_log_messages", "error"])

        self.send_command([
            "observe_property", 1, "time-pos"
        ])

        self.send_command([
            "observe_property", 2, "duration"
        ])

        self.send_command([
            "observe_property", 3, "pause"
        ])

        self.send_command(["loadfile", self.video_path])

    def send_command(self, command):
        if self.ipc.state() != QLocalSocket.ConnectedState:
            return

        self.request_id += 1

        payload = {
            "command": command,
            "request_id": self.request_id
        }

        data = json.dumps(payload) + "\n"
        self.ipc.write(data.encode("utf-8"))
        self.ipc.flush()

    # -------------------------
    # IPC events
    # -------------------------

    def on_ipc_data(self):
        while self.ipc.canReadLine():
            line = bytes(self.ipc.readLine()).decode(
                "utf-8", errors="replace"
            ).strip()

            try:
                message = json.loads(line)
                self.handle_ipc_message(message)
            except json.JSONDecodeError:
                pass

    def handle_ipc_message(self, message):
        event = message.get("event")

        if event == "property-change":
            self.handle_property_change(message)

        elif event == "start-file":
            self.load_error = None

        elif event == "log-message":
            # Keep the first error: it names the cause, later ones are
            # usually consequences of it.
            text = (message.get("text") or "").strip()

            if text and self.load_error is None:
                self.load_error = text

        elif event == "file-loaded":
            self.set_status(self.video_name())

        elif event == "end-file" and message.get("reason") == "error":
            self.stop_video(
                self.describe_load_error(message.get("file_error"))
            )

    def video_name(self):
        path = self.video_path or ""

        if is_video_url(path):
            return path

        return os.path.basename(path)

    def describe_load_error(self, file_error):
        reason = self.load_error or file_error or "unknown error"

        if "youtube-dl failed: not found" in reason:
            return (
                "Could not play URL: yt-dlp not found. "
                "Set its path in the settings menu."
            )

        if reason.startswith("ERROR: "):
            reason = reason[len("ERROR: "):]

        return "Could not play video: " + reason

    def handle_property_change(self, message):
        name = message.get("name")
        value = message.get("data")

        if name == "time-pos" and value is not None:
            self.current_position = value
            self.update_timeline()

        elif name == "duration" and value is not None:
            self.duration = value
            self.update_timeline()

        elif name == "pause":
            self.set_paused(bool(value))

    # -------------------------
    # Playback controls
    # -------------------------

    def toggle_pause(self):
        self.send_command(["cycle", "pause"])

    def stop_video(self, status="No video loaded"):
        self.connect_timer.stop()
        self.ipc.abort()
        self.kill_mpv()

        self.set_paused(True)
        self.set_status(status)

    def selected_speed(self):
        try:
            return float(
                self.speed_selector.currentText().replace("x", "")
            )
        except ValueError:
            return 1.0

    def change_speed(self, text):
        try:
            speed = float(text.replace("x", ""))
            self.send_command([
                "set_property", "speed", speed
            ])
        except ValueError:
            pass

    # -------------------------
    # Timeline
    # -------------------------

    def seek_video(self):
        if self.duration <= 0:
            return

        value = self.timeline.value()

        position = (value / 1000.0) * self.duration

        self.send_command([
            "seek", position, "absolute"
        ])

    def update_timeline(self):
        if self.duration <= 0:
            return

        if not self.timeline.isSliderDown():
            value = int(
                (self.current_position / self.duration) * 1000
            )
            self.timeline.setValue(value)

        self.time_label.setText(
            self.format_time(self.current_position)
        )

        self.duration_label.setText(
            self.format_time(self.duration)
        )

    @staticmethod
    def format_time(seconds):
        seconds = int(seconds or 0)
        minutes, seconds = divmod(seconds, 60)
        hours, minutes = divmod(minutes, 60)

        if hours:
            return "{:02}:{:02}:{:02}".format(
                hours, minutes, seconds
            )

        return "{:02}:{:02}".format(minutes, seconds)

    # -------------------------
    # Process monitoring
    # -------------------------

    def check_process(self):
        if self.process and self.process.poll() is not None:
            code = self.process.returncode

            self.stop_video(
                "MPV exited unexpectedly (code {}). See {}".format(
                    code, LOG_PATH
                )
            )

    # -------------------------
    # Cleanup
    # -------------------------

    def closeEvent(self, event):
        self.stop_video()
        super().closeEvent(event)

    def shutdown(self):
        """Stop MPV when Krita exits. May run after the Qt widgets are
        gone, so it only touches them defensively."""
        if self.shut_down:
            return

        self.shut_down = True

        try:
            self.process_timer.stop()
            self.connect_timer.stop()
            self.ipc.abort()
        except RuntimeError:
            # Underlying Qt objects already deleted.
            pass

        self.kill_mpv()


Krita.instance().addDockWidgetFactory(
    DockWidgetFactory(
        "mpvReferenceDocker",
        DockWidgetFactoryBase.DockRight,
        MPVDocker
    )
)
