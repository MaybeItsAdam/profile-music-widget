import re
import time
from dataclasses import dataclass
from urllib.parse import quote_plus

import requests


@dataclass(frozen=True)
class ListenBrainzTrack:
    artist: str
    album: str | None
    title: str
    url: str
    thumbnail_url: str | None
    duration_seconds: int
    duration_label: str
    elapsed_seconds: int
    is_playing_now: bool

    @property
    def channel_name(self) -> str:
        if self.album:
            return f"{self.artist} • {self.album}"
        return self.artist


class ListenBrainzClient:
    API_BASE = "https://api.listenbrainz.org/1"

    def __init__(self, *, timeout: int = 8) -> None:
        self.timeout = timeout
        self.headers = {
            "User-Agent": "profile-music-widget/1.0 (+https://github.com/MaybeItsAdam/profile-music-widget)",
            "Accept": "application/json",
        }

    def fetch_current_or_recent(self, username: str) -> ListenBrainzTrack | None:
        user = username.strip()
        if not user:
            return None

        # 1. Try live "playing-now" first
        listen = self._fetch_first_listen(f"{self.API_BASE}/user/{quote_plus(user)}/playing-now")
        is_playing_now = listen is not None

        # 2. Fall back to most recent scrobble
        if listen is None:
            listen = self._fetch_first_listen(
                f"{self.API_BASE}/user/{quote_plus(user)}/listens",
                params={"count": 1},
            )
            if listen is None:
                return None

        meta = listen.get("track_metadata") or {}
        additional = meta.get("additional_info") or {}
        mbid_mapping = meta.get("mbid_mapping") or {}

        title = (meta.get("track_name") or "").strip() or "Unknown Track"
        artist = (meta.get("artist_name") or "").strip() or "Unknown Artist"
        album = (meta.get("release_name") or "").strip() or None

        duration_s = self._extract_duration_seconds(additional)
        thumb_url, itunes_dur = self._resolve_artwork_and_duration(
            artist=artist,
            title=title,
            album=album,
            additional=additional,
            mbid_mapping=mbid_mapping,
        )
        if duration_s is None and itunes_dur is not None:
            duration_s = itunes_dur
        if duration_s is None or duration_s <= 0:
            duration_s = 240

        elapsed_s = 0
        if is_playing_now:
            started_at = listen.get("listened_at") or listen.get("created")
            if isinstance(started_at, (int, float)) and started_at > 0:
                delta = int(time.time() - started_at)
                if 0 < delta < duration_s:
                    elapsed_s = delta

        url = self._resolve_track_url(artist=artist, title=title, additional=additional)

        return ListenBrainzTrack(
            artist=artist,
            album=album,
            title=title,
            url=url,
            thumbnail_url=thumb_url,
            duration_seconds=duration_s,
            duration_label=self._format_duration(duration_s),
            elapsed_seconds=elapsed_s,
            is_playing_now=is_playing_now,
        )

    def _fetch_first_listen(self, url: str, params: dict | None = None) -> dict | None:
        try:
            r = requests.get(url, params=params, headers=self.headers, timeout=self.timeout)
            if r.status_code != 200:
                return None
            payload = r.json().get("payload") or {}
            listens = payload.get("listens") or []
            if listens and isinstance(listens[0], dict):
                return listens[0]
        except Exception:
            return None
        return None

    @staticmethod
    def _extract_duration_seconds(additional: dict) -> int | None:
        raw_ms = additional.get("duration_ms")
        if raw_ms is not None:
            try:
                val = int(round(float(raw_ms) / 1000.0))
                if val > 0:
                    return val
            except (TypeError, ValueError):
                pass
        raw_s = additional.get("duration")
        if raw_s is not None:
            try:
                val = int(round(float(raw_s)))
                if val > 0:
                    return val
            except (TypeError, ValueError):
                pass
        return None

    def _resolve_artwork_and_duration(
        self,
        *,
        artist: str,
        title: str,
        album: str | None,
        additional: dict,
        mbid_mapping: dict,
    ) -> tuple[str | None, int | None]:
        itunes_art, itunes_dur = self._lookup_itunes(artist, title, album)
        if itunes_art:
            return itunes_art, itunes_dur

        caa_release = mbid_mapping.get("caa_release_mbid") or additional.get("release_mbid")
        if caa_release:
            caa_url = f"https://coverartarchive.org/release/{caa_release}/front-250"
            return caa_url, itunes_dur

        origin_url = additional.get("origin_url") or ""
        m = re.search(r"(?:v=|youtu\.be/)([A-Za-z0-9_-]{11})", str(origin_url))
        if m:
            return f"https://i.ytimg.com/vi/{m.group(1)}/mqdefault.jpg", itunes_dur

        return None, itunes_dur

    def _lookup_itunes(
        self, artist: str, title: str, album: str | None
    ) -> tuple[str | None, int | None]:
        query = f"{artist} {title}"
        try:
            r = requests.get(
                "https://itunes.apple.com/search",
                params={"term": query, "entity": "song", "limit": 3},
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=4,
            )
            if r.status_code != 200:
                return None, None
            results = r.json().get("results") or []
            if not results:
                return None, None

            best = results[0]
            if album:
                album_cf = album.casefold()
                for item in results:
                    if album_cf in (item.get("collectionName") or "").casefold():
                        best = item
                        break

            art = best.get("artworkUrl100") or best.get("artworkUrl60")
            if art:
                art = re.sub(r"/\d+x\d+bb\.", "/600x600bb.", art)
            dur_ms = best.get("trackTimeMillis")
            dur_s = int(round(dur_ms / 1000.0)) if isinstance(dur_ms, (int, float)) and dur_ms > 0 else None
            return art, dur_s
        except Exception:
            return None, None

    @staticmethod
    def _resolve_track_url(*, artist: str, title: str, additional: dict) -> str:
        origin = additional.get("origin_url")
        if isinstance(origin, str) and origin.startswith(("http://", "https://")):
            return origin
        spotify = additional.get("spotify_id")
        if isinstance(spotify, str) and spotify.startswith(("http://", "https://")):
            return spotify
        return f"https://music.youtube.com/search?q={quote_plus(f'{artist} {title}')}"

    def fetch_image_bytes(self, url: str) -> tuple[bytes, str] | None:
        try:
            r = requests.get(
                url,
                headers={"User-Agent": "Mozilla/5.0", "Accept": "image/*,*/*;q=0.8"},
                timeout=self.timeout,
            )
            if r.status_code != 200 or not r.content:
                return None
            ctype = r.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if not ctype.startswith("image/"):
                ctype = "image/jpeg"
            return r.content, ctype
        except Exception:
            return None

    @staticmethod
    def _format_duration(seconds: int) -> str:
        if seconds < 0:
            seconds = 0
        h, rem = divmod(seconds, 3600)
        m, s = divmod(rem, 60)
        if h > 0:
            return f"{h}:{m:02d}:{s:02d}"
        return f"{m:02d}:{s:02d}"
