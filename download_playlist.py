import argparse
import getpass
import io
import re
import shutil
import subprocess
import sys
from glob import escape
from optparse import OptParseError
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

try:
    from yt_dlp import YoutubeDL, parse_options
    from yt_dlp.cookies import CookieLoadError
    from yt_dlp.postprocessor.common import PostProcessor
    from yt_dlp.utils import MEDIA_EXTENSIONS, PostProcessingError
except ModuleNotFoundError as error:
    if error.name != "yt_dlp":
        raise
    raise SystemExit("找不到 yt-dlp。请先运行 conda activate yt-dlp。") from None


DOWNLOAD_DIR = Path(__file__).resolve().parent / "downloads"
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}
ENGLISH_LANG = re.compile(r"^en(?:[-.]|$)", re.IGNORECASE)
SRT_TIMING = re.compile(r"(\d{2}:\d{2}:\d{2}[,.]\d{3})\s+-->\s+(\d{2}:\d{2}:\d{2}[,.]\d{3})")


def youtube_url(value):
    parts = urlsplit(value.strip())
    if parts.scheme not in {"http", "https"}:
        raise ValueError("Invalid YouTube URL")

    host = parts.hostname
    path = parts.path.rstrip("/")
    query = parse_qs(parts.query)
    if host in YOUTUBE_HOSTS and path in {"/playlist", "/watch"} and "list" in query:
        playlist_ids = query["list"]
        if len(playlist_ids) == 1 and re.fullmatch(r"[A-Za-z0-9_-]+", playlist_ids[0]):
            return f"https://www.youtube.com/playlist?list={playlist_ids[0]}", True
        raise ValueError("Invalid YouTube playlist URL")

    video_id = ""
    if host in {"youtu.be", "www.youtu.be"}:
        video_id = path.removeprefix("/")
    elif host in YOUTUBE_HOSTS:
        if path == "/watch":
            video_ids = query.get("v", [])
            if len(video_ids) == 1:
                video_id = video_ids[0]
        else:
            prefix, _, video_id_from_path = path.rpartition("/")
            if prefix in {"/shorts", "/live", "/embed"}:
                video_id = video_id_from_path

    if re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        return f"https://www.youtube.com/watch?v={video_id}", False
    raise ValueError("Invalid YouTube video or playlist URL")


