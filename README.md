# Krita MPV Docker

A Krita Python plugin that embeds the [MPV](https://mpv.io/) video player in a
docker, so reference footage can play next to the canvas.

## Features

- Plays local video files and URLs (YouTube and other sites through `yt-dlp`)
- Plays a video URL straight from the clipboard with one click
- Play/pause, stop, timeline seeking, current time and duration
- Playback speed from 0.25x to 2.0x
- Video keeps its aspect ratio inside the docker

## Requirements

- Linux with an X11 session (MPV is embedded through the X11 window ID)
- Krita 5.2 or later
- `mpv` on `PATH`
- `yt-dlp` for streaming URLs (optional)

## Install

1. Download `krita_mpv_docker.zip` from the
   [latest release](https://github.com/Manas-salian/krita-mpv-docker/releases/latest).
2. In Krita, go to **Tools → Scripts → Import Python Plugin from File** and
   select the zip.
3. Accept the prompt to enable the plugin, or tick **MPV Video Docker** under
   **Settings → Configure Krita → Python Plugin Manager**.
4. Restart Krita.
5. Show the docker with **Settings → Dockers → MPV Reference Player**.

To update, import the newer zip the same way and restart Krita.

## Development

Symlink the plugin into Krita's `pykrita` directory so edits in this
repository take effect on the next Krita start:

```sh
ln -s "$PWD/krita_mpv_docker.desktop" ~/.local/share/krita/pykrita/
ln -s "$PWD/krita_mpv_docker" ~/.local/share/krita/pykrita/
```

Then enable **MPV Video Docker** in the Python Plugin Manager and restart
Krita.

### Releasing

Push a version tag. The release workflow builds `krita_mpv_docker.zip` with
`package.sh` and publishes a GitHub release with the zip attached:

```sh
git tag v0.2.0
git push origin v0.2.0
```

## yt-dlp

Streaming sites such as YouTube need `yt-dlp`. The plugin looks for it on
`PATH`, then in `$VIRTUAL_ENV/bin`, `~/.local/bin`, `~/bin`, `~/.venv/bin` and
`/usr/local/bin`.

If it is installed somewhere else, open the settings menu in the docker and
choose **Set yt-dlp path...**. The same menu shows which executable is in use,
and **Auto-detect yt-dlp** clears a path you set earlier.

## Known limitations

- X11 only. Wayland sessions are not supported.

## Debugging

When a video fails to load, the status line under the controls shows the
reason; hover it for the full message. MPV's complete log is in
`/tmp/krita-mpv-docker.log`:

```sh
tail -f /tmp/krita-mpv-docker.log
```

## How it works

MPV runs as a separate process and renders into the docker's native window
(`--wid`). The plugin controls it with MPV's JSON IPC protocol over a Unix
socket at `/tmp/krita-mpv-<uuid>.sock`.

MPV is stopped and its socket removed when the video is stopped, the docker
is closed, or Krita exits. If Krita crashes, the kernel terminates MPV, and
the leftover socket is removed the next time the plugin loads.

## License

Licensed under the [GNU General Public License v3.0](LICENSE).
