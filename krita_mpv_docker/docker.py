import os
import json
import uuid
import shutil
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
        self.log_file = None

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
        layout.addWidget(self.status)

        self.setWidget(self.container)

        # IPC socket
        self.ipc = QLocalSocket(self)
        self.ipc.connected.connect(self.on_ipc_connected)
        self.ipc.readyRead.connect(self.on_ipc_data)

        # Signals
        self.open_button.clicked.connect(self.open_video)
        self.play_button.clicked.connect(self.toggle_pause)
        self.stop_button.clicked.connect(self.stop_video)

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
            self.status.setText("Clipboard does not contain a video URL")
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
            self.status.setText("Not an executable file: " + path)
            return

        Krita.instance().writeSetting(
            SETTINGS_GROUP, YTDL_SETTING, path
        )

        self.status.setText("yt-dlp path set to " + path)

    def reset_ytdl_path(self):
        Krita.instance().writeSetting(
            SETTINGS_GROUP, YTDL_SETTING, ""
        )

        path = find_ytdl()

        if path:
            self.status.setText("yt-dlp auto-detected at " + path)
        else:
            self.status.setText("yt-dlp not found")

    # -------------------------
    # MPV process
    # -------------------------

    def start_mpv(self):
        self.stop_video()

        self.socket_path = (
            "/tmp/krita-mpv-" + str(uuid.uuid4()) + ".sock"
        )

        wid = int(self.video_widget.winId())

        log_path = "/tmp/krita-mpv-docker.log"

        self.ytdl_path = find_ytdl(self.configured_ytdl_path())

        args = [
            "mpv",
            "--wid={}".format(wid),
            "--no-terminal",
            "--keep-open=yes",
            "--keepaspect=yes",
            "--panscan=0",
            "--video-unscaled=no",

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
            "--log-file={}".format(log_path),
            "--msg-level=all=info,ytdl_hook=debug",
        ]

        # Without a known path MPV falls back to looking up yt-dlp itself.
        if self.ytdl_path:
            args.append(
                "--script-opts=ytdl_hook-ytdl_path={}".format(
                    self.ytdl_path
                )
            )

        args.append(self.video_path)

        try:
            self.process = subprocess.Popen(args)

        except Exception as e:
            self.status.setText("MPV error: " + str(e))
            return

        self.duration = 0
        self.current_position = 0
        self.timeline.setValue(0)
        self.time_label.setText("00:00")
        self.duration_label.setText("00:00")
        self.set_paused(False)

        self.status.setText("Starting MPV...")

        self.connect_attempts = 0
        QTimer.singleShot(200, self.connect_ipc)

    # -------------------------
    # IPC connection
    # -------------------------

    def connect_ipc(self):
        if not self.process or self.process.poll() is not None:
            return

        if self.ipc.state() == QLocalSocket.ConnectedState:
            return

        self.connect_attempts += 1

        self.ipc.abort()
        self.ipc.connectToServer(self.socket_path)

        if self.connect_attempts < 30:
            QTimer.singleShot(200, self.connect_ipc)
        else:
            self.status.setText("Could not connect to MPV IPC")

    def on_ipc_connected(self):
        self.status.setText("MPV connected")

        self.send_command([
            "observe_property", 1, "time-pos"
        ])

        self.send_command([
            "observe_property", 2, "duration"
        ])

        self.send_command([
            "observe_property", 3, "pause"
        ])

        self.send_command([
            "get_property", "duration"
        ])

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
        if message.get("event") != "property-change":
            return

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

    def stop_video(self):
        if self.ipc.state() == QLocalSocket.ConnectedState:
            self.send_command(["quit"])

        self.ipc.abort()

        if self.process:
            if self.process.poll() is None:
                self.process.terminate()

                try:
                    self.process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait()

            self.process = None

        if self.log_file:
            self.log_file.close()
            self.log_file = None

        if self.socket_path and os.path.exists(self.socket_path):
            os.unlink(self.socket_path)

        self.socket_path = None

        self.set_paused(True)
        self.status.setText("No video loaded")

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

            self.process = None
            self.ipc.abort()

            if self.log_file:
                self.log_file.close()
                self.log_file = None

            if self.socket_path and os.path.exists(self.socket_path):
                os.unlink(self.socket_path)

            self.socket_path = None

            is_url = (self.video_path or "").startswith(
                ("http://", "https://")
            )

            if code != 0 and is_url and not self.ytdl_path:
                self.status.setText(
                    "Could not play URL: yt-dlp not found. "
                    "Set its path in the settings menu."
                )
            else:
                self.status.setText(
                    "MPV exited (code {})".format(code)
                )

            self.set_paused(True)

    def closeEvent(self, event):
        self.process_timer.stop()
        self.stop_video()
        super().closeEvent(event)


Krita.instance().addDockWidgetFactory(
    DockWidgetFactory(
        "mpvReferenceDocker",
        DockWidgetFactoryBase.DockRight,
        MPVDocker
    )
)
