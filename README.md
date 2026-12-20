# Krita MPV Docker

A Krita Python plugin that embeds the [MPV](https://mpv.io/) video player in a
docker, so reference footage can play next to the canvas.

## Features

- Plays local video files and URLs (YouTube and other sites through `yt-dlp`)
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

`./package.sh` builds `dist/krita_mpv_docker.zip`, containing only the files
Krita needs. Attach it to a GitHub release:

```sh
./package.sh
gh release create v0.1.0 dist/krita_mpv_docker.zip --generate-notes
```

## Known limitations

- The path to `yt-dlp` is currently hardcoded in
  `krita_mpv_docker/docker.py`. Change the `ytdl_hook-ytdl_path` option there
  to match your system until automatic discovery is added.
- X11 only. Wayland sessions are not supported.

## Debugging

MPV logs to `/tmp/krita-mpv-docker.log`:

```sh
tail -f /tmp/krita-mpv-docker.log
```

## How it works

MPV runs as a separate process and renders into the docker's native window
(`--wid`). The plugin controls it with MPV's JSON IPC protocol over a Unix
socket at `/tmp/krita-mpv-<uuid>.sock`.

## License

Licensed under the [GNU General Public License v3.0](LICENSE).
