# Mac Video Library

Add a direct video link in a browser on your Mac, then play the video in **Roku Media Player** on your TV. The Mac relays the video over your local network. Playback runs on the Roku while the Mac stays awake.

## Start

1. Connect the Mac and Roku to the same network. Find the Roku's IPv4 address in **Settings → Network → About**.
2. On the TV, add the free **Roku Media Player** app from the Streaming Store.
3. With Python 3 already available on the Mac, run the command below. Replace the example address with the Roku's address.

```sh
curl -fsSL https://raw.githubusercontent.com/manoj060603/simple-roku-remote/codex/roku-mac-streamer/mac-streamer/streamer.py | python3 -B -u - --tv 192.168.1.30
```

4. Open the local link printed in Terminal. Add a direct video URL, then choose **Open Roku Media Player**.
5. On the Roku, select **Mac Video Library**, then your video. The Mac page includes the arrow pad if you need it.

The script runs from memory. The library is cleared when the process stops. Press Control-C in the Terminal where you started it to stop it.

## Video links

Paste a seekable, public **MP4, MKV, or MOV** link. Use a video you can access from the source. The format and codecs must be supported by your Roku, such as H.264 video in an MP4 or MKV container. A movie page URL, a browser-only blob URL, or a link that needs the browser's sign-in cookies will need a direct link from its player. The Mac does not transcode the video.

If your browser offers **Copy video address** on the player, use that to get the link. The optional **Send video to Mac Library** bookmark on the local page can read the playing video's address from its own tab. If the video lives in an embedded player, use the tab containing that player.

## Network behavior

The browser controls listen on the Mac's loopback interface. Media and discovery replies serve only the selected Roku IP. The Mac forwards video ranges as the Roku requests them and keeps a small buffer in memory. The app does not write videos or entered links to disk.

[Roku Media Player guide](https://support.roku.com/en-us/article/share-media-over-usb-or-network)

MIT licensed. See [LICENSE](../LICENSE).