def cookie_stream(header):
    if "\r" in header or "\n" in header:
        raise ValueError("请只粘贴一行 Cookie 请求头。")

    header = re.sub(r"^cookie:[ \t]*", "", header.strip(), count=1, flags=re.IGNORECASE)
    cookies = {}
    for pair in header.split(";"):
        if not pair.strip():
            continue
        name, separator, value = pair.strip().partition("=")
        if (
            not separator
            or not re.fullmatch(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+", name)
            or re.search(r"[^\x20-\x7e]", value)
        ):
            raise ValueError("Cookie 格式有误。请使用 name=value; other=value 格式。")
        # A request may contain the same name for multiple paths. Keep the first value.
        cookies.setdefault(name, value)

    if not cookies:
        raise ValueError("Cookie 请求头里没有可用的名称和值。")

    # The header has no domain, path, or expiry metadata. Scope it to YouTube's HTTPS host.
    lines = ["# Netscape HTTP Cookie File\n"]
    lines.extend(f"www.youtube.com\tFALSE\t/\tTRUE\t0\t{name}\t{value}\n" for name, value in cookies.items())
    return io.StringIO("".join(lines))


def prompt_cookie():
    prompt = "请粘贴 YouTube Cookie 请求头（输入隐藏，留空则匿名访问）："
    if sys.stdin.isatty():
        return getpass.getpass(prompt)
    print(prompt, file=sys.stderr, flush=True)
    return sys.stdin.readline().rstrip("\r\n")


def english_tracks(tracks, *, automatic=False):
    for lang, formats in tracks.items():
        if not ENGLISH_LANG.match(lang):
            continue
        if automatic:
            # YouTube also lists machine translations under automatic captions.
            formats = [
                track for track in formats
                if "tlang" not in parse_qs(urlsplit(track["url"]).query, keep_blank_values=True)
            ]
        if formats:
            yield lang, formats


class PlaylistDownloader(YoutubeDL):
    def existing_file(self, filepaths, *, default_overwrite=True):
        filepaths = tuple(filepaths)
        existing = super().existing_file(filepaths, default_overwrite=default_overwrite)
        if existing or default_overwrite:
            return existing

        # yt-dlp uses default_overwrite=False for the final video. The selected
        # container may differ from the file on disk for older downloads.
        for filename in filepaths:
            path = Path(filename)
            if not path.suffix:
                continue
            for ext in MEDIA_EXTENSIONS.video:
                candidate = path.with_suffix(f".{ext}")
                if candidate.is_file():
                    return str(candidate)
        return None

    def _write_subtitles(self, info_dict, filename):
        output_name = self.prepare_filename(info_dict, "subtitle")
        if output_name:
            base = Path(output_name)
            requested = info_dict.get("requested_subtitles") or {}
            matches = {}
            for path in sorted(base.parent.glob(f"{escape(base.stem)}.[eE][nN]*.srt")):
                lang = path.stem[len(base.stem) + 1:]
                if ENGLISH_LANG.match(lang) and path.is_file():
                    matches[lang] = path
            if matches:
                lang = next((code for code in requested if code in matches), next(iter(matches)))
                path = str(matches[lang])
                info_dict["requested_subtitles"] = {
                    lang: {**requested.get(lang, {}), "ext": "srt", "filepath": path},
                }
                self.to_screen(f"[字幕] 已有 {matches[lang].name}，跳过下载")
                return [(path, path)]
        return super()._write_subtitles(info_dict, filename)

    def process_subtitles(self, video_id, normal_subtitles, automatic_captions):
        manual = dict(english_tracks(normal_subtitles or {}))
        if manual:
            lang = "en" if "en" in manual else next(iter(manual))
            self.to_screen(f"[字幕] {video_id} 使用人工提供的英文字幕（{lang}）")
            return super().process_subtitles(video_id, {lang: manual[lang]}, {})

        automatic = dict(english_tracks(automatic_captions or {}, automatic=True))
        if automatic:
            preferred = (code for code in ("en-orig", "en") if code in automatic)
            lang = next(preferred, next(iter(automatic)))
            self.to_screen(f"[字幕] {video_id} 使用自动生成的英文字幕（{lang}）")
            return super().process_subtitles(video_id, {}, {lang: automatic[lang]})

        self.to_screen(f"[字幕] {video_id} 无可用英文字幕，继续下载视频")
        return None


def single_line_srt(source):
    cues = []
    for block in re.split(r"\n\s*\n", source.strip()):
        lines = block.splitlines()
        timing = SRT_TIMING.match(lines[1]) if len(lines) >= 3 else None
        if timing is None:
            raise PostProcessingError("SRT 字幕格式无效，无法生成单行字幕。")
        start, end = (value.replace(".", ",") for value in timing.groups())
        cues.append((start, end, " ".join(line.strip() for line in lines[2:])))

    # YouTube rolling captions overlap. Switch to the new cue at its start time.
    cues.sort(key=lambda cue: cue[0])
    blocks = []
    for index, (start, end, text) in enumerate(cues):
        if index + 1 < len(cues):
            end = min(end, cues[index + 1][0])
        if start < end:
            blocks.append(f"{len(blocks) + 1}\n{start} --> {end}\n{text}\n")
    if not blocks:
        raise PostProcessingError("SRT 字幕没有可烧录的字幕段。")
    return "\n".join(blocks)


class BurnSubtitlesPP(PostProcessor):
    def run(self, info):
        video = Path(info["filepath"])
        subtitles = info.get("requested_subtitles")
        if not subtitles:
            return [], info

        track = next(iter(subtitles.values()))
        subtitle_path = track.get("filepath")
        if not subtitle_path:
            raise PostProcessingError(f"英文字幕下载失败，无法烧录：{video.name}")

        subtitle = Path(subtitle_path)
        if subtitle.suffix.lower() != ".srt" or not subtitle.is_file():
            raise PostProcessingError(f"找不到可烧录的 SRT 字幕：{subtitle}")

        output = video.with_name(f"{video.stem}.single-line.burned.mp4")
        if output.is_file() and output.stat().st_size > 0:
            self.to_screen(f"已有 {output.name}，跳过烧录")
            return [], info

        self.to_screen(f"使用 VideoCaptioner 烧录字幕：{subtitle.name}")
        try:
            with TemporaryDirectory(prefix=".burn-", dir=video.parent) as temp_dir:
                temp_path = Path(temp_dir)
                single_line = temp_path / "subtitle.srt"
                subtitle_text = subtitle.read_text(encoding="utf-8-sig")
                single_line.write_text(single_line_srt(subtitle_text), encoding="utf-8")
                rendered = temp_path / "video.mp4"
                subprocess.run([
                    "videocaptioner", "synthesize", str(video), "-s", str(single_line),
                    "--subtitle-mode", "hard", "-o", str(rendered),
                ], check=True)
                if not rendered.is_file() or rendered.stat().st_size == 0:
                    raise PostProcessingError(f"VideoCaptioner 未生成视频：{output.name}")
                rendered.replace(output)
        except (OSError, UnicodeError, subprocess.CalledProcessError) as error:
            raise PostProcessingError(f"字幕烧录失败（{video.name}）：{error}") from error

        self.to_screen(f"硬字幕视频已保存：{output}")
        return [], info


def main():
    parser = argparse.ArgumentParser(description="下载最高 1080p 的 YouTube 视频，并烧录可用的英文字幕。")
    parser.add_argument("--first-only", action="store_true", help="试跑模式，仅下载播放列表第一条视频。")
    parser.add_argument("--url", metavar="URL", help="YouTube 视频或播放列表链接。省略时交互询问。")
    auth = parser.add_mutually_exclusive_group()
    auth.add_argument(
        "--cookie",
        metavar="HEADER",
        help="YouTube 的 Cookie 请求头，例如 'name=value; other=value'。留空则匿名访问。",
    )
    auth.add_argument(
        "--cookies-from-browser",
        metavar="BROWSER[+KEYRING][:PROFILE][::CONTAINER]",
        help="使用已登录 YouTube 的浏览器会话，例如 firefox、chrome 或 'chrome:Profile 1'。",
    )
    args = parser.parse_args()
    browser_spec = None
    if args.cookies_from_browser is not None:
        browser = args.cookies_from_browser.strip()
        if not browser:
            parser.error("--cookies-from-browser 需要指定浏览器。")
        try:
            parsed = parse_options(["--ignore-config", f"--cookies-from-browser={browser}"])
        except OptParseError:
            parser.error("--cookies-from-browser 的浏览器或配置格式无效，请查看 --help。")
        browser_spec = parsed.ydl_opts["cookiesfrombrowser"]

    missing = [name for name in ("ffmpeg", "deno", "videocaptioner") if shutil.which(name) is None]
    if missing:
        print(f"当前 PATH 找不到 {', '.join(missing)}，请检查 yt-dlp 环境。", file=sys.stderr)
        return 1

    url = None
    if args.url is not None:
        try:
            url, is_playlist = youtube_url(args.url)
        except ValueError:
            parser.error("--url 需要有效的 YouTube 视频或播放列表链接。")
    while url is None:
        value = input("请粘贴 YouTube 视频或播放列表链接（留空退出）：")
        if not value.strip():
            return 0
        try:
            url, is_playlist = youtube_url(value)
        except ValueError:
            print("请粘贴有效的 YouTube 视频或播放列表链接。")

    download_dir = DOWNLOAD_DIR
    filename = "%(title).150B [%(id)s].%(ext)s"
    if is_playlist:
        filename = f"%(playlist_title,playlist_id).120B [%(playlist_id)s]/%(playlist_index)03d - {filename}"
    else:
        download_dir = DOWNLOAD_DIR / "single"

    options = {
        "format": "bestvideo*[height<=1080][ext=mp4]+bestaudio[ext=m4a]/best[height<=1080][ext=mp4]",
        "merge_output_format": "mp4",
        "paths": {"home": str(download_dir)},
        "outtmpl": filename,
        "noplaylist": not is_playlist,
        "writesubtitles": True,
        "writeautomaticsub": True,
        "subtitlesformat": "srt/vtt/ttml/best",
        "postprocessors": [{"key": "FFmpegSubtitlesConvertor", "format": "srt", "when": "before_dl"}],
        "js_runtimes": {"deno": {}},
        "ignoreerrors": True,
        "continuedl": True,
        "overwrites": False,
        "socket_timeout": 15,
    }
    if is_playlist and args.first_only:
        options.update(playlist_items="1", lazy_playlist=True)
    if browser_spec is not None:
        options["cookiesfrombrowser"] = browser_spec
    else:
        while True:
            header = args.cookie if args.cookie is not None else prompt_cookie()
            if not header.strip():
                break
            try:
                options["cookiefile"] = cookie_stream(header)
                break
            except ValueError as error:
                if args.cookie is not None:
                    parser.error(str(error))
                print(error, file=sys.stderr)

    print(f"保存位置：{download_dir}")
    if is_playlist:
        mode = "试跑模式，仅下载第一条视频。" if args.first_only else "正在处理完整播放列表。"
    else:
        mode = "正在处理单个视频。"
    print(mode, flush=True)
    try:
        with PlaylistDownloader(options) as downloader:
            downloader.add_post_processor(BurnSubtitlesPP(), when="after_move")
            status = downloader.download([url])
    except CookieLoadError:
        print("无法读取 Cookie，请检查输入格式或所选浏览器配置。", file=sys.stderr)
        return 1
    if status:
        print("下载或字幕烧录失败，请查看上方日志。", file=sys.stderr)
    return status


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except EOFError:
        raise SystemExit(0) from None
    except KeyboardInterrupt:
        print("\n下载已中止。", file=sys.stderr)
        raise SystemExit(130) from None
