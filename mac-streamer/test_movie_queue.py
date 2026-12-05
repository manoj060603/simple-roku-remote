import io
import ssl
import unittest
import xml.etree.ElementTree as ET
from unittest.mock import patch

from streamer import (
    DIDL_NS, HLS_TYPE, MovieMatch, Video, VideoError, didl_response,
    inspect_movie, inspect_video, search_movies, usb_playlist,
)


class MovieQueueTests(unittest.TestCase):
    def test_search_selects_exact_year_and_open_movie_pages(self):
        html = """
        <a class="movie-card" href="/moviesjoy/dune-part-two">
          <div class="meta-details">Movie &bull; 2024</div>
          <div class="title" title="Dune: Part Two">Dune: Part Two</div>
        </a>
        <a class="movie-card" href="/moviesjoy/dune-7">
          <div class="meta-details">Movie &bull; 2021</div>
          <div class="title" title="Dune">Dune</div>
        </a>
        <a class="movie-card" href="/seriesjoy/dune-prophecy">
          <div class="meta-details">TV &bull; 2021</div>
          <div class="title" title="Dune: Prophecy">Dune: Prophecy</div>
        </a>
        <a class="movie-card" href="https://external.example/moviesjoy/dune">
          <div class="meta-details">Movie &bull; 2021</div>
          <div class="title" title="Dune">Dune</div>
        </a>
        """
        with patch("streamer.moviesjoy_page", return_value=html) as get:
            results = search_movies("Dune (2021)")
            get.assert_called_once_with("/filter?q=Dune")
        self.assertEqual(results, [
            MovieMatch("Dune", "2021", "https://moviesjoy.mom/moviesjoy/dune-7"),
        ])

    def test_movie_add_uses_a_public_video_element(self):
        sample = "https://example.com/sample.mp4"
        with patch("streamer.moviesjoy_page", return_value=f'<video src="{sample}"></video>'):
            with patch("streamer.inspect_video") as probe:
                inspect_movie("https://moviesjoy.mom/moviesjoy/sample", "Sample", direct=True)
        probe.assert_called_once_with(sample, "Sample", direct=True)

    def test_embedded_player_and_private_page_are_not_queued_as_video(self):
        with patch("streamer.moviesjoy_page", return_value='<iframe src="https://example.com/player"></iframe>'):
            with patch("streamer.inspect_video") as probe:
                with self.assertRaisesRegex(VideoError, "Open its player"):
                    inspect_movie("https://moviesjoy.mom/moviesjoy/sample", "Sample", direct=True)
        probe.assert_not_called()
        with patch("streamer.moviesjoy_page") as get:
            with self.assertRaises(VideoError):
                inspect_movie("https://example.org/moviesjoy/sample", "Sample", direct=True)
        get.assert_not_called()

    def test_direct_video_advertises_validated_destination(self):
        class VideoResponse(io.BytesIO):
            status = 206
            def getheader(self, name):
                return {"Content-Type": "video/mp4", "Content-Range": "bytes 0-0/99"}.get(name)

        endpoint = "https://example.com/initial.mp4"
        final_url = "https://cdn.example.com/sample.mp4?expires=123&quality=high"
        connection = unittest.mock.Mock()
        with patch("streamer.open_source", return_value=(final_url, connection, VideoResponse(b"0"))):
            movie = inspect_video(endpoint, "Sample", direct=True)
        connection.close.assert_called_once()
        self.assertEqual(movie.direct_url, final_url)
        manifest = didl_response([movie], False, "http://192.168.1.20:1234")
        root = ET.fromstring(manifest)
        self.assertEqual(root.find(f".//{{{DIDL_NS}}}res").text, final_url)

    def test_usb_playlist_contains_only_direct_video_entries(self):
        direct = Video("a", "Sample", "https://example.com/demo.mp4", "video/mp4", 99,
                       "https://example.com/demo.mp4")
        relay = Video("b", "Relay", "https://example.com/relay.mp4", "video/mp4", 99)
        self.assertEqual(usb_playlist([direct, relay]),
                         "#EXTM3U\n#EXTINF:-1,Sample\nhttps://example.com/demo.mp4\n")
        manifest = didl_response([relay], False, "http://192.168.1.20:1234")
        self.assertIn("http://192.168.1.20:1234/video/b.mp4", manifest)


