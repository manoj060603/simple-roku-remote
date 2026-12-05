# Roku Movie Queue

Search MoviesJoy by title or title and year. Choose **Add to Roku** when the movie page publishes a direct video link, or open the player and import a seekable MP4, MKV, MOV, or public HLS (.m3u8) address from it. The app checks video file ranges or the HLS playlist and a media segment before adding the title to **Roku Media Player → Roku Movie Queue**.

The MoviesJoy watch page and its embedded players serve different purposes. A working browser player can use a browser-local `blob:` address or require a browser session. When a movie page does not expose a usable video link, the queue reports that and leaves the list unchanged. A direct address can also expire after it was added. HLS entries need a valid certificate and reachable media segments. Protected playlists require their own compatible player.

## Start the queue

Keep this device and the Roku on the same Wi-Fi. Use the Roku's IPv4 address from **Settings → Network → About**.

```sh
curl -fsSL https://raw.githubusercontent.com/manoj060603/simple-roku-remote/codex/roku-movie-queue/mac-streamer/streamer.py | python3 -B -u - --tv 192.168.1.30 --port 0
```

Open the local page printed in Terminal. Use the browser's search and queue controls or ask Codex for a title and release year. Codex can look up titles using `--search 'Dune (2021)'` instead of `--tv` and submit a verified link through the queue page. Media URLs and search results stay in memory.

## Playback

- Open **Roku Media Player → Video → Roku Movie Queue** and play a title. The queue publishes the verified source URL to the Roku. Use the queue while adding titles and starting playback. After the Roku starts streaming directly, it can fetch the video from its source.
- Use **Download USB playlist** to save the list to a USB drive. Open it in Roku Media Player to browse the titles while the queue host is off. The playlist contains the stream addresses. Roku documents USB playlist playback with direct HTTP URLs. Test your URL on your model before relying on it. [Roku playlist guide](https://support.roku.com/en-us/article/share-media-over-usb-or-network)
- For links that play through the original relay, use `--relay` at startup. Keep the device running the relay awake throughout playback.

The browser controls listen only on the queue host's loopback interface. Discovery and DLNA are limited to the selected Roku address. The app serves a catalog and streams media on demand in relay mode. It saves no movies or entered URLs to disk. Close the process to clear the queue.

## Checks

```sh
python3 -B -m unittest discover -s mac-streamer -p 'test_*.py' -v
```

MIT licensed. See [LICENSE](../LICENSE).
