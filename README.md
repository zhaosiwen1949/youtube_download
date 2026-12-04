# YouTube 视频下载工具

[download_playlist.py](download_playlist.py) 支持下载单个 YouTube 视频或整个播放列表，画质最高 1080p。每条视频优先下载人工提供的英文字幕，其次使用 YouTube 自动生成的英文字幕（CC）。字幕保存为 `.srt`，并由 VideoCaptioner 烧录到独立的 `.single-line.burned.mp4` 文件。没有英文字幕时，仅保存原视频。

## 运行环境

在项目目录激活 `yt-dlp` Conda 环境。首次使用时安装 [VideoCaptioner](https://github.com/WEIFENG2333/VideoCaptioner)。`ffmpeg` 需支持 `ass` 滤镜和 `libx264` 编码，`deno` 需能从当前终端调用。

```bash
conda activate yt-dlp
python -m pip install videocaptioner httpx
python -m yt_dlp --version
videocaptioner synthesize --help
ffmpeg -version
deno --version
```

如果 VideoCaptioner 1.4.2 提示 `Style preset not found: 'default'`，可从官方版本补齐 PyPI 包缺少的默认字幕样式。

```bash
style_dir="${XDG_DATA_HOME:-$HOME/.local/share}/VideoCaptioner/resource/subtitle_style"
mkdir -p "$style_dir"
curl -fL 'https://raw.githubusercontent.com/WEIFENG2333/VideoCaptioner/v1.4.2/resource/subtitle_style/ass-default.json' \
  -o "$style_dir/ass-default.json"
```

## 交互式运行

运行脚本后，按提示粘贴单个视频或播放列表链接。首次下载播放列表时，可以加 `--first-only` 只试跑第一条。

```bash
python download_playlist.py
```

1. 粘贴 YouTube 视频或播放列表链接，按回车。留空会退出。
2. 如果需要登录，粘贴从 YouTube 请求中复制的 Cookie，按回车。终端会隐藏输入。直接按回车会匿名访问。

普通 `watch?v=...` 链接、`youtu.be` 短链接和 Shorts 链接都可以下载单个视频。`watch` 链接带 `list=` 时会按播放列表处理。如果只要其中一个视频，可以使用该视频的 `youtu.be` 分享链接，或从 `watch` 链接中去掉 `list=` 参数。

## 使用命令行参数

同时提供 `--url` 和 `--cookie` 时，脚本会直接开始处理。下面的 Cookie 值仅用于演示格式，整段参数用引号包住，以便 Bash 正确处理空格和分号。

```bash
python download_playlist.py --first-only \
  --url 'https://www.youtube.com/playlist?list=PLMrJAkhIeNNSVjnsviglFoY2nXildDCcv' \
  --cookie 'Cookie: name=value; other=value'
```

下载单个视频并匿名访问的示例。

```bash
python download_playlist.py --url 'https://www.youtube.com/watch?v=gXbThCXjZFM' --cookie ''
```

真实 Cookie 建议通过交互模式输入，命令行参数可能出现在 Shell 历史和进程列表中。脚本接受带 `Cookie:` 前缀的整行，也接受只复制值。它会在内存中转换成 `yt-dlp` 可读的格式。

| 参数 | 用途 |
| --- | --- |
| `--url URL` | 指定单个视频或播放列表链接。省略时询问链接。 |
| `--cookie HEADER` | 指定 Cookie 请求头。省略时询问 Cookie，除非选择了 `--cookies-from-browser`。传入 `--cookie ''` 可直接匿名访问。 |
| `--cookies-from-browser BROWSER` | 读取指定浏览器的 Cookie，可指定 Profile。与 `--cookie` 二选一。 |
| `--first-only` | 对播放列表只下载第一条视频。省略时处理整个播放列表。 |
| `--help` | 查看命令行帮助。 |

## 从 Windows Chrome 获取 Cookie

1. 在 Windows Chrome 中登录 YouTube，打开一个可播放的 YouTube 视频页面。
2. 按 `F12` 打开开发者工具，切到 **网络（Network）**，再按 `Ctrl+R` 刷新页面。
3. 在请求列表中选择 **文档（Doc）**，点开 `www.youtube.com` 下 `watch?v=...` 的页面请求。
4. 打开 **标头（Headers）→ 请求标头（Request Headers）**，找到 `cookie` 并复制完整值。如果有 **查看源代码（view source）**，也可以复制整行 `cookie: ...`。[Chrome 开发者工具文档](https://developer.chrome.com/docs/devtools/network/reference#headers)
5. 回到 WSL 终端，在脚本的 Cookie 提示处粘贴并按回车。Cookie 是登录凭证，请留在本机，避免发到聊天或提交到仓库。

### 直接读取浏览器 Cookie

如果你在 **WSL 内的 Firefox** 登录了 YouTube，可以让脚本读取该浏览器的 Cookie。

```bash
python download_playlist.py --first-only --cookies-from-browser firefox
```

如果下载脚本和 Chrome 都在同一个 Linux 环境中，可以用 `--cookies-from-browser 'chrome:Default'` 或 `--cookies-from-browser 'chrome:Profile 1'`。在已登录 YouTube 的 Chrome 窗口打开 `chrome://version`，查看 **个人资料路径（Profile Path）** 的最后一段来确定 Profile 名称。[Chromium 文档](https://chromium.googlesource.com/chromium/src/%2B/HEAD/docs/user_data_dir.md#current-location)

WSL 中的 `yt-dlp` 可以访问挂载在 `/mnt/c/` 下的 Windows Chrome 文件，但无法用 Linux 的解密方式读取 Windows Chrome 的登录 Cookie。使用 Windows Chrome 时，按上一节的步骤复制请求头即可。[Chrome Cookie 加密说明](https://security.googleblog.com/2024/07/improving-security-of-chrome-cookies-on.html) · [yt-dlp 实现](https://github.com/yt-dlp/yt-dlp/blob/master/yt_dlp/cookies.py)

## 字幕烧录与保存位置

下载结束后，脚本会生成临时 SRT，将同一条字幕里的换行合并为空格，并在下一条开始时结束上一条，避免两条字幕同时显示。VideoCaptioner 会把处理后的字幕烧录到画面，下载的 SRT 会随原视频保留。可用指定播放列表的第一条视频试跑。

```bash
python download_playlist.py --first-only \
  --url 'https://www.youtube.com/watch?v=jNC0jxb0OxE&list=PLMrJAkhIeNNT_Xh3Oy0Y4LTj0Oxo8GqsC' \
  --cookie ''
```

文件保存在脚本旁的 `downloads/` 中。单个视频保存在 `downloads/single/`，播放列表各有一个目录。视频文件名包含标题和 ID，列表视频还包含序号。

```text
downloads/
├── single/
│   ├── 视频标题 [视频ID].mp4
│   ├── 视频标题 [视频ID].single-line.burned.mp4
│   └── 视频标题 [视频ID].en.srt
└── 播放列表标题 [列表ID]/
    ├── 001 - 视频标题 [视频ID].mp4
    ├── 001 - 视频标题 [视频ID].single-line.burned.mp4
    └── 001 - 视频标题 [视频ID].en.srt
```

### 继续下载

中断后重新运行原命令即可继续，无需添加参数。脚本会在对应的下载目录中分别查找同一文件名前缀的视频和英文 `.srt`。已有视频或字幕会跳过对应下载，只补齐缺少的文件。已有视频即使是另一种容器格式（例如上次保存的 MKV），也可复用。

请保留 `.part` 临时文件，`yt-dlp` 会在支持续传时接着下载。脚本会复用已完成的 `.single-line.burned.mp4`。如果更新了 SRT 并需要重新烧录，可以先移走对应的 `.single-line.burned.mp4` 再运行原命令。

## 常见问题

- **YouTube 提示 `Sign in to confirm you’re not a bot`**。在浏览器确认已登录且能播放视频，重新复制当前请求的 Cookie，再用 `--first-only` 试跑。
- **代理连接提示 `Operation not permitted`**。在实际运行脚本的同一个 WSL 终端执行 `wget --spider https://www.youtube.com/`，确认该终端可以通过代理访问 YouTube。
