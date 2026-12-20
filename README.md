# Krita MPV Docker

Watch reference videos inside Krita. This plugin adds a small video player
panel that docks next to your canvas, so you can study footage, tutorials or
animation references without switching windows.

It plays video files from your computer and videos from YouTube and other
sites.

## What you can do

- Open a video file from your computer
- Play an online video by copying its link and clicking one button
- Play, pause, stop, and jump to any point on the timeline
- Slow a video down to 0.25x or speed it up to 2x
- Resize the panel freely; the video always keeps its proportions

## Before you install

You need:

- **Linux.** The plugin was built and tested on Linux Mint with an X11
  session and Krita 5.2.2. Wayland sessions have not been tested.
- **Krita 5.2 or later.**
- **mpv**, the video player that does the actual playback. Install it from
  your software manager, or in a terminal:

  | Distribution | Command |
  |---|---|
  | Ubuntu, Linux Mint, Debian | `sudo apt install mpv` |
  | Fedora | `sudo dnf install mpv` |
  | Arch, Manjaro | `sudo pacman -S mpv` |

- **yt-dlp**, only if you want to play online videos such as YouTube links.
  See [Online videos](#online-videos) below.

## Install

1. Download `krita_mpv_docker.zip` from the
   [latest release](https://github.com/Manas-salian/krita-mpv-docker/releases/latest).
   Do not unzip it.
2. Open Krita and go to **Tools → Scripts → Import Python Plugin from File**.
   Select the zip you downloaded.
3. Krita asks whether to enable the plugin. Choose **Yes**.
4. Restart Krita.
5. Go to **Settings → Dockers** and tick **MPV Reference Player**.

The player appears as a panel. Drag it by its title bar to dock it wherever
you like.

If the plugin is not listed in step 5, go to **Settings → Configure Krita →
Python Plugin Manager**, tick **MPV Video Docker**, and restart Krita.

**Updating:** download the newer zip, import it the same way, and restart
Krita.

## Using the player

The buttons under the video, from left to right:

| Button | What it does |
|---|---|
| **Open** | Choose a video file from your computer. |
| **Paste** | Play the video link currently on your clipboard. |
| **Play / Pause** | Pause or resume the video. |
| **Stop** | Close the current video. |
| **Speed** | Pick a playback speed from 0.25x to 2x. |
| **Settings** | Options for online videos. |

Hover over any button to see its name.

Drag the timeline slider to jump to another part of the video. The numbers
beside it show the current time and the total length.

The line of text at the bottom shows what is playing, or what went wrong if a
video could not be played.

### Playing an online video

1. Copy the video's link, for example from your browser's address bar.
2. Click the **Paste** button in the player.

The video starts after a few seconds. There is no box to type the link into;
the player reads it from your clipboard.

## Online videos

Playing links from YouTube and similar sites needs a separate free tool called
[yt-dlp](https://github.com/yt-dlp/yt-dlp). Video files on your computer work
without it.

Video sites change often, and an outdated yt-dlp stops working. The versions
in distribution software managers are frequently too old, so installing it
with `pipx` is recommended:

```sh
sudo apt install pipx     # Ubuntu, Linux Mint, Debian
pipx install yt-dlp
```

To update it later, run `pipx upgrade yt-dlp`.

The player finds yt-dlp by itself in the usual places. If you installed it
somewhere unusual and the player reports **yt-dlp not found**:

1. Click the **Settings** button in the player.
2. Choose **Set yt-dlp path...** and select the `yt-dlp` program.

The Settings menu also shows which yt-dlp is being used. **Auto-detect
yt-dlp** makes the player search for it again.

## Troubleshooting

When a video does not play, read the line of text at the bottom of the player.
Hover over it to see the full message.

| Message | What to do |
|---|---|
| **mpv not found** | Install mpv (see [Before you install](#before-you-install)), then restart Krita. |
| **yt-dlp not found** | Install yt-dlp, or point the player to it (see [Online videos](#online-videos)). |
| **Clipboard does not contain a video URL** | Copy the video's link again, then click **Paste**. |
| **This video is unavailable**, or another message naming the site | The link is wrong, private or region-locked. If every link from that site fails, update yt-dlp. |
| **unrecognized file format** | The file is not a video mpv can play. |

The player does not appear in **Settings → Dockers**: enable **MPV Video
Docker** in **Settings → Configure Krita → Python Plugin Manager** and restart
Krita.

Still stuck? [Open an issue](https://github.com/Manas-salian/krita-mpv-docker/issues)
and attach the file `/tmp/krita-mpv-docker.log`, which records what the video
player did.

## For developers

The plugin is a single Python module, `krita_mpv_docker/docker.py`, using
Krita's Python API and PyQt5.

**How it works.** MPV runs as a separate process and renders into the docker's
native X11 window (`--wid`). It starts idle; the plugin then connects to MPV's
JSON IPC socket at `/tmp/krita-mpv-<uuid>.sock`, loads the video, and observes
playback position, duration, pause state and error log messages. MPV is
stopped and its socket removed when the video is stopped, the docker is
closed, or Krita exits. If Krita crashes, `PR_SET_PDEATHSIG` terminates MPV,
and the leftover socket is removed the next time the plugin loads.

**Setup.** Symlink the plugin into Krita's `pykrita` directory so edits take
effect the next time Krita starts:

```sh
git clone https://github.com/Manas-salian/krita-mpv-docker.git
cd krita-mpv-docker
ln -s "$PWD/krita_mpv_docker.desktop" ~/.local/share/krita/pykrita/
ln -s "$PWD/krita_mpv_docker" ~/.local/share/krita/pykrita/
```

Enable **MPV Video Docker** in the Python Plugin Manager and restart Krita.

**Debugging.** MPV logs to `/tmp/krita-mpv-docker.log`. Python errors show up
in Krita's error dialog, and in the terminal if Krita was started from one.

```sh
tail -f /tmp/krita-mpv-docker.log
```

**Releasing.** Push a version tag. The release workflow runs `package.sh` to
build `krita_mpv_docker.zip` and publishes a GitHub release with it attached.

```sh
git tag v1.0.0
git push origin v1.0.0
```

## License

Licensed under the [GNU General Public License v3.0](LICENSE).
