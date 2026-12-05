# TV Library

TV Library is a standalone Roku app for direct MKV, MP4, and HLS video links.
Once installed, open its tile from the Roku Home screen. The Roku streams
directly from the video host. The app stores up to eight added links on the TV.

Select **Add a video link** to enter a direct HTTPS video address. To prefill a
personal build, edit `channel/config/library.json` before packaging. Each
entry needs a title and a direct video URL:

```json
[
  {"title": "My video", "url": "https://example.com/videos/my-video.mp4"}
]
```

Use links you can access without a browser session. Catalog pages and embedded
web players do not work as video links. The public installer begins with an
empty library.

## Build and install

[Ready-to-install Roku ZIP](./dist/tv-library.zip)

Run `python3 package.py --output tv-library.zip` from this directory. Pass
`--library /path/to/library.json` to include your own initial list of links.
The package contains a native Roku SceneGraph app with MKV support enabled.

For a private installation, open the Development Application Installer for
your Roku on the same network, sign in as `rokudev` with the TV’s developer
password, and upload the ZIP. Only one developer app can be installed at a
time. [Roku's installation guide](https://developer.roku.com/dev/docs/developer-setup)
explains how to open the installer.

Open **TV Library**, choose a video, and press OK to play. Back returns to the
library. Video controls are provided by Roku.