class HlsQueueTests(unittest.TestCase):
    def test_verified_hls_points_the_roku_at_the_source(self):
        master = "https://video.example.com/master.m3u8"
        rendition = "https://video.example.com/h264/index.m3u8"
        segment = "https://cdn.example.com/first.ts"
        responses = [
            self.response(master, b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1000000\nh264/index.m3u8\n"),
            self.response(rendition, b"#EXTM3U\n#EXTINF:4.0,\nhttps://cdn.example.com/first.ts\n"),
            self.response(segment, b"G", 206, "video/mp2t"),
        ]
        with patch("streamer.open_source", side_effect=responses) as fetch:
            movie = inspect_video(master, "HLS sample", direct=True)
        self.assertEqual(
            [call.args for call in fetch.call_args_list],
            [(master, None), (rendition, None), (segment, "bytes=0-0")],
        )
        self.assertEqual(movie.direct_url, master)
        root = ET.fromstring(didl_response([movie], False, "http://192.168.1.20:1234"))
        resource = root.find(f".//{{{DIDL_NS}}}res")
        self.assertEqual(resource.text, master)
        self.assertEqual(resource.attrib, {"protocolInfo": f"http-get:*:{HLS_TYPE}:*"})
        self.assertIn(master, usb_playlist([movie]))

    def test_hls_rejects_a_segment_with_an_invalid_certificate(self):
        master = "https://video.example.com/master.m3u8"
        playlist = self.response(master, b"#EXTM3U\n#EXTINF:4.0,\nhttps://cdn.example.com/first.ts\n")
        with patch("streamer.open_source", side_effect=[playlist, ssl.SSLCertVerificationError("hostname mismatch")]):
            with self.assertRaisesRegex(VideoError, "certificate"):
                inspect_video(master, "Bad certificate", direct=True)

    def test_hls_tries_the_alternate_rendition_if_the_first_fails(self):
        master = "https://video.example.com/master.m3u8"
        first = "https://video.example.com/first.m3u8"
        second = "https://video.example.com/second.m3u8"
        items = [
            self.response(master, b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nfirst.m3u8\n#EXT-X-STREAM-INF:BANDWIDTH=2\nsecond.m3u8\n"),
            self.response(first, b"#EXTM3U\n#EXTINF:4.0,\nhttps://cdn.example.com/bad.ts\n"),
            ssl.SSLCertVerificationError("hostname mismatch"),
            self.response(second, b"#EXTM3U\n#EXTINF:4.0,\nhttps://cdn.example.com/good.ts\n"),
            self.response("https://cdn.example.com/good.ts", b"G", 206, "video/mp2t"),
        ]
        with patch("streamer.open_source", side_effect=items):
            self.assertEqual(inspect_video(master, "Sample", direct=True).direct_url, master)

    def test_hls_rejects_protected_streams_and_relay_mode(self):
        master = "https://video.example.com/master.m3u8"
        response = self.response(master, b'#EXTM3U\n#EXT-X-KEY:METHOD=SAMPLE-AES,URI="skd://key"\n#EXTINF:4.0,\nmedia.ts\n')
        with patch("streamer.open_source", return_value=response) as fetch:
            with self.assertRaisesRegex(VideoError, "direct mode"):
                inspect_video(master, "Sample")
            fetch.assert_not_called()
            with self.assertRaisesRegex(VideoError, "protected player"):
                inspect_video(master, "Sample", direct=True)

    @staticmethod
    def response(url, body, status=200, content_type="application/vnd.apple.mpegurl"):
        connection = unittest.mock.Mock()
        response = io.BytesIO(body)
        response.status = status
        response.getheader = lambda name: content_type if name == "Content-Type" else None
        return url, connection, response


if __name__ == "__main__":
    unittest.main()
