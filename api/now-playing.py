import base64
import os
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from generate_widget import (  # noqa: E402
    parse_background,
    parse_corner_radius_scale,
    scaled_rx,
    to_base64,
    to_plain_bg_data,
)
from tools.listenbrainz_client import ListenBrainzClient  # noqa: E402
from tools.render_svg import RenderContext, SvgRenderer  # noqa: E402
from tools.youtube_client import YouTubeClient  # noqa: E402

FALLBACK_THUMB_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256" viewBox="0 0 256 256">'
    '<rect width="256" height="256" fill="#1e2230"/>'
    '<path d="M104 166a22 22 0 1 1-14-20.5V82l84-16v84a22 22 0 1 1-14-20.5V88l-56 10.6V166z" '
    'fill="rgba(255,255,255,0.65)"/>'
    "</svg>"
)


def _render_live_svg(params: dict[str, list[str]]) -> str:
    def get_param(name: str, default: str = "") -> str:
        vals = params.get(name)
        return vals[0].strip() if vals and vals[0].strip() else default

    user = get_param("user", os.getenv("LISTENBRAINZ_USER", ""))
    theme_input = get_param("theme", "default.svg")
    background_mode = parse_background(get_param("background", "plain"))
    corner_scale = parse_corner_radius_scale(get_param("corner_radius_scale", "1.0"))
    fallback_playlist = get_param("fallback_playlist", os.getenv("YT_PLAYLIST_ID", ""))

    if theme_input not in {"default.svg", "yt_phone.svg"}:
        theme_input = "default.svg"
    theme_path = ROOT / "themes" / theme_input

    lb = ListenBrainzClient()
    svg_renderer = SvgRenderer()

    track = lb.fetch_current_or_recent(user) if user else None

    if track is not None:
        title = track.title
        channel_name = track.channel_name
        url = track.url
        duration_seconds = track.duration_seconds
        duration_label = track.duration_label
        elapsed_seconds = track.elapsed_seconds

        img_result = lb.fetch_image_bytes(track.thumbnail_url) if track.thumbnail_url else None
        if img_result:
            thumb_data = to_base64(img_result[0], img_result[1])
            color1, color2 = svg_renderer.extract_color_from_img(thumb_data)
        else:
            thumb_data = to_base64(FALLBACK_THUMB_SVG.encode("utf-8"), "image/svg+xml")
            color1, color2 = "#1e2230", "#11131c"
    elif fallback_playlist:
        yt = YouTubeClient()
        entry = yt.pick_random_entry(fallback_playlist)
        title = entry.title
        channel_name = entry.channel_name
        url = entry.url
        duration_seconds = entry.duration_seconds
        duration_label = entry.duration_label
        elapsed_seconds = 0
        img_bytes, mime = yt.image_url_to_base64(entry.thumbnail_url)
        thumb_data = to_base64(img_bytes, mime)
        color1, color2 = svg_renderer.extract_color_from_img(thumb_data)
    else:
        title = "Nothing playing yet"
        channel_name = f"ListenBrainz • {user}" if user else "Pass ?user=<listenbrainz_username>"
        url = f"https://listenbrainz.org/user/{user}/" if user else "https://listenbrainz.org/"
        duration_seconds = 240
        duration_label = "04:00"
        elapsed_seconds = 0
        thumb_data = to_base64(FALLBACK_THUMB_SVG.encode("utf-8"), "image/svg+xml")
        color1, color2 = "#1e2230", "#11131c"

    bg_data = to_plain_bg_data(color1) if background_mode == "plain" else thumb_data

    is_phone_theme = theme_input == "yt_phone.svg"
    card_base = 14 if is_phone_theme else 12
    card_border_base = 13 if is_phone_theme else card_base
    thumb_base = 8 if is_phone_theme else 6
    thumb_inner_base = 7 if is_phone_theme else thumb_base

    track_begin = f"-{elapsed_seconds}s" if elapsed_seconds > 0 else "0s"

    ctx = RenderContext(
        title=title,
        url=url,
        thumb_data=thumb_data,
        bg_data=bg_data,
        time_left="00:00",
        time_right=duration_label,
        channel_name=channel_name,
        color_1=color1,
        color_2=color2,
        card_rx=scaled_rx(card_base, corner_scale),
        card_border_rx=scaled_rx(card_border_base, corner_scale),
        thumb_rx=scaled_rx(thumb_base, corner_scale),
        thumb_inner_rx=scaled_rx(thumb_inner_base, corner_scale),
        track_dur_s=str(max(1, duration_seconds)),
        track_begin_s=track_begin,
    )
    return svg_renderer.render(theme_path, ctx)


class handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        try:
            svg = _render_live_svg(params)
            body = svg.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-store, must-revalidate, max-age=0")
            self.send_header("Pragma", "no-cache")
            self.send_header("Expires", "0")
            self.end_headers()
            self.wfile.write(body)
        except Exception as exc:
            err_svg = (
                '<svg xmlns="http://www.w3.org/2000/svg" width="560" height="160" viewBox="0 0 560 160">'
                '<rect width="560" height="160" rx="12" fill="#181820"/>'
                '<text x="24" y="84" fill="#fff" font-family="sans-serif" font-size="14">'
                f"Widget error: {base64.b64encode(str(exc).encode()).decode()[:60]}"
                "</text></svg>"
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-store, must-revalidate, max-age=0")
            self.end_headers()
            self.wfile.write(err_svg)
